"""داده نمونه برای دیدن پنل: python manage.py seed_demo"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from insurance.models import Company, Contact, InsuranceCompany


class Command(BaseCommand):
    help = "ساخت کاربر admin و چند شرکت و بیمه نمونه"

    def handle(self, *args, **opts):
        User = get_user_model()
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", password="admin12345")
            self.stdout.write("کاربر admin با رمز admin12345 ساخته شد (حتما عوضش کنید).")
        companies = [("شرکت سبزگستر", "C01"), ("شرکت پارک‌آرا", "C02"), ("شرکت نگین سبز", "C03")]
        for name, code in companies:
            c, _ = Company.objects.get_or_create(code=code, defaults={"name": name})
            Contact.objects.get_or_create(company=c, eitaa_id=f"{code.lower()}_channel", defaults={"title": f"رابط {name}"})
        ins, _ = InsuranceCompany.objects.get_or_create(code="TAMIN", defaults={"name": "بیمه نمونه", "is_default": True})
        Contact.objects.get_or_create(insurer=ins, eitaa_id="insurer_channel", defaults={"title": "کارشناس صدور"})
        self.stdout.write(self.style.SUCCESS("داده نمونه آماده است."))
