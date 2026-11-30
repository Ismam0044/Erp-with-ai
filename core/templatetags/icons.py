from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

from core.icons import ICONS

register = template.Library()

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'class="lucide lucide-{name}{extra}" aria-hidden="true"{attrs}>{body}</svg>'
)


@register.simple_tag
def icon(name, css_class="", **attrs):
    """{% icon "shopping-cart" "size-4 text-ink-3" %} -> inline Lucide SVG.

    Extra keyword arguments become attributes, e.g. id="search-spinner"."""
    body = ICONS.get(name)
    if body is None:
        raise template.TemplateSyntaxError(f"Unknown icon {name!r} - add it to core/icons.py")
    attr_html = "".join(f' {k.replace("_", "-")}="{escape(v)}"' for k, v in attrs.items())
    return mark_safe(_SVG.format(
        name=name, extra=f" {escape(css_class)}" if css_class else "", attrs=attr_html, body=body,
    ))


@register.filter
def money(value, decimals=2):
    """Taka amount with thousands separators and a proper minus sign: −৳1,234.50."""
    from decimal import Decimal, InvalidOperation

    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return value
    text = f"{abs(amount):,.{int(decimals)}f}"
    return f"−৳{text}" if amount < 0 else f"৳{text}"
