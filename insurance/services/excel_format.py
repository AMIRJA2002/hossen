"""
قالب ثابت اکسل‌های ورودی (افزایشی و کاهشی) و مقادیر پیش‌فرض قوانین ستون‌ها.

اکسل‌ها دقیقاً همان فایل‌های نمونه insurance/samples هستند:
    ردیف ۱: عنوان انگلیسی ستون‌ها (Name, LName, CodeMelli, …)
    ردیف ۲: توضیح فارسی ستون‌ها
    از ردیف ۳ به بعد: داده

قوانین «باید پر باشد / باید خالی باشد / اختیاری» و کدهای مجاز هر ستون در دیتابیس
(مدل‌های ColumnRule و ColumnCode) نگه داشته می‌شوند و از پنل ادمین قابل تغییرند.
مقدار اولیه آن‌ها در migrations/0002_seed_rules.py است.
"""

INCREASE = "increase"
DECREASE = "decrease"

# (عنوان انگلیسی ستون، عنوان فارسی)
COLUMNS = [
    ("Name", "نام"),
    ("LName", "نام خانوادگی"),
    ("CodeKhanvar", "کد ملی بیمه‌شده اصلی"),
    ("PersonelCode", "کد پرسنلی"),
    ("SodurPlace", "محل صدور"),
    ("IdentityNo", "شماره شناسنامه"),
    ("BirthYear", "سال تولد"),
    ("BirthMonth", "ماه تولد"),
    ("BirthDay", "روز تولد"),
    ("CodeMelli", "کد ملی"),
    ("Address", "آدرس"),
    ("Mobile", "موبایل بیمه‌شده اصلی"),
    ("Tel", "تلفن"),
    ("Jens", "جنسیت"),
    ("FatherName", "نام پدر"),
    ("BSKind", "اصلی/فرعی"),
    ("Nesbat", "نسبت"),
    ("BeginDate", "تاریخ شروع پوشش"),
    ("EndDate", "تاریخ پایان پوشش"),
    ("TakafolKind", "نوع تکفل (اصلی/فرعی)"),
    ("Tarh", "طرح"),
    ("workunit", "واحد کاری"),
    ("AccNO", "شماره حساب بیمه‌گر"),
    ("BimegarOneNo", "شماره بیمه‌گر"),
    ("BeginDateLastBNo", "تاریخ شروع آخرین شماره بیمه"),
    ("BsAddKind", "دلیل افزایش/کاهش الحاقیه"),
    ("BSaddKinddate", "تاریخ دلیل الحاقیه"),
    ("Bank", "نام بانک"),
    ("BranchCode", "شماره حساب"),
    ("CardNo", "شماره کارت"),
    ("ShebaAcc", "شماره شبا"),
    ("IsIranian", "ایرانی است"),
]
COLUMN_LABELS = dict(COLUMNS)
COLUMN_ORDER = [c for c, _ in COLUMNS]

REQUIRED = "required"
FORBIDDEN = "forbidden"
OPTIONAL = "optional"

# مقادیر پیش‌فرض قوانین و کدها در migrations/0002_seed_rules.py هستند.

# معنای ثابت کدها در منطق برنامه
BS_MAIN = "31"
BS_DEPENDENT = "32"
TAKAFOL_DEPENDENT = "21"
EMPTY_WORDS = {"خالی", "-", "—"}

# ستون‌هایی که در مدل‌ها فیلد جدا دارند
FIELD_MAP = {
    "CodeMelli": "national_code",
    "Name": "first_name",
    "LName": "last_name",
    "FatherName": "father_name",
    "CodeKhanvar": "household_code",
    "BSKind": "bs_kind",
    "Nesbat": "relation",
    "TakafolKind": "takafol_kind",
    "Jens": "gender",
    "Mobile": "mobile",
    "ShebaAcc": "iban",
    "BeginDate": "begin_date",
    "BsAddKind": "add_kind",
}
