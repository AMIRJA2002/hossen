"""
منطق اصلی فرایند لیست‌ها:
دریافت فایل → اعتبارسنجی (قوانین ستون‌ها) → تداخل → تایید موارد فرعی (کاهشی) → ارسال به بیمه.

ثبت «بیمه‌شده» و «پایان بیمه» در services/coverage.py است؛ ارسال لیست به بیمه به‌تنهایی
کسی را بیمه‌شده ثبت نمی‌کند.
ویوها فقط این توابع را صدا می‌زنند تا منطق در یک جا باشد و بعدا راحت به API تبدیل شود.
"""

import os

import jdatetime
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import (
    AuditEvent, Conflict, Contact, Employee, MessageTemplate, PanelSettings, Submission, SubmissionRow,
)
from .audit import log_event
from .eitaa import notify
from .excel import ExcelStructureError, parse_workbook
from .excel_format import FIELD_MAP
from .rules import RuleSet

Kind = Submission.Kind
Status = Submission.Status
RowStatus = SubmissionRow.Status

DEFAULT_TEMPLATES = {
    MessageTemplate.Key.RECEIVED: (
        "📥 {company}\n"
        "فایل «{kind}» به همراه نامه پیوست{letter} دریافت شد و در حال بررسی است.\n"
        "شماره پیگیری: {ref}\n"
        "زمان دریافت: {date}"
    ),
    MessageTemplate.Key.INVALID: (
        "⚠️ {company}\n"
        "«{kind}» با شماره پیگیری {ref} رد شد.\n"
        "تعداد کل سطرها: {total} — سطرهای دارای خطا: {error_count}\n"
        "لطفاً موارد زیر اصلاح و فایل به همراه نامه مجدداً ارسال شود:\n\n"
        "{errors}"
    ),
    MessageTemplate.Key.TO_INSURER: (
        "{insurer} محترم\n"
        "با سلام و احترام، «{kind}» کارکنان شرکت {company} شامل {count} نفر "
        "جهت اقدام لازم پیوست می‌باشد.\n"
        "شماره پیگیری: {ref}\n"
        "زمان ارسال: {date}"
    ),
    MessageTemplate.Key.FORWARDED: (
        "✅ {company}\n"
        "«{kind}» با شماره پیگیری {ref} تایید شد و برای بیمه {insurer} ارسال گردید ({count} نفر)."
    ),
    MessageTemplate.Key.TEST: (
        "🔔 پیام آزمایشی سامانه بیمه کارکنان\n"
        "اتصال ایتا برقرار است. زمان: {date}"
    ),
}

PLACEHOLDERS = {
    "company": "نام شرکت پیمانکار", "kind": "نوع لیست", "ref": "شماره پیگیری", "date": "تاریخ و ساعت (شمسی)",
    "letter": "شماره نامه", "total": "تعداد کل سطرها", "error_count": "تعداد سطرهای خطادار",
    "errors": "متن خطاها", "insurer": "نام شرکت بیمه", "count": "تعداد نفرات ارسالی",
}

MAX_ERROR_LINES = 60


class WorkflowError(Exception):
    pass


# ---------------------------------------------------------------------------
# قالب پیام
# ---------------------------------------------------------------------------
class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def get_template(key):
    tpl, _ = MessageTemplate.objects.get_or_create(key=key, defaults={"body": DEFAULT_TEMPLATES[key]})
    return tpl.body


def jalali_now():
    return jdatetime.datetime.fromgregorian(datetime=timezone.localtime()).strftime("%Y/%m/%d ساعت %H:%M")


def current_period():
    """ماه شمسی جاری به‌شکل 1405/09"""
    return jdatetime.datetime.fromgregorian(datetime=timezone.localtime()).strftime("%Y/%m")


def render_message(key, submission=None, **extra):
    ctx = _SafeDict(date=jalali_now())
    if submission is not None:
        ctx.update(
            company=submission.company.name,
            kind=submission.get_kind_display(),
            ref=submission.ref,
            letter=f" (شماره نامه {submission.letter_number})" if submission.letter_number else "",
            total=submission.total_rows,
            error_count=submission.error_rows,
            insurer=submission.insurer.name if submission.insurer else "",
            count=submission.valid_rows,
        )
    ctx.update(extra)
    return get_template(key).format_map(ctx)


def company_contacts(company):
    return list(Contact.objects.filter(company=company, is_active=True))


def insurer_contacts(insurer):
    return list(Contact.objects.filter(insurer=insurer, is_active=True))


# ---------------------------------------------------------------------------
# سهمیه ماهانه: هر شرکت در هر ماه فقط یک‌بار
# ---------------------------------------------------------------------------
def monthly_duplicate(company, kind, period=None):
    """اگر شرکت در این ماه قبلاً لیستی (که رد یا لغو نشده) فرستاده باشد، همان را برمی‌گرداند."""
    period = period or current_period()
    qs = Submission.objects.filter(company=company, period=period).exclude(status__in=Submission.NOT_COUNTED_STATUSES)
    if PanelSettings.load().monthly_limit_per_kind:
        qs = qs.filter(kind=kind)
    return qs.order_by("created_at").first()


# ---------------------------------------------------------------------------
# دریافت فایل
# ---------------------------------------------------------------------------
_ROW_MAX = {f.name: f.max_length for f in SubmissionRow._meta.get_fields() if getattr(f, "max_length", None)}


def _fit(field, value):
    return (value or "")[: _ROW_MAX.get(field, 255)]


def process_upload(submission, user=None):
    """بعد از ذخیره Submission (اکسل + PDF) صدا زده می‌شود."""
    if not submission.period:
        submission.period = current_period()
        submission.save(update_fields=["period"])
    log_event(
        AuditEvent.Action.UPLOADED,
        f"«{submission.get_kind_display()}» شرکت {submission.company} با شماره {submission.ref} "
        f"برای ماه {submission.period} بارگذاری شد.",
        user=user, company=submission.company, submission=submission,
        meta={"excel": submission.excel_file.name, "letter": submission.letter_file.name, "period": submission.period},
    )
    notify(
        company_contacts(submission.company), render_message(MessageTemplate.Key.RECEIVED, submission),
        template_key=MessageTemplate.Key.RECEIVED, company=submission.company, submission=submission, user=user,
    )

    try:
        submission.excel_file.open("rb")
        parsed = parse_workbook(submission.excel_file)
    except ExcelStructureError as exc:
        submission.parse_error = str(exc)
        submission.status = Status.INVALID
        submission.validated_at = timezone.now()
        submission.save()
        log_event(AuditEvent.Action.VALIDATED, f"ساختار فایل نامعتبر: {exc}", user=user,
                  company=submission.company, submission=submission, meta={"result": Status.INVALID})
        _notify_invalid(submission, user, f"ساختار فایل: {exc}")
        return submission
    finally:
        submission.excel_file.close()

    objs = []
    for item in parsed:
        values = item["values"]
        row = SubmissionRow(submission=submission, row_number=item["row_number"], data=values)
        for col, field in FIELD_MAP.items():
            setattr(row, field, _fit(field, values.get(col, "")))
        objs.append(row)
    SubmissionRow.objects.bulk_create(objs)
    log_event(AuditEvent.Action.PARSED, f"{len(parsed)} سطر از فایل خوانده شد.", user=user,
              company=submission.company, submission=submission, meta={"rows": len(parsed)})
    return validate_submission(submission, user=user, notify_company=True)


# ---------------------------------------------------------------------------
# اعتبارسنجی
# ---------------------------------------------------------------------------
def household_members(row):
    """
    بیمه‌شدگان فعالی که با پایان بیمه این سطر، بیمه‌شان پایان می‌یابد:
    خود شخص + بیمه‌شده اصلی خانوار + سایر افراد فرعی همان خانوار.
    (قانون: حذف مورد فرعی در طول سال یعنی حذف مورد اصلی، و با حذف اصلی، فرعی‌ها هم حذف می‌شوند.)
    """
    hh = row.household_code or row.national_code
    cond = Q(national_code=row.national_code) | Q(national_code=hh) | Q(household_code=hh)
    return list(Employee.objects.filter(cond, status=Employee.Status.ACTIVE).order_by("bs_kind", "last_name"))


def used_insurance_message(emp, row):
    if emp.national_code == row.national_code:
        return (f"این فرد {emp.full_name} ({emp.national_code}) از بیمه خود استفاده کرده و نمی‌تواند "
                f"تا زمان تسویه حساب بیمه خود را به پایان برساند")
    return (f"عضو خانوار {emp.full_name} ({emp.national_code}) از بیمه خود استفاده کرده و با حذف این سطر "
            f"بیمه او هم پایان می‌یابد؛ تا زمان تسویه حساب امکان پایان بیمه نیست")


def _find_conflicts(row, submission):
    """تداخل‌های یک کد ملی سالم با شرکت‌ها/لیست‌های دیگر."""
    found = []
    employee = Employee.objects.filter(national_code=row.national_code).select_related("company").first()
    if (employee and employee.status == Employee.Status.ACTIVE
            and employee.company_id and employee.company_id != submission.company_id):
        found.append({
            "other_company": employee.company, "employee": employee,
            "reason": f"این شخص هم‌اکنون از طرف شرکت «{employee.company}» بیمه‌شده است.",
        })
    others = (
        SubmissionRow.objects
        .filter(national_code=row.national_code, submission__status__in=Submission.LOCKING_STATUSES)
        .exclude(submission=submission).exclude(status__in=[RowStatus.EXCLUDED, RowStatus.ERROR])
        .exclude(submission__company=submission.company)
        .select_related("submission__company")
    )
    for other in others:
        osub = other.submission
        found.append({
            "other_company": osub.company, "other_submission": osub, "other_row": other, "employee": employee,
            "reason": (f"این کد ملی در {osub.get_kind_display()} باز {osub.ref} "
                       f"از طرف شرکت «{osub.company}» در حال پیگیری است."),
        })
    return found, employee


def _recount(submission):
    rows = submission.rows.all()
    submission.total_rows = rows.count()
    submission.valid_rows = rows.filter(status=RowStatus.OK).count()
    submission.error_rows = rows.filter(status=RowStatus.ERROR).count()
    submission.conflict_rows = rows.filter(status=RowStatus.CONFLICT).count()
    submission.excluded_rows = rows.filter(status=RowStatus.EXCLUDED).count()
    submission.dependent_rows = rows.filter(status=RowStatus.OK, bs_kind="32").count()


_SAVE_FIELDS = ["national_code", "household_code", "first_name", "last_name", "father_name", "bs_kind", "relation",
                "takafol_kind", "gender", "mobile", "iban", "begin_date", "add_kind", "birth_date",
                "errors", "warnings", "status", "employee"]


@transaction.atomic
def validate_submission(submission, user=None, notify_company=False):
    if submission.parse_error or not submission.is_locking and submission.status != Status.INVALID:
        return submission
    if submission.status == Status.SENT:
        return submission  # لیست ارسال‌شده دیگر بررسی نمی‌شود

    submission.conflicts.filter(status=Conflict.Status.OPEN).delete()
    rows = list(submission.rows.exclude(status=RowStatus.EXCLUDED))
    kind = submission.kind
    rules = RuleSet(kind)

    seen = {}
    for row in rows:
        errors, warnings, fields = rules.check_row(row.data, submission.period)
        for name, value in fields.items():
            setattr(row, name, _fit(name, value))
        code = row.national_code
        if code:
            if code in seen:
                errors.append(f"کد ملی تکراری است (با سطر {seen[code]})")
            else:
                seen[code] = row.row_number
        row.errors, row.warnings = errors, warnings
        row.status = RowStatus.ERROR if errors else RowStatus.OK
        row.employee = None

    codes_in_file = set(seen)
    for row in rows:
        if row.status != RowStatus.OK:
            continue
        emp = Employee.objects.filter(national_code=row.national_code).select_related("company").first()
        row.employee = emp
        active_here = emp and emp.status == Employee.Status.ACTIVE and emp.company_id == submission.company_id
        if kind == Kind.INCREASE:
            if active_here:
                row.warnings.append("این شخص هم‌اکنون از طرف همین شرکت بیمه‌شده است")
            if row.is_dependent and row.household_code and row.household_code not in codes_in_file:
                main_active = Employee.objects.filter(national_code=row.household_code, status=Employee.Status.ACTIVE).exists()
                if not main_active:
                    row.warnings.append(f"بیمه‌شده اصلی ({row.household_code}) نه در این لیست هست و نه در فهرست بیمه‌شدگان")
        else:
            if not active_here and not (emp and emp.status == Employee.Status.ACTIVE):
                row.warnings.append("این شخص در فهرست بیمه‌شدگان فعال نیست")
            for member in household_members(row):
                if member.used_insurance:
                    row.errors.append(used_insurance_message(member, row))
            if row.errors:
                row.status = RowStatus.ERROR

    has_errors = any(r.status == RowStatus.ERROR for r in rows)
    conflicts_to_create = []
    for row in rows:
        if row.status != RowStatus.OK:
            continue
        found, _ = _find_conflicts(row, submission)
        if not found:
            continue
        if has_errors:
            # فایل در هر حال رد می‌شود؛ تداخل‌ها فقط برای اطلاع در پیام می‌آیند
            row.warnings.extend(f["reason"] for f in found)
        else:
            row.status = RowStatus.CONFLICT
            conflicts_to_create.extend(
                Conflict(submission=submission, row=row, national_code=row.national_code, **f) for f in found
            )

    SubmissionRow.objects.bulk_update(rows, _SAVE_FIELDS)
    Conflict.objects.bulk_create(conflicts_to_create)

    _recount(submission)
    if submission.error_rows:
        submission.status = Status.INVALID
    elif submission.conflict_rows:
        submission.status = Status.CONFLICT
    elif kind == Kind.DECREASE and submission.dependent_rows and not submission.dependents_confirmed_at:
        submission.status = Status.PENDING
    else:
        submission.status = Status.VALID
    submission.validated_at = timezone.now()
    submission.save()

    log_event(
        AuditEvent.Action.VALIDATED,
        f"نتیجه اعتبارسنجی {submission.ref}: {submission.get_status_display()} — "
        f"سالم {submission.valid_rows}، خطا {submission.error_rows}، تداخل {submission.conflict_rows}"
        + (f"، فرعی {submission.dependent_rows}" if submission.dependent_rows else ""),
        user=user, company=submission.company, submission=submission,
        meta={"result": submission.status, "valid": submission.valid_rows, "errors": submission.error_rows,
              "conflicts": submission.conflict_rows, "dependents": submission.dependent_rows},
    )
    for c in conflicts_to_create:
        log_event(
            AuditEvent.Action.CONFLICT_FOUND,
            f"تداخل کد ملی {c.national_code} با شرکت «{c.other_company}»: {c.reason}",
            user=user, company=submission.company, submission=submission,
            meta={"national_code": c.national_code, "other_company_id": c.other_company_id},
        )

    if submission.status == Status.INVALID and notify_company:
        _notify_invalid(submission, user)
    return submission


def build_error_text(submission):
    if submission.parse_error:
        return f"ساختار فایل: {submission.parse_error}"
    lines = []
    bad = submission.rows.filter(status=RowStatus.ERROR).order_by("row_number")
    for row in bad[:MAX_ERROR_LINES]:
        who = " - ".join(x for x in (row.full_name, row.national_code) if x)
        notes = row.errors + [f"(توجه) {w}" for w in row.warnings]
        lines.append(f"• سطر {row.row_number}{f' ({who})' if who else ''}: " + "؛ ".join(notes))
    remaining = bad.count() - MAX_ERROR_LINES
    if remaining > 0:
        lines.append(f"… و {remaining} سطر دیگر")
    return "\n".join(lines)


def _notify_invalid(submission, user, errors_text=None):
    text = render_message(MessageTemplate.Key.INVALID, submission, errors=errors_text or build_error_text(submission))
    notify(company_contacts(submission.company), text, template_key=MessageTemplate.Key.INVALID,
           company=submission.company, submission=submission, user=user)


def revalidate_dependents(submission, user=None):
    """لیست‌هایی که با این لیست تداخل داشتند دوباره بررسی می‌شوند."""
    ids = (Conflict.objects.filter(other_submission=submission, status=Conflict.Status.OPEN)
           .values_list("submission_id", flat=True).distinct())
    for sub in Submission.objects.filter(pk__in=list(ids)):
        validate_submission(sub, user=user)


# ---------------------------------------------------------------------------
# تایید موارد فرعی لیست کاهشی
# ---------------------------------------------------------------------------
def dependent_impact(submission):
    """برای پاپ‌آپ: هر سطر فرعی و افرادی که با حذف آن بیمه‌شان پایان می‌یابد."""
    out = []
    for row in submission.rows.filter(status=RowStatus.OK, bs_kind="32").order_by("row_number"):
        members = household_members(row)
        main = next((m for m in members if m.national_code == row.household_code), None)
        out.append({"row": row, "main": main, "members": [m for m in members if m.national_code != row.national_code]})
    return out


def confirm_dependents(submission, user=None):
    if submission.status != Status.PENDING:
        raise WorkflowError("این لیست منتظر تایید موارد فرعی نیست.")
    submission.dependents_confirmed_at = timezone.now()
    submission.dependents_confirmed_by = user if getattr(user, "is_authenticated", False) else None
    submission.save(update_fields=["dependents_confirmed_at", "dependents_confirmed_by", "updated_at"])
    log_event(AuditEvent.Action.DEPENDENTS_CONFIRMED,
              f"حذف {submission.dependent_rows} مورد فرعی در {submission.ref} تایید شد "
              f"(با حذف مورد فرعی، بیمه‌شده اصلی و سایر اعضای خانوار هم حذف می‌شوند).",
              user=user, company=submission.company, submission=submission,
              meta={"dependents": submission.dependent_rows})
    return validate_submission(submission, user=user)


# ---------------------------------------------------------------------------
# رسیدگی به تداخل
# ---------------------------------------------------------------------------
@transaction.atomic
def resolve_conflict(conflict, action, user=None, note=""):
    if conflict.status != Conflict.Status.OPEN:
        raise WorkflowError("این تداخل قبلاً رسیدگی شده است.")
    submission = conflict.submission
    now = timezone.now()

    if action == "transfer":
        other_row = conflict.other_row
        if other_row and other_row.submission.is_locking and other_row.status != RowStatus.EXCLUDED:
            other_row.status = RowStatus.EXCLUDED
            other_row.warnings = other_row.warnings + [f"به‌دلیل ثبت در شرکت «{submission.company}» ({submission.ref}) کنار گذاشته شد"]
            other_row.save(update_fields=["status", "warnings"])
            Conflict.objects.filter(row=other_row, status=Conflict.Status.OPEN).update(
                status=Conflict.Status.REJECTED, resolved_by=user, resolved_at=now,
                resolution_note=f"به‌دلیل انتقال به {submission.company} کنار گذاشته شد",
            )
        emp = conflict.employee
        if emp and emp.status == Employee.Status.ACTIVE and emp.company_id == conflict.other_company_id:
            emp.status = Employee.Status.ENDED
            emp.ended_at = now
            emp.ended_by = user
            emp.end_reason = "انتقال به شرکت دیگر"
            emp.end_note = f"برای ثبت در شرکت «{submission.company}» ({submission.ref}) آزاد شد."
            emp.save()
        conflict.status = Conflict.Status.TRANSFERRED
        desc = (f"کد ملی {conflict.national_code} از شرکت «{conflict.other_company}» آزاد شد "
                f"تا در لیست {submission.ref} شرکت «{submission.company}» ثبت شود.")
    elif action == "reject":
        row = conflict.row
        row.status = RowStatus.EXCLUDED
        row.warnings = row.warnings + [f"به‌دلیل تعلق به شرکت «{conflict.other_company}» از این لیست کنار گذاشته شد"]
        row.save(update_fields=["status", "warnings"])
        Conflict.objects.filter(row=row, status=Conflict.Status.OPEN).exclude(pk=conflict.pk).update(
            status=Conflict.Status.REJECTED, resolved_by=user, resolved_at=now, resolution_note="سطر کنار گذاشته شد",
        )
        conflict.status = Conflict.Status.REJECTED
        desc = (f"کد ملی {conflict.national_code} در شرکت «{conflict.other_company}» باقی ماند "
                f"و از لیست {submission.ref} کنار گذاشته شد.")
    else:
        raise WorkflowError("نوع رسیدگی نامعتبر است.")

    conflict.resolved_by = user
    conflict.resolved_at = now
    conflict.resolution_note = note
    conflict.save()
    log_event(AuditEvent.Action.CONFLICT_RESOLVED, desc + (f" یادداشت: {note}" if note else ""),
              user=user, company=submission.company, submission=submission,
              meta={"conflict_id": conflict.pk, "action": action, "other_company_id": conflict.other_company_id})

    validate_submission(submission, user=user)
    if conflict.other_submission_id and action == "transfer":
        other = Submission.objects.get(pk=conflict.other_submission_id)
        if other.is_locking and other.status != Status.SENT:
            validate_submission(other, user=user)
    return conflict


# ---------------------------------------------------------------------------
# ارسال به بیمه: همان فایل اصلی اکسل، بدون هیچ تغییری
# ---------------------------------------------------------------------------
def send_to_insurer(submission, insurer, user=None, extra_text=""):
    if not submission.can_send:
        raise WorkflowError("فقط لیست تایید شده با حداقل یک سطر سالم قابل ارسال است.")
    contacts = insurer_contacts(insurer)
    if not contacts:
        raise WorkflowError(f"برای شرکت بیمه «{insurer}» هیچ گیرنده ایتای فعالی ثبت نشده است.")

    submission.insurer = insurer
    with submission.excel_file.open("rb") as fh:
        file_bytes = fh.read()
    file_name = f"{submission.ref}-{submission.company.code}-{submission.kind}{os.path.splitext(submission.excel_file.name)[1]}"
    text = render_message(MessageTemplate.Key.TO_INSURER, submission)
    excluded = list(submission.rows.filter(status=RowStatus.EXCLUDED).order_by("row_number"))
    if excluded:
        # فایل تغییر نمی‌کند؛ سطرهای کنار گذاشته فقط در متن پیام اعلام می‌شوند
        text += "\n\nتوجه: این سطرهای فایل به‌دلیل تداخل کنار گذاشته شده‌اند و نباید بیمه شوند:\n" + "\n".join(
            f"• سطر {r.row_number}: {r.full_name} ({r.national_code})" for r in excluded)
    if extra_text.strip():
        text = f"{text}\n\n{extra_text.strip()}"

    logs = notify(contacts, text, template_key=MessageTemplate.Key.TO_INSURER, company=submission.company,
                  insurer=insurer, submission=submission, user=user, file_name=file_name, file_bytes=file_bytes)
    if all(log.status == log.Status.FAILED for log in logs):
        raise WorkflowError("ارسال به هیچ‌یک از گیرندگان شرکت بیمه موفق نبود. جزئیات در بخش پیام‌ها ثبت شد.")

    submission.status = Status.SENT
    submission.sent_at = timezone.now()
    submission.save()
    log_event(AuditEvent.Action.SENT_TO_INSURER,
              f"{submission.get_kind_display()} {submission.ref} ({submission.valid_rows} نفر) "
              f"با فایل اصلی و بدون تغییر برای بیمه «{insurer}» ارسال شد.",
              user=user, company=submission.company, insurer=insurer, submission=submission,
              meta={"rows": submission.valid_rows, "file": file_name})

    notify(company_contacts(submission.company), render_message(MessageTemplate.Key.FORWARDED, submission),
           template_key=MessageTemplate.Key.FORWARDED, company=submission.company, insurer=insurer,
           submission=submission, user=user)
    return submission


@transaction.atomic
def cancel_submission(submission, user=None, note=""):
    if not submission.can_cancel:
        raise WorkflowError("این لیست قابل لغو نیست.")
    submission.status = Status.CANCELLED
    submission.save(update_fields=["status", "updated_at"])
    submission.conflicts.filter(status=Conflict.Status.OPEN).update(
        status=Conflict.Status.REJECTED, resolved_by=user, resolved_at=timezone.now(), resolution_note="لیست لغو شد",
    )
    log_event(AuditEvent.Action.CANCELLED, f"لیست {submission.ref} لغو شد." + (f" دلیل: {note}" if note else ""),
              user=user, company=submission.company, submission=submission)
    revalidate_dependents(submission, user)
    return submission
