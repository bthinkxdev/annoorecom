"""Server-side HTML sanitiser for staff-authored rich text (pages, policies, FAQs, blog, size charts).

Staff with only a content permission must not be able to run script in a Super Admin's (or any visitor's)
browser. Everything stored as HTML is cleaned with ``nh3`` (Rust ``ammonia``) twice: on save (models) and again
at render time through the ``clean_html`` template filter, so rows written by migrations, shell or raw SQL are
covered too. Cleaning is idempotent: clean(clean(x)) == clean(x).

Allow-list: headings, paragraphs, lists, basic emphasis, blockquote, tables, links (http/https/mailto/tel,
``rel="noopener noreferrer"`` forced), images (http/https or relative ``src``, no ``data:``). No ``style``,
``class``, ``id`` or event-handler attributes; script, style, iframe, form, object and embed are dropped with
their content.
"""

from __future__ import annotations

import nh3

ALLOWED_TAGS = frozenset({
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "div", "span",
    "ul", "ol", "li", "b", "strong", "i", "em", "u", "s", "sub", "sup", "small", "code", "pre", "blockquote",
    "a", "img",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "colgroup", "col",
})
ALLOWED_ATTRIBUTES = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"colspan", "rowspan", "scope"},
    "td": {"colspan", "rowspan"},
    "col": {"span"},
    "colgroup": {"span"},
    "table": {"border"},
    "ol": {"start", "type"},
}
ALLOWED_URL_SCHEMES = frozenset({"http", "https", "mailto", "tel"})


def clean_html(value: str | None) -> str:
    """Return ``value`` with everything outside the allow-list removed."""
    if not value:
        return ""
    return nh3.clean(
        str(value),
        tags=set(ALLOWED_TAGS),
        attributes={tag: set(attrs) for tag, attrs in ALLOWED_ATTRIBUTES.items()},
        url_schemes=set(ALLOWED_URL_SCHEMES),
        link_rel="noopener noreferrer",
        strip_comments=True,
    )
