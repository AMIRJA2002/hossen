from django.contrib import admin

from . import models


class ContactInline(admin.TabularInline):
    model = models.Contact
    extra = 0


@admin.register(models.Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "national_id", "is_active")
    search_fields = ("name", "code", "national_id")
    inlines = [ContactInline]
    exclude = ()


@admin.register(models.InsuranceCompany)
class InsurerAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_default", "is_active")
    inlines = [ContactInline]


@admin.register(models.Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("national_code", "first_name", "last_name", "personnel_code", "company", "status")
    list_filter = ("status", "company")
    search_fields = ("national_code", "first_name", "last_name", "personnel_code")


class RowInline(admin.TabularInline):
    model = models.SubmissionRow
    extra = 0
    can_delete = False
    fields = ("row_number", "national_code", "first_name", "last_name", "status", "errors")
    readonly_fields = fields


@admin.register(models.Submission)
class SubmissionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "kind", "status", "total_rows", "created_at")
    list_filter = ("status", "kind", "company")
    inlines = [RowInline]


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
