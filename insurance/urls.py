from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "insurance"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("login/", auth_views.LoginView.as_view(template_name="insurance/login.html", redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),

    path("companies/", views.company_list, name="company_list"),
    path("companies/new/", views.company_form, name="company_create"),
    path("companies/<int:pk>/", views.company_detail, name="company_detail"),
    path("companies/<int:pk>/edit/", views.company_form, name="company_edit"),

    path("insurers/", views.insurer_list, name="insurer_list"),
    path("insurers/new/", views.insurer_form, name="insurer_create"),
    path("insurers/<int:pk>/edit/", views.insurer_form, name="insurer_edit"),

    path("submissions/", views.submission_list, name="submission_list"),
    path("submissions/upload/", views.submission_upload, name="submission_upload"),
    path("submissions/sample/<str:kind>.xlsx", views.sample_template, name="sample_template"),
    path("submissions/<int:pk>/", views.submission_detail, name="submission_detail"),
    path("submissions/<int:pk>/file/<str:which>/", views.submission_file, name="submission_file"),
    path("submissions/<int:pk>/<str:action>/", views.submission_action, name="submission_action"),

    path("conflicts/", views.conflict_list, name="conflict_list"),
    path("conflicts/<int:pk>/resolve/", views.conflict_resolve, name="conflict_resolve"),

    path("employees/", views.employee_list, name="employee_list"),
    path("employees/<int:pk>/", views.employee_detail, name="employee_detail"),
    path("employees/<int:pk>/used/", views.employee_used, name="employee_used"),

    path("coverage/", views.coverage_home, name="coverage_home"),
    path("coverage/apply/<int:pk>/", views.apply_list, name="apply_list"),
    path("coverage/endorsements/<int:pk>/", views.endorsement_detail, name="endorsement_detail"),
    path("coverage/endorsements/<int:pk>/file/", views.endorsement_file, name="endorsement_file"),
    path("coverage/endorsements/<int:pk>/<str:action>/", views.endorsement_action, name="endorsement_action"),
    path("coverage/ended/", views.ended_list, name="ended_list"),
    path("coverage/not-insured/", views.not_insured_list, name="not_insured_list"),
    path("settings/excel/", views.excel_settings, name="excel_settings"),

    path("messages/", views.message_list, name="message_list"),
    path("reports/", views.report, name="report"),
    path("templates/", views.template_list, name="template_list"),
    path("eitaa/check/", views.eitaa_check, name="eitaa_check"),
    path("eitaa/test/", views.eitaa_test, name="eitaa_test"),

    path("api/v1/employees/<str:national_code>/", views.api_employee, name="api_employee"),
    path("api/v1/submissions/", views.api_submissions, name="api_submissions"),
]
