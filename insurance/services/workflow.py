"""
منطق اصلی فرایند: دریافت فایل → اعتبارسنجی → تداخل → ارسال به بیمه → اعمال روی کارکنان.
ویوها فقط این توابع را صدا می‌زنند تا منطق در یک جا باشد و بعدا راحت به API تبدیل شود.
"""

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from ..models import (
    AuditEvent, Conflict, Contact, Employee, MessageTemplate, Submission, SubmissionRow,
)
from . import validators as v
from .audit import log_event
from .eitaa import notify
from .excel import ExcelStructureError, build_output, parse_workbook

Kind = Submission.Kind
Status = Submission.Status
RowStatus = SubmissionRow.Status

DEFAULT_TEMPLATES = {
    MessageTemplate.Key.RECEIVED: (
        "📥 {company}\n"
        "فایل اکسل «{kind}» به همراه نامه پیوست{letter} دریافت شد و در حال بررسی است.\n"
        "شماره پیگیری: {ref}\n"
        "زمان دریافت: {date}"
    ),
    MessageTemplate.Key.INVALID: (
        "⚠️ {company}\n"
        "لیست «{kind}» با شماره پیگیری {ref} تایید نشد.\n"
        "تعداد کل سطرها: {total} — سطرهای دارای خطا: {error_count}\n"
        "لطفاً موارد زیر اصلاح و فایل به همراه نامه مجدداً ارسال شود:\n\n"
        "{errors}"
    ),
    MessageTemplate.Key.TO_INSURER: (
        "{insurer} محترم\n"
        "با سلام و احترام، لیست «{kind}» کارکنان شرکت {company} شامل {count} نفر "
        "جهت اقدام لازم پیوست می‌باشد.\n"
        "شماره پیگیری: {ref}\n"
        "زمان ارسال: {date}"
    ),
    MessageTemplate.Key.FORWARDED: (
        "✅ {company}\n"
        "لیست «{kind}» با شماره پیگیری {ref} تایید شد و برای بیمه {insurer} ارسال گردید ({count} نفر)."
    ),
}

PLACEHOLDERS = {
    "company": "نام شرکت پیمانکار", "kind": "نوع لیست", "ref": "شماره پیگیری", "date": "تاریخ و ساعت (شمسی)",
    "letter": "شماره نامه", "total": "تعداد کل سطرها", "error_count": "تعداد سطرهای خطادار",
    "errors": "متن خطاها", "insurer": "نام شرکت بیمه", "count": "تعداد نفرات ارسالی",
}

REQUIRED_FIELDS = {
    Kind.NEW: ["national_code", "first_name", "last_name", "personnel_code", "iban"],
    Kind.INCREASE: ["national_code", "first_name", "last_name", "personnel_code", "iban"],
    Kind.EDIT: ["national_code"],
    Kind.DECREASE: ["national_code"],
}

FIELD_LABELS = {
    "national_code": "کد ملی", "first_name": "نام", "last_name": "نام خانوادگی", "personnel_code": "کد پرسنلی",
    "iban": "شماره شبا", "mobile": "موبایل", "father_name": "نام پدر", "birth_date": "تاریخ تولد",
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
    import jdatetime
    return jdatetime.datetime.fromgregorian(datetime=timezone.localtime()).strftime("%Y/%m/%d ساعت %H:%M")


def render_message(key, submission, **extra):
    ctx = _SafeDict(
        company=submission.company.name,
        kind=submission.get_kind_display(),
        ref=submission.ref,
        date=jalali_now(),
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
# دریافت فایل
# ---------------------------------------------------------------------------
def process_upload(submission, user=None):
    """بعد از ذخیره Submission (اکسل + PDF) صدا زده می‌شود."""
    log_event(
        AuditEvent.Action.UPLOADED,
        f"لیست «{submission.get_kind_display()}» شرکت {submission.company} با شماره {submission.ref} بارگذاری شد.",
        user=user, company=submission.company, submission=submission,
        meta={"excel": submission.excel_file.name, "letter": submission.letter_file.name},
    )
    # اولین پیام: دریافت شد و در حال بررسی است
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

    SubmissionRow.objects.bulk_create([
        SubmissionRow(
            submission=submission, row_number=item["row_number"],
            national_code=v.to_text(item.get("national_code"))[:20],
            first_name=v.to_text(item.get("first_name"))[:100],
            last_name=v.to_text(item.get("last_name"))[:150],
            father_name=v.to_text(item.get("father_name"))[:100],
            personnel_code=v.to_text(item.get("personnel_code"))[:50],
            iban=v.to_text(item.get("iban"))[:40],
            birth_date=v.to_text(item.get("birth_date"))[:20],
            mobile=v.to_text(item.get("mobile"))[:20],
            extra=item.get("extra", {}),
        )
        for item in parsed
    ])
    log_event(AuditEvent.Action.PARSED, f"{len(parsed)} سطر از فایل خوانده شد.", user=user,
              company=submission.company, submission=submission, meta={"rows": len(parsed)})
    return validate_submission(submission, user=user, notify_company=True)


# ---------------------------------------------------------------------------
# اعتبارسنجی
# ---------------------------------------------------------------------------
def _check_row(row, kind):
    """نرمال‌سازی و بررسی قالب یک سطر. خروجی: لیست خطا"""
    row.national_code = v.normalize_national_code(row.national_code)
    row.iban = v.normalize_iban(row.iban)
    row.mobile = v.normalize_mobile(row.mobile)
    row.personnel_code = v.digits_only(row.personnel_code)
    row.first_name = v.normalize_name(row.first_name)
    row.last_name = v.normalize_name(row.last_name)
    row.father_name = v.normalize_name(row.father_name)

    errors = []
    for field in REQUIRED_FIELDS[kind]:
        if not getattr(row, field):
            errors.append(f"{FIELD_LABELS[field]} خالی است")

    if row.national_code and not v.is_valid_national_code(row.national_code):
        errors.append(f"کد ملی «{row.national_code}» نامعتبر است (باید ۱۰ رقم با رقم کنترل صحیح باشد)")
    if row.iban and not v.is_valid_iban(row.iban):
        errors.append(f"شماره شبا «{row.iban}» نامعتبر است (باید IR + ۲۴ رقم صحیح باشد)")
    if row.personnel_code and not v.is_valid_personnel_code(row.personnel_code):
        errors.append(f"کد پرسنلی «{row.personnel_code}» باید فقط عدد و حداکثر ۱۵ رقم باشد")
    if row.mobile and not v.is_valid_mobile(row.mobile):
        errors.append(f"شماره موبایل «{row.mobile}» نامعتبر است")
    for field in ("first_name", "last_name", "father_name"):
        value = getattr(row, field)
        if value and v.has_digit(value):
            errors.append(f"{FIELD_LABELS[field]} «{value}» نباید عدد داشته باشد")
    return errors


def _find_conflicts(row, submission):
    """تداخل‌های یک کد ملی سالم با شرکت‌ها/لیست‌های دیگر."""
    found = []
    employee = Employee.objects.filter(national_code=row.national_code).select_related("company").first()
    if (employee and employee.status == Employee.Status.ACTIVE
            and employee.company_id and employee.company_id != submission.company_id):
        found.append({
            "other_company": employee.company, "employee": employee,
            "reason": f"این شخص هم‌اکنون از طرف شرکت «{employee.company}» در سامانه بیمه است.",
        })
    others = (
        SubmissionRow.objects
        .filter(national_code=row.national_code, submission__status__in=Submission.LOCKING_STATUSES)
        .exclude(submission=submission).exclude(status=RowStatus.EXCLUDED)
        .select_related("submission__company")
    )
    for other in others:
        osub = other.submission
        found.append({
            "other_company": osub.company, "other_submission": osub, "other_row": other, "employee": employee,
            "reason": (f"این کد ملی در لیست باز {osub.ref} ({osub.get_kind_display()}) "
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


@transaction.atomic
def validate_submission(submission, user=None, notify_company=False):
    if submission.parse_error or submission.status in (Status.SENT, Status.CANCELLED):
        return submission

    submission.conflicts.filter(status=Conflict.Status.OPEN).delete()
    rows = list(submission.rows.exclude(status=RowStatus.EXCLUDED))
    kind = submission.kind

    seen = {"national_code": {}, "personnel_code": {}, "iban": {}}
    for row in rows:
        row.errors = _check_row(row, kind)
        row.warnings = []
        for field in seen:
            value = getattr(row, field)
            if not value:
                continue
            if value in seen[field]:
                msg = f"{FIELD_LABELS[field]} تکراری است (با سطر {seen[field][value]})"
                (row.errors if field == "national_code" else row.warnings).append(msg)
            else:
                seen[field][value] = row.row_number
        row.status = RowStatus.ERROR if row.errors else RowStatus.OK

    has_errors = any(r.status == RowStatus.ERROR for r in rows)
    conflicts_to_create = []
    for row in rows:
        if row.status != RowStatus.OK:
            continue
        found, employee = _find_conflicts(row, submission)
        row.employee = employee
        own_active = employee and employee.status == Employee.Status.ACTIVE and employee.company_id == submission.company_id
        if kind in (Kind.NEW, Kind.INCREASE) and own_active:
            row.warnings.append("این شخص هم‌اکنون از طرف همین شرکت در سامانه بیمه است")
        if kind in (Kind.DECREASE, Kind.EDIT) and not own_active and not found:
            row.warnings.append("این شخص در سامانه به‌عنوان کارمند فعال این شرکت ثبت نشده است")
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

    SubmissionRow.objects.bulk_update(
        rows, ["national_code", "first_name", "last_name", "father_name", "personnel_code", "iban",
               "mobile", "errors", "warnings", "status", "employee"],
    )
    Conflict.objects.bulk_create(conflicts_to_create)

    _recount(submission)
    if submission.error_rows:
        submission.status = Status.INVALID
    elif submission.conflict_rows:
        submission.status = Status.CONFLICT
    else:
        submission.status = Status.VALID
    submission.validated_at = timezone.now()
    submission.save()

    log_event(
        AuditEvent.Action.VALIDATED,
        f"نتیجه اعتبارسنجی {submission.ref}: {submission.get_status_display()} — "
        f"سالم {submission.valid_rows}، خطا {submission.error_rows}، تداخل {submission.conflict_rows}",
        user=user, company=submission.company, submission=submission,
        meta={"result": submission.status, "valid": submission.valid_rows,
              "errors": submission.error_rows, "conflicts": submission.conflict_rows},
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
            emp.status = Employee.Status.REMOVED
            emp.save(update_fields=["status", "updated_at"])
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
        if other.is_locking:
            validate_submission(other, user=user)
    return conflict


# ---------------------------------------------------------------------------
# ارسال به بیمه
# ---------------------------------------------------------------------------
def send_to_insurer(submission, insurer, user=None, extra_text=""):
    if not submission.can_send:
        raise WorkflowError("فقط لیست تایید شده با حداقل یک سطر سالم قابل ارسال است.")
    contacts = insurer_contacts(insurer)
    if not contacts:
        raise WorkflowError(f"برای شرکت بیمه «{insurer}» هیچ گیرنده ایتای فعالی ثبت نشده است.")

    rows = list(submission.rows.filter(status=RowStatus.OK))
    submission.insurer = insurer
    file_bytes = build_output(submission, rows)
    file_name = f"{submission.ref}-{submission.company.code}-{submission.kind}.xlsx"
    text = render_message(MessageTemplate.Key.TO_INSURER, submission)
    if extra_text.strip():
        text = f"{text}\n\n{extra_text.strip()}"

    logs = notify(contacts, text, template_key=MessageTemplate.Key.TO_INSURER, company=submission.company,
                  insurer=insurer, submission=submission, user=user, file_name=file_name, file_bytes=file_bytes)
    if all(log.status == log.Status.FAILED for log in logs):
        raise WorkflowError("ارسال به هیچ‌یک از گیرندگان شرکت بیمه موفق نبود. جزئیات در بخش پیام‌ها ثبت شد.")

    with transaction.atomic():
        submission.sent_file.save(file_name, ContentFile(file_bytes), save=False)
        submission.status = Status.SENT
        submission.sent_at = timezone.now()
        submission.save()
        log_event(AuditEvent.Action.SENT_TO_INSURER,
                  f"لیست {submission.ref} ({len(rows)} نفر) برای بیمه «{insurer}» ارسال شد.",
                  user=user, company=submission.company, insurer=insurer, submission=submission,
                  meta={"rows": len(rows), "file": file_name})
        _apply_to_employees(submission, rows, user)

    notify(company_contacts(submission.company), render_message(MessageTemplate.Key.FORWARDED, submission),
           template_key=MessageTemplate.Key.FORWARDED, company=submission.company, insurer=insurer,
           submission=submission, user=user)
    revalidate_dependents(submission, user)
    return submission


def _apply_to_employees(submission, rows, user):
    created = updated = removed = 0
    fields = ["first_name", "last_name", "father_name", "personnel_code", "iban", "birth_date", "mobile"]
    for row in rows:
        emp = Employee.objects.filter(national_code=row.national_code).first()
        if submission.kind == Kind.DECREASE:
            if emp is None:
                emp = Employee(national_code=row.national_code, company=submission.company)
                created += 1
            for f in fields:
                if getattr(row, f) and not getattr(emp, f):
                    setattr(emp, f, getattr(row, f))
            emp.status = Employee.Status.REMOVED
            removed += 1
        else:
            if emp is None:
                emp = Employee(national_code=row.national_code)
                created += 1
            else:
                updated += 1
            for f in fields:
                if getattr(row, f):
                    setattr(emp, f, getattr(row, f))
            emp.company = submission.company
            emp.status = Employee.Status.ACTIVE
        emp.last_submission = submission
        emp.save()
        row.employee = emp
    SubmissionRow.objects.bulk_update(rows, ["employee"])
    log_event(AuditEvent.Action.EMPLOYEES_APPLIED,
              f"اعمال لیست {submission.ref} روی کارکنان: جدید {created}، به‌روزرسانی {updated}، حذف {removed}",
              user=user, company=submission.company, submission=submission,
              meta={"created": created, "updated": updated, "removed": removed})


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
