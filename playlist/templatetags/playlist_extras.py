import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

_URL_PATTERN = re.compile(
    r'(https?://[^\s<>"\']+|(?:(?<=^)|(?<=[\s(\[{]))www\.[^\s<>"\']+)',
    re.IGNORECASE,
)
_TRAILING_PUNCT = '.,!?;:\'"'


def _split_trailing_punct(url):
    """Separate trailing sentence punctuation and unmatched closing brackets from a matched URL."""
    trailing = ''
    bracket_pairs = {')': '(', ']': '[', '}': '{'}

    while url:
        last = url[-1]
        if last in _TRAILING_PUNCT:
            trailing = last + trailing
            url = url[:-1]
            continue
        if last in bracket_pairs:
            opener = bracket_pairs[last]
            if url.count(last) > url.count(opener):
                trailing = last + trailing
                url = url[:-1]
                continue
        break

    return url, trailing


def _escape_with_breaks(text):
    escaped = escape(text)
    return escaped.replace('\r\n', '<br>').replace('\r', '<br>').replace('\n', '<br>')


@register.filter(name='linkify_memo')
def linkify_memo(value):
    """Escape memo text safely while turning http(s):// and www. URLs into new-tab links."""
    if not value:
        return ''

    text = str(value)
    parts = []
    last_end = 0

    for match in _URL_PATTERN.finditer(text):
        start, end = match.span()
        if start > last_end:
            parts.append(_escape_with_breaks(text[last_end:start]))

        raw_url = match.group(0)
        clean_url, trailing = _split_trailing_punct(raw_url)
        if clean_url:
            href = clean_url if clean_url.lower().startswith(('http://', 'https://')) else f'https://{clean_url}'
            safe_href = escape(href)
            safe_label = escape(clean_url)
            parts.append(
                f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer" class="memo-link">{safe_label}</a>'
            )
        if trailing:
            parts.append(_escape_with_breaks(trailing))

        last_end = end

    if last_end < len(text):
        parts.append(_escape_with_breaks(text[last_end:]))

    return mark_safe(''.join(parts))
