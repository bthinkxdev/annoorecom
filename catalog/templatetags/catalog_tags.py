"""Catalog template helpers."""

from __future__ import annotations

from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def query_with(context, **kwargs) -> str:
    """Build a query string from the current request (empty params dropped), overriding named params."""
    request = context["request"]
    params = request.GET.copy()
    for key in [k for k in params if not any(params.getlist(k))]:
        del params[key]
    for key, value in kwargs.items():
        if value is None or value == "":
            params.pop(key, None)
        else:
            params[key] = str(value)
    return params.urlencode()


@register.simple_tag
def product_url(product, store=None) -> str:
    """Product page URL — inside a vendor storefront it stays within that store's navigation."""
    from django.urls import reverse

    if store and hasattr(store, "slug"):
        return reverse("vendors:store-pdp", kwargs={"slug": store.slug, "product_slug": product.slug})
    return reverse("catalog:pdp", kwargs={"slug": product.slug})


_VIDEO_FILE_SUFFIXES = (".mp4", ".webm", ".ogg", ".mov", ".m4v")


@register.filter
def video_embed(url: str) -> dict:
    """
    Classify a product video URL for the gallery: ``{"kind": "file"|"embed"|"link", "src": ...}``.

    YouTube and Vimeo links become privacy-friendly embed URLs, direct video files play in a
    <video> element, and anything else is offered as a plain link. Only http(s) URLs are used.
    """
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        return {"kind": "link", "src": ""}
    host = (parsed.hostname or "").removeprefix("www.")
    video_id = ""
    if host in ("youtube.com", "m.youtube.com"):
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif parsed.path.startswith(("/embed/", "/shorts/")):
            video_id = parsed.path.split("/")[2]
    elif host == "youtu.be":
        video_id = parsed.path.lstrip("/")
    if video_id and video_id.replace("-", "").replace("_", "").isalnum():
        return {"kind": "embed", "src": f"https://www.youtube-nocookie.com/embed/{video_id}"}
    if host in ("vimeo.com", "player.vimeo.com"):
        vimeo_id = parsed.path.rstrip("/").split("/")[-1]
        if vimeo_id.isdigit():
            return {"kind": "embed", "src": f"https://player.vimeo.com/video/{vimeo_id}"}
    if parsed.path.lower().endswith(_VIDEO_FILE_SUFFIXES):
        return {"kind": "file", "src": url}
    return {"kind": "link", "src": url}
