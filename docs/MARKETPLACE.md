# Annoor Marketplace — architecture & operations

## 1. Model in one paragraph

A product is **one row** owned by one vendor, with two independent flags (`is_store_visible`, `is_marketplace_visible`) and one stock count. A checkout produces one **parent `Order`** plus one **`VendorOrder`** per vendor; each vendor fulfils and is paid for its own slice and the customer sees one order whose status is *derived* from its vendor orders. Money (orders, VAT, commission, ledger, settlements) lives centrally — a storefront never has its own financial system.

## 1a. Four separate surfaces

| Surface | Entry | Notes |
| --- | --- | --- |
| Central storefront (Annoor) | `/` | Admin-managed **categories**, all active vendors' marketplace-visible products |
| Vendor storefront | `/store/<slug>/` | Own header/footer, vendor-created **collections**, store-scoped search; no marketplace categories |
| Vendor portal | `/vendor/login/` → `/vendor/` | Standalone auth pages; strictly scoped to the signed-in vendor |
| Admin dashboard | `/dashboard/login/` → `/dashboard/` | Standalone auth page; role-based |

Category vs collection: a vendor **must pick an admin category** for every product (this powers the marketplace filters) and can optionally place it in its own **collections** (`catalog.Collection`, one vendor each). Only the Super Admin edits categories.

## 2. Business rules implemented

| Rule | Where |
| --- | --- |
| Visibility matrix (store / marketplace / both / neither) | `catalog.models.ProductQuerySet` (`marketplace()`, `for_store()`, `publicly_visible()`) |
| Vendor lifecycle: pending → active ⇄ suspended, rejected | `vendors.services` |
| Per-vendor product approval (auto / manual), switchable any time by Super Admin | `vendors.models.Vendor.approval_mode`, `vendors.services.initial_approval_status` |
| Email-only vendor verification; staff-created vendors get a signed invitation link (no password shared) | `vendors.services` |
| Stock reservation: opening checkout holds stock (default 15 min, editable), countdown on the page, auto-release, re-validated atomically on order | `catalog.services.reserve_for_checkout / consume_reservations_and_deduct_stock` |
| No overselling / double processing: row locks in a fixed order, `adjust_stock` refuses negatives, idempotent `place_order` | `catalog.services`, `checkout.services` |
| Per-vendor delivery charge (0 = free) and per-vendor VAT mode (prices include / exclude VAT, or not VAT-registered) | `checkout.pricing.build_quote` |
| Decimal money, AED 2-dp half-up rounding, `net + VAT == gross` always | `core.money` |
| Commission: percent or fixed-per-unit; global → category → vendor → vendor+category precedence; snapshot per item so edits never touch history | `finance.models.CommissionRule`, `finance.services` |
| COD commission pending until the vendor order is **Delivered**, then earned; cancelled orders void it | `orders.services.transition_vendor_order`, `finance.services` |
| Cancellation allowed until Dispatched; returns the stock; no refunds/returns workflow (out of scope) | `orders.services` |
| Guest tracking by reference alone: random 10-char reference (~50 bits), masked page, rate-limited, `noindex` | `orders.views`, `orders.services.generate_public_reference` |
| Audit log for financial operations, order status changes, Super Admin configuration | `core.audit`, `core.models.AuditLog` |

## 3. Roles and permissions

Roles are Django groups bundling marketplace permissions (`core.PlatformPermission`); the Super Admin can add or remove individual permissions per account at **Dashboard → Staff & permissions**. Settings, staff management, the audit log and commission-rule editing are Super Admin only. Finance, commission and settlement views need their own permission, so no staff member sees money implicitly.

| Role | Permissions |
| --- | --- |
| Operations Manager | vendors, customers, orders, inventory, reports |
| Vendor Onboarding Staff | vendors |
| Product Management Staff | products, categories, inventory |
| Customer Support Staff | customers, orders |
| Finance Staff | commission, settlements, reports |
| Super Admin | everything |

## 4. Configuration (Super Admin dashboard, no code or DB access needed)

* **Settings** — VAT rate and TRN, reservation minutes, COD on/off, vendor registration open/closed, "vendors need approval", contact details, currency.
* **Commission rules** — global default (seeded at 10 %), plus overrides per category, vendor or vendor+category.
* **Vendors** — approval mode, storefront visibility, status.

Vendors control their own delivery charge, VAT registration and whether their prices include VAT (**Vendor portal → Store settings**).

## 5. Payments and adding ACE Bank later

`payments.registry.PAYMENT_GATEWAYS` maps a key to an adapter (`create_payment_intent`, `verify_webhook`, `capture`, `refund`). Only `cod` is registered. To add ACE Bank: implement an adapter (use `is_async = True` for redirect + callback), register it, and add its credentials to the environment. Checkout, orders and finance need no change — `payments.services.confirm_payment_success` is the single convergence point. A generic webhook route already exists at `/payments/webhooks/<gateway_key>/`.

## 6. Operations

* **Celery Beat** runs `catalog.tasks.expire_stock_reservations` every minute. Correctness does not depend on it (expired holds are ignored immediately); it only tidies status.
* **Hosting** — `deploy/` has Nginx, Gunicorn and systemd units for the web app, Celery worker and Beat. Redis is required in production (cache + broker); dev settings need neither.
* **Backups** — see `deploy/docs/BACKUP_RESTORE.md`.
* **Legal copy** — the About / Terms / Shipping / Refund pages were adapted for the UAE marketplace but must be reviewed by the client's legal adviser.

## 6a. Database design

* One fresh `0001_initial` per app (accounts, cart and catalog also have a `0002_initial` that Django generates to break circular foreign keys between apps). Baseline data (AED currency, site-settings row, staff role groups, the default global commission rule) is created idempotently after `migrate` — there are no data migrations.
* **Normalised to 3NF** wherever a value has one home:
  * a vendor's email lives only on its login user (`Vendor.email` is a read-only property);
  * an order item belongs to a vendor *through* its vendor order (no second vendor column);
  * commission entries hold only the snapshotted rule and result — quantity and net amount come from the order item;
  * delivery contact and address are real columns shared by checkout session and order (`core.DeliveryContact`), not JSON.
* **Deliberate, documented denormalisation** (historical records or hot read paths): the order keeps its own copy of the delivery address, item name / SKU / unit price / VAT and the commission rate (they must not change when the catalogue changes); order, vendor-order and item totals are stored aggregates guarded by `CHECK` constraints so they can never disagree with their parts; `Product.stock_quantity` caches the sum of variant stock.
* **Integrity in the database, not just the app:** non-negative money, positive quantities, `total = net + VAT + delivery`, one active commission rule per target, scope/target consistency, one SALE and one COMMISSION ledger entry per vendor order, unique SKU suffix and options per product, unique collection slug per vendor.
* Indexes follow the access paths (vendor + status + date, source + date, status + expiry, customer + date, visibility flags). Ledger, settlements, audit log and status history are append-only.

## 6b. Storefront theme and localisation

- **Palette** (tokens in `static/css/main.css` `:root`): Deep Navy `#17324D` (header utility bar, footer, headings), Teal `#087E83` (buttons, active nav, links; `--jm-accent-dark` `#066468` for text on ivory so it stays AA), Warm Ivory `#F7F5EF` (page background), White (cards), Soft Mist `#D9E3E8` (borders), Champagne Gold `#D6A34A` (deal badges and promo highlights only). Change a colour once in `:root`; every legacy `--annoor-*` alias follows.
- **Components** live in `static/css/annoor-theme.css` (prefix `an-`), written with logical CSS properties so they mirror under RTL. Legacy `jm-*` rules in `main.css` still style the search box, product cards, PDP, cart and checkout.
- **Homepage** (`templates/cms/homepage.html`) is a fixed marketplace layout: category icon row (mobile), hero, promo banners (first three categories), trust strip, shop by category, today's deals, featured stores, discover products (HTMX tabs via `cms:discover`), sellers promo, app promo. These CMS section types are built in and skipped when rendering: `hero_slider`, `shop_by_category`, `new_arrivals`, `featured_products`, `best_sellers`, `category_products`, `featured_brands` (see `NATIVE_SECTIONS` in `cms/views.py`). Every other enabled section (reviews, newsletter, banners) still renders below, in the admin's order. Hero slides come from the `HeroSlide` uploads; with none, a default navy/teal hero is shown. For Ramadan, Eid or National Day, upload hero slides.
- **Deals** = products whose MRP is above their price (`/shop/?deals=1`).
- **Languages**: English and Arabic (`LANGUAGES`, `LocaleMiddleware`, `/i18n/setlang/`); Arabic switches `dir="rtl"` and loads Bootstrap's RTL build. Translations are in `locale/ar/LC_MESSAGES/django.po` and cover the storefront chrome and homepage only; untranslated strings fall back to English. After editing the `.po`, recompile the `.mo` (`python manage.py compilemessages`, needs GNU gettext, or `polib`'s `save_as_mofile`).
- **Delivery emirate**: the "Deliver to" selector stores `delivery_emirate` in the session (`core:set-emirate`) and pre-selects it at checkout.

## 6c. Vendor coupons

- A vendor creates coupons in the portal (**Coupons**). A code is globally unique, belongs to one vendor and discounts only that vendor's items; delivery is never discounted. One coupon per order.
- The discount is spread over the vendor's lines and VAT is recomputed on the reduced amounts, so `line_net + vat = line_total`, the order/vendor-order totals and the commission (taken on `line_net`) are all on the discounted price. The vendor funds it: their earnings fall by the discount.
- Validation (`coupons.services.evaluate_coupon`) runs on every cart summary and again under a row lock inside `place_order`, so total and per-customer limits hold under concurrent checkouts. A coupon that stops being valid after the customer saw the discounted total blocks the order with a message instead of silently charging more.
- Redemptions are kept when an order is cancelled (the usage still counts). A 100% coupon on a free-delivery order gives a zero total; vendors choose this themselves. Per-customer limits are by account (guests by the account their email maps to), so a guest can sidestep them with new emails; use the total-uses limit to cap exposure.

## 6d. Store rating

- Each vendor has an admin-set **starting rating** (`Vendor.initial_rating`, 0-5, optional) and a stored, customer-facing **rating** with its review count and update time.
- Every midnight (Dubai time) the Celery task `vendors.tasks.recalculate_vendor_ratings` blends the starting rating with the approved reviews of the vendor's products. The starting rating counts as `VENDOR_RATING_PRIOR_WEIGHT` (default 5) imaginary reviews, so it carries a new store and fades as real reviews accumulate. With no starting rating the store shows the plain review average; with neither it shows no rating.
- The Super Admin sets or clears the starting rating on the vendor page (Store rating card); the displayed rating updates immediately and the change is audit-logged. "Recalculate now" runs the same calculation for one vendor. Other staff cannot change it.
- The rating shows on store cards, the homepage's featured stores, the product page's seller card, the cart and the storefront header. Beat must be running (`celery -A annoor beat`) for the nightly refresh.

## 7. Known limitations and follow-ups

* Concurrency (simultaneous checkouts, double submits) is covered by row-lock design and sequential race tests on SQLite; run a load test against PostgreSQL before go-live (`loadtests/`).
* Opening checkout reserves stock, so a bot could hold stock for the reservation window; add a Cloudflare rate-limit rule on `/checkout/`.
* Partial cancellations lower the pending COD amount, but the parent order's `total_amount` keeps the originally ordered total.
* Coupons, flash sales, referrals, rentals, subscriptions, delivery zones and phone-OTP login from the previous single-vendor store were removed (not in the PRD).
* Customer registration uses the existing passwordless email-OTP login (the PRD's "password" registration was not rebuilt).
* The default `django.contrib.auth.User` is used instead of a custom User model; vendors and staff are distinguished by their `Vendor` record, groups and permissions.
* Online refunds, returns, SMS, Arabic/RTL and courier APIs are out of scope (PRD §23).

## 8. PRD traceability

| PRD § | Status |
| --- | --- |
| 1–3 marketplace + storefronts + switching | Done — `/`, `/stores/`, `/store/<slug>/`, "Back to Marketplace" bar, shared session cart |
| 4 customer site, guest checkout, PWA | Done (registration = existing email-OTP) |
| 5 vendor onboarding (self + staff), login | Done — 3-step stepper, email verification, invitations, email/mobile login, remember me, password reset |
| 6 storefront management | Done — vendor portal → Store settings; URL shown and copyable |
| 7 products, staff upload, publishing destinations, stock | Done — shared product form (mobile camera upload via file input), approval queue |
| 8 staff management, roles, activity tracking | Done — roles, per-user permissions, audit log, created/updated-by on products |
| 9 multi-vendor orders | Done |
| 10–11 commission, earnings, manual settlements | Done |
| 12 payments | COD done; ACE Bank deferred by client decision, adapter-ready |
| 13 delivery | Done — vendor delivery charge, manual tracking reference |
| 14 UAE configuration | Done — AED, +971 validation, emirates, VAT tax invoice, WhatsApp link, Asia/Dubai |
| 15 notifications | Email + in-app |
| 16–19 architecture, security, NFRs | Done in code; infrastructure on the existing server is a deployment task |
