"""
اعتبارسنجی یک سطر اکسل با قوانین قابل تغییر از پنل ادمین:

* ColumnRule: هر ستون «باید پر باشد / باید خالی باشد / اختیاری»
* ColumnCode: مقادیر مجاز ستون‌های کدی (جنسیت ۲۶/۲۷، اصلی/فرعی ۳۱/۳۲، نسبت، تکفل، دلیل الحاقیه)
* PanelSettings: بازه مجاز روز شروع پوشش و …

خود فایل اکسل تغییر نمی‌کند؛ مقادیر نرمال‌شده فقط در دیتابیس ذخیره می‌شوند.
"""

import re
from collections import defaultdict

from django.db.models import Q

from ..models import ColumnCode, ColumnRule, ListKind, PanelSettings
from . import validators as v
from .excel_format import (
    BS_DEPENDENT, BS_MAIN, COLUMN_LABELS, COLUMN_ORDER, EMPTY_WORDS, FORBIDDEN, REQUIRED, TAKAFOL_DEPENDENT,
)


def code_key(value) -> str:
    """مقدار سلول کدی برای مقایسه: «۲۶.۰» → «26»، «خالی» → ""."""
    text = re.sub(r"\s+", " ", v.to_text(value)).strip()
    return "" if text in EMPTY_WORDS else text


def col_label(column) -> str:
    return f"{column} ({COLUMN_LABELS.get(column, column)})"


def all_code_titles():
    """{(column, value): title} برای نمایش «26 (مرد)» در گزارش‌ها."""
    return {(c.column, c.value): c.title for c in ColumnCode.objects.all()}


def decode(column, value, titles) -> str:
    key = code_key(value)
    title = titles.get((column, key))
    if title is None:
        return v.to_text(value)
    if key == "":
        return f"خالی ({title})"
    if title == key:
        return key
    return f"{key} ({title})"


class RuleSet:
    def __init__(self, kind):
        self.kind = kind
        self.settings = PanelSettings.load()
        self.requirements = dict(ColumnRule.objects.filter(kind=kind).values_list("column", "requirement"))
        self.codes = defaultdict(dict)  # column -> {value: (title, is_active)}
        for c in ColumnCode.objects.filter(Q(kind=kind) | Q(kind="")):
            self.codes[c.column][c.value] = (c.title, c.is_active)

    def _allowed_text(self, column):
        return "، ".join(f"{val or 'خالی'} ({title})" for val, (title, active) in self.codes[column].items() if active)

    def check_row(self, values, period=""):
        """
        values: {"CodeMelli": "...", ...} مقادیر خام سطر
        خروجی: (errors, warnings, fields) — fields مقادیر نرمال‌شده برای ذخیره در مدل
        """
        errors, warnings = [], []
        get = lambda c: v.to_text(values.get(c, ""))  # noqa: E731

        # ۱) باید پر / باید خالی
        for col in COLUMN_ORDER:
            req = self.requirements.get(col)
            raw = get(col)
            if req == FORBIDDEN and raw:
                errors.append(f"ستون {col_label(col)} باید خالی باشد ولی مقدار «{raw}» دارد")
            elif req == REQUIRED and not code_key(raw):
                errors.append(f"ستون {col_label(col)} نباید خالی باشد")

        # ۲) ستون‌های کدی
        keys = {}
        for col, allowed in self.codes.items():
            key = code_key(get(col))
            keys[col] = key
            if key == "" and "" not in allowed:
                continue  # خالی بودن را قانون «باید پر باشد» بررسی می‌کند
            if key not in allowed:
                errors.append(f"مقدار «{get(col)}» برای ستون {col_label(col)} مجاز نیست؛ مقادیر مجاز: {self._allowed_text(col)}")
            elif not allowed[key][1]:
                errors.append(f"کد «{key}» ({allowed[key][0]}) در ستون {col_label(col)} تعریف شده ولی فعلاً قابل استفاده نیست")

        # ۳) کد ملی‌ها
        national_code = v.normalize_national_code(get("CodeMelli"))
        if national_code and not v.is_valid_national_code(national_code):
            errors.append(f"کد ملی «{get('CodeMelli')}» نامعتبر است (باید ۱۰ رقم با رقم کنترل صحیح باشد)")
        household = v.normalize_national_code(get("CodeKhanvar"))
        if household and not v.is_valid_national_code(household):
            errors.append(f"کد ملی بیمه‌شده اصلی (CodeKhanvar) «{get('CodeKhanvar')}» نامعتبر است")

        # ۴) سازگاری اصلی/فرعی با نسبت و تکفل
        bs = keys.get("BSKind", code_key(get("BSKind")))
        relation = keys.get("Nesbat", code_key(get("Nesbat")))
        takafol = keys.get("TakafolKind", code_key(get("TakafolKind")))
        if bs == BS_MAIN:
            if relation:
                errors.append(f"برای بیمه‌شده اصلی (BSKind=31) ستون Nesbat (نسبت) باید خالی باشد، نه «{relation}»")
            if takafol:
                errors.append(f"برای بیمه‌شده اصلی (BSKind=31) ستون TakafolKind باید خالی باشد، نه «{takafol}»")
            if household and national_code and household != national_code:
                warnings.append("برای بیمه‌شده اصلی، CodeKhanvar معمولاً همان کد ملی خود شخص است")
        elif bs == BS_DEPENDENT:
            if not relation:
                errors.append("برای مورد فرعی (BSKind=32) ستون Nesbat (نسبت) باید پر باشد (همسر ۱۲، دختر ۸، پسر ۷، مادر ۶، پدر ۵)")
            if takafol != TAKAFOL_DEPENDENT:
                errors.append(f"برای مورد فرعی (BSKind=32) ستون TakafolKind باید ۲۱ باشد، نه «{takafol or 'خالی'}»")
            if household and household == national_code:
                errors.append("برای مورد فرعی، CodeKhanvar باید کد ملی بیمه‌شده اصلی باشد نه کد ملی خود شخص")

        # ۵) موبایل: هم 09… و هم +989…
        mobile_raw = get("Mobile")
        mobile = v.normalize_mobile(mobile_raw)
        if mobile_raw and not v.is_valid_mobile_input(mobile_raw):
            errors.append(f"شماره موبایل «{mobile_raw}» نامعتبر است (باید ۰۹xxxxxxxxx یا ‎+989xxxxxxxxx باشد)")

        # ۶) تاریخ شروع پوشش: روز ۱ تا ۲۵ همان ماه
        begin_raw = get("BeginDate")
        begin = ""
        if begin_raw:
            parsed = v.parse_jalali_date(begin_raw)
            if not parsed:
                errors.append(f"تاریخ شروع پوشش «{begin_raw}» تاریخ شمسی معتبر نیست (نمونه: 1405/09/01)")
            else:
                y, m, d = parsed
                begin = f"{y:04d}/{m:02d}/{d:02d}"
                if self.kind == ListKind.INCREASE:
                    max_day = self.settings.begin_date_max_day
                    if d > max_day:
                        errors.append(f"تاریخ شروع پوشش «{begin}»: روز باید بین ۱ تا {max_day} ماه باشد")
                    if self.settings.begin_date_same_month and period and f"{y:04d}/{m:02d}" != period:
                        errors.append(f"تاریخ شروع پوشش «{begin}» باید در همان ماه بارگذاری ({period}) باشد")

        # ۷) شبا
        iban = v.normalize_iban(get("ShebaAcc"))
        if iban and not v.is_valid_iban(iban):
            errors.append(f"شماره شبا «{get('ShebaAcc')}» نامعتبر است (IR + ۲۴ رقم با رقم کنترل صحیح)")

        # ۸) نام‌ها، شناسنامه، تولد
        for col in ("Name", "LName", "FatherName"):
            if v.has_digit(get(col)):
                errors.append(f"{col_label(col)} «{get(col)}» نباید عدد داشته باشد")
        ident = v.digits_only(get("IdentityNo"))
        if ident and not ident.isdigit():
            errors.append(f"شماره شناسنامه «{get('IdentityNo')}» باید عدد باشد")
        birth = [v.digits_only(get(c)) for c in ("BirthYear", "BirthMonth", "BirthDay")]
        birth_date = ""
        if any(birth):
            ok = all(x.isdigit() for x in birth)
            if ok:
                y, m, d = (int(x) for x in birth)
                ok = 1250 <= y <= 1500 and 1 <= m <= 12 and 1 <= d <= 31
            if ok:
                birth_date = f"{y:04d}/{m:02d}/{d:02d}"
            else:
                errors.append(f"تاریخ تولد «{'/'.join(get(c) for c in ('BirthYear', 'BirthMonth', 'BirthDay'))}» نامعتبر است")

        fields = {
            "national_code": national_code,
            "household_code": household,
            "first_name": v.normalize_name(get("Name")),
            "last_name": v.normalize_name(get("LName")),
            "father_name": v.normalize_name(get("FatherName")),
            "bs_kind": bs,
            "relation": relation,
            "takafol_kind": takafol,
            "gender": keys.get("Jens", code_key(get("Jens"))),
            "mobile": mobile,
            "iban": iban,
            "begin_date": begin or begin_raw,
            "add_kind": keys.get("BsAddKind", code_key(get("BsAddKind"))),
            "birth_date": birth_date,
        }
        return errors, warnings, fields
