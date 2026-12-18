"""
خواندن اکسل‌های ورودی (قالب ثابت افزایشی/کاهشی)، اکسل الحاقیه بیمه و ساخت اکسل گزارش‌ها.

فایل‌های ورودی هیچ‌وقت تغییر داده نمی‌شوند؛ همان فایل اصلی برای بیمه ارسال می‌شود.
"""

import io
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .excel_format import COLUMN_ORDER
from .validators import to_text


class ExcelStructureError(Exception):
    pass


def _norm_header(value) -> str:
    return re.sub(r"[\s‌_\-:*()]", "", to_text(value)).lower()


_HEADER_KEYS = {_norm_header(c): c for c in COLUMN_ORDER}
_PERSIAN = re.compile(r"[؀-ۿ]")


def _load_rows(file_obj):
    try:
        wb = load_workbook(file_obj, data_only=True)
    except Exception as exc:  # فایل خراب یا غیر xlsx
        raise ExcelStructureError(f"فایل اکسل قابل خواندن نیست: {exc}") from exc
    ws = wb.worksheets[0]
    # سلول‌های ادغام‌شده یادداشت هستند نه داده (مثل یادداشت F10:H16 در فایل نمونه)
    merged = set()
    for rng in ws.merged_cells.ranges:
        if rng.size["rows"] * rng.size["columns"] > 1:
            merged.update((r, c) for r in range(rng.min_row, rng.max_row + 1) for c in range(rng.min_col, rng.max_col + 1))
    rows = [
        tuple(None if (cell.row, cell.column) in merged else cell.value for cell in row)
        for row in ws.iter_rows()
    ]
    wb.close()
    if not rows:
        raise ExcelStructureError("فایل اکسل خالی است.")
    return rows


def parse_workbook(file_obj):
    """
    اکسل افزایشی/کاهشی را می‌خواند.
    خروجی: [{"row_number": n, "values": {"Name": "...", "CodeMelli": "...", ...}}]
    """
    rows = _load_rows(file_obj)

    header_idx, mapping = None, {}
    for idx, row in enumerate(rows[:10]):
        found = {}
        for col, cell in enumerate(row):
            key = _HEADER_KEYS.get(_norm_header(cell))
            if key and key not in found.values():
                found[col] = key
        if "CodeMelli" in found.values():
            header_idx, mapping = idx, found
            break

    if header_idx is None:
        raise ExcelStructureError(
            "ردیف عنوان ستون‌ها پیدا نشد. فایل باید دقیقاً روی اکسل نمونه سایت "
            "(با ستون‌های Name، LName، CodeMelli و …) پر شده باشد."
        )
    missing = [c for c in COLUMN_ORDER if c not in mapping.values()]
    if missing:
        raise ExcelStructureError(
            "این ستون‌های قالب در فایل نیست: " + "، ".join(missing) + ". لطفاً از اکسل نمونه سایت استفاده شود."
        )

    code_col = next(col for col, key in mapping.items() if key == "CodeMelli")
    result = []
    for offset, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if row is None or all(to_text(c) == "" for c in row):
            continue
        code_cell = to_text(row[code_col]) if code_col < len(row) else ""
        # ردیف توضیح فارسی زیر عنوان‌ها («کدملی»، «نام»، …) داده نیست
        if offset <= header_idx + 3 and _PERSIAN.search(code_cell):
            continue
        values = {key: (to_text(row[col]) if col < len(row) else "") for col, key in mapping.items()}
        result.append({"row_number": offset, "values": values})

    if not result:
        raise ExcelStructureError("هیچ سطر داده‌ای زیر ردیف عنوان پیدا نشد.")
    return result


# ---------------------------------------------------------------------------
# اکسل الحاقیه بیمه
# ---------------------------------------------------------------------------
_CODE_HEADERS = {_norm_header(x) for x in ("CodeMelli", "کد ملی", "کدملی", "شماره ملی", "national_code")}
_NAME_HEADERS = {_norm_header("Name"): "1", _norm_header("نام"): "1",
                 _norm_header("LName"): "2", _norm_header("نام خانوادگی"): "2"}


def parse_endorsement(file_obj):
    """
    اکسل جواب بیمه را می‌خواند. ستون مشترک کد ملی (CodeMelli) الزامی است.
    خروجی: (rows, notes) — rows: [{"row_number", "code", "name"}]، notes: نتیجه بررسی ستون‌ها
    """
    rows = _load_rows(file_obj)
    header_idx = code_col = None
    for idx, row in enumerate(rows[:10]):
        for col, cell in enumerate(row):
            if _norm_header(cell) in _CODE_HEADERS:
                header_idx, code_col = idx, col
                break
        if header_idx is not None:
            break
    if header_idx is None:
        raise ExcelStructureError("ستون کد ملی (CodeMelli) در اکسل الحاقیه پیدا نشد.")

    header = rows[header_idx]
    name_cols = {}
    for col, cell in enumerate(header):
        k = _NAME_HEADERS.get(_norm_header(cell))
        if k and k not in name_cols:
            name_cols[k] = col
    present = {_HEADER_KEYS[_norm_header(c)] for c in header if _norm_header(c) in _HEADER_KEYS}
    notes = [f"ستون مقایسه: «{to_text(header[code_col])}» (ستون {get_column_letter(code_col + 1)} اکسل)"]
    if len(present) > 1:
        missing = [c for c in COLUMN_ORDER if c not in present]
        notes.append(f"{len(present)} ستون از {len(COLUMN_ORDER)} ستون قالب استاندارد در فایل هست"
                     + (f"؛ ستون‌های نبوده: {'، '.join(missing)}" if missing else "؛ همه ستون‌های قالب موجود است."))
    else:
        notes.append("فایل در قالب استاندارد ۳۲ ستونی نیست؛ فقط ستون کد ملی برای مقایسه استفاده شد.")

    out = []
    for offset, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if row is None or all(to_text(c) == "" for c in row):
            continue
        code = to_text(row[code_col]) if code_col < len(row) else ""
        if offset <= header_idx + 3 and _PERSIAN.search(code):
            continue
        name = " ".join(to_text(row[c]) for _, c in sorted(name_cols.items()) if c < len(row) and to_text(row[c]))
        out.append({"row_number": offset, "code": code, "name": name})
    if not out:
        raise ExcelStructureError("هیچ سطر داده‌ای در اکسل الحاقیه پیدا نشد.")
    return out, notes


# ---------------------------------------------------------------------------
# خروجی گزارش‌ها
# ---------------------------------------------------------------------------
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
