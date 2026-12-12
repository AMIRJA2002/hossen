from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "مدیریت ابزار بیمه"
admin.site.site_title = "ابزار بیمه"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("insurance.urls")),
]
