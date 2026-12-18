from django import forms
from django.forms import inlineformset_factory

from .models import Company, Contact, InsuranceCompany, MessageTemplate, PanelSettings, Submission
from .services import validators as v
from .services.validators import normalize_mobile


class StyledMixin:
    """کلاس CSS سیستم دیزاین را روی همه فیلدها می‌گذارد."""

    def _style(self):
        for field in self.fields.values():
            w = field.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "ds-check")
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs.setdefault("class", "ds-select")
            elif isinstance(w, forms.FileInput):
                w.attrs.setdefault("class", "ds-file")
            else:
                w.attrs.setdefault("class", "ds-input")


class CompanyForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Company
        fields = ["name", "code", "national_id", "contract_number", "manager_name", "address", "notes", "is_active"]
        widgets = {"address": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_national_id(self):
        return self.cleaned_data.get("national_id") or None


class InsurerForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = InsuranceCompany
        fields = ["name", "code", "branch", "notes", "is_active", "is_default"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def save(self, commit=True):
        obj = super().save(commit)
        if commit and obj.is_default:
            InsuranceCompany.objects.exclude(pk=obj.pk).update(is_default=False)
        return obj


class ContactForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Contact
        fields = ["title", "phone", "eitaa_id", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_phone(self):
        phone = self.cleaned_data.get("phone", "")
        return normalize_mobile(phone) if phone else ""


CompanyContactFormSet = inlineformset_factory(
    Company, Contact, form=ContactForm, fk_name="company", extra=1, can_delete=True,
)
InsurerContactFormSet = inlineformset_factory(
    InsuranceCompany, Contact, form=ContactForm, fk_name="insurer", extra=1, can_delete=True,
)


class UploadForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Submission
        fields = ["company", "kind", "excel_file", "letter_file", "letter_number", "description"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "excel_file": forms.ClearableFileInput(attrs={"accept": ".xlsx"}),
            "letter_file": forms.ClearableFileInput(attrs={"accept": "application/pdf,.pdf"}),
        }

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["company"].queryset = Company.objects.filter(is_active=True)
        self.fields["excel_file"].required = True
        self.fields["letter_file"].required = True
        self.duplicate = None
        self._style()

    @staticmethod
    def _magic(f, prefix):
        pos = f.tell()
        head = f.read(len(prefix))
        f.seek(pos)
        return head == prefix

    def clean_excel_file(self):
        f = self.cleaned_data["excel_file"]
        if not self._magic(f, b"PK"):
            raise forms.ValidationError("فایل اکسل باید با فرمت xlsx باشد.")
        return f

    def clean_letter_file(self):
        f = self.cleaned_data["letter_file"]
        if not self._magic(f, b"%PDF"):
            raise forms.ValidationError("نامه پیوست باید فایل PDF معتبر باشد.")
        return f

    def clean(self):
        data = super().clean()
        company, kind = data.get("company"), data.get("kind")
        if company and kind:
            from .services.workflow import current_period, monthly_duplicate
            dup = monthly_duplicate(company, kind)
            if dup:
                self.duplicate = dup
                per_kind = PanelSettings.load().monthly_limit_per_kind
                raise forms.ValidationError(
                    f"شرکت «{company}» در ماه {current_period()} قبلاً "
                    f"{dup.get_kind_display()} {dup.ref} ({dup.get_status_display()}) را فرستاده است. "
                    + ("هر شرکت در ماه فقط یک‌بار از هر نوع لیست می‌تواند بفرستد."
                       if per_kind else "هر شرکت در ماه فقط یک‌بار می‌تواند اکسل ارسال کند.")
                    + " اگر آن لیست اشتباه است ابتدا لغوش کنید."
                )
        return data


class SendForm(StyledMixin, forms.Form):
    insurer = forms.ModelChoiceField(
        label="شرکت بیمه", queryset=InsuranceCompany.objects.filter(is_active=True), empty_label=None,
    )
    extra_text = forms.CharField(
        label="متن تکمیلی (اختیاری)", required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class ResolveForm(StyledMixin, forms.Form):
    action = forms.ChoiceField(choices=[("transfer", "انتقال به این شرکت"), ("reject", "باقی ماندن در شرکت دیگر")])
    note = forms.CharField(label="یادداشت", required=False, max_length=500)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class TemplateForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = MessageTemplate
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 8, "dir": "rtl"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


# ---------------------------------------------------------------------------
# بیمه‌شدگان
# ---------------------------------------------------------------------------
class SubmissionPicker(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def label_from_instance(self, s):
        return f"{s.ref} — {s.company} — {s.valid_rows} نفر"


class EndorsementForm(StyledMixin, forms.Form):
    insurer = forms.ModelChoiceField(label="شرکت بیمه", queryset=InsuranceCompany.objects.filter(is_active=True),
                                     required=False)
    number = forms.CharField(label="شماره الحاقیه", required=False, max_length=100)
    file = forms.FileField(label="اکسل الحاقیه (جواب بیمه)", widget=forms.ClearableFileInput(attrs={"accept": ".xlsx"}))
    submissions = SubmissionPicker(label="لیست‌های افزایشی برای مقایسه", queryset=Submission.objects.none())
    note = forms.CharField(label="توضیحات", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from .services.coverage import selectable_increase_lists
        self.fields["submissions"].queryset = selectable_increase_lists()
        self.fields["insurer"].initial = InsuranceCompany.objects.filter(is_default=True).first()
        self._style()

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not UploadForm._magic(f, b"PK"):
            raise forms.ValidationError("اکسل الحاقیه باید با فرمت xlsx باشد.")
        return f


def _code_choices(column, blank_label=None):
    from .models import ColumnCode
    out = [(c.value, f"{c.value or 'خالی'} — {c.title}") for c in ColumnCode.objects.filter(column=column, is_active=True)]
    return ([("", blank_label)] if blank_label else []) + [c for c in out if c[0] or not blank_label]


class ManualInsuredForm(StyledMixin, forms.Form):
    company = forms.ModelChoiceField(label="شرکت", queryset=Company.objects.filter(is_active=True))
    insurer = forms.ModelChoiceField(label="شرکت بیمه", queryset=InsuranceCompany.objects.filter(is_active=True), required=False)
    national_code = forms.CharField(label="کد ملی (CodeMelli)", max_length=20)
    first_name = forms.CharField(label="نام", max_length=100)
    last_name = forms.CharField(label="نام خانوادگی", max_length=150)
    father_name = forms.CharField(label="نام پدر", max_length=100, required=False)
    bs_kind = forms.ChoiceField(label="اصلی/فرعی (BSKind)")
    relation = forms.ChoiceField(label="نسبت (Nesbat)", required=False)
    household_code = forms.CharField(label="کد ملی بیمه‌شده اصلی (CodeKhanvar)", max_length=20, required=False,
                                     help_text="برای مورد اصلی خالی بگذارید")
    gender = forms.ChoiceField(label="جنسیت (Jens)")
    mobile = forms.CharField(label="موبایل", max_length=20, required=False, help_text="09… یا ‎+989…")
    iban = forms.CharField(label="شماره شبا", max_length=40, required=False)
    begin_date = forms.CharField(label="تاریخ شروع پوشش", max_length=10, required=False, help_text="نمونه: 1405/09/01")
    note = forms.CharField(label="توضیح", required=False, max_length=300)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["bs_kind"].choices = _code_choices("BSKind")
        self.fields["relation"].choices = _code_choices("Nesbat", "خالی — اصلی (خود شخص)")
        self.fields["gender"].choices = _code_choices("Jens")
        self.fields["insurer"].initial = InsuranceCompany.objects.filter(is_default=True).first()
        self._style()

    def clean_national_code(self):
        code = v.normalize_national_code(self.cleaned_data["national_code"])
        if not v.is_valid_national_code(code):
            raise forms.ValidationError("کد ملی نامعتبر است.")
        return code

    def clean_household_code(self):
        code = v.normalize_national_code(self.cleaned_data.get("household_code", ""))
        if code and not v.is_valid_national_code(code):
            raise forms.ValidationError("کد ملی بیمه‌شده اصلی نامعتبر است.")
        return code

    def clean_mobile(self):
        raw = self.cleaned_data.get("mobile", "")
        if raw and not v.is_valid_mobile_input(raw):
            raise forms.ValidationError("موبایل باید ۰۹xxxxxxxxx یا ‎+989xxxxxxxxx باشد.")
        return v.normalize_mobile(raw) if raw else ""

    def clean_iban(self):
        iban = v.normalize_iban(self.cleaned_data.get("iban", ""))
        if iban and not v.is_valid_iban(iban):
            raise forms.ValidationError("شماره شبا نامعتبر است.")
        return iban

    def clean_begin_date(self):
        raw = self.cleaned_data.get("begin_date", "")
        if not raw:
            return ""
        parsed = v.parse_jalali_date(raw)
        if not parsed:
            raise forms.ValidationError("تاریخ شمسی معتبر نیست (نمونه: 1405/09/01).")
        return "%04d/%02d/%02d" % parsed

    def clean(self):
        data = super().clean()
        from .services.excel_format import BS_DEPENDENT
        if data.get("bs_kind") == BS_DEPENDENT:
            if not data.get("relation"):
                self.add_error("relation", "برای مورد فرعی نسبت را انتخاب کنید.")
            if not data.get("household_code"):
                self.add_error("household_code", "برای مورد فرعی کد ملی بیمه‌شده اصلی لازم است.")
            elif data.get("household_code") == data.get("national_code"):
                self.add_error("household_code", "کد ملی بیمه‌شده اصلی نباید با کد ملی خود شخص یکی باشد.")
        elif data.get("relation"):
            self.add_error("relation", "برای بیمه‌شده اصلی نسبت باید خالی باشد.")
        return data


class ListChoice(forms.ModelChoiceField):
    def label_from_instance(self, s):
        return f"{s.ref} — {s.company} — {s.valid_rows} نفر — {s.get_status_display()}"


class ApplyListForm(StyledMixin, forms.Form):
    submission = ListChoice(label="لیست", queryset=Submission.objects.none(), empty_label="انتخاب لیست…")

    def __init__(self, *a, queryset=None, **kw):
        super().__init__(*a, **kw)
        self.fields["submission"].queryset = queryset
        self._style()


class PanelSettingsForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = PanelSettings
        fields = ["monthly_limit_per_kind", "begin_date_max_day", "begin_date_same_month"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class EitaaTestForm(StyledMixin, forms.Form):
    contact = forms.ModelChoiceField(label="گیرنده", queryset=Contact.objects.filter(is_active=True),
                                     empty_label="انتخاب گیرنده…")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()
