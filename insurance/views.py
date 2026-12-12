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
    CompanyContactFormSet, CompanyForm, InsurerContactFormSet, InsurerForm, ResolveForm, SendForm,
    TemplateForm, UploadForm,
)
from .models import (
    AuditEvent, Company, Conflict, Employee, InsuranceCompany, MessageLog, MessageTemplate, Submission,
    SubmissionRow,
)
from .services import workflow
from .services.audit import log_event
from .services.excel import build_table, build_template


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
        pending=Count("id", filter=Q(status__in=[Submission.Status.RECEIVED, Submission.Status.VALID])),
        invalid=Count("id", filter=Q(status=Submission.Status.INVALID)),
        sent=Count("id", filter=Q(status=Submission.Status.SENT)),
    )
    ctx = {
        "stats": {
            "companies": Company.objects.filter(is_active=True).count(),
            "employees": Employee.objects.filter(status=Employee.Status.ACTIVE).count(),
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
    form = UploadForm(request.POST or None, request.FILES or None, initial={"company": request.GET.get("company")})
    if request.method == "POST" and form.is_valid():
        sub = form.save(commit=False)
        sub.uploaded_by = request.user
        sub.save()
        workflow.process_upload(sub, user=request.user)
        level = {Submission.Status.VALID: messages.SUCCESS, Submission.Status.INVALID: messages.ERROR}.get(
            sub.status, messages.WARNING)
        messages.add_message(request, level, f"لیست {sub.ref} بارگذاری شد — نتیجه: {sub.get_status_display()}")
        return redirect("insurance:submission_detail", pk=sub.pk)
    return render(request, "insurance/submission_upload.html", {"form": form})


@login_required
def submission_detail(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("company", "insurer", "uploaded_by"), pk=pk)
    row_filter = request.GET.get("rows", "")
    rows = sub.rows.select_related("employee__company")
    if row_filter:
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
    field = {"excel": sub.excel_file, "letter": sub.letter_file, "sent": sub.sent_file}.get(which)
    if not field:
        raise Http404
    return FileResponse(field.open("rb"), as_attachment=which != "letter", filename=os.path.basename(field.name))


@login_required
def sample_template(request):
    return xlsx_response("insurance-template.xlsx", build_template())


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
@login_required
def employee_list(request):
    q = request.GET.get("q", "").strip()
    company = request.GET.get("company", "")
    status = request.GET.get("status", "")
    qs = Employee.objects.select_related("company", "last_submission")
    if q:
        qs = qs.filter(Q(national_code__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q)
                       | Q(personnel_code__icontains=q))
    if company:
        qs = qs.filter(company_id=company)
    if status:
        qs = qs.filter(status=status)
    if request.GET.get("export"):
        data = [(e.national_code, e.first_name, e.last_name, e.personnel_code, e.iban, e.mobile,
                 str(e.company or ""), e.get_status_display()) for e in qs]
        return xlsx_response("employees.xlsx", build_table(
            "کارکنان", ["کد ملی", "نام", "نام خانوادگی", "کد پرسنلی", "شبا", "موبایل", "شرکت", "وضعیت"], data))
    return render(request, "insurance/employee_list.html", {
        "page": paginate(request, qs), "q": q, "company": company, "status": status,
        "companies": Company.objects.all(), "statuses": Employee.Status.choices,
    })


@login_required
def employee_detail(request, pk):
    emp = get_object_or_404(Employee.objects.select_related("company"), pk=pk)
    rows = SubmissionRow.objects.filter(national_code=emp.national_code).select_related("submission__company")
    return render(request, "insurance/employee_detail.html", {
        "emp": emp, "rows": rows,
        "conflicts": Conflict.objects.filter(national_code=emp.national_code).select_related("submission", "other_company"),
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
    })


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
        "personnel_code": emp.personnel_code, "iban": emp.iban, "status": emp.status,
        "company": {"id": emp.company_id, "code": emp.company.code, "name": emp.company.name} if emp.company else None,
        "updated_at": emp.updated_at.isoformat(),
    })


def api_submissions(request):
    if not _api_auth(request):
        return JsonResponse({"detail": "unauthorized"}, status=401)
    qs = Submission.objects.select_related("company", "insurer")[:200]
    return JsonResponse({"results": [{
        "ref": s.ref, "company": s.company.code, "kind": s.kind, "status": s.status,
        "insurer": s.insurer.code if s.insurer else None, "total_rows": s.total_rows, "valid_rows": s.valid_rows,
        "created_at": s.created_at.isoformat(), "sent_at": s.sent_at.isoformat() if s.sent_at else None,
    } for s in qs]})
