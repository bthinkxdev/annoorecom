"""HTTP views for the core app; thin request parsing delegating to selectors/services."""

from __future__ import annotations

import json

from urllib.parse import urlencode
import threading
from django.core.mail import EmailMessage
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import translation
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django.contrib import messages
from django.shortcuts import get_object_or_404

from core import meta_pixel
from core.i18n import localized
from core.net import client_ip, safe_back
from core.throttle import throttle
from core.forms import ContactInquiryForm
from core.page_rerender import is_htmx_request, rerender_app_shell
from catalog.models import Product
from cms.selectors import get_published_policies
from core.seo import seo_context
from core.services import get_site_settings
from core.validators import EMIRATES


def health_view(request: HttpRequest) -> HttpResponse:
    """Return a simple 200 OK for load-balancer health probes."""
    return HttpResponse("ok", content_type="text/plain")


@require_GET
def about_us_view(request: HttpRequest) -> HttpResponse:
    """Render About Us with live marketplace stats (a stat that is zero is not shown)."""
    from vendors.models import Vendor, VendorStatus

    context = seo_context(
        request=request,
        title=_("About Us | Annoor"),
        description=_("AnNoor is a multi-vendor marketplace in the United Arab Emirates. Learn who we are and what we stand for."),
    )
    context["stats"] = [
        {"value": value, "label": label}
        for value, label in (
            (
                Vendor.objects.filter(status=VendorStatus.ACTIVE, store_visible=True).count(),
                _("Verified stores"),
            ),
            (Product.objects.marketplace().count(), _("Products live")),
            (len(EMIRATES), _("Emirates covered by delivery")),
        )
        if value
    ]
    return render(request, "core/about_us.html", context)


@require_GET
def help_view(request: HttpRequest) -> HttpResponse:
    """Help & Support hub: shortcuts to FAQ, contact, order tracking and the key policies."""
    context = seo_context(
        request=request,
        title=_("Help & Support | Annoor"),
        description=_("Find answers, track an order, read our delivery and payment policies, or contact AnNoor support."),
    )
    return render(request, "core/help.html", context)


@require_GET
def policy_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Render one published policy document, with the full policy list for the sidebar."""
    policies = get_published_policies()
    policy = next((p for p in policies if p.slug == slug), None)
    if policy is None:
        raise Http404("Policy not found")
    context = seo_context(
        request=request,
        title=f"{localized(policy, 'title')} | Annoor",
        description=policy.meta_description or localized(policy, "title"),
        obj=policy,
    )
    context["policy"] = policy
    context["policies"] = policies
    return render(request, "core/policy.html", context)


@require_GET
def contact_us_view(request: HttpRequest) -> HttpResponse:
    """Render the static Contact Us page with a contact form."""
    import time

    form = ContactInquiryForm()
    if request.user.is_authenticated:
        form.initial["name"] = request.user.get_full_name() or request.user.email
        form.initial["email"] = request.user.email

    context = seo_context(
        request=request,
        title=_("Contact Us | Annoor"),
        description=_("Get in touch with Annoor customer support."),
    )
    context["form"] = form
    context["captcha_bust"] = int(time.time() * 1000)
    return render(request, "core/contact_us.html", context)


@require_POST
@throttle("contact-inquiry", limit=5, window=600)
def submit_inquiry_view(request: HttpRequest) -> HttpResponse:
    """Handle contact form submissions."""
    from django.core.exceptions import ValidationError

    from core import image_captcha

    form = ContactInquiryForm(request.POST)
    if form.is_valid():
        try:
            image_captcha.verify_answer(
                request,
                image_captcha.extract_image_captcha_value(request),
                scope="contact",
                ip_address=client_ip(request),
            )
        except ValidationError as exc:
            msg = exc.messages[0] if getattr(exc, "messages", None) else str(exc)
            messages.error(request, msg)
            import time

            context = seo_context(
                request=request,
                title=_("Contact Us | Annoor"),
                description=_("Get in touch with Annoor customer support."),
            )
            context["form"] = form
            context["captcha_bust"] = int(time.time() * 1000)

            return render(request, "core/contact_us.html", context)          

        inquiry = form.save()
        meta_pixel.queue_event(request, "Contact", {"contact_type": "inquiry"})

        site_settings = get_site_settings()
        
        #dispatch background email to vendor
        if site_settings.contact_email:
            subject = f"New Inquiry from {inquiry.name}"
            message = (
                f"Name: {inquiry.name}\n"
                f"Email: {inquiry.email}\n"
                f"Message:\n{inquiry.message}"
            )
            
            def send_bg_email():
                #display name as the user, but actual sender as SMTP mail
                from_email_str = f'"{inquiry.name}" <{settings.DEFAULT_FROM_EMAIL}>'
                
                msg = EmailMessage(
                    subject=subject,
                    body=message,
                    from_email=from_email_str,
                    to=[site_settings.contact_email],
                    reply_to=[inquiry.email]
                )
                try:
                    msg.send(fail_silently=True)
                except Exception:
                    pass
            threading.Thread(target=send_bg_email, daemon=True).start()

        messages.success(request, _("Your message has been sent successfully. We will get back to you soon."))
    else:
        messages.error(request, _("There was an error sending your message. Please check the form and try again."))
    
    return redirect(request.META.get("HTTP_REFERER", "core:contact-us"))


@require_GET
def faq_view(request: HttpRequest) -> HttpResponse:
    """Render the static FAQ page."""
    context = seo_context(
        request=request,
        title=_("FAQ | Annoor"),
        description=_("Frequently asked questions about ordering, delivery, and payments at Annoor."),
    )
    
    from cms.models import FAQItem
    context["faqs"] = FAQItem.objects.filter(is_published=True)
    
    return render(request, "core/faq.html", context)


@require_GET
def blog_view(request: HttpRequest) -> HttpResponse:
    """Render the storefront blog page."""
    context = seo_context(
        request=request,
        title=_("Blog | Annoor"),
        description=_("Read our latest news and mobile technology articles."),
    )
    from cms.models import BlogPost
    context["blogs"] = BlogPost.objects.filter(is_published=True)
    return render(request, "core/blog.html", context)


@require_GET
def blog_detail_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Render an individual blog post with its own SEO/OG context."""
    from cms.models import BlogPost
    blog = get_object_or_404(BlogPost, slug=slug, is_published=True)
    context = seo_context(
        request=request,
        obj=blog,
        title=f"{localized(blog, 'title')} | Annoor",
        description=blog.meta_description or localized(blog, "excerpt") or localized(blog, "title"),
    )
    context["page"] = blog
    return render(request, "core/page.html", context)


@require_GET
def page_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a dynamic storefront CMS page."""
    from cms.models import Page
    page = get_object_or_404(Page, slug=slug, is_published=True)
    
    context = seo_context(
        request=request,
        obj=page,
        title=f"{localized(page, 'title')} | Annoor",
        description=page.meta_description or localized(page, "title"),
    )
    context["page"] = page
    return render(request, "core/page.html", context)


@require_POST
def set_currency_view(request: HttpRequest) -> HttpResponse:
    """Persist currency code to session."""
    code = request.POST.get("currency")
    if not code:
        from core.selectors import get_default_currency
        default_curr = get_default_currency()
        code = default_curr.code if default_curr else "AED"
    request.session["storefront_currency"] = code

    if not is_htmx_request(request):
        return redirect(safe_back(request))

    return rerender_app_shell(request)


@require_POST
def set_country_view(request: HttpRequest) -> HttpResponse:
    """Persist the delivery country choice to session."""
    code = request.POST.get("country", "").strip().upper()
    request.session["storefront_country"] = code

    if not is_htmx_request(request):
        return redirect(safe_back(request))

    return rerender_app_shell(request)


@require_POST
def set_emirate_view(request: HttpRequest) -> HttpResponse:
    """Remember the emirate the shopper delivers to (pre-fills checkout)."""
    emirate = request.POST.get("emirate", "").strip()
    if emirate in EMIRATES:
        request.session["delivery_emirate"] = emirate
    elif not emirate:
        request.session.pop("delivery_emirate", None)
    target = request.POST.get("next") or request.META.get("HTTP_REFERER") or "/"
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = "/"
    return redirect(target)


from django.core.exceptions import ValidationError
from django.views import View
from django.http import HttpResponse

from core import image_captcha

class ImageCaptchaImageView(View):
    """GET /captcha/<scope>.png — issue scoped image CAPTCHA into session."""

    http_method_names = ['get']

    def get(self, request, scope: str, *args, **kwargs):
        try:
            scope = image_captcha.normalize_scope(scope)
        except ValidationError:
            return HttpResponse('Not found', status=404, content_type='text/plain')

        ip_address = client_ip(request)
        if image_captcha.is_ip_locked(ip_address, scope):
            return HttpResponse(image_captcha.MSG_IP_LOCKED, status=429, content_type='text/plain')

        code = image_captcha.issue_captcha(request, scope)
        png = image_captcha.render_png(code)
        response = HttpResponse(png, content_type='image/png')
        response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response['Pragma'] = 'no-cache'
        return response


# ------------------------------------------------------------------------- PWA


@require_GET
def manifest_view(request: HttpRequest) -> HttpResponse:
    """Web app manifest — name, icons and theme colour come from the Super Admin's site settings."""
    from django.http import JsonResponse
    from django.templatetags.static import static

    site = get_site_settings()
    data = {
        "name": site.site_name or "Annoor",
        "short_name": (site.site_name or "Annoor")[:12],
        "description": "Shop from many vendors in one place — pay on delivery.",
        "start_url": "/?source=pwa",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait-primary",
        "background_color": "#F7F5EF",
        "theme_color": site.primary_color or "#087E83",
        "lang": "en",
        "icons": [
            {"src": static("pwa/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("pwa/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("pwa/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    response = JsonResponse(data, content_type="application/manifest+json")
    response["Cache-Control"] = "public, max-age=3600"
    return response


@require_GET
def service_worker_view(request: HttpRequest) -> HttpResponse:
    """Serve the service worker from the site root so its scope covers the whole marketplace."""
    from pathlib import Path

    path = Path(settings.BASE_DIR) / "static" / "pwa" / "sw.js"
    response = HttpResponse(path.read_text(encoding="utf-8"), content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


@require_GET
def offline_view(request: HttpRequest) -> HttpResponse:
    """Shown by the service worker when there is no connection (browsing only — no offline ordering)."""
    return render(request, "core/offline.html")
