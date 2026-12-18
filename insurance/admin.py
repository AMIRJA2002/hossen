from django.contrib import admin

from . import models
from .services.excel_format import COLUMN_LABELS


class ContactInline(admin.TabularInline):
    model = models.Contact
    extra = 0


@admin.register(models.Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "national_id", "is_active")
    search_fields = ("name", "code", "national_id")
    inlines = [ContactInline]


@admin.register(models.InsuranceCompany)
class InsurerAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_default", "is_active")
    inlines = [ContactInline]


# ---------------------------------------------------------------------------
# قوانین اکسل: باید پر / باید خالی / اختیاری و کدهای مجاز
# ---------------------------------------------------------------------------
@admin.register(models.PanelSettings)
class PanelSettingsAdmin(admin.ModelAdmin):
    list_display = ("__str__", "monthly_limit_per_kind", "begin_date_max_day", "begin_date_same_month")

    def has_add_permission(self, request):
        return not models.PanelSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(models.ColumnRule)
class ColumnRuleAdmin(admin.ModelAdmin):
    list_display = ("column", "persian", "kind", "requirement")
    list_editable = ("requirement",)
    list_filter = ("kind", "requirement")
    search_fields = ("column",)
    list_per_page = 100

    @admin.display(description="عنوان فارسی")
    def persian(self, obj):
        return COLUMN_LABELS.get(obj.column, "")


@admin.register(models.ColumnCode)
class ColumnCodeAdmin(admin.ModelAdmin):
    list_display = ("column", "kind", "value", "title", "is_active")
    list_editable = ("title", "is_active")
    list_filter = ("column", "kind", "is_active")


# ---------------------------------------------------------------------------
@admin.register(models.Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("national_code", "first_name", "last_name", "bs_kind", "company", "status", "used_insurance")
    list_filter = ("status", "used_insurance", "source", "company")
    search_fields = ("national_code", "first_name", "last_name", "household_code")


class RowInline(admin.TabularInline):
    model = models.SubmissionRow
    extra = 0
    can_delete = False
    fields = ("row_number", "national_code", "first_name", "last_name", "bs_kind", "status", "errors")
    readonly_fields = fields


@admin.register(models.Submission)
class SubmissionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "kind", "period", "status", "total_rows", "created_at")
    list_filter = ("status", "kind", "period", "company")
    inlines = [RowInline]


class EndorsementItemInline(admin.TabularInline):
    model = models.EndorsementItem
    extra = 0
    can_delete = False
    fields = ("result", "national_code", "full_name", "company", "submission", "file_row_number")
    readonly_fields = fields


@admin.register(models.Endorsement)
class EndorsementAdmin(admin.ModelAdmin):
    list_display = ("ref", "insurer", "number", "status", "matched", "not_insured", "extra", "created_at")
    list_filter = ("status", "insurer")
    inlines = [EndorsementItemInline]


@admin.register(models.Conflict)
class ConflictAdmin(admin.ModelAdmin):
    list_display = ("national_code", "submission", "other_company", "status", "created_at")
    list_filter = ("status",)


@admin.register(models.MessageLog)
class MessageLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "template_key", "recipient_title", "recipient_id", "status")
    list_filter = ("status", "template_key")
    search_fields = ("text", "recipient_id")


@admin.register(models.AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "company", "submission", "actor")
    list_filter = ("action",)
    search_fields = ("description",)


admin.site.register(models.MessageTemplate)
admin.site.site_header = "مدیریت سامانه بیمه کارکنان"
