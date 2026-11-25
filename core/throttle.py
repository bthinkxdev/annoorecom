"""Cache-backed request throttling that actually runs, and is atomic.

Two layers, because each alone is weak: a per-IP bucket stops one machine hammering many accounts, a
per-subject bucket (account email, order reference, ...) stops many machines hammering one account.

``hit(scope, key, limit, window)`` counts one attempt and says whether the caller is now over the limit.
The counter uses ``cache.add`` + ``cache.incr`` (atomic on Redis and on the local-memory cache), never a
read-then-write, so concurrent requests cannot multiply the allowance.

``throttle(...)`` decorates a view: over the limit it answers HTTP 429 with a Retry-After header (JSON for
XHR/HTMX/JSON clients, plain text otherwise). Use ``count_only_failures=False`` (default) to count every
request; for logins prefer calling ``hit`` yourself only on FAILED attempts and ``blocked`` before checking.
"""

from __future__ import annotations

import functools
import hashlib
from typing import Callable, Optional

from django.core.cache import cache
from django.http import HttpRequest, HttpResponse, JsonResponse

from core.net import client_ip

PREFIX = "throttle"


def _key(scope: str, subject: str, window: int) -> str:
    digest = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32]      # fixed length, no raw emails in cache keys
    return f"{PREFIX}:{scope}:{window}:{digest}"


def hit(scope: str, subject: str, *, limit: int, window: int) -> bool:
    """Count one attempt for ``subject``; True when it is now OVER ``limit`` within ``window`` seconds."""
    key = _key(scope, subject, window)
    if cache.add(key, 1, timeout=window):
        return 1 > limit
    try:
        return cache.incr(key) > limit
    except ValueError:                      # expired between add and incr
        cache.set(key, 1, timeout=window)
        return 1 > limit


def blocked(scope: str, subject: str, *, limit: int, window: int) -> bool:
    """True when ``subject`` has already used up its allowance (does not count an attempt)."""
    return int(cache.get(_key(scope, subject, window), 0)) >= limit


def reset(scope: str, subject: str, *, window: int) -> None:
    cache.delete(_key(scope, subject, window))


def too_many(request: HttpRequest, *, retry_after: int) -> HttpResponse:
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", "")
    if wants_json:
        response: HttpResponse = JsonResponse({"success": False, "code": "rate_limited", "message": "Too many requests. Please try again later."}, status=429)
    else:
        response = HttpResponse("Too many requests. Please wait a few minutes and try again.", status=429, content_type="text/plain; charset=utf-8")
    response["Retry-After"] = str(retry_after)
    return response


def throttle(
    scope: str,
    *,
    limit: int,
    window: int,
    subject: Optional[Callable[[HttpRequest], str]] = None,
    methods: tuple[str, ...] = ("POST",),
):
    """
    Limit a view per client IP and, when ``subject(request)`` returns something (an email, a reference...),
    per subject too. Only ``methods`` are counted (default POST: browsing a form is free, submitting it is not).
    """

    def decorator(view: Callable) -> Callable:
        @functools.wraps(view)
        def wrapper(request: HttpRequest, *args, **kwargs):
            if request.method in methods:
                over = hit(scope + ":ip", client_ip(request), limit=limit, window=window)
                who = (subject(request) if subject else "") or ""
                if who:
                    over = hit(scope + ":subject", who.strip().lower(), limit=limit, window=window) or over
                if over:
                    return too_many(request, retry_after=window)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
