"""
مدل‌های ابزار بیمه.

جریان کلی:
    شرکت پیمانکار (Company) → بارگذاری اکسل + نامه PDF (Submission)
    → خواندن سطرها (SubmissionRow) → اعتبارسنجی و بررسی تداخل (Conflict)
    → ارسال پیام ایتا (MessageLog) → ارسال به شرکت بیمه (InsuranceCompany)
    → اعمال تغییرات روی کارکنان (Employee)
تمام رویدادها در AuditEvent ثبت می‌شوند تا قابل گزارش‌گیری باشند.
"""

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import Q


class TimeStamped(models.Model):
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("آخرین تغییر", auto_now=True)

    class Meta:
        abstract = True


# ---------------------------------------------------------------------------
# طرف‌های حساب
# ---------------------------------------------------------------------------
class Company(TimeStamped):
    """شرکت پیمانکار طرف قرارداد سازمان."""

    name = models.CharField("نام شرکت", max_length=200, unique=True)
    code = models.CharField("کد شرکت", max_length=50, unique=True)
    national_id = models.CharField("شناسه ملی", max_length=20, unique=True, null=True, blank=True)
    contract_number = models.CharField("شماره قرارداد", max_length=100, blank=True)
    manager_name = models.CharField("نام مدیرعامل / رابط", max_length=200, blank=True)
    address = models.TextField("آدرس", blank=True)
    notes = models.TextField("توضیحات", blank=True)
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "شرکت پیمانکار"
        verbose_name_plural = "شرکت‌های پیمانکار"

    def __str__(self):
        return self.name


class InsuranceCompany(TimeStamped):
    """شرکت بیمه‌گر."""

    name = models.CharField("نام شرکت بیمه", max_length=200, unique=True)
    code = models.CharField("کد", max_length=50, unique=True)
    branch = models.CharField("شعبه / نمایندگی", max_length=200, blank=True)
    notes = models.TextField("توضیحات", blank=True)
    is_active = models.BooleanField("فعال", default=True)
    is_default = models.BooleanField("پیش‌فرض", default=False)

    class Meta:
        ordering = ["-is_default", "name"]
        verbose_name = "شرکت بیمه"
        verbose_name_plural = "شرکت‌های بیمه"

    def __str__(self):
        return self.name


class Contact(TimeStamped):
    """گیرنده پیام ایتا؛ متعلق به یک شرکت پیمانکار یا یک شرکت بیمه."""

    company = models.ForeignKey(
        Company, verbose_name="شرکت پیمانکار", on_delete=models.CASCADE,
        null=True, blank=True, related_name="contacts",
    )
    insurer = models.ForeignKey(
        InsuranceCompany, verbose_name="شرکت بیمه", on_delete=models.CASCADE,
        null=True, blank=True, related_name="contacts",
    )
    title = models.CharField("عنوان / نام شخص", max_length=150)
    phone = models.CharField("شماره تماس", max_length=20, blank=True)
    eitaa_id = models.CharField(
        "شناسه ایتا (chat_id)", max_length=100,
        help_text="شناسه کانال/گروه/کاربر در ایتا که پیام به آن ارسال می‌شود",
    )
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        ordering = ["title"]
        verbose_name = "گیرنده ایتا"
        verbose_name_plural = "گیرندگان ایتا"
        constraints = [
            models.CheckConstraint(
                name="contact_has_exactly_one_owner",
                condition=(Q(company__isnull=False, insurer__isnull=True)
                           | Q(company__isnull=True, insurer__isnull=False)),
            ),
            models.UniqueConstraint(
                fields=["company", "eitaa_id"], name="uniq_company_eitaa",
                condition=Q(company__isnull=False),
            ),
            models.UniqueConstraint(
                fields=["insurer", "eitaa_id"], name="uniq_insurer_eitaa",
                condition=Q(insurer__isnull=False),
            ),
        ]

    def __str__(self):
        return f"{self.title} ({self.eitaa_id})"


# ---------------------------------------------------------------------------
# کارکنان
# ---------------------------------------------------------------------------
class Employee(TimeStamped):
    """
    هر کد ملی فقط یک رکورد دارد. فیلد company نشان می‌دهد این شخص در این سامانه
    از طرف کدام شرکت بیمه شده است؛ یک کد ملی هم‌زمان نمی‌تواند از طرف دو شرکت فعال باشد.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال (بیمه شده)"
        REMOVED = "removed", "حذف شده"

    national_code = models.CharField("کد ملی", max_length=10, unique=True)
    first_name = models.CharField("نام", max_length=100, blank=True)
    last_name = models.CharField("نام خانوادگی", max_length=150, blank=True)
    father_name = models.CharField("نام پدر", max_length=100, blank=True)
    personnel_code = models.CharField("کد پرسنلی", max_length=30, blank=True)
    iban = models.CharField("شماره شبا", max_length=26, blank=True)
    birth_date = models.CharField("تاریخ تولد", max_length=20, blank=True)
    mobile = models.CharField("موبایل", max_length=15, blank=True)
    company = models.ForeignKey(
        Company, verbose_name="شرکت فعلی", on_delete=models.PROTECT,
        null=True, blank=True, related_name="employees",
    )
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.ACTIVE)
    last_submission = models.ForeignKey(
        "Submission", verbose_name="آخرین لیست", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )

    class Meta:
        ordering = ["last_name", "first_name"]
        verbose_name = "کارمند"
        verbose_name_plural = "کارکنان"

    def __str__(self):
        return f"{self.full_name} ({self.national_code})"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip() or "—"


# ---------------------------------------------------------------------------
# لیست‌های بارگذاری شده
# ---------------------------------------------------------------------------
def submission_upload_path(instance, filename):
    return f"submissions/{instance.company_id}/{filename}"


class Submission(TimeStamped):
    class Kind(models.TextChoices):
        NEW = "new", "کارکنان جدید"
        INCREASE = "increase", "لیست افزایش"
        DECREASE = "decrease", "لیست کاهش"
        EDIT = "edit", "ویرایش اطلاعات"

    class Status(models.TextChoices):
        RECEIVED = "received", "دریافت شده"
        INVALID = "invalid", "دارای خطا"
        CONFLICT = "conflict", "دارای تداخل"
        VALID = "valid", "تایید شده"
        SENT = "sent", "ارسال شده به بیمه"
        CANCELLED = "cancelled", "لغو شده"

    # وضعیت‌هایی که کدهای ملی داخل لیست را «قفل» می‌کنند
    LOCKING_STATUSES = (Status.RECEIVED, Status.CONFLICT, Status.VALID)

    company = models.ForeignKey(Company, verbose_name="شرکت", on_delete=models.PROTECT, related_name="submissions")
    kind = models.CharField("نوع لیست", max_length=10, choices=Kind.choices)
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.RECEIVED, db_index=True)
    insurer = models.ForeignKey(
        InsuranceCompany, verbose_name="شرکت بیمه", on_delete=models.PROTECT,
        null=True, blank=True, related_name="submissions",
    )
    excel_file = models.FileField(
        "فایل اکسل", upload_to=submission_upload_path,
        validators=[FileExtensionValidator(["xlsx"])],
    )
    letter_file = models.FileField(
        "نامه پیوست (PDF)", upload_to=submission_upload_path,
        validators=[FileExtensionValidator(["pdf"])],
    )
    letter_number = models.CharField("شماره نامه", max_length=100, blank=True)
    description = models.TextField("توضیحات", blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="بارگذاری توسط",
        on_delete=models.SET_NULL, null=True, related_name="+",
    )
    total_rows = models.PositiveIntegerField("تعداد سطر", default=0)
    valid_rows = models.PositiveIntegerField("سطر سالم", default=0)
    error_rows = models.PositiveIntegerField("سطر خطادار", default=0)
    conflict_rows = models.PositiveIntegerField("سطر تداخل‌دار", default=0)
    excluded_rows = models.PositiveIntegerField("سطر کنار گذاشته", default=0)
    parse_error = models.TextField("خطای ساختار فایل", blank=True)
    validated_at = models.DateTimeField("زمان اعتبارسنجی", null=True, blank=True)
    sent_at = models.DateTimeField("زمان ارسال به بیمه", null=True, blank=True)
    sent_file = models.FileField("فایل ارسال شده به بیمه", upload_to="outgoing/", blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "لیست بارگذاری"
        verbose_name_plural = "لیست‌های بارگذاری"

    def __str__(self):
        return f"{self.ref} — {self.company}"

    @property
    def ref(self):
        return f"INS-{self.pk:05d}" if self.pk else "INS-NEW"

    @property
    def is_locking(self):
        return self.status in self.LOCKING_STATUSES

    @property
    def can_send(self):
        return self.status == self.Status.VALID and self.valid_rows > 0

    @property
    def can_cancel(self):
        return self.status in (self.Status.RECEIVED, self.Status.INVALID, self.Status.CONFLICT, self.Status.VALID)


class SubmissionRow(models.Model):
    class Status(models.TextChoices):
        OK = "ok", "سالم"
        ERROR = "error", "خطا"
        CONFLICT = "conflict", "تداخل"
        EXCLUDED = "excluded", "کنار گذاشته"

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="rows")
    row_number = models.PositiveIntegerField("شماره سطر در اکسل")
    national_code = models.CharField("کد ملی", max_length=20, blank=True, db_index=True)
    first_name = models.CharField("نام", max_length=100, blank=True)
    last_name = models.CharField("نام خانوادگی", max_length=150, blank=True)
    father_name = models.CharField("نام پدر", max_length=100, blank=True)
    personnel_code = models.CharField("کد پرسنلی", max_length=50, blank=True)
    iban = models.CharField("شماره شبا", max_length=40, blank=True)
    birth_date = models.CharField("تاریخ تولد", max_length=20, blank=True)
    mobile = models.CharField("موبایل", max_length=20, blank=True)
    extra = models.JSONField("ستون‌های دیگر", default=dict, blank=True)
    errors = models.JSONField("خطاها", default=list, blank=True)
    warnings = models.JSONField("هشدارها", default=list, blank=True)
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.OK)
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True, blank=True, related_name="rows")

    class Meta:
        ordering = ["row_number"]
        verbose_name = "سطر لیست"
        verbose_name_plural = "سطرهای لیست"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()


class Conflict(TimeStamped):
    """
    تداخل یعنی کد ملی‌ای که در این لیست آمده، هم‌زمان در اختیار شرکت دیگری است
    (یا در لیست باز دیگری قرار دارد). تا تکلیف آن روشن نشود لیست قابل ارسال نیست.
    """

    class Status(models.TextChoices):
        OPEN = "open", "باز"
        TRANSFERRED = "transferred", "به این شرکت منتقل شد"
        REJECTED = "rejected", "از این لیست کنار گذاشته شد"

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="conflicts")
    row = models.ForeignKey(SubmissionRow, on_delete=models.CASCADE, related_name="conflicts")
    national_code = models.CharField("کد ملی", max_length=10, db_index=True)
    other_company = models.ForeignKey(Company, verbose_name="شرکت دیگر", on_delete=models.PROTECT, related_name="+")
    other_submission = models.ForeignKey(
        Submission, verbose_name="لیست دیگر", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    other_row = models.ForeignKey(SubmissionRow, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True, blank=True, related_name="conflicts")
    reason = models.TextField("شرح تداخل")
    status = models.CharField("وضعیت", max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    resolved_at = models.DateTimeField("زمان رسیدگی", null=True, blank=True)
    resolution_note = models.TextField("یادداشت رسیدگی", blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "تداخل"
        verbose_name_plural = "تداخل‌ها"


# ---------------------------------------------------------------------------
# پیام‌ها و لاگ رویدادها
# ---------------------------------------------------------------------------
class MessageTemplate(TimeStamped):
    class Key(models.TextChoices):
        RECEIVED = "received", "دریافت فایل (به شرکت پیمانکار)"
        INVALID = "invalid", "اعلام خطا (به شرکت پیمانکار)"
        TO_INSURER = "to_insurer", "ارسال لیست (به شرکت بیمه)"
        FORWARDED = "forwarded", "اطلاع ارسال به بیمه (به شرکت پیمانکار)"

    key = models.CharField("کلید", max_length=20, choices=Key.choices, unique=True)
    body = models.TextField("متن پیام")

    class Meta:
        verbose_name = "قالب پیام"
        verbose_name_plural = "قالب‌های پیام"

    def __str__(self):
        return self.get_key_display()


class MessageLog(models.Model):
    class Status(models.TextChoices):
        SENT = "sent", "ارسال شد"
        FAILED = "failed", "ناموفق"
        SIMULATED = "simulated", "شبیه‌سازی (بدون توکن)"

    created_at = models.DateTimeField("زمان", auto_now_add=True, db_index=True)
    channel = models.CharField("کانال", max_length=20, default="eitaa")
    template_key = models.CharField("نوع پیام", max_length=20, choices=MessageTemplate.Key.choices, blank=True)
    contact = models.ForeignKey(Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="messages")
    recipient_title = models.CharField("گیرنده", max_length=150)
    recipient_id = models.CharField("شناسه ایتا", max_length=100)
    recipient_phone = models.CharField("شماره", max_length=20, blank=True)
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="messages")
    insurer = models.ForeignKey(InsuranceCompany, on_delete=models.SET_NULL, null=True, blank=True, related_name="messages")
    submission = models.ForeignKey(Submission, on_delete=models.SET_NULL, null=True, blank=True, related_name="messages")
    text = models.TextField("متن ارسال شده")
    attachment_name = models.CharField("پیوست", max_length=255, blank=True)
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices)
    response = models.TextField("پاسخ سرویس", blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "پیام ارسالی"
        verbose_name_plural = "پیام‌های ارسالی"


class AuditEvent(models.Model):
    class Action(models.TextChoices):
        COMPANY_CREATED = "company_created", "ثبت شرکت"
        COMPANY_UPDATED = "company_updated", "ویرایش شرکت"
        INSURER_CREATED = "insurer_created", "ثبت شرکت بیمه"
        INSURER_UPDATED = "insurer_updated", "ویرایش شرکت بیمه"
        UPLOADED = "uploaded", "بارگذاری لیست"
        PARSED = "parsed", "خواندن فایل"
        VALIDATED = "validated", "اعتبارسنجی"
        CONFLICT_FOUND = "conflict_found", "کشف تداخل"
        CONFLICT_RESOLVED = "conflict_resolved", "رسیدگی به تداخل"
        MESSAGE_SENT = "message_sent", "ارسال پیام"
        SENT_TO_INSURER = "sent_to_insurer", "ارسال به بیمه"
        EMPLOYEES_APPLIED = "employees_applied", "اعمال تغییرات کارکنان"
        CANCELLED = "cancelled", "لغو لیست"
        TEMPLATE_UPDATED = "template_updated", "ویرایش قالب پیام"

    created_at = models.DateTimeField("زمان", auto_now_add=True, db_index=True)
    action = models.CharField("رویداد", max_length=30, choices=Action.choices, db_index=True)
    description = models.TextField("شرح")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    insurer = models.ForeignKey(InsuranceCompany, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    submission = models.ForeignKey(Submission, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "رویداد"
        verbose_name_plural = "رویدادها"
