import json
from pathlib import Path

import jdatetime
from django import template
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

# آیکون‌ها از پکیج iconsax-react پروژه front-zibal (نسخه Linear) استخراج شده‌اند
_ICONS = json.loads((Path(__file__).parent / "icons.json").read_text(encoding="utf-8"))
_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


@register.simple_tag
def icon(name, size=20, cls=""):
    body = _ICONS.get(name, "")
    return mark_safe(
        f'<svg class="ic {cls}" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'aria-hidden="true">{body}</svg>'
    )


@register.filter
def jdate(value, fmt="%Y/%m/%d ساعت %H:%M"):
    if not value:
        return "—"
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return jdatetime.datetime.fromgregorian(datetime=value).strftime(fmt)


@register.filter
def jday(value):
    return jdate(value, "%Y/%m/%d")


@register.filter
def fa(value):
    return str(value).translate(_FA)


_TONES = {
    # Submission
    "received": "info", "invalid": "danger", "conflict": "warning", "valid": "success",
    "sent": "primary", "cancelled": "muted",
    # Row
    "ok": "success", "error": "danger", "excluded": "muted",
    # Conflict
    "open": "warning", "transferred": "success", "rejected": "muted",
    # Message
    "failed": "danger", "simulated": "info",
    "pending": "warning", "applied": "success",
    # Employee
    "active": "success", "ended": "muted",
    # Endorsement
    "draft": "info", "discarded": "muted", "matched": "success", "not_insured": "danger", "extra": "warning",
}


@register.simple_tag
def badge(value, label):
    return format_html('<span class="badge badge--{}">{}</span>', _TONES.get(value, "muted"), label)


@register.simple_tag(takes_context=True)
def qs(context, **kwargs):
    """کوئری‌استرینگ فعلی با جایگزینی کلیدهای داده شده (برای صفحه‌بندی و فیلترها)."""
    params = context["request"].GET.copy()
    for k, v in kwargs.items():
        if v in (None, ""):
            params.pop(k, None)
        else:
            params[k] = v
    return "?" + params.urlencode() if params else "?"


@register.simple_tag(takes_context=True)
def nav_active(context, *prefixes):
    path = context["request"].resolver_match.url_name or ""
    return "is-active" if any(path.startswith(p) for p in prefixes) else ""


# ---------------------------------------------------------------------------
# نمایش کدهای اکسل: «26 (مرد)» و ریز جزئیات همه ستون‌ها
# ---------------------------------------------------------------------------
def _titles(context):
    from ..services.rules import all_code_titles
    cache = context.render_context.get("_code_titles")
    if cache is None:
        cache = context.render_context["_code_titles"] = all_code_titles()
    return cache


@register.simple_tag(takes_context=True)
def code(context, column, value):
    from ..services.rules import decode
    text = decode(column, value or "", _titles(context))
    return format_html('<span class="code-val">{}</span>', text or "—")


@register.simple_tag(takes_context=True)
def details_of(context, data):
    """[(ستون، عنوان فارسی، مقدار خوانا)] برای ستون‌های پرشده یک سطر"""
    from ..services.excel_format import COLUMNS
    from ..services.rules import decode
    from ..services.validators import to_text
    titles = _titles(context)
    data = data or {}
    return [(col, label, decode(col, data.get(col, ""), titles)) for col, label in COLUMNS if to_text(data.get(col))]
