from django import forms
from django.forms import inlineformset_factory

from .models import Company, Contact, InsuranceCompany, MessageTemplate, Submission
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
