"""CMS management: hero slides, blog, pages, FAQs, policies (the homepage builder is in homepage_builder.py)."""

from __future__ import annotations

from cms.models import BlogPost, FAQItem, HeroSlide, Page, PolicyDocument
from coupons.forms import CouponForm
from coupons.models import Coupon
from dashboard import forms
from dashboard.views.base import (
    DashboardCreateView,
    DashboardDeleteView,
    DashboardListView,
    DashboardUpdateView,
)


class HeroSlideListView(DashboardListView):
    model = HeroSlide
    nav_section = "heroslides"
    url_basename = "heroslide"
    singular_name = "Hero Slide"
    plural_name = "Hero Slides"
    columns = [
        {"label": "Image", "name": "image", "type": "image"},
        {"label": "Title", "name": "title"},
        {"label": "Order", "name": "display_order"},
        {"label": "Active", "name": "is_active", "type": "bool"},
    ]


class HeroSlideCreateView(DashboardCreateView):
    model = HeroSlide
    form_class = forms.HeroSlideForm
    nav_section = "heroslides"
    url_basename = "heroslide"
    singular_name = "Hero Slide"


class HeroSlideUpdateView(DashboardUpdateView):
    model = HeroSlide
    form_class = forms.HeroSlideForm
    nav_section = "heroslides"
    url_basename = "heroslide"
    singular_name = "Hero Slide"


class HeroSlideDeleteView(DashboardDeleteView):
    model = HeroSlide
    nav_section = "heroslides"
    url_basename = "heroslide"
    singular_name = "Hero Slide"


class BlogPostListView(DashboardListView):
    model = BlogPost
    nav_section = "blog"
    url_basename = "blogpost"
    singular_name = "Blog Post"
    plural_name = "Blog Posts"
    search_fields = ["title", "slug"]
    columns = [
        {"label": "Title", "name": "title"},
        {"label": "Slug", "name": "slug"},
        {"label": "Published", "name": "is_published", "type": "bool"},
        {"label": "Publish at", "name": "publish_at", "type": "datetime"},
    ]


class BlogPostCreateView(DashboardCreateView):
    model = BlogPost
    form_class = forms.BlogPostForm
    nav_section = "blog"
    url_basename = "blogpost"
    singular_name = "Blog Post"


class BlogPostUpdateView(DashboardUpdateView):
    model = BlogPost
    form_class = forms.BlogPostForm
    nav_section = "blog"
    url_basename = "blogpost"
    singular_name = "Blog Post"


class BlogPostDeleteView(DashboardDeleteView):
    model = BlogPost
    nav_section = "blog"
    url_basename = "blogpost"
    singular_name = "Blog Post"


class PageListView(DashboardListView):
    model = Page
    nav_section = "pages"
    url_basename = "page"
    singular_name = "Page"
    plural_name = "Pages"
    search_fields = ["title", "slug"]
    columns = [
        {"label": "Title", "name": "title"},
        {"label": "Slug", "name": "slug"},
        {"label": "Published", "name": "is_published", "type": "bool"},
    ]


class PageCreateView(DashboardCreateView):
    model = Page
    form_class = forms.PageForm
    nav_section = "pages"
    url_basename = "page"
    singular_name = "Page"


class PageUpdateView(DashboardUpdateView):
    model = Page
    form_class = forms.PageForm
    nav_section = "pages"
    url_basename = "page"
    singular_name = "Page"


class PageDeleteView(DashboardDeleteView):
    model = Page
    nav_section = "pages"
    url_basename = "page"
    singular_name = "Page"


class FAQItemListView(DashboardListView):
    model = FAQItem
    nav_section = "faqs"
    url_basename = "faq"
    singular_name = "FAQ"
    plural_name = "FAQs"
    search_fields = ["question"]
    columns = [
        {"label": "Question", "name": "question"},
        {"label": "Order", "name": "display_order"},
        {"label": "Published", "name": "is_published", "type": "bool"},
    ]


class FAQItemCreateView(DashboardCreateView):
    model = FAQItem
    form_class = forms.FAQItemForm
    nav_section = "faqs"
    url_basename = "faq"
    singular_name = "FAQ"


class FAQItemUpdateView(DashboardUpdateView):
    model = FAQItem
    form_class = forms.FAQItemForm
    nav_section = "faqs"
    url_basename = "faq"
    singular_name = "FAQ"


class FAQItemDeleteView(DashboardDeleteView):
    model = FAQItem
    nav_section = "faqs"
    url_basename = "faq"
    singular_name = "FAQ"


class PolicyDocumentListView(DashboardListView):
    model = PolicyDocument
    nav_section = "pages"
    url_basename = "policy"
    singular_name = "Policy"
    plural_name = "Policy Documents"
    search_fields = ["title", "slug"]
    columns = [
        {"label": "Title", "name": "title"},
        {"label": "Type", "name": "policy_type"},
        {"label": "Version", "name": "version"},
        {"label": "Published", "name": "is_published", "type": "bool"},
    ]


class PolicyDocumentCreateView(DashboardCreateView):
    model = PolicyDocument
    form_class = forms.PolicyDocumentForm
    template_name = "dashboard/crud/policy_form.html"
    nav_section = "pages"
    url_basename = "policy"
    singular_name = "Policy"


class PolicyDocumentUpdateView(DashboardUpdateView):
    model = PolicyDocument
    form_class = forms.PolicyDocumentForm
    template_name = "dashboard/crud/policy_form.html"
    nav_section = "pages"
    url_basename = "policy"
    singular_name = "Policy"


class PolicyDocumentDeleteView(DashboardDeleteView):
    model = PolicyDocument
    nav_section = "pages"
    url_basename = "policy"
    singular_name = "Policy"


class _MarketplaceCouponMixin:
    model = Coupon
    nav_section = "coupons"
    url_basename = "coupon"
    singular_name = "Coupon"

    def get_queryset(self):
        return Coupon.objects.filter(vendor__isnull=True)


class CouponListView(_MarketplaceCouponMixin, DashboardListView):
    plural_name = "Coupons"
    search_fields = ["code"]
    columns = [
        {"label": "Code", "name": "code"},
        {"label": "Type", "name": "get_discount_type_display"},
        {"label": "Value", "name": "value"},
        {"label": "Min order", "name": "min_order_amount"},
        {"label": "Used", "name": "times_used"},
        {"label": "Active", "name": "is_active", "type": "bool"},
    ]


class CouponCreateView(_MarketplaceCouponMixin, DashboardCreateView):
    form_class = CouponForm


class CouponUpdateView(_MarketplaceCouponMixin, DashboardUpdateView):
    form_class = CouponForm


class CouponDeleteView(_MarketplaceCouponMixin, DashboardDeleteView):
    pass
