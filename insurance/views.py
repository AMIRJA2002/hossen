import os
from datetime import datetime, time

import jdatetime
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import (
    ApplyListForm, CompanyContactFormSet, CompanyForm, EitaaTestForm, EndorsementForm, InsurerContactFormSet,
    InsurerForm, ManualInsuredForm, PanelSettingsForm, ResolveForm, SendForm, TemplateForm, UploadForm,
)
from .models import (
    AuditEvent, ColumnCode, ColumnRule, Company, Conflict, Employee, Endorsement, EndorsementItem, InsuranceCompany,
    MessageLog, MessageTemplate, PanelSettings, Submission, SubmissionRow,
)
from .services import coverage, workflow
from .services.audit import log_event
from .services.eitaa import EitaaClient, notify
from .services.excel import build_table
from .services.excel_format import COLUMN_LABELS, COLUMNS
from .services.rules import all_code_titles, decode


def paginate(request, qs, per_page=25):
    return Paginator(qs, per_page).get_page(request.GET.get("page"))


def parse_jalali(value, end=False):
    """«۱۴۰۵/۰۹/۲۱» → datetime آگاه از منطقه زمانی"""
    if not value:
        return None
    from .services.validators import to_text
    try:
        y, m, d = (int(p) for p in to_text(value).replace("-", "/").split("/"))
        g = jdatetime.date(y, m, d).togregorian()
    except (ValueError, TypeError):
        return None
    return timezone.make_aware(datetime.combine(g, time.max if end else time.min))


def xlsx_response(name, content):
    resp = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


# ---------------------------------------------------------------------------
@login_required
def dashboard(request):
    sub_stats = Submission.objects.aggregate(
        total=Count("id"),
        pending=Count("id", filter=Q(status__in=[Submission.Status.RECEIVED, Submission.Status.VALID,
                                                 Submission.Status.PENDING])),
        invalid=Count("id", filter=Q(status=Submission.Status.INVALID)),
        sent=Count("id", filter=Q(status=Submission.Status.SENT)),
    )
    ctx = {
        "stats": {
            "companies": Company.objects.filter(is_active=True).count(),
            "employees": Employee.objects.filter(status=Employee.Status.ACTIVE).count(),
            "ended": Employee.objects.filter(status=Employee.Status.ENDED).count(),
            "endorsements": Endorsement.objects.filter(status=Endorsement.Status.DRAFT).count(),
            "conflicts": Conflict.objects.filter(status=Conflict.Status.OPEN).count(),
            "messages": MessageLog.objects.count(),
            **sub_stats,
        },
        "ready": Submission.objects.filter(status=Submission.Status.VALID).select_related("company")[:5],
        "recent": Submission.objects.select_related("company", "insurer")[:8],
        "events": AuditEvent.objects.select_related("company", "actor")[:10],
        "by_kind": Submission.objects.values("kind").annotate(n=Count("id")).order_by("-n"),
        "kinds": dict(Submission.Kind.choices),
    }
    return render(request, "insurance/dashboard.html", ctx)


# ---------------------------------------------------------------------------
# شرکت‌های پیمانکار
# ---------------------------------------------------------------------------
@login_required
def company_list(request):
    q = request.GET.get("q", "").strip()
    qs = Company.objects.annotate(
        active_emp=Count("employees", filter=Q(employees__status=Employee.Status.ACTIVE), distinct=True),
        sub_count=Count("submissions", distinct=True),
        contact_count=Count("contacts", distinct=True),
    ).order_by("name")
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q) | Q(national_id__icontains=q))
    return render(request, "insurance/company_list.html", {"page": paginate(request, qs), "q": q})


def _owner_form(request, form_cls, formset_cls, instance, template, created_action, updated_action, kind_label):
    form = form_cls(request.POST or None, instance=instance)
    formset = formset_cls(request.POST or None, instance=instance or form_cls._meta.model(), prefix="contacts")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        is_new = instance is None
        obj = form.save()
        formset.instance = obj
        formset.save()
        action = created_action if is_new else updated_action
        kw = {"company": obj} if isinstance(obj, Company) else {"insurer": obj}
        log_event(action, f"{kind_label} «{obj}» {'ثبت' if is_new else 'ویرایش'} شد.", user=request.user, **kw)
        messages.success(request, f"{kind_label} «{obj}» ذخیره شد.")
        return redirect(obj_url(obj)), None
    return None, {"form": form, "formset": formset, "object": instance}


def obj_url(obj):
    from django.urls import reverse
    if isinstance(obj, Company):
        return reverse("insurance:company_detail", args=[obj.pk])
    return reverse("insurance:insurer_list")


@login_required
def company_form(request, pk=None):
    instance = get_object_or_404(Company, pk=pk) if pk else None
    resp, ctx = _owner_form(request, CompanyForm, CompanyContactFormSet, instance, None,
                            AuditEvent.Action.COMPANY_CREATED, AuditEvent.Action.COMPANY_UPDATED, "شرکت")
    if resp:
        return resp
    ctx["owner_kind"] = "company"
    return render(request, "insurance/owner_form.html", ctx)


@login_required
def company_detail(request, pk):
    company = get_object_or_404(Company, pk=pk)
    ctx = {
        "company": company,
        "contacts": company.contacts.all(),
        "submissions": company.submissions.select_related("insurer")[:10],
        "employee_count": company.employees.filter(status=Employee.Status.ACTIVE).count(),
        "messages_list": company.messages.all()[:10],
        "events": company.events.select_related("actor")[:15],
    }
    return render(request, "insurance/company_detail.html", ctx)


# ---------------------------------------------------------------------------
# شرکت‌های بیمه
# ---------------------------------------------------------------------------
@login_required
def insurer_list(request):
    qs = InsuranceCompany.objects.annotate(
        sub_count=Count("submissions", distinct=True), contact_count=Count("contacts", distinct=True),
    ).prefetch_related("contacts")
    return render(request, "insurance/insurer_list.html", {"insurers": qs})


@login_required
def insurer_form(request, pk=None):
    instance = get_object_or_404(InsuranceCompany, pk=pk) if pk else None
    resp, ctx = _owner_form(request, InsurerForm, InsurerContactFormSet, instance, None,
                            AuditEvent.Action.INSURER_CREATED, AuditEvent.Action.INSURER_UPDATED, "شرکت بیمه")
    if resp:
        return resp
    ctx["owner_kind"] = "insurer"
    return render(request, "insurance/owner_form.html", ctx)


# ---------------------------------------------------------------------------
# لیست‌ها
# ---------------------------------------------------------------------------
@login_required
def submission_list(request):
    qs = Submission.objects.select_related("company", "insurer")
    f = {k: request.GET.get(k, "") for k in ("company", "status", "kind", "q")}
    if f["company"]:
        qs = qs.filter(company_id=f["company"])
    if f["status"]:
        qs = qs.filter(status=f["status"])
    if f["kind"]:
        qs = qs.filter(kind=f["kind"])
    if f["q"]:
        q = f["q"].upper().replace("INS-", "")
        cond = Q(rows__national_code=f["q"]) | Q(letter_number__icontains=f["q"])
        if q.isdigit():
            cond |= Q(pk=int(q))
        qs = qs.filter(cond).distinct()
    ctx = {
        "page": paginate(request, qs), "f": f, "companies": Company.objects.all(),
        "statuses": Submission.Status.choices, "kinds": Submission.Kind.choices,
    }
    return render(request, "insurance/submission_list.html", ctx)


@login_required
def submission_upload(request):
    form = UploadForm(request.POST or None, request.FILES or None,
                      initial={"company": request.GET.get("company"), "kind": request.GET.get("kind")})
    if request.method == "POST" and not form.is_valid() and form.duplicate:
        log_event(AuditEvent.Action.UPLOAD_REJECTED,
                  f"بارگذاری «{form.cleaned_data['kind'] and dict(Submission.Kind.choices)[form.cleaned_data['kind']]}» "
                  f"شرکت {form.cleaned_data['company']} رد شد: در این ماه قبلاً {form.duplicate.ref} ارسال شده است.",
                  user=request.user, company=form.cleaned_data["company"], submission=form.duplicate)
    if request.method == "POST" and form.is_valid():
        sub = form.save(commit=False)
        sub.uploaded_by = request.user
        sub.save()
        workflow.process_upload(sub, user=request.user)
        level = {Submission.Status.VALID: messages.SUCCESS, Submission.Status.INVALID: messages.ERROR}.get(
            sub.status, messages.WARNING)
        messages.add_message(request, level, f"لیست {sub.ref} بارگذاری شد — نتیجه: {sub.get_status_display()}")
        return redirect("insurance:submission_detail", pk=sub.pk)
    return render(request, "insurance/submission_upload.html", {
        "form": form, "period": workflow.current_period(), "settings_obj": PanelSettings.load(),
    })


@login_required
def submission_detail(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("company", "insurer", "uploaded_by"), pk=pk)
    row_filter = request.GET.get("rows", "")
    rows = sub.rows.select_related("employee__company")
    if row_filter == "dependent":
        rows = rows.filter(bs_kind="32")
    elif row_filter:
        rows = rows.filter(status=row_filter)
    default_insurer = InsuranceCompany.objects.filter(is_active=True, is_default=True).first()
    ctx = {
        "sub": sub,
        "rows": paginate(request, rows, 50),
        "row_filter": row_filter,
        "row_statuses": SubmissionRow.Status.choices,
        "conflicts": sub.conflicts.select_related("other_company", "other_submission", "row", "resolved_by"),
        "events": sub.events.select_related("actor"),
        "messages_list": sub.messages.select_related("contact"),
        "send_form": SendForm(initial={"insurer": sub.insurer or default_insurer}),
        "error_text": workflow.build_error_text(sub) if sub.status == Submission.Status.INVALID else "",
        "impact": workflow.dependent_impact(sub) if sub.status == Submission.Status.PENDING else [],
        "endorsements": sub.endorsements.all(),
    }
    return render(request, "insurance/submission_detail.html", ctx)


@login_required
@require_POST
def submission_action(request, pk, action):
    sub = get_object_or_404(Submission, pk=pk)
    try:
        if action == "revalidate":
            workflow.validate_submission(sub, user=request.user)
            messages.info(request, f"اعتبارسنجی مجدد انجام شد: {sub.get_status_display()}")
        elif action == "send":
            form = SendForm(request.POST)
            if not form.is_valid():
                raise workflow.WorkflowError("شرکت بیمه را انتخاب کنید.")
            workflow.send_to_insurer(sub, form.cleaned_data["insurer"], request.user, form.cleaned_data["extra_text"])
            messages.success(request, f"لیست {sub.ref} برای بیمه «{sub.insurer}» ارسال شد.")
        elif action == "confirm_dependents":
            workflow.confirm_dependents(sub, request.user)
            messages.success(request, f"حذف موارد فرعی تایید شد؛ وضعیت لیست: {sub.get_status_display()}")
        elif action == "cancel":
            workflow.cancel_submission(sub, request.user, request.POST.get("note", ""))
            messages.info(request, f"لیست {sub.ref} لغو شد.")
        elif action == "notify_errors":
            if sub.status != Submission.Status.INVALID:
                raise workflow.WorkflowError("فقط برای لیست دارای خطا.")
            workflow._notify_invalid(sub, request.user, None if not sub.parse_error else f"ساختار فایل: {sub.parse_error}")
            messages.info(request, "پیام خطا دوباره ارسال شد.")
        else:
            raise Http404
    except workflow.WorkflowError as exc:
        messages.error(request, str(exc))
    return redirect("insurance:submission_detail", pk=sub.pk)


@login_required
def submission_file(request, pk, which):
    sub = get_object_or_404(Submission, pk=pk)
    field = {"excel": sub.excel_file, "letter": sub.letter_file}.get(which)
    if not field:
        raise Http404
    return FileResponse(field.open("rb"), as_attachment=which != "letter", filename=os.path.basename(field.name))


SAMPLES = {"increase": "نمونه-اکسل-افزایشی.xlsx", "decrease": "نمونه-لیست-کاهشی.xlsx"}


@login_required
def sample_template(request, kind):
    """فایل نمونه‌ای که شرکت‌ها باید روی آن پر کنند (همان فایل اصلی، بدون تغییر)."""
    if kind not in SAMPLES:
        raise Http404
    path = os.path.join(os.path.dirname(__file__), "samples", f"{kind}.xlsx")
    return FileResponse(open(path, "rb"), as_attachment=True, filename=SAMPLES[kind])


# ---------------------------------------------------------------------------
# تداخل‌ها
# ---------------------------------------------------------------------------
@login_required
def conflict_list(request):
    status = request.GET.get("status", Conflict.Status.OPEN)
    qs = Conflict.objects.select_related("submission__company", "other_company", "other_submission", "row", "resolved_by")
    if status:
        qs = qs.filter(status=status)
    return render(request, "insurance/conflict_list.html", {
        "page": paginate(request, qs), "status": status, "statuses": Conflict.Status.choices,
    })


@login_required
@require_POST
def conflict_resolve(request, pk):
    conflict = get_object_or_404(Conflict, pk=pk)
    form = ResolveForm(request.POST)
    if form.is_valid():
        try:
            workflow.resolve_conflict(conflict, form.cleaned_data["action"], request.user, form.cleaned_data["note"])
            messages.success(request, f"تداخل کد ملی {conflict.national_code} رسیدگی شد.")
        except workflow.WorkflowError as exc:
            messages.error(request, str(exc))
    return redirect(request.POST.get("next") or "insurance:conflict_list")


# ---------------------------------------------------------------------------
# کارکنان
# ---------------------------------------------------------------------------
def _employee_filter(request, qs):
    f = {k: request.GET.get(k, "").strip() for k in ("q", "company", "status", "used", "bs")}
    if f["q"]:
        qs = qs.filter(Q(national_code__icontains=f["q"]) | Q(first_name__icontains=f["q"])
                       | Q(last_name__icontains=f["q"]) | Q(household_code__icontains=f["q"]))
    if f["company"]:
        qs = qs.filter(company_id=f["company"])
    if f["status"]:
        qs = qs.filter(status=f["status"])
    if f["used"]:
        qs = qs.filter(used_insurance=f["used"] == "1")
    if f["bs"]:
        qs = qs.filter(bs_kind=f["bs"])
    return qs, f


def _emp_export_row(e, titles):
    return [e.national_code, e.first_name, e.last_name, e.father_name, e.household_code,
            decode("BSKind", e.bs_kind, titles), decode("Nesbat", e.relation, titles), decode("Jens", e.gender, titles),
            e.mobile, e.begin_date, str(e.company or ""), e.get_status_display(),
            "بله" if e.used_insurance else "خیر"]


EMP_HEADERS = ["کد ملی", "نام", "نام خانوادگی", "نام پدر", "کد ملی اصلی خانوار", "اصلی/فرعی", "نسبت", "جنسیت",
               "موبایل", "شروع پوشش", "شرکت", "وضعیت", "از بیمه استفاده کرده"]


@login_required
def employee_list(request):
    qs, f = _employee_filter(request, Employee.objects.select_related("company", "insurer"))
    if request.GET.get("export"):
        titles = all_code_titles()
        return xlsx_response("insured.xlsx", build_table("بیمه‌شدگان", EMP_HEADERS,
                                                         [_emp_export_row(e, titles) for e in qs]))
    return render(request, "insurance/employee_list.html", {
        "page": paginate(request, qs, 24), "f": f, "companies": Company.objects.all(),
        "statuses": Employee.Status.choices,
        "counts": Employee.objects.aggregate(
            active=Count("id", filter=Q(status=Employee.Status.ACTIVE)),
            ended=Count("id", filter=Q(status=Employee.Status.ENDED)),
            used=Count("id", filter=Q(used_insurance=True, status=Employee.Status.ACTIVE)),
        ),
    })


@login_required
def employee_detail(request, pk):
    emp = get_object_or_404(Employee.objects.select_related("company", "insurer", "insured_submission",
                                                            "end_submission", "endorsement"), pk=pk)
    rows = SubmissionRow.objects.filter(national_code=emp.national_code).select_related("submission__company")
    household = Employee.objects.filter(
        Q(household_code=emp.household_code or emp.national_code) | Q(national_code=emp.household_code)
    ).exclude(pk=emp.pk) if (emp.household_code or emp.national_code) else Employee.objects.none()
    return render(request, "insurance/employee_detail.html", {
        "emp": emp, "rows": rows, "household": household,
        "conflicts": Conflict.objects.filter(national_code=emp.national_code).select_related("submission", "other_company"),
        "events": AuditEvent.objects.filter(meta__national_code=emp.national_code).select_related("actor")[:20],
    })


@login_required
@require_POST
def employee_used(request, pk):
    emp = get_object_or_404(Employee, pk=pk)
    coverage.set_used_insurance(emp, request.POST.get("used") == "1", request.user)
    if request.headers.get("X-Requested-With") == "fetch":
        return JsonResponse({"used": emp.used_insurance, "name": emp.full_name})
    messages.success(request, f"وضعیت استفاده از بیمه {emp.full_name} ذخیره شد.")
    return redirect(request.POST.get("next") or "insurance:employee_list")


# ---------------------------------------------------------------------------
# الحاقیه و ثبت بیمه‌شدگان
# ---------------------------------------------------------------------------
@login_required
def coverage_home(request):
    action = request.POST.get("form") if request.method == "POST" else None
    endo_form = EndorsementForm(request.POST if action == "endorsement" else None,
                                request.FILES if action == "endorsement" else None)
    manual_form = ManualInsuredForm(request.POST if action == "manual" else None, prefix="m")
    inc_form = ApplyListForm(request.POST if action == "increase" else None, prefix="inc",
                             queryset=coverage.selectable_increase_lists())
    dec_form = ApplyListForm(request.POST if action == "decrease" else None, prefix="dec",
                             queryset=coverage.selectable_decrease_lists())
    try:
        if action == "endorsement" and endo_form.is_valid():
            d = endo_form.cleaned_data
            endo = coverage.create_endorsement(file=d["file"], submissions=d["submissions"], insurer=d["insurer"],
                                               number=d["number"], note=d["note"], user=request.user)
            messages.info(request, f"الحاقیه {endo.ref} مقایسه شد؛ نتیجه را بررسی و سپس تایید کنید.")
            return redirect("insurance:endorsement_detail", pk=endo.pk)
        if action == "manual" and manual_form.is_valid():
            emp = coverage.add_manual(manual_form.cleaned_data, request.user)
            messages.success(request, f"{emp.full_name} به فهرست بیمه‌شدگان اضافه شد.")
            return redirect("insurance:employee_detail", pk=emp.pk)
        if action in ("increase", "decrease"):
            form = inc_form if action == "increase" else dec_form
            if form.is_valid():
                return redirect("insurance:apply_list", pk=form.cleaned_data["submission"].pk)
    except workflow.WorkflowError as exc:
        messages.error(request, str(exc))

    return render(request, "insurance/coverage.html", {
        "endo_form": endo_form, "manual_form": manual_form, "inc_form": inc_form, "dec_form": dec_form,
        "action": action, "increase_lists": coverage.selectable_increase_lists(),
        "selected_subs": request.POST.getlist("submissions"),
        "endorsements": Endorsement.objects.select_related("insurer", "uploaded_by")[:15],
        "stats": {
            "active": Employee.objects.filter(status=Employee.Status.ACTIVE).count(),
            "ended": Employee.objects.filter(status=Employee.Status.ENDED).count(),
            "not_insured": EndorsementItem.objects.filter(result=EndorsementItem.Result.NOT_INSURED,
                                                          endorsement__status=Endorsement.Status.APPLIED).count(),
            "waiting": coverage.selectable_increase_lists().count(),
        },
    })


@login_required
def apply_list(request, pk):
    """صفحه تایید اعمال مستقیم یک لیست افزایشی (ثبت بیمه) یا کاهشی (پایان بیمه)."""
    sub = get_object_or_404(Submission.objects.select_related("company"), pk=pk)
    if request.method == "POST":
        try:
            if sub.kind == Submission.Kind.INCREASE:
                n = coverage.apply_increase_list(sub, request.user)
                messages.success(request, f"{n} نفر از {sub.ref} بیمه‌شده ثبت شدند.")
                return redirect("insurance:employee_list")
            ended, missing = coverage.apply_decrease_list(sub, request.user)
            messages.success(request, f"بیمه {ended} نفر پایان یافت." + (f" {missing} نفر در فهرست فعال نبودند." if missing else ""))
            return redirect("insurance:ended_list")
        except workflow.WorkflowError as exc:
            messages.error(request, str(exc))
    ctx = {"sub": sub, "rows": sub.rows.filter(status=SubmissionRow.Status.OK).select_related("employee")}
    if sub.kind == Submission.Kind.DECREASE:
        ctx["plan"], ctx["blocked"], ctx["missing"] = coverage.decrease_plan(sub)
    return render(request, "insurance/apply_list.html", ctx)


@login_required
def endorsement_detail(request, pk):
    endo = get_object_or_404(Endorsement.objects.select_related("insurer", "uploaded_by", "applied_by"), pk=pk)
    result = request.GET.get("result", "")
    items = endo.items.select_related("company", "submission", "employee", "row")
    if result:
        items = items.filter(result=result)
    if request.GET.get("export"):
        data = [(i.get_result_display(), i.national_code, i.full_name, str(i.company or ""),
                 i.submission.ref if i.submission else "", i.file_row_number or "") for i in items]
        return xlsx_response(f"{endo.ref}.xlsx", build_table(endo.ref, ["نتیجه", "کد ملی", "نام", "شرکت", "لیست", "سطر الحاقیه"], data))
    return render(request, "insurance/endorsement_detail.html", {
        "endo": endo, "items": paginate(request, items, 50), "result": result,
        "results": EndorsementItem.Result.choices, "subs": endo.submissions.select_related("company"),
        "events": endo.events.select_related("actor"),
    })


@login_required
@require_POST
def endorsement_action(request, pk, action):
    endo = get_object_or_404(Endorsement, pk=pk)
    try:
        if action == "apply":
            coverage.apply_endorsement(endo, request.user)
            messages.success(request, f"الحاقیه {endo.ref} اعمال شد؛ {endo.matched} نفر بیمه‌شده ثبت شدند.")
        elif action == "discard":
            coverage.discard_endorsement(endo, request.user)
            messages.info(request, f"الحاقیه {endo.ref} کنار گذاشته شد.")
        else:
            raise Http404
    except workflow.WorkflowError as exc:
        messages.error(request, str(exc))
    return redirect("insurance:endorsement_detail", pk=endo.pk)


@login_required
def endorsement_file(request, pk):
    endo = get_object_or_404(Endorsement, pk=pk)
    return FileResponse(endo.file.open("rb"), as_attachment=True, filename=os.path.basename(endo.file.name))


@login_required
def ended_list(request):
    qs, f = _employee_filter(request, Employee.objects.filter(status=Employee.Status.ENDED)
                             .select_related("company", "end_submission", "ended_by"))
    qs = qs.order_by("-ended_at")
    if request.GET.get("export"):
        from .templatetags.insurance_tags import jdate
        titles = all_code_titles()
        data = [_emp_export_row(e, titles) + [jdate(e.ended_at), e.end_reason,
                                              e.end_submission.ref if e.end_submission else "", e.end_note] for e in qs]
        return xlsx_response("ended.xlsx", build_table("بیمه‌های پایان‌یافته", EMP_HEADERS + [
            "زمان پایان", "دلیل", "لیست کاهشی", "جزئیات"], data))
    return render(request, "insurance/ended_list.html", {"page": paginate(request, qs), "f": f,
                                                         "companies": Company.objects.all()})


@login_required
def not_insured_list(request):
    qs = (EndorsementItem.objects.filter(result=EndorsementItem.Result.NOT_INSURED,
                                         endorsement__status=Endorsement.Status.APPLIED)
          .select_related("endorsement", "company", "submission", "row"))
    q, company = request.GET.get("q", "").strip(), request.GET.get("company", "")
    if q:
        qs = qs.filter(Q(national_code__icontains=q) | Q(full_name__icontains=q))
    if company:
        qs = qs.filter(company_id=company)
    # کسانی که بعداً بیمه شدند از این فهرست حذف می‌شوند
    qs = qs.exclude(national_code__in=Employee.objects.filter(status=Employee.Status.ACTIVE).values("national_code"))
    if request.GET.get("export"):
        data = [(i.national_code, i.full_name, str(i.company or ""), i.submission.ref if i.submission else "",
                 i.endorsement.ref) for i in qs]
        return xlsx_response("not-insured.xlsx", build_table("بیمه نشده‌ها", ["کد ملی", "نام", "شرکت", "لیست افزایشی", "الحاقیه"], data))
    return render(request, "insurance/not_insured_list.html", {
        "page": paginate(request, qs), "q": q, "company": company, "companies": Company.objects.all(),
    })


# ---------------------------------------------------------------------------
# تنظیمات قوانین اکسل
# ---------------------------------------------------------------------------
@login_required
def excel_settings(request):
    rules = {(r.kind, r.column): r for r in ColumnRule.objects.all()}
    codes = list(ColumnCode.objects.all())
    settings_obj = PanelSettings.load()
    form = PanelSettingsForm(request.POST or None, instance=settings_obj)
    if request.method == "POST":
        if not request.user.is_staff:
            messages.error(request, "فقط کاربر مدیر می‌تواند قوانین را تغییر دهد.")
            return redirect("insurance:excel_settings")
        if form.is_valid():
            changes = []
            for rule in rules.values():
                new = request.POST.get(f"rule-{rule.pk}")
                if new in ColumnRule.Requirement.values and new != rule.requirement:
                    changes.append(f"{rule.get_kind_display()}/{rule.column}: {rule.get_requirement_display()} → "
                                   f"{ColumnRule.Requirement(new).label}")
                    rule.requirement = new
                    rule.save(update_fields=["requirement"])
            for code in codes:
                active = request.POST.get(f"code-{code.pk}") == "1"
                if active != code.is_active:
                    changes.append(f"کد {code.column}={code.value or 'خالی'} ({code.title}): {'مجاز' if active else 'غیرمجاز'}")
                    code.is_active = active
                    code.save(update_fields=["is_active"])
            if form.has_changed():
                changes.append("تنظیمات عمومی: " + "، ".join(form.changed_data))
            form.save()
            if changes:
                log_event(AuditEvent.Action.SETTINGS_UPDATED, "تغییر قوانین اکسل: " + "؛ ".join(changes),
                          user=request.user, meta={"changes": changes})
            messages.success(request, f"تنظیمات ذخیره شد ({len(changes)} تغییر).")
            return redirect("insurance:excel_settings")
    grid = [{"column": col, "label": label,
             "increase": rules.get(("increase", col)), "decrease": rules.get(("decrease", col))} for col, label in COLUMNS]
    return render(request, "insurance/excel_settings.html", {
        "grid": grid, "codes": codes, "form": form, "requirements": ColumnRule.Requirement.choices,
        "column_labels": COLUMN_LABELS,
    })


# ---------------------------------------------------------------------------
# پیام‌ها و گزارش‌ها
# ---------------------------------------------------------------------------
def _filter_common(request, qs, date_field="created_at"):
    f = {k: request.GET.get(k, "") for k in ("company", "insurer", "from", "to", "status", "action", "kind", "q")}
    if f["company"]:
        qs = qs.filter(company_id=f["company"])
    if f["insurer"]:
        qs = qs.filter(insurer_id=f["insurer"])
    start, end = parse_jalali(f["from"]), parse_jalali(f["to"], end=True)
    if start:
        qs = qs.filter(**{f"{date_field}__gte": start})
    if end:
        qs = qs.filter(**{f"{date_field}__lte": end})
    return qs, f


@login_required
def message_list(request):
    qs, f = _filter_common(request, MessageLog.objects.select_related("company", "insurer", "submission", "sent_by"))
    if f["status"]:
        qs = qs.filter(status=f["status"])
    if f["kind"]:
        qs = qs.filter(template_key=f["kind"])
    if f["q"]:
        qs = qs.filter(Q(text__icontains=f["q"]) | Q(recipient_id__icontains=f["q"]) | Q(recipient_phone__icontains=f["q"]))
    if request.GET.get("export"):
        from .templatetags.insurance_tags import jdate
        data = [(jdate(m.created_at), m.get_template_key_display(), m.recipient_title, m.recipient_id, m.recipient_phone,
                 str(m.company or ""), str(m.insurer or ""), m.submission.ref if m.submission else "",
                 m.get_status_display(), m.attachment_name, m.text) for m in qs]
        return xlsx_response("messages.xlsx", build_table(
            "پیام‌ها", ["زمان", "نوع", "گیرنده", "شناسه ایتا", "شماره", "شرکت", "بیمه", "لیست", "وضعیت", "پیوست", "متن"], data))
    return render(request, "insurance/message_list.html", {
        "page": paginate(request, qs), "f": f, "companies": Company.objects.all(),
        "insurers": InsuranceCompany.objects.all(), "statuses": MessageLog.Status.choices,
        "kinds": MessageTemplate.Key.choices,
    })


@login_required
def report(request):
    qs, f = _filter_common(request, AuditEvent.objects.select_related("company", "insurer", "submission", "actor"))
    if f["action"]:
        qs = qs.filter(action=f["action"])
    if f["q"]:
        qs = qs.filter(description__icontains=f["q"])
    if request.GET.get("export"):
        from .templatetags.insurance_tags import jdate
        data = [(jdate(e.created_at), e.get_action_display(), str(e.company or ""), str(e.insurer or ""),
                 e.submission.ref if e.submission else "", e.actor.get_username() if e.actor else "سیستم",
                 e.description) for e in qs]
        return xlsx_response("report.xlsx", build_table(
            "گزارش", ["زمان", "رویداد", "شرکت", "بیمه", "لیست", "کاربر", "شرح"], data))

    subs, _ = _filter_common(request, Submission.objects.all())
    summary = (subs.values("company__name").annotate(
        total=Count("id"),
        sent=Count("id", filter=Q(status=Submission.Status.SENT)),
        invalid=Count("id", filter=Q(status=Submission.Status.INVALID)),
        conflict=Count("id", filter=Q(status=Submission.Status.CONFLICT)),
    ).order_by("-total"))
    return render(request, "insurance/report.html", {
        "page": paginate(request, qs, 40), "f": f, "summary": summary,
        "companies": Company.objects.all(), "insurers": InsuranceCompany.objects.all(),
        "actions": AuditEvent.Action.choices,
    })


@login_required
def template_list(request):
    for key in MessageTemplate.Key.values:
        workflow.get_template(key)
    forms_ = []
    for tpl in MessageTemplate.objects.all():
        form = TemplateForm(request.POST if request.POST.get("key") == tpl.key else None, instance=tpl, prefix=tpl.key)
        if request.method == "POST" and request.POST.get("key") == tpl.key and form.is_valid():
            form.save()
            log_event(AuditEvent.Action.TEMPLATE_UPDATED, f"قالب پیام «{tpl}» ویرایش شد.", user=request.user,
                      meta={"key": tpl.key, "body": tpl.body})
            messages.success(request, f"قالب «{tpl}» ذخیره شد.")
            return redirect("insurance:template_list")
        forms_.append((tpl, form))
    return render(request, "insurance/template_list.html", {
        "forms": forms_, "placeholders": workflow.PLACEHOLDERS, "eitaa_enabled": bool(settings.EITAA["TOKEN"]),
        "test_form": EitaaTestForm(), "eitaa_base": settings.EITAA["BASE_URL"],
    })


@login_required
@require_POST
def eitaa_check(request):
    ok, body = EitaaClient().get_me()
    log_event(AuditEvent.Action.MESSAGE_SENT, f"بررسی اتصال ایتا (getMe): {'موفق' if ok else 'ناموفق'} — {body[:300]}",
              user=request.user, meta={"ok": ok})
    (messages.success if ok else messages.error)(request, f"اتصال ایتا {'برقرار است' if ok else 'برقرار نشد'}: {body[:300]}")
    return redirect("insurance:template_list")


@login_required
@require_POST
def eitaa_test(request):
    form = EitaaTestForm(request.POST)
    if not form.is_valid():
        messages.error(request, "گیرنده را انتخاب کنید.")
        return redirect("insurance:template_list")
    contact = form.cleaned_data["contact"]
    logs = notify([contact], workflow.render_message(MessageTemplate.Key.TEST), template_key=MessageTemplate.Key.TEST,
                  company=contact.company, insurer=contact.insurer, user=request.user)
    log = logs[0]
    (messages.success if log.status != MessageLog.Status.FAILED else messages.error)(
        request, f"پیام آزمایشی به {contact}: {log.get_status_display()} — {log.response[:300]}")
    return redirect("insurance:template_list")


# ---------------------------------------------------------------------------
# API ساده JSON برای یکپارچه‌سازی با سامانه اصلی
# ---------------------------------------------------------------------------
def _api_auth(request):
    key = settings.INTEGRATION_API_KEY
    if request.user.is_authenticated:
        return True
    return bool(key) and request.headers.get("X-Api-Key") == key


def api_employee(request, national_code):
    if not _api_auth(request):
        return JsonResponse({"detail": "unauthorized"}, status=401)
    emp = Employee.objects.filter(national_code=national_code).select_related("company").first()
    if not emp:
        return JsonResponse({"detail": "not found"}, status=404)
    return JsonResponse({
        "national_code": emp.national_code, "first_name": emp.first_name, "last_name": emp.last_name,
        "household_code": emp.household_code, "bs_kind": emp.bs_kind, "relation": emp.relation,
        "gender": emp.gender, "iban": emp.iban, "status": emp.status, "used_insurance": emp.used_insurance,
        "begin_date": emp.begin_date, "ended_at": emp.ended_at.isoformat() if emp.ended_at else None,
        "end_reason": emp.end_reason,
        "company": {"id": emp.company_id, "code": emp.company.code, "name": emp.company.name} if emp.company else None,
        "updated_at": emp.updated_at.isoformat(),
    })


def api_submissions(request):
    if not _api_auth(request):
        return JsonResponse({"detail": "unauthorized"}, status=401)
    qs = Submission.objects.select_related("company", "insurer")[:200]
    return JsonResponse({"results": [{
        "ref": s.ref, "company": s.company.code, "kind": s.kind, "status": s.status, "period": s.period,
        "insurer": s.insurer.code if s.insurer else None, "total_rows": s.total_rows, "valid_rows": s.valid_rows,
        "created_at": s.created_at.isoformat(), "sent_at": s.sent_at.isoformat() if s.sent_at else None,
    } for s in qs]})
