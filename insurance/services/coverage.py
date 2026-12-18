"""
فهرست بیمه‌شدگان:

* الحاقیه بیمه: اکسل جواب بیمه با لیست‌های افزایشی انتخاب‌شده (بر اساس CodeMelli) مقایسه می‌شود؛
  هر کس در الحاقیه باشد «بیمه‌شده» ثبت می‌شود و بقیه در گزارش «بیمه نشده‌ها» می‌مانند.
* ثبت دستی یک نفر، یا اعمال مستقیم کل یک لیست افزایشی.
* اعمال لیست کاهشی: پایان بیمه همه افراد لیست (و اعضای خانوارشان) با ذکر دلیل.
* علامت «از بیمه استفاده کرده».
"""

from django.db import transaction
from django.utils import timezone

from ..models import AuditEvent, Employee, Endorsement, EndorsementItem, Submission, SubmissionRow
from . import validators as v
from .audit import log_event
from .excel import ExcelStructureError, parse_endorsement
from .workflow import WorkflowError, household_members, used_insurance_message

RowStatus = SubmissionRow.Status
_PROFILE_FIELDS = ["first_name", "last_name", "father_name", "household_code", "bs_kind", "relation", "gender",
                   "mobile", "iban", "birth_date", "begin_date"]


def _user(user):
    return user if getattr(user, "is_authenticated", False) else None


def _insure_from_row(row, *, source, user, insurer=None, endorsement=None, now=None):
    sub = row.submission
    emp = Employee.objects.filter(national_code=row.national_code).first() or Employee(national_code=row.national_code)
    created = emp.pk is None
    for f in _PROFILE_FIELDS:
        value = getattr(row, f)
        if value or created:
            setattr(emp, f, value[: Employee._meta.get_field(f).max_length])
    emp.data = row.data
    emp.company = sub.company
    emp.insurer = insurer or sub.insurer
    emp.status = Employee.Status.ACTIVE
    emp.source = source
    emp.insured_at = now or timezone.now()
    emp.insured_submission = sub
    emp.endorsement = endorsement
    emp.ended_at = None
    emp.end_reason = emp.end_note = ""
    emp.end_submission = None
    emp.ended_by = None
    emp.save()
    row.employee = emp
    row.save(update_fields=["employee"])
    return emp, created


def selectable_increase_lists():
    return (Submission.objects.filter(kind=Submission.Kind.INCREASE, status__in=[Submission.Status.VALID, Submission.Status.SENT])
            .select_related("company", "insurer").order_by("-created_at"))


def selectable_decrease_lists():
    return (Submission.objects.filter(kind=Submission.Kind.DECREASE, status__in=[Submission.Status.VALID, Submission.Status.SENT])
            .select_related("company").order_by("-created_at"))


# ---------------------------------------------------------------------------
# الحاقیه
# ---------------------------------------------------------------------------
@transaction.atomic
def create_endorsement(*, file, submissions, insurer=None, number="", note="", user=None):
    """فایل را می‌خواند و مقایسه را به‌صورت پیش‌نمایش (اعمال نشده) ذخیره می‌کند."""
    submissions = list(submissions)
    if not submissions:
        raise WorkflowError("حداقل یک لیست افزایشی برای مقایسه انتخاب کنید.")
    try:
        file.seek(0)
        rows, notes = parse_endorsement(file)
        file.seek(0)
    except ExcelStructureError as exc:
        raise WorkflowError(str(exc)) from exc

    endo = Endorsement.objects.create(insurer=insurer, number=number, file=file, note=note,
                                      uploaded_by=_user(user), structure_notes=notes, file_rows=len(rows))
    endo.submissions.set(submissions)

    in_file = {}
    items = []
    for r in rows:
        code = v.normalize_national_code(r["code"])
        if not v.is_valid_national_code(code):
            items.append(EndorsementItem(endorsement=endo, result=EndorsementItem.Result.INVALID,
                                         national_code=r["code"][:20], full_name=r["name"][:250],
                                         file_row_number=r["row_number"]))
            continue
        in_file.setdefault(code, r)

    listed = set()
    for row in (SubmissionRow.objects.filter(submission__in=submissions, status=RowStatus.OK)
                .select_related("submission__company").order_by("submission__created_at", "row_number")):
        if row.national_code in listed:
            continue
        listed.add(row.national_code)
        hit = in_file.get(row.national_code)
        items.append(EndorsementItem(
            endorsement=endo, row=row, submission=row.submission, company=row.submission.company,
            national_code=row.national_code, full_name=row.full_name,
            result=EndorsementItem.Result.MATCHED if hit else EndorsementItem.Result.NOT_INSURED,
            file_row_number=hit["row_number"] if hit else None,
        ))
    for code, r in in_file.items():
        if code not in listed:
            items.append(EndorsementItem(endorsement=endo, result=EndorsementItem.Result.EXTRA, national_code=code,
                                         full_name=r["name"][:250], file_row_number=r["row_number"]))
    EndorsementItem.objects.bulk_create(items)

    count = lambda res: sum(1 for i in items if i.result == res)  # noqa: E731
    endo.matched = count(EndorsementItem.Result.MATCHED)
    endo.not_insured = count(EndorsementItem.Result.NOT_INSURED)
    endo.extra = count(EndorsementItem.Result.EXTRA) + count(EndorsementItem.Result.INVALID)
    endo.save()
    log_event(AuditEvent.Action.ENDORSEMENT_UPLOADED,
              f"الحاقیه {endo.ref}{f' (شماره {number})' if number else ''} با {len(submissions)} لیست افزایشی "
              f"({'، '.join(s.ref for s in submissions)}) مقایسه شد: در الحاقیه {endo.matched} نفر، "
              f"بیمه نشده {endo.not_insured} نفر، فقط در الحاقیه {endo.extra} مورد.",
              user=user, insurer=insurer, endorsement=endo,
              meta={"submissions": [s.pk for s in submissions], "matched": endo.matched,
                    "not_insured": endo.not_insured, "extra": endo.extra})
    return endo


@transaction.atomic
def apply_endorsement(endo, user=None):
    if endo.status != Endorsement.Status.DRAFT:
        raise WorkflowError("این الحاقیه قبلاً اعمال یا کنار گذاشته شده است.")
    now = timezone.now()
    created = updated = 0
    for item in endo.items.filter(result=EndorsementItem.Result.MATCHED).select_related("row__submission"):
        if not item.row:
            continue
        emp, is_new = _insure_from_row(item.row, source=Employee.Source.ENDORSEMENT, user=user,
                                       insurer=endo.insurer, endorsement=endo, now=now)
        item.employee = emp
        item.save(update_fields=["employee"])
        created += is_new
        updated += not is_new
    subs = list(endo.submissions.filter(status__in=[Submission.Status.VALID, Submission.Status.SENT]))
    for sub in subs:
        sub.status = Submission.Status.APPLIED
        sub.applied_at, sub.applied_by = now, _user(user)
        sub.applied_note = f"با الحاقیه {endo.ref}"
        sub.save()
    endo.status = Endorsement.Status.APPLIED
    endo.applied_at, endo.applied_by = now, _user(user)
    endo.save()
    log_event(AuditEvent.Action.ENDORSEMENT_APPLIED,
              f"الحاقیه {endo.ref} اعمال شد: {endo.matched} نفر بیمه‌شده ثبت شدند (جدید {created}، به‌روزرسانی {updated})؛ "
              f"{endo.not_insured} نفر از لیست‌های {'، '.join(s.ref for s in subs)} بیمه نشدند.",
              user=user, insurer=endo.insurer, endorsement=endo,
              meta={"created": created, "updated": updated, "not_insured": endo.not_insured})
    return endo


def discard_endorsement(endo, user=None):
    if endo.status != Endorsement.Status.DRAFT:
        raise WorkflowError("فقط الحاقیه اعمال‌نشده قابل کنار گذاشتن است.")
    endo.status = Endorsement.Status.DISCARDED
    endo.save(update_fields=["status", "updated_at"])
    log_event(AuditEvent.Action.ENDORSEMENT_DISCARDED, f"الحاقیه {endo.ref} بدون اعمال کنار گذاشته شد.",
              user=user, insurer=endo.insurer, endorsement=endo)


# ---------------------------------------------------------------------------
# ثبت مستقیم
# ---------------------------------------------------------------------------
@transaction.atomic
def apply_increase_list(sub, user=None):
    if sub.kind != Submission.Kind.INCREASE or not sub.can_apply:
        raise WorkflowError("فقط لیست افزایشی تاییدشده یا ارسال‌شده قابل اعمال است.")
    now = timezone.now()
    rows = list(sub.rows.filter(status=RowStatus.OK).select_related("submission"))
    created = 0
    for row in rows:
        _, is_new = _insure_from_row(row, source=Employee.Source.LIST, user=user, now=now)
        created += is_new
    sub.status = Submission.Status.APPLIED
    sub.applied_at, sub.applied_by, sub.applied_note = now, _user(user), "اعمال مستقیم کل لیست افزایشی"
    sub.save()
    log_event(AuditEvent.Action.INSURED_FROM_LIST,
              f"همه {len(rows)} نفر لیست افزایشی {sub.ref} مستقیماً بیمه‌شده ثبت شدند (جدید {created}).",
              user=user, company=sub.company, submission=sub, meta={"rows": len(rows), "created": created})
    return len(rows)


@transaction.atomic
def add_manual(data, user=None):
    """data: cleaned_data فرم ثبت دستی"""
    code = data["national_code"]
    emp = Employee.objects.filter(national_code=code).first()
    if emp and emp.status == Employee.Status.ACTIVE and emp.company_id != data["company"].pk:
        raise WorkflowError(f"کد ملی {code} هم‌اکنون از طرف شرکت «{emp.company}» بیمه‌شده است؛ ابتدا تداخل را رفع کنید.")
    emp = emp or Employee(national_code=code)
    for f in ("first_name", "last_name", "father_name", "household_code", "bs_kind", "relation", "gender",
              "mobile", "iban", "begin_date", "personnel_code"):
        setattr(emp, f, data.get(f) or "")
    if not emp.household_code:
        emp.household_code = code
    emp.company = data["company"]
    emp.insurer = data.get("insurer")
    emp.status = Employee.Status.ACTIVE
    emp.source = Employee.Source.MANUAL
    emp.insured_at = timezone.now()
    emp.ended_at = None
    emp.end_reason = emp.end_note = ""
    emp.end_submission = None
    emp.save()
    log_event(AuditEvent.Action.INSURED_MANUAL,
              f"{emp.full_name} ({code}) به‌صورت دستی برای شرکت «{emp.company}» بیمه‌شده ثبت شد."
              + (f" توضیح: {data['note']}" if data.get("note") else ""),
              user=user, company=emp.company, insurer=emp.insurer, meta={"national_code": code})
    return emp


# ---------------------------------------------------------------------------
# پایان بیمه با لیست کاهشی
# ---------------------------------------------------------------------------
def decrease_plan(sub):
    """چه کسانی با اعمال این لیست کاهشی از فهرست بیمه‌شدگان خارج می‌شوند."""
    plan, seen, blocked, missing = [], set(), [], []
    for row in sub.rows.filter(status=RowStatus.OK).order_by("row_number"):
        members = household_members(row)
        if not any(m.national_code == row.national_code for m in members):
            missing.append(row)
        for m in members:
            if m.used_insurance:
                blocked.append(used_insurance_message(m, row))
            if m.national_code in seen:
                continue
            seen.add(m.national_code)
            direct = m.national_code == row.national_code
            plan.append({"emp": m, "row": row, "direct": direct})
    return plan, blocked, missing


@transaction.atomic
def apply_decrease_list(sub, user=None):
    if sub.kind != Submission.Kind.DECREASE or not sub.can_apply:
        raise WorkflowError("فقط لیست کاهشی تاییدشده یا ارسال‌شده قابل اعمال است.")
    plan, blocked, missing = decrease_plan(sub)
    if blocked:
        raise WorkflowError("اعمال ممکن نیست: " + "؛ ".join(blocked))
    now = timezone.now()
    for p in plan:
        emp, row = p["emp"], p["row"]
        emp.status = Employee.Status.ENDED
        emp.ended_at, emp.ended_by, emp.end_submission = now, _user(user), sub
        emp.end_reason = (row.add_kind or "ترک کار")[:100]
        if p["direct"]:
            emp.end_note = f"در {sub.get_kind_display()} {sub.ref} (سطر {row.row_number}) آمده بود."
        else:
            emp.end_note = (f"عضو خانوار {row.full_name} ({row.national_code})؛ با حذف او در {sub.ref} "
                            f"(سطر {row.row_number}) بیمه این شخص هم پایان یافت.")
        emp.save()
        if p["direct"]:
            row.employee = emp
            row.save(update_fields=["employee"])
    sub.status = Submission.Status.APPLIED
    sub.applied_at, sub.applied_by, sub.applied_note = now, _user(user), "پایان بیمه افراد لیست"
    sub.save()
    log_event(AuditEvent.Action.COVERAGE_ENDED,
              f"با اعمال {sub.ref} بیمه {len(plan)} نفر پایان یافت "
              f"({sum(1 for p in plan if not p['direct'])} نفر به‌عنوان عضو خانوار)."
              + (f" {len(missing)} نفر از لیست در فهرست بیمه‌شدگان فعال نبودند." if missing else ""),
              user=user, company=sub.company, submission=sub,
              meta={"ended": [p["emp"].national_code for p in plan], "missing": [r.national_code for r in missing]})
    return len(plan), len(missing)


def set_used_insurance(emp, value, user=None):
    value = bool(value)
    if emp.used_insurance == value:
        return emp
    emp.used_insurance = value
    emp.used_insurance_at = timezone.now() if value else None
    emp.used_insurance_by = _user(user) if value else None
    emp.save(update_fields=["used_insurance", "used_insurance_at", "used_insurance_by", "updated_at"])
    log_event(AuditEvent.Action.USED_INSURANCE,
              f"{emp.full_name} ({emp.national_code}): "
              + ("از بیمه استفاده کرده است (تا تسویه حساب، لیست کاهشی شامل او رد می‌شود)." if value
                 else "علامت استفاده از بیمه برداشته شد."),
              user=user, company=emp.company, meta={"national_code": emp.national_code, "used": value})
    return emp
