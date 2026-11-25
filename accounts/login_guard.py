"""Failed-login lockout shared by every password login (dashboard, vendor portal, Django admin).

Only FAILED attempts are counted, whether or not the submitted account exists (so the lockout itself never
reveals which accounts are real). Three buckets, because a single per-account bucket lets anyone lock a
victim out of their own account just by failing five times on purpose:

* per (account, client IP): 5 failures -> that IP is locked out of that account only;
* per client IP: 20 failures across any accounts -> that IP is locked out of the form;
* per account across ALL IPs: 60 failures -> a distributed guessing run slows to a crawl (the owner is
  affected only after a sustained attack, never by one hostile machine).

A correct password does not bypass an active lockout. A success clears the (account, IP) counter.
"""

from __future__ import annotations

import functools

from django.http import HttpRequest

from core import throttle
from core.net import client_ip

PAIR_LIMIT = 5
IP_LIMIT = 20
ACCOUNT_LIMIT = 60
WINDOW = 15 * 60


def is_locked(request: HttpRequest, scope: str, identifier: str) -> bool:
    ident = (identifier or "").strip().lower()
    if throttle.blocked(f"login:{scope}:ip", client_ip(request), limit=IP_LIMIT, window=WINDOW):
        return True
    if not ident:
        return False
    return throttle.blocked(f"login:{scope}:pair", f"{ident}|{client_ip(request)}", limit=PAIR_LIMIT, window=WINDOW) or throttle.blocked(
        f"login:{scope}:acct", ident, limit=ACCOUNT_LIMIT, window=WINDOW
    )


def record_failure(request: HttpRequest, scope: str, identifier: str) -> None:
    throttle.hit(f"login:{scope}:ip", client_ip(request), limit=IP_LIMIT, window=WINDOW)
    ident = (identifier or "").strip().lower()
    if ident:
        throttle.hit(f"login:{scope}:pair", f"{ident}|{client_ip(request)}", limit=PAIR_LIMIT, window=WINDOW)
        throttle.hit(f"login:{scope}:acct", ident, limit=ACCOUNT_LIMIT, window=WINDOW)


def record_success(request: HttpRequest, scope: str, identifier: str) -> None:
    ident = (identifier or "").strip().lower()
    if ident:
        throttle.reset(f"login:{scope}:pair", f"{ident}|{client_ip(request)}", window=WINDOW)


def guard_admin_login(login_view):
    """Wrap ``admin.site.login`` with the same lockout (the admin form posts ``username``)."""

    @functools.wraps(login_view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if request.method != "POST":
            return login_view(request, *args, **kwargs)
        identifier = request.POST.get("username", "")
        if is_locked(request, "admin", identifier):
            return throttle.too_many(request, retry_after=WINDOW)
        response = login_view(request, *args, **kwargs)
        if getattr(request.user, "is_authenticated", False):
            record_success(request, "admin", identifier)
        else:
            record_failure(request, "admin", identifier)
        return response

    return wrapper
