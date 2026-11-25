"""Who is really calling: one trusted-proxy-aware client IP helper for the whole project.

``X-Forwarded-For`` is a list the client can prepend to, so the FIRST entry is attacker-controlled. Only
entries appended by proxies we operate can be trusted, and those are at the END of the list.

* ``TRUSTED_PROXY_COUNT = 0`` (development default): ignore the header, use ``REMOTE_ADDR``.
* ``TRUSTED_PROXY_COUNT = n``: the client is the n-th entry from the RIGHT (nginx alone = 1).
* ``CLIENT_IP_HEADER`` (for example ``CF-Connecting-IP``): a header the edge sets itself (Cloudflare).
  Used only when a proxy is trusted AND the origin accepts traffic only from that edge, otherwise a
  client could send the header directly. Leave empty unless that is true.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest
from django.utils.http import url_has_allowed_host_and_scheme


def client_ip(request: HttpRequest) -> str:
    trusted = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0))
    remote = request.META.get("REMOTE_ADDR", "") or "unknown"
    if trusted <= 0:
        return remote
    header = getattr(settings, "CLIENT_IP_HEADER", "")
    if header:
        value = request.META.get("HTTP_" + header.upper().replace("-", "_"), "").strip()
        if value:
            return value
    forwarded = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    if len(forwarded) >= trusted:
        return forwarded[-trusted]
    return remote


def safe_back(request: HttpRequest) -> str:
    """The referring page when it is on this host, else the home page (no open redirect through Referer)."""
    target = request.META.get("HTTP_REFERER", "/")
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return "/"
