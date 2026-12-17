"""URL routing for the admin dashboard."""

from __future__ import annotations

from django.urls import path

from dashboard.views import (
    auth,
    catalog,
    cms,
    customers,
    home,
    homepage_builder,
    marketing,
    misc,
    orders,
    marketplace,
    reports,
)

app_name = "dashboard"


def _crud(basename, list_v, create_v, update_v, delete_v):
    """Return the four standard CRUD url patterns for an entity."""
    return [
        path(f"{basename}/", list_v.as_view(), name=f"{basename}-list"),
        path(f"{basename}/create/", create_v.as_view(), name=f"{basename}-create"),
        path(f"{basename}/<int:pk>/edit/", update_v.as_view(), name=f"{basename}-update"),
        path(f"{basename}/<int:pk>/delete/", delete_v.as_view(), name=f"{basename}-delete"),
    ]


urlpatterns = [
    path("login/", auth.login_view, name="login"),
    path("logout/", auth.logout_view, name="logout"),
    path("", home.home_view, name="home"),
    path("orders/", orders.order_list, name="order-list"),
    path("orders/<int:pk>/", orders.order_detail, name="order-detail"),
    path("orders/<int:pk>/invoice/", orders.order_invoice_detail, name="order-invoice"),
    path("orders/bulk-invoice/", orders.order_bulk_invoice_detail, name="order-bulk-invoice"),
    path("orders/<int:pk>/transition/", orders.order_transition, name="order-transition"),
    path("orders/<int:pk>/collect-cod/", orders.order_collect_cod, name="order-collect-cod"),
    path("orders/<int:pk>/refunds/<int:refund_pk>/retry/", orders.order_refund_retry, name="order-refund-retry"),
    path("vendor-orders/<int:pk>/transition/", orders.vendor_order_transition, name="vendor-order-transition"),
    path("orders/<int:pk>/address/", orders.order_address_update, name="order-address-update"),
    path("reports/", reports.reports_view, name="reports"),
    path("reports/export/", reports.reports_export_csv, name="reports-export"),
    path("reports/recompute/", reports.reports_recompute, name="reports-recompute"),
    path("product/", catalog.ProductListView.as_view(), name="product-list"),
    path("product/create/", catalog.product_create, name="product-create"),
    path("product/create/advanced/", catalog.product_create_advanced, name="product-create-advanced"),
    path("product/<int:pk>/edit/", catalog.product_update, name="product-update"),
    path("product/<int:pk>/edit/advanced/", catalog.product_update_advanced, name="product-update-advanced"),
    path("product/<int:pk>/home-toggle/", catalog.product_home_toggle, name="product-home-toggle"),
    path("product/<int:pk>/delete/", catalog.ProductDeleteView.as_view(), name="product-delete"),
    path("review/", catalog.ReviewListView.as_view(), name="review-list"),
    path("review/<int:pk>/edit/", catalog.ReviewUpdateView.as_view(), name="review-update"),
    path("review/<int:pk>/delete/", catalog.ReviewDeleteView.as_view(), name="review-delete"),
    path("customer/", customers.CustomerListView.as_view(), name="customer-list"),
    path("customer/create/", customers.customer_create, name="customer-create"),
    path("customer/<int:pk>/", customers.customer_detail, name="customer-detail"),
    path("customer/<int:pk>/edit/", customers.CustomerUpdateView.as_view(), name="customer-update"),

    path("inquiry/", customers.ContactInquiryListView.as_view(), name="inquiry-list"),
    path("inquiry/<int:pk>/", customers.inquiry_detail, name="inquiry-detail"),
    path("inquiry/<int:pk>/delete/", customers.ContactInquiryDeleteView.as_view(), name="inquiry-delete"),
    path("settings/", misc.settings_view, name="settings"),
    path("payment/", misc.payment_list, name="payment-list"),
]

urlpatterns += [
    # vendors & storefronts
    path("vendors/", marketplace.vendor_list, name="vendor-list"),
    path("vendors/new/", marketplace.vendor_create, name="vendor-create"),
    path("vendors/<int:pk>/", marketplace.vendor_detail, name="vendor-detail"),
    path("vendors/<int:pk>/edit/", marketplace.vendor_update, name="vendor-update"),
    path("vendors/<int:pk>/action/", marketplace.vendor_action, name="vendor-action"),
    # product approvals
    path("product-approvals/", marketplace.pending_product_list, name="pending-product-list"),
    path("product-approvals/<int:pk>/decision/", marketplace.pending_product_decision, name="pending-product-decision"),
    # commission
    path("commission/", marketplace.commission_list, name="commission-list"),
    # finance
    path("finance/", marketplace.finance_list, name="finance-list"),
    path("finance/<int:pk>/", marketplace.finance_vendor, name="finance-vendor"),
    path("settlements/", marketplace.settlement_list, name="settlement-list"),
    # staff & audit
    path("staff/", marketplace.staff_list, name="staff-list"),
    path("staff/new/", marketplace.staff_edit, name="staff-create"),
    path("staff/<int:pk>/edit/", marketplace.staff_edit, name="staff-update"),
    path("staff/<int:pk>/deactivate/", marketplace.staff_deactivate, name="staff-deactivate"),
    path("audit-log/", marketplace.audit_list, name="audit-list"),
]

urlpatterns += _crud(
    "category",
    catalog.CategoryListView,
    catalog.CategoryCreateView,
    catalog.CategoryUpdateView,
    catalog.CategoryDeleteView,
)

urlpatterns += _crud(
    "brand",
    catalog.BrandListView,
    catalog.BrandCreateView,
    catalog.BrandUpdateView,
    catalog.BrandDeleteView,
)

urlpatterns += _crud(
    "sizechart",
    catalog.SizeChartListView,
    catalog.SizeChartCreateView,
    catalog.SizeChartUpdateView,
    catalog.SizeChartDeleteView,
)


urlpatterns += _crud(
    "newsletter",
    marketing.NewsletterListView,
    marketing.NewsletterCreateView,
    marketing.NewsletterUpdateView,
    marketing.NewsletterDeleteView,
)
urlpatterns += [
    # homepage builder (url names keep the `homepagesection` prefix: it maps to the manage_content permission)
    path("homepagesection/", homepage_builder.builder, name="homepagesection-list"),
    path("homepagesection/create/", homepage_builder.section_form, name="homepagesection-create"),
    path("homepagesection/product-search/", homepage_builder.product_search, name="homepagesection-product-search"),
    path("homepagesection/<int:pk>/edit/", homepage_builder.section_form, name="homepagesection-update"),
    path("homepagesection/<int:pk>/toggle/", homepage_builder.section_toggle, name="homepagesection-toggle"),
    path("homepagesection/<int:pk>/move/", homepage_builder.section_move, name="homepagesection-move"),
    path("homepagesection/<int:pk>/delete/", homepage_builder.section_delete, name="homepagesection-delete"),
]
urlpatterns += _crud(
    "heroslide",
    cms.HeroSlideListView,
    cms.HeroSlideCreateView,
    cms.HeroSlideUpdateView,
    cms.HeroSlideDeleteView,
)
urlpatterns += _crud(
    "blogpost",
    cms.BlogPostListView,
    cms.BlogPostCreateView,
    cms.BlogPostUpdateView,
    cms.BlogPostDeleteView,
)
urlpatterns += _crud(
    "page",
    cms.PageListView,
    cms.PageCreateView,
    cms.PageUpdateView,
    cms.PageDeleteView,
)
urlpatterns += _crud(
    "faq",
    cms.FAQItemListView,
    cms.FAQItemCreateView,
    cms.FAQItemUpdateView,
    cms.FAQItemDeleteView,
)
urlpatterns += _crud(
    "coupon",
    cms.CouponListView,
    cms.CouponCreateView,
    cms.CouponUpdateView,
    cms.CouponDeleteView,
)
urlpatterns += _crud(
    "policy",
    cms.PolicyDocumentListView,
    cms.PolicyDocumentCreateView,
    cms.PolicyDocumentUpdateView,
    cms.PolicyDocumentDeleteView,
)


