"""Response security headers Django does not set by itself: Content-Security-Policy and Permissions-Policy.

The policy is deliberately honest about what the templates need today: they use a number of inline
event handlers and scripts, so ``script-src`` still allows ``'unsafe-inline'``. Everything else is
locked down: no plugins, no framing by other sites, forms and ``<base>`` pinned to this origin, and
scripts/styles only from this origin and the pinned CDNs (every CDN tag also carries a Subresource
Integrity hash). Moving the inline handlers to external files and switching to nonces is the follow-up
that would let ``'unsafe-inline'`` go.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse

CDNS = ("https://cdn.jsdelivr.net", "https://unpkg.com", "https://cdnjs.cloudflare.com")
META = ("https://connect.facebook.net", "https://www.facebook.com")        # Meta Pixel, only loaded when configured
VIDEO = ("https://www.youtube.com", "https://www.youtube-nocookie.com", "https://player.vimeo.com")   # product video embeds


def build_policy(*, framing: str, upgrade_insecure: bool) -> str:
    directives = [
        "default-src 'self'",
        f"script-src 'self' 'unsafe-inline' {' '.join(CDNS + META)}",
        f"style-src 'self' 'unsafe-inline' {' '.join(CDNS)} https://fonts.googleapis.com",
        f"font-src 'self' data: {' '.join(CDNS)} https://fonts.gstatic.com",
        f"img-src 'self' data: blob: {' '.join(CDNS + META)}",
        f"connect-src 'self' {' '.join(CDNS + META)}",
        "media-src 'self' blob:",
        f"frame-src 'self' {' '.join(VIDEO)}",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self' https://checkout.stripe.com",   # the checkout form's POST ends in a redirect to Stripe
        f"frame-ancestors {framing}",
    ]
    if upgrade_insecure:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


class SecurityHeadersMiddleware:
    """Adds CSP and Permissions-Policy to every response (a view can set its own CSP to override)."""

    PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"

    def __init__(self, get_response):
        self.get_response = get_response
        framing = "'self'" if getattr(settings, "X_FRAME_OPTIONS", "DENY") == "SAMEORIGIN" else "'none'"
        self.policy = build_policy(framing=framing, upgrade_insecure=not settings.DEBUG)
        self.header = (
            "Content-Security-Policy-Report-Only" if getattr(settings, "CSP_REPORT_ONLY", False) else "Content-Security-Policy"
        )

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        if self.header not in response and "Content-Security-Policy" not in response:
            response[self.header] = self.policy
        response.setdefault("Permissions-Policy", self.PERMISSIONS_POLICY)
        return response
