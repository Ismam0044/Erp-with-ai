import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_BULLET = re.compile(r"^\s*[*\-•]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")


def _inline(text):
    text = _BOLD.sub(r'<strong class="font-semibold text-ink">\1</strong>', text)
    return _CODE.sub(r'<code class="rounded bg-surface-3 px-1 py-0.5 text-[12px]">\1</code>', text)


@register.filter
def chat_markdown(value):
    """Render the small Markdown subset Gemini uses (bold, inline code,
    bullet/numbered lists, paragraphs). Input is HTML-escaped first, so model
    output can never inject markup."""
    blocks, list_items, list_tag = [], [], None

    def flush_list():
        nonlocal list_items, list_tag
        if list_items:
            cls = "list-disc" if list_tag == "ul" else "list-decimal"
            items = "".join(f'<li class="pl-1">{i}</li>' for i in list_items)
            blocks.append(f'<{list_tag} class="{cls} space-y-1 pl-5 marker:text-ink-3">{items}</{list_tag}>')
        list_items, list_tag = [], None

    for raw in escape(value or "").splitlines():
        bullet, numbered = _BULLET.match(raw), _NUMBERED.match(raw)
        match, tag = (bullet, "ul") if bullet else (numbered, "ol") if numbered else (None, None)
        if match:
            if list_tag and list_tag != tag:
                flush_list()
            list_tag = tag
            list_items.append(_inline(match.group(1)))
        elif raw.strip():
            flush_list()
            blocks.append(f"<p>{_inline(raw.strip())}</p>")
        else:
            flush_list()
    flush_list()
    return mark_safe("".join(blocks))
