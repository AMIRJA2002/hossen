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
