"""نرمال‌سازی و اعتبارسنجی مقادیر یک سطر اکسل."""

import re

_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_AR_LETTERS = str.maketrans({"ي": "ی", "ك": "ک", "ى": "ی", "ة": "ه"})


def to_text(value) -> str:
    """هر مقدار سلول اکسل را به رشته تمیز تبدیل می‌کند (عدد اعشاری 123.0 → 123)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).translate(_FA_DIGITS).translate(_AR_LETTERS)
    return text.replace("‌", " ").replace("\xa0", " ").strip()


def digits_only(value) -> str:
    return re.sub(r"[\s\-_/.]", "", to_text(value))


def normalize_national_code(value) -> str:
    code = digits_only(value)
    # اکسل صفرهای ابتدای کد ملی عددی را حذف می‌کند
    if code.isdigit() and 8 <= len(code) < 10:
        code = code.zfill(10)
    return code


def normalize_iban(value) -> str:
    iban = digits_only(value).upper()
    if iban.isdigit() and len(iban) == 24:
        iban = "IR" + iban
    return iban


def normalize_mobile(value) -> str:
    mobile = digits_only(value)
    if mobile.startswith("+98"):
        mobile = "0" + mobile[3:]
    elif mobile.startswith("98") and len(mobile) == 12:
        mobile = "0" + mobile[2:]
    elif len(mobile) == 10 and mobile.startswith("9"):
        mobile = "0" + mobile
    return mobile


def normalize_name(value) -> str:
    return re.sub(r"\s+", " ", to_text(value))


# ---------------------------------------------------------------------------
def is_valid_national_code(code: str) -> bool:
    if not re.fullmatch(r"\d{10}", code) or len(set(code)) == 1:
        return False
    check = int(code[9])
    total = sum(int(code[i]) * (10 - i) for i in range(9)) % 11
    return check == total if total < 2 else check == 11 - total


def is_valid_iban(iban: str) -> bool:
    if not re.fullmatch(r"IR\d{24}", iban):
        return False
    rearranged = iban[4:] + "1827" + iban[2:4]  # I=18, R=27
    return int(rearranged) % 97 == 1


def is_valid_mobile(mobile: str) -> bool:
    return bool(re.fullmatch(r"09\d{9}", mobile))


def is_valid_personnel_code(code: str) -> bool:
    return bool(re.fullmatch(r"\d{1,15}", code))


def has_digit(text: str) -> bool:
    return any(ch.isdigit() for ch in text)


# ---------------------------------------------------------------------------
# قالب جدید اکسل
# ---------------------------------------------------------------------------
def is_valid_mobile_input(value: str) -> bool:
    """موبایل در اکسل: هم 09xxxxxxxxx و هم +989xxxxxxxxx (یا 989xxxxxxxxx) پذیرفته می‌شود."""
    raw = re.sub(r"[\s\-]", "", to_text(value))
    return bool(re.fullmatch(r"(?:09|\+989|989|00989)\d{9}", raw))


def normalize_code(value) -> str:
    """مقدار ستون‌های کدی: «26.0» → «26»، فاصله‌های اضافه حذف."""
    return re.sub(r"\s+", " ", to_text(value))


def parse_jalali_date(value):
    """
    «1405/09/01»، «1405-9-1»، «14050901» → (1405, 9, 1) یا None.
    تاریخ باید یک تاریخ شمسی واقعی باشد.
    """
    import jdatetime

    text = to_text(value)
    if not text:
        return None
    m = re.fullmatch(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})", text) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    try:
        jdatetime.date(y, mo, d)
    except ValueError:
        return None
    return y, mo, d
