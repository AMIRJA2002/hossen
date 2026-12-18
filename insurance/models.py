"""
مدل‌های ابزار بیمه.

جریان کلی:
    شرکت پیمانکار (Company) → بارگذاری اکسل + نامه PDF (Submission)
    → خواندن سطرها (SubmissionRow) → اعتبارسنجی با قوانین ستون‌ها (ColumnRule/ColumnCode)
    → بررسی تداخل (Conflict) → ارسال پیام ایتا (MessageLog) → ارسال به شرکت بیمه
    → جواب بیمه: اکسل الحاقیه (Endorsement) → ثبت بیمه‌شدگان (Employee)
    → لیست کاهشی → پایان بیمه (Employee.status = ended)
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
# تنظیمات قالب اکسل (از پنل ادمین قابل تغییر)
# ---------------------------------------------------------------------------
class ListKind(models.TextChoices):
    INCREASE = "increase", "لیست افزایشی"
    DECREASE = "decrease", "لیست کاهشی"


class PanelSettings(models.Model):
    """تنظیمات عمومی (همیشه فقط یک رکورد)."""

    monthly_limit_per_kind = models.BooleanField(
        "محدودیت ماهانه جدا برای هر نوع لیست", default=False,
        help_text="خاموش: هر شرکت در هر ماه فقط یک لیست (افزایشی یا کاهشی). روشن: یک افزایشی و یک کاهشی.",
    )
    begin_date_max_day = models.PositiveSmallIntegerField(
        "آخرین روز مجاز شروع پوشش", default=25, help_text="روز تاریخ شروع پوشش باید بین ۱ و این عدد باشد.",
    )
    begin_date_same_month = models.BooleanField(
        "شروع پوشش فقط در ماه بارگذاری", default=True,
        help_text="روشن: سال و ماه تاریخ شروع پوشش باید همان ماه بارگذاری لیست باشد.",
    )

    class Meta:
        verbose_name = "تنظیمات"
        verbose_name_plural = "تنظیمات"

    def __str__(self):
        return "تنظیمات عمومی"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ColumnRule(models.Model):
    """برای هر نوع لیست و هر ستون: باید پر باشد / باید خالی باشد / اختیاری."""

    class Requirement(models.TextChoices):
        REQUIRED = "required", "باید پر باشد"
        FORBIDDEN = "forbidden", "باید خالی باشد"
        OPTIONAL = "optional", "اختیاری"

    kind = models.CharField("نوع لیست", max_length=10, choices=ListKind.choices)
    column = models.CharField("ستون", max_length=40)
    requirement = models.CharField("وضعیت", max_length=10, choices=Requirement.choices, default=Requirement.OPTIONAL)

    class Meta:
        ordering = ["kind", "id"]
        verbose_name = "قانون ستون"
        verbose_name_plural = "قوانین ستون‌ها"
        constraints = [models.UniqueConstraint(fields=["kind", "column"], name="uniq_column_rule")]

    def __str__(self):
        return f"{self.get_kind_display()} / {self.column}: {self.get_requirement_display()}"


class ColumnCode(models.Model):
    """مقادیر مجاز یک ستون کدی (جنسیت، اصلی/فرعی، نسبت، تکفل، دلیل الحاقیه)."""

    column = models.CharField("ستون", max_length=40, db_index=True)
    kind = models.CharField("نوع لیست", max_length=10, choices=ListKind.choices, blank=True,
                            help_text="خالی یعنی برای هر دو نوع لیست")
    value = models.CharField("مقدار", max_length=50, blank=True, help_text="خالی یعنی سلول خالی")
    title = models.CharField("معنی", max_length=100)
    is_active = models.BooleanField("فعلاً مجاز", default=True)

    class Meta:
        ordering = ["column", "kind", "id"]
        verbose_name = "کد مجاز ستون"
        verbose_name_plural = "کدهای مجاز ستون‌ها"
        constraints = [models.UniqueConstraint(fields=["column", "kind", "value"], name="uniq_column_code")]

    def __str__(self):
        return f"{self.column}={self.value or 'خالی'} ({self.title})"


# ---------------------------------------------------------------------------
# بیمه‌شدگان
# ---------------------------------------------------------------------------
class Employee(TimeStamped):
    """
    فهرست بیمه‌شدگان. هر کد ملی فقط یک رکورد دارد.
    شخص فقط وقتی اینجا «بیمه‌شده» ثبت می‌شود که در اکسل الحاقیه بیمه آمده باشد
    (یا دستی / با اعمال مستقیم یک لیست افزایشی ثبت شود). با اعمال لیست کاهشی بیمه‌اش پایان می‌یابد.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "بیمه‌شده"
        ENDED = "ended", "بیمه پایان یافته"

    class Source(models.TextChoices):
        ENDORSEMENT = "endorsement", "اکسل الحاقیه بیمه"
        LIST = "list", "اعمال مستقیم لیست افزایشی"
        MANUAL = "manual", "ورود دستی"

    national_code = models.CharField("کد ملی", max_length=10, unique=True)
    first_name = models.CharField("نام", max_length=100, blank=True)
    last_name = models.CharField("نام خانوادگی", max_length=150, blank=True)
    father_name = models.CharField("نام پدر", max_length=100, blank=True)
    household_code = models.CharField("کد ملی بیمه‌شده اصلی", max_length=10, blank=True, db_index=True)
    bs_kind = models.CharField("اصلی/فرعی", max_length=10, blank=True)
    relation = models.CharField("نسبت", max_length=10, blank=True)
    gender = models.CharField("جنسیت", max_length=10, blank=True)
    personnel_code = models.CharField("کد پرسنلی", max_length=30, blank=True)
    iban = models.CharField("شماره شبا", max_length=26, blank=True)
    birth_date = models.CharField("تاریخ تولد", max_length=20, blank=True)
    mobile = models.CharField("موبایل", max_length=15, blank=True)
    begin_date = models.CharField("تاریخ شروع پوشش", max_length=10, blank=True)
    data = models.JSONField("همه ستون‌های اکسل", default=dict, blank=True)

    company = models.ForeignKey(
        Company, verbose_name="شرکت", on_delete=models.PROTECT, null=True, blank=True, related_name="employees",
    )
    insurer = models.ForeignKey(
        InsuranceCompany, verbose_name="شرکت بیمه", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="employees",
    )
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    source = models.CharField("نحوه ثبت", max_length=12, choices=Source.choices, blank=True)
    insured_at = models.DateTimeField("زمان ثبت بیمه", null=True, blank=True)
    insured_submission = models.ForeignKey(
        "Submission", verbose_name="لیست افزایشی", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    endorsement = models.ForeignKey(
        "Endorsement", verbose_name="الحاقیه", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )

    used_insurance = models.BooleanField("از بیمه استفاده کرده", default=False)
    used_insurance_at = models.DateTimeField("زمان ثبت استفاده از بیمه", null=True, blank=True)
    used_insurance_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )

    ended_at = models.DateTimeField("زمان پایان بیمه", null=True, blank=True)
    end_reason = models.CharField("دلیل پایان", max_length=100, blank=True)
    end_note = models.TextField("جزئیات پایان", blank=True)
    end_submission = models.ForeignKey(
        "Submission", verbose_name="لیست کاهشی", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["last_name", "first_name"]
        verbose_name = "بیمه‌شده"
        verbose_name_plural = "بیمه‌شدگان"

    def __str__(self):
        return f"{self.full_name} ({self.national_code})"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip() or "—"

    @property
    def is_dependent(self):
        from .services.excel_format import BS_DEPENDENT
        return self.bs_kind == BS_DEPENDENT


# ---------------------------------------------------------------------------
# لیست‌های بارگذاری شده
# ---------------------------------------------------------------------------
def submission_upload_path(instance, filename):
    return f"submissions/{instance.company_id}/{filename}"


class Submission(TimeStamped):
    Kind = ListKind

    class Status(models.TextChoices):
        RECEIVED = "received", "دریافت شده"
        INVALID = "invalid", "رد شده (دارای خطا)"
        CONFLICT = "conflict", "دارای تداخل"
        PENDING = "pending", "در انتظار تایید (مورد فرعی)"
        VALID = "valid", "تایید شده"
        SENT = "sent", "ارسال شده به بیمه"
        APPLIED = "applied", "اعمال شده"
        CANCELLED = "cancelled", "لغو شده"

    # وضعیت‌هایی که کدهای ملی داخل لیست را «قفل» می‌کنند
    LOCKING_STATUSES = (Status.RECEIVED, Status.CONFLICT, Status.PENDING, Status.VALID, Status.SENT)
    # وضعیت‌هایی که در سهمیه ماهانه شرکت حساب نمی‌شوند
    NOT_COUNTED_STATUSES = (Status.INVALID, Status.CANCELLED)

    company = models.ForeignKey(Company, verbose_name="شرکت", on_delete=models.PROTECT, related_name="submissions")
    kind = models.CharField("نوع لیست", max_length=10, choices=ListKind.choices)
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.RECEIVED, db_index=True)
    period = models.CharField("ماه (شمسی)", max_length=7, db_index=True, blank=True, help_text="مثلا 1405/09")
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
    dependent_rows = models.PositiveIntegerField("سطر فرعی", default=0)
    parse_error = models.TextField("خطای ساختار فایل", blank=True)
    validated_at = models.DateTimeField("زمان اعتبارسنجی", null=True, blank=True)
    dependents_confirmed_at = models.DateTimeField("زمان تایید موارد فرعی", null=True, blank=True)
    dependents_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    sent_at = models.DateTimeField("زمان ارسال به بیمه", null=True, blank=True)
    applied_at = models.DateTimeField("زمان اعمال", null=True, blank=True)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    applied_note = models.CharField("نحوه اعمال", max_length=200, blank=True)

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
        return self.status in (self.Status.RECEIVED, self.Status.INVALID, self.Status.CONFLICT,
                               self.Status.PENDING, self.Status.VALID)

    @property
    def can_apply(self):
        """قابل اعمال مستقیم روی فهرست بیمه‌شدگان (افزودن یا پایان بیمه)."""
        return self.status in (self.Status.VALID, self.Status.SENT) and self.valid_rows > 0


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
    household_code = models.CharField("کد ملی بیمه‌شده اصلی", max_length=20, blank=True, db_index=True)
    bs_kind = models.CharField("اصلی/فرعی", max_length=20, blank=True)
    relation = models.CharField("نسبت", max_length=20, blank=True)
    takafol_kind = models.CharField("نوع تکفل", max_length=20, blank=True)
    gender = models.CharField("جنسیت", max_length=20, blank=True)
    mobile = models.CharField("موبایل", max_length=20, blank=True)
    iban = models.CharField("شماره شبا", max_length=40, blank=True)
    begin_date = models.CharField("تاریخ شروع پوشش", max_length=20, blank=True)
    add_kind = models.CharField("دلیل الحاقیه", max_length=50, blank=True)
    birth_date = models.CharField("تاریخ تولد", max_length=20, blank=True)
    data = models.JSONField("مقادیر خام همه ستون‌ها", default=dict, blank=True)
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

    @property
    def is_dependent(self):
        from .services.excel_format import BS_DEPENDENT
        return self.bs_kind == BS_DEPENDENT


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
# الحاقیه بیمه (جواب شرکت بیمه)
# ---------------------------------------------------------------------------
class Endorsement(TimeStamped):
    """
    اکسل جواب بیمه. کدهای ملی آن با سطرهای سالم لیست‌های افزایشی انتخاب‌شده مقایسه می‌شود:
    هر کس در الحاقیه باشد بیمه‌شده ثبت می‌شود و بقیه در گزارش «بیمه نشده‌ها» می‌آیند.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "پیش‌نمایش (اعمال نشده)"
        APPLIED = "applied", "اعمال شده"
        DISCARDED = "discarded", "کنار گذاشته شد"

    insurer = models.ForeignKey(InsuranceCompany, verbose_name="شرکت بیمه", on_delete=models.PROTECT,
                                null=True, blank=True, related_name="endorsements")
    number = models.CharField("شماره الحاقیه", max_length=100, blank=True)
    file = models.FileField("اکسل الحاقیه", upload_to="endorsements/", validators=[FileExtensionValidator(["xlsx"])])
    submissions = models.ManyToManyField(Submission, verbose_name="لیست‌های افزایشی مقایسه شده", related_name="endorsements")
    status = models.CharField("وضعیت", max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    note = models.TextField("توضیحات", blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    file_rows = models.PositiveIntegerField("سطرهای اکسل الحاقیه", default=0)
    matched = models.PositiveIntegerField("بیمه شده", default=0)
    not_insured = models.PositiveIntegerField("بیمه نشده", default=0)
    extra = models.PositiveIntegerField("فقط در الحاقیه", default=0)
    structure_notes = models.JSONField("بررسی ستون‌ها", default=list, blank=True)
    applied_at = models.DateTimeField("زمان اعمال", null=True, blank=True)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "الحاقیه بیمه"
        verbose_name_plural = "الحاقیه‌های بیمه"

    def __str__(self):
        return self.ref

    @property
    def ref(self):
        return f"END-{self.pk:05d}" if self.pk else "END-NEW"


class EndorsementItem(models.Model):
    class Result(models.TextChoices):
        MATCHED = "matched", "در الحاقیه هست (بیمه شد)"
        NOT_INSURED = "not_insured", "در الحاقیه نیست (بیمه نشد)"
        EXTRA = "extra", "فقط در الحاقیه (در لیست‌های انتخابی نبود)"
        INVALID = "invalid", "کد ملی نامعتبر در الحاقیه"

    endorsement = models.ForeignKey(Endorsement, on_delete=models.CASCADE, related_name="items")
    result = models.CharField("نتیجه", max_length=12, choices=Result.choices, db_index=True)
    national_code = models.CharField("کد ملی", max_length=20, db_index=True)
    full_name = models.CharField("نام", max_length=250, blank=True)
    row = models.ForeignKey(SubmissionRow, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    submission = models.ForeignKey(Submission, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    file_row_number = models.PositiveIntegerField("سطر در الحاقیه", null=True, blank=True)
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["result", "id"]
        verbose_name = "نتیجه مقایسه الحاقیه"
        verbose_name_plural = "نتایج مقایسه الحاقیه"


# ---------------------------------------------------------------------------
# پیام‌ها و لاگ رویدادها
# ---------------------------------------------------------------------------
class MessageTemplate(TimeStamped):
    class Key(models.TextChoices):
        RECEIVED = "received", "دریافت فایل (به شرکت پیمانکار)"
        INVALID = "invalid", "اعلام خطا (به شرکت پیمانکار)"
        TO_INSURER = "to_insurer", "ارسال لیست (به شرکت بیمه)"
        FORWARDED = "forwarded", "اطلاع ارسال به بیمه (به شرکت پیمانکار)"
        TEST = "test", "پیام آزمایشی اتصال"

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
        UPLOAD_REJECTED = "upload_rejected", "رد بارگذاری (سهمیه ماهانه)"
        PARSED = "parsed", "خواندن فایل"
        VALIDATED = "validated", "اعتبارسنجی"
        DEPENDENTS_CONFIRMED = "dependents_confirmed", "تایید حذف موارد فرعی"
        CONFLICT_FOUND = "conflict_found", "کشف تداخل"
        CONFLICT_RESOLVED = "conflict_resolved", "رسیدگی به تداخل"
        MESSAGE_SENT = "message_sent", "ارسال پیام"
        SENT_TO_INSURER = "sent_to_insurer", "ارسال به بیمه"
        ENDORSEMENT_UPLOADED = "endorsement_uploaded", "بارگذاری الحاقیه"
        ENDORSEMENT_APPLIED = "endorsement_applied", "اعمال الحاقیه"
        ENDORSEMENT_DISCARDED = "endorsement_discarded", "کنار گذاشتن الحاقیه"
        INSURED_MANUAL = "insured_manual", "ثبت دستی بیمه‌شده"
        INSURED_FROM_LIST = "insured_from_list", "ثبت بیمه از لیست افزایشی"
        COVERAGE_ENDED = "coverage_ended", "پایان بیمه (لیست کاهشی)"
        USED_INSURANCE = "used_insurance", "تغییر وضعیت استفاده از بیمه"
        CANCELLED = "cancelled", "لغو لیست"
        TEMPLATE_UPDATED = "template_updated", "ویرایش قالب پیام"
        SETTINGS_UPDATED = "settings_updated", "تغییر تنظیمات اکسل"

    created_at = models.DateTimeField("زمان", auto_now_add=True, db_index=True)
    action = models.CharField("رویداد", max_length=30, choices=Action.choices, db_index=True)
    description = models.TextField("شرح")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    insurer = models.ForeignKey(InsuranceCompany, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    submission = models.ForeignKey(Submission, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    endorsement = models.ForeignKey(Endorsement, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "رویداد"
        verbose_name_plural = "رویدادها"
