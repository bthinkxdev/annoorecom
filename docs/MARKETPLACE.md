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
| Commission is **per vendor**: percent or fixed-per-unit, set by the Super Admin when creating or approving the vendor (an approved vendor always has one; the DB enforces it). No category or global rules. Snapshotted per item so edits never touch history | `vendors.models.Vendor.commission_*`, `vendors.services.approve_vendor` / `set_commission`, `finance.services` |
| COD commission pending until the vendor order is **Delivered**, then earned; cancelled orders void it | `orders.services.transition_vendor_order`, `finance.services` |
| Cancellation allowed until Dispatched; returns the stock; no refunds/returns workflow (out of scope) | `orders.services` |
| Guest tracking by reference alone: random 10-char reference (~50 bits), masked page, rate-limited, `noindex` | `orders.views`, `orders.services.generate_public_reference` |
| Audit log for financial operations, order status changes, Super Admin configuration | `core.audit`, `core.models.AuditLog` |

## 3. Roles and permissions

Roles are Django groups bundling marketplace permissions (`core.PlatformPermission`); the Super Admin can add or remove individual permissions per account at **Dashboard → Staff & permissions**. Settings, staff management, the audit log and setting a vendor's commission are Super Admin only. Finance, commission and settlement views need their own permission, so no staff member sees money implicitly.

| Role | Permissions |
| --- | --- |
| Operations Manager | vendors, customers, orders, inventory, reports |
| Vendor Onboarding Staff | vendors |
| Product Management Staff | products, categories, inventory |
| Customer Support Staff | customers, orders |
| Finance Staff | commission, settlements, reports |
| Super Admin | everything |

## 4. Configuration (Super Admin dashboard, no code or DB access needed)

* **Settings** — VAT rate and TRN, reservation minutes, COD on/off, Card payments on/off, vendor registration open/closed, contact details, currency.
* **Vendor commission** — percent of net sales or fixed AED per unit, entered with the vendor (Add vendor, or the Approve step) and changeable on the vendor page (Commission card). Changes apply to new orders only and are audit-logged. Vendors always need approval: there is no auto-approve switch, because approval is where the commission is agreed.
* **Vendors** — approval mode, storefront visibility, status.

Vendors control their own delivery charge, VAT registration and whether their prices include VAT (**Vendor portal → Store settings**).

## 5. Payments

`payments.registry.PAYMENT_GATEWAYS` maps a key to an adapter. Two are registered: `cod` and `stripe`. A gateway is offered at checkout only when its switch in Settings is on **and** its keys are in the environment.

### Card payments (Stripe Checkout)

The customer pays on Stripe's hosted page; card data never reaches this server.

1. `place_order` creates the order as `awaiting_payment`: stock is held, not deducted; the cart is kept; vendors and the customer see nothing (`Order.objects.placed()` / `VendorOrder.objects.placed()` exclude it, **use them in any new list or count of orders**).
2. The webhook and the customer's return page both call `payments.stripe_services.confirm_session`, which re-reads the session from Stripe, checks amount, currency and order, and places the order exactly once.
3. A cancelled or expired payment page leaves the order `payment_failed` and gives back the stock hold and the coupon use. A payment that arrives when the order can no longer be honoured is refunded in full.
4. Cancelling a vendor order of a paid order refunds that vendor order's share. A refund that could not be sent has a **Retry** button on the dashboard order page. Chargebacks are flagged there and emailed to staff.

Vendor earnings and commission are the same as for COD. Stripe's fees are paid by the marketplace. Stripe Connect is not used; vendors are paid through the existing settlements.

### Setup and go-live

1. `pip install -r requirements.txt` and `python manage.py migrate`.
2. In the environment set `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET`. No publishable key is needed.
3. In Stripe, **Developers → Webhooks**, add the endpoint `https://<domain>/payments/webhooks/stripe/` with these events, and copy its signing secret (`whsec_...`) into `STRIPE_WEBHOOK_SECRET`:
   `checkout.session.completed`, `checkout.session.expired`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `refund.created`, `refund.updated`, `refund.failed`, `charge.dispute.created`, `charge.dispute.updated`, `charge.dispute.closed`.
   Locally: `stripe listen --forward-to 127.0.0.1:8000/payments/webhooks/stripe/` prints the secret to use.
4. Schedule `python manage.py reconcile_payments` every 10 minutes (cron). It catches up on missed webhooks and closes abandoned payment pages.
5. Turn on **Card payments** in dashboard **Settings**. Turning it off stops new card payments; webhooks and refunds for existing orders keep working.
6. Test with card `4242 4242 4242 4242`, any future expiry and any CVC, before switching to live keys. Live mode has its own keys **and its own webhook endpoint and secret**.

Before taking real money: confirm with Stripe that the account may collect payments on behalf of other sellers without Connect, and replace the "Cash on Delivery only" wording in the Terms, Payment and Refund pages.

### Adding another gateway

Implement `payments.adapters.base.PaymentGatewayAdapter` (`is_async = True` for a redirect flow), register it, and drive `checkout.services.finalize_paid_order` / `release_unpaid_order` from its confirmation, as `payments/stripe_services.py` does.

## 6. Operations

* **Celery Beat** runs `catalog.tasks.expire_stock_reservations` every minute. Correctness does not depend on it (expired holds are ignored immediately); it only tidies status.
* **Hosting** — `deploy/` has Nginx, Gunicorn and systemd units for the web app, Celery worker and Beat. Redis is required in production (cache + broker); dev settings need neither.
* **Backups** — see `deploy/docs/BACKUP_RESTORE.md`.
* **Legal copy** — the About / Terms / Shipping / Refund pages were adapted for the UAE marketplace but must be reviewed by the client's legal adviser.

## 6a. Database design

* One fresh `0001_initial` per app (accounts, cart and catalog also have a `0002_initial` that Django generates to break circular foreign keys between apps). Baseline data (AED currency, site-settings row, staff role groups) is created idempotently after `migrate`. The only data migration is `vendors/0003`, which copied each approved vendor's previous commission (its own rule, else the global rule, else 10 %) onto the vendor before commission rules were removed.
* **Normalised to 3NF** wherever a value has one home:
  * a vendor's email lives only on its login user (`Vendor.email` is a read-only property);
  * an order item belongs to a vendor *through* its vendor order (no second vendor column);
  * commission entries hold only the snapshotted type, rate and result — quantity and net amount come from the order item;
  * delivery contact and address are real columns shared by checkout session and order (`core.DeliveryContact`), not JSON.
* **Deliberate, documented denormalisation** (historical records or hot read paths): the order keeps its own copy of the delivery address, item name / SKU / unit price / VAT and the commission rate (they must not change when the catalogue changes); order, vendor-order and item totals are stored aggregates guarded by `CHECK` constraints so they can never disagree with their parts; `Product.stock_quantity` caches the sum of variant stock.
* **Integrity in the database, not just the app:** non-negative money, positive quantities, `total = net + VAT + delivery`, commission rate within range and always set on an approved vendor, one SALE and one COMMISSION ledger entry per vendor order, unique SKU suffix and options per product, unique collection slug per vendor.
* Indexes follow the access paths (vendor + status + date, source + date, status + expiry, customer + date, visibility flags). Ledger, settlements, audit log and status history are append-only.

## 6b. Storefront theme and localisation

- **Palette** (tokens in `static/css/main.css` `:root`): Deep Navy `#17324D` (header utility bar, footer, headings), Teal `#087E83` (buttons, active nav, links; `--jm-accent-dark` `#066468` for text on ivory so it stays AA), Warm Ivory `#F7F5EF` (page background), White (cards), Soft Mist `#D9E3E8` (borders), Champagne Gold `#D6A34A` (deal badges and promo highlights only). Change a colour once in `:root`; every legacy `--annoor-*` alias follows.
- **Components** live in `static/css/annoor-theme.css` (prefix `an-`), written with logical CSS properties so they mirror under RTL. Legacy `jm-*` rules in `main.css` still style the search box, product cards, PDP, cart and checkout.
- **Homepage** (`templates/cms/homepage.html`) is a fixed marketplace layout: category icon row (mobile), hero, promo banners (first three categories), trust strip, shop by category, today's deals, featured stores, discover products (HTMX tabs via `cms:discover`), sellers promo, app promo. These CMS section types are built in and skipped when rendering: `hero_slider`, `shop_by_category`, `new_arrivals`, `featured_products`, `best_sellers`, `category_products`, `featured_brands` (see `NATIVE_SECTIONS` in `cms/views.py`). Every other enabled section (reviews, newsletter, banners) still renders below, in the admin's order. Hero slides come from the `HeroSlide` uploads; with none, a default navy/teal hero is shown. For Ramadan, Eid or National Day, upload hero slides.
- **Deals** = products whose MRP is above their price (`/shop/?deals=1`).
- **Languages**: English and Arabic (`LANGUAGES`, `LocaleMiddleware`, `/i18n/setlang/`); Arabic switches `dir="rtl"` and loads Bootstrap's RTL build, and amounts show د.إ instead of AED. Two things are translated, in different ways:
  - **Shop content** (product, variant, specification, category, brand, collection and store names and descriptions, homepage section titles, hero slides, pages, FAQs, policies, blog posts) has an optional Arabic column next to the English one (`name_ar`, `title_ar`, ...). Staff and vendors type it on the same screens (the product Quick form has it under *More options*). While browsing in Arabic the storefront shows the Arabic text when it is filled in and the English text otherwise, so nothing is ever blank. Templates use `{{ obj|loc:"name" }}`, Python uses `core.i18n.localized(obj, "name")`. Slugs and URLs stay English. Orders store the Arabic product name when placed.
  - **Fixed wording** (buttons, messages, checkout, errors) is in `locale/ar/LC_MESSAGES/django.po`. The test `core.test_i18n.ArabicStringCoverageTests` fails if any storefront string lacks an Arabic translation, and prints what to add. The admin dashboard, the vendor portal and invoices are English only. GNU gettext is not needed: add the entries to the `.po`, then compile the `.mo` with `python -c "import polib; polib.pofile('locale/ar/LC_MESSAGES/django.po').save_as_mofile('locale/ar/LC_MESSAGES/django.mo')"` (`polib` is in `requirements-dev.txt`) and commit both files.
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

## 6e. Homepage Builder

- The home page is assembled from `cms.HomepageSection` rows in the admin's order (dashboard: **Content > Homepage**). Each row is one of 30 section types (`cms/homepage_registry.py`: intro, offers, product discovery, vendors, engagement, conversion). A fresh install seeds one section of every type; 18 are on by default and the rest can be switched on.
- Per section the admin controls: enable/disable, position (up/down), heading, subtitle, desktop and mobile banners, categories, vendors, hand-picked products (which override the rule), automatic selection rule, item count, grid or carousel, "View all" link, start and end dates, and "skip products already shown above". "Preview homepage" (`/?preview=1`, Super Admin only) also shows disabled and scheduled-out sections, flagged. Every change is audit-logged.
- **Automatic rules** (`catalog/home_selectors.py`, rankings cached about 2 minutes): best sellers (units ordered in the last 90 days, falling back to the best-seller flag), new arrivals, featured, deals, biggest discounts (at least 10% off the MRP), under AED 50 / 100, top rated (at least 3 approved reviews and 4.0 average, relaxed to 1 review while the catalogue is young), customer favourites (wishlist counts), recently viewed (the visitor's own history). Store rules live in `vendors/selectors.py` (featured, top rated, newest, local = the visitor's emirate).
- **Behaviour rules:** a section with nothing to show is not rendered; the same product never appears in two sections unless de-duplication is off for one of them; only the first six sections are rendered in the first response, the rest are placeholders loaded as the visitor scrolls (`cms:homepage-section`, HTMX `revealed`), which keeps phone first-paint small.
- **Adding a section type:** an enum value in `cms/models.py`, a `SectionSpec` in `cms/homepage_registry.py`, a resolver branch in `cms/homepage_engine.py` if it needs new data, and a template in `templates/cms/sections/` (templates read the variable `block`).
- Not built yet (need new tracking or content): flash sale, trending, most viewed, recommended for you, frequently bought together, trending searches, seasonal and gift collections, clearance, official/brand stores, coupon zone, shopping guides, social showcase.

## 6f. Security

* **Client IP.** Always `core.net.client_ip(request)`; never read `X-Forwarded-For` directly (its first entry is client-controlled). `TRUSTED_PROXY_COUNT` is the number of proxies we operate in front of Django (0 in development: use `REMOTE_ADDR`; 1 for nginx alone; 2 for Cloudflare + nginx). `CLIENT_IP_HEADER` (for example `CF-Connecting-IP`) is used only when a proxy is trusted AND the origin accepts traffic only from that edge. Wrong values either let attackers spoof their IP or make every visitor share one throttle bucket.
* **Content-Security-Policy and headers.** Set in `core/security_headers.py` on every response (`object-src 'none'`, `base-uri 'self'`, `form-action 'self' https://checkout.stripe.com`, `frame-ancestors`, Permissions-Policy). Third-party scripts carry SRI hashes. nginx adds `nosniff`, `default-src 'none'`, `X-Frame-Options` and `Content-Disposition: attachment` (non-raster types) on `/media/`.
* **Throttles.** `core/throttle.py` (`throttle(...)`, `hit`, `blocked`): contact form, review submission (per user and IP), checkout stock holds (`CHECKOUT_RESERVATIONS_PER_IP`, default 6 per 15 minutes), guest coupon use (`COUPON_GUEST_ORDERS_PER_IP`, default 3 per day per coupon), coupon guessing, order tracking. A hold is capped at `RESERVATION_MAX_UNITS_PER_LINE` (10) per product and `RESERVATION_MAX_UNITS_PER_SESSION` (30); the remainder is verified when the order is placed. The cache backend must be shared (Redis) in production for throttles to span workers.
* **HTML sanitiser.** Staff-authored HTML (pages, policies, FAQ answers, blog posts, size charts) is cleaned with `nh3` through `core/sanitize.py` on save and again at render (`|clean_html`, never `|safe`). Scripts, styles, event handlers, `style`/`class`/`id` and `javascript:`/`data:` URLs are removed; links get `rel="noopener noreferrer"`.
* **CSV exports** go through `core/csv_safe.SafeWriter`, which prefixes cells beginning with `= + - @ TAB CR` with a quote. Use it for every new export.
* **Dashboard gate.** `dashboard_required` and `DashboardAccessMixin` fail closed: a request without a resolved dashboard route is Super Admin only. The HTMX shell re-render (`core/page_rerender.py`) only re-dispatches public `core`/`catalog`/`cms` pages, otherwise it asks the browser to refresh.
* **Checkout.** The placement key is generated server-side (`CheckoutSession.idempotency_key`) and a replay only finds an order of the requester's own cart. Guests never get an account created or reused from a typed email. The confirmation page shows the full address only to the browser session that placed the order or the signed-in owner; everyone else sees the masked tracking view. The reference is kept out of URLs sent to Meta.
* **Vendor self-dealing (known residual risk).** An order whose buyer account, email or phone matches the vendor's own is flagged in the dashboard and cannot be marked delivered by the vendor. Not solved: there is still no proof of delivery (OTP/signature) and no settlement hold, so a vendor colluding with a different person's identity can still self-confirm delivery. A settlement holding period and delivery OTP should be designed with finance before go-live.

## 7. Known limitations and follow-ups

* Concurrency (simultaneous checkouts, double submits) is covered by row-lock design and sequential race tests on SQLite; run a load test against PostgreSQL before go-live (`loadtests/`).
* Opening checkout reserves stock (capped and throttled per client, see Security); keep a Cloudflare rate-limit rule on `/checkout/` as a second layer.
* Partial cancellations lower the pending COD amount, but the parent order's `total_amount` keeps the originally ordered total.
* Coupons, flash sales, referrals, rentals, subscriptions, delivery zones and phone-OTP login from the previous single-vendor store were removed (not in the PRD).
* Customer registration uses the existing passwordless email-OTP login (the PRD's "password" registration was not rebuilt).
* The default `django.contrib.auth.User` is used instead of a custom User model; vendors and staff are distinguished by their `Vendor` record, groups and permissions.
* Returns, SMS, Arabic/RTL and courier APIs are out of scope (PRD §23). Card refunds happen on cancellation only; a refund after delivery is made in the Stripe Dashboard and syncs back to the order.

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
| 12 payments | COD and Stripe card payments done; ACE Bank deferred by client decision, adapter-ready |
| 13 delivery | Done — vendor delivery charge, manual tracking reference |
| 14 UAE configuration | Done — AED, +971 validation, emirates, VAT tax invoice, WhatsApp link, Asia/Dubai |
| 15 notifications | Email + in-app |
| 16–19 architecture, security, NFRs | Done in code; infrastructure on the existing server is a deployment task |
