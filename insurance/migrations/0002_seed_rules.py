"""مقادیر پیش‌فرض قوانین ستون‌ها و کدهای مجاز (بعداً از پنل ادمین قابل تغییرند)."""

from django.db import migrations

# مقادیر اینجا ثابت نوشته شده‌اند تا تغییرات بعدی کد روی این migration اثر نگذارد.
COLUMNS = [
    "Name", "LName", "CodeKhanvar", "PersonelCode", "SodurPlace", "IdentityNo", "BirthYear", "BirthMonth",
    "BirthDay", "CodeMelli", "Address", "Mobile", "Tel", "Jens", "FatherName", "BSKind", "Nesbat", "BeginDate",
    "EndDate", "TakafolKind", "Tarh", "workunit", "AccNO", "BimegarOneNo", "BeginDateLastBNo", "BsAddKind",
    "BSaddKinddate", "Bank", "BranchCode", "CardNo", "ShebaAcc", "IsIranian",
]
FORBIDDEN = {
    "increase": {"PersonelCode", "SodurPlace", "Tarh", "workunit", "AccNO", "BimegarOneNo", "BeginDateLastBNo",
                 "BSaddKinddate", "CardNo", "IsIranian"},
    "decrease": {"PersonelCode", "SodurPlace", "Tarh", "workunit", "AccNO", "BimegarOneNo", "BeginDateLastBNo",
                 "BSaddKinddate", "Bank", "BranchCode", "CardNo", "ShebaAcc", "IsIranian"},
}
REQUIRED = {
    "increase": {"Name", "LName", "CodeKhanvar", "CodeMelli", "Jens", "BSKind", "BeginDate", "BsAddKind"},
    "decrease": {"Name", "LName", "CodeKhanvar", "CodeMelli", "BSKind", "BsAddKind"},
}
CODES = [
    ("Jens", "", "26", "مرد", True),
    ("Jens", "", "27", "زن", True),
    ("BSKind", "", "31", "اصلی", True),
    ("BSKind", "", "32", "فرعی", True),
    ("Nesbat", "", "", "اصلی (خود شخص)", True),
    ("Nesbat", "", "12", "همسر", True),
    ("Nesbat", "", "8", "فرزند دختر", True),
    ("Nesbat", "", "7", "فرزند پسر", True),
    ("Nesbat", "", "6", "مادر", True),
    ("Nesbat", "", "5", "پدر", True),
    ("TakafolKind", "", "", "اصلی", True),
    ("TakafolKind", "", "21", "فرعی", True),
    ("BsAddKind", "increase", "60", "جدید الورود", True),
    ("BsAddKind", "increase", "49", "ازدواج", False),
    ("BsAddKind", "increase", "40", "نوزاد", False),
    ("BsAddKind", "increase", "79", "جامانده", False),
    ("BsAddKind", "decrease", "ترک کار", "ترک کار", True),
]


def seed(apps, schema_editor):
    ColumnRule = apps.get_model("insurance", "ColumnRule")
    ColumnCode = apps.get_model("insurance", "ColumnCode")
    PanelSettings = apps.get_model("insurance", "PanelSettings")
    for kind in ("increase", "decrease"):
        for col in COLUMNS:
            req = "forbidden" if col in FORBIDDEN[kind] else "required" if col in REQUIRED[kind] else "optional"
            ColumnRule.objects.get_or_create(kind=kind, column=col, defaults={"requirement": req})
    for column, kind, value, title, active in CODES:
        ColumnCode.objects.get_or_create(column=column, kind=kind, value=value,
                                         defaults={"title": title, "is_active": active})
    PanelSettings.objects.get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [("insurance", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
