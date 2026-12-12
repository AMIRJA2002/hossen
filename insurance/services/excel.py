"""خواندن اکسل ورودی، ساخت اکسل نمونه و اکسل خروجی برای شرکت بیمه."""

import io
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .validators import to_text

# ستون‌های استاندارد و عنوان‌هایی که در اکسل شرکت‌ها برایشان دیده می‌شود.
# برای پشتیبانی از عنوان جدید کافیست به این لیست اضافه شود.
COLUMNS = {
    "national_code": ("کد ملی", ["کد ملی", "کدملی", "شماره ملی", "شمارهملی", "national_code", "nationalcode"]),
    "first_name": ("نام", ["نام", "first_name", "firstname"]),
    "last_name": ("نام خانوادگی", ["نام خانوادگی", "نامخانوادگی", "فامیلی", "last_name", "lastname"]),
    "full_name": ("نام و نام خانوادگی", ["نام و نام خانوادگی", "ناموناموخانوادگی", "full_name", "fullname"]),
    "father_name": ("نام پدر", ["نام پدر", "father_name"]),
    "personnel_code": ("کد پرسنلی", ["کد پرسنلی", "کدپرسنلی", "شماره پرسنلی", "شمارهپرسنلی", "personnel_code"]),
    "iban": ("شماره شبا", ["شماره شبا", "شبا", "شمارهشبا", "شبا بانکی", "iban", "sheba"]),
    "birth_date": ("تاریخ تولد", ["تاریخ تولد", "تاریختولد", "birth_date"]),
    "mobile": ("موبایل", ["موبایل", "شماره موبایل", "شماره همراه", "تلفن همراه", "همراه", "mobile"]),
}

OUTPUT_COLUMNS = ["national_code", "first_name", "last_name", "father_name", "personnel_code", "iban", "birth_date", "mobile"]


class ExcelStructureError(Exception):
    pass


def _norm_header(value) -> str:
    text = to_text(value).lower()
    text = re.sub(r"[\s‌_\-:*()]", "", text)
    return text


_ALIAS = {}
for _key, (_label, _aliases) in COLUMNS.items():
    for _a in _aliases:
        _ALIAS[_norm_header(_a)] = _key


def parse_workbook(file_obj):
    """
    خروجی: لیستی از dict شامل row_number و ستون‌های شناخته‌شده و extra.
    ردیف عنوان در ۱۰ ردیف اول جستجو می‌شود.
    """
    try:
        wb = load_workbook(file_obj, read_only=True, data_only=True)
    except Exception as exc:  # فایل خراب یا غیر xlsx
        raise ExcelStructureError(f"فایل اکسل قابل خواندن نیست: {exc}") from exc

    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        raise ExcelStructureError("فایل اکسل خالی است.")

    header_idx, mapping = None, {}
    for idx, row in enumerate(rows[:10]):
        found = {}
        for col, cell in enumerate(row):
            key = _ALIAS.get(_norm_header(cell))
            if key and key not in found.values():
                found[col] = key
        if len(found) >= 2:
            header_idx, mapping = idx, found
            break

    if header_idx is None:
        raise ExcelStructureError("ردیف عنوان ستون‌ها پیدا نشد. ستون‌هایی مثل «کد ملی» و «نام» باید وجود داشته باشد.")
    if "national_code" not in mapping.values():
        raise ExcelStructureError("ستون «کد ملی» در فایل وجود ندارد.")

    headers = rows[header_idx]
    result = []
    for offset, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if row is None or all(to_text(c) == "" for c in row):
            continue
        item = {"row_number": offset, "extra": {}}
        for col, cell in enumerate(row):
            if col in mapping:
                item[mapping[col]] = cell
            elif col < len(headers) and to_text(headers[col]):
                value = to_text(cell)
                if value:
                    item["extra"][to_text(headers[col])] = value
        if "full_name" in item and not (item.get("first_name") or item.get("last_name")):
            parts = to_text(item.pop("full_name")).split(" ", 1)
            item["first_name"] = parts[0]
            item["last_name"] = parts[1] if len(parts) > 1 else ""
        item.pop("full_name", None)
        result.append(item)

    if not result:
        raise ExcelStructureError("هیچ سطر داده‌ای زیر ردیف عنوان پیدا نشد.")
    return result


def _styled_sheet(ws, headers):
    ws.sheet_view.rightToLeft = True
    head_fill = PatternFill("solid", fgColor="3A3AE4")
    for i, title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=i, value=title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = 22
    ws.freeze_panes = "A2"


def build_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "کارکنان"
    _styled_sheet(ws, [COLUMNS[k][0] for k in OUTPUT_COLUMNS])
    ws.append(["0012345679", "علی", "رضایی", "حسن", "1001", "IR820540102680020817909002", "1370/01/15", "09121234567"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_output(submission, rows) -> bytes:
    """اکسل تمیز و اعتبارسنجی‌شده برای ارسال به شرکت بیمه."""
    wb = Workbook()
    ws = wb.active
    ws.title = submission.get_kind_display()[:30]
    _styled_sheet(ws, ["ردیف"] + [COLUMNS[k][0] for k in OUTPUT_COLUMNS] + ["شرکت"])
    for i, row in enumerate(rows, start=1):
        ws.append([i] + [getattr(row, k) for k in OUTPUT_COLUMNS] + [submission.company.name])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_table(title, headers, data_rows) -> bytes:
    """خروجی اکسل عمومی برای گزارش‌ها."""
    wb = Workbook()
    ws = wb.active
    ws.title = title[:30]
    _styled_sheet(ws, headers)
    for r in data_rows:
        ws.append([to_text(v) if not isinstance(v, (int, float)) else v for v in r])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
