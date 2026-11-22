"""Default policy documents seeded on first install (see ``cms.apps._seed_policies``).

Bodies are plain HTML. Each ``<h2>`` is one numbered section (numbering is drawn by CSS on the
storefront). The text only states the approved marketplace rules: Cash on Delivery only, no
returns/refunds process, vendor-fulfilled delivery, 15-minute stock hold, guest order tracking.
The Super Admin can edit every document from the dashboard; edits are never overwritten.
"""

from __future__ import annotations

REVIEW_NOTE = (
    "<p><em>This document is a working draft and is subject to legal review by the operator, "
    "ANNOOR E-COM CREATIONS TRADING LLC.</em></p>"
)

# (slug, title, policy_type, meta_description, body). Order here is the display order everywhere.
DEFAULT_POLICIES = (
    (
        "terms-and-conditions",
        "Terms & Conditions",
        "terms",
        "The terms that apply when you browse and order on the AnNoor marketplace.",
        """
<h2>About these terms</h2>
<p>AnNoor is an online marketplace in the United Arab Emirates operated by ANNOOR E-COM CREATIONS TRADING LLC
(&ldquo;AnNoor&rdquo;, &ldquo;we&rdquo;). By using the website or placing an order you agree to these terms.</p>

<h2>How the marketplace works</h2>
<p>Products are sold by independent vendors. When you order, you buy from the vendor whose store lists the item.
An order with items from several vendors is split into one order per vendor, and each vendor prepares and delivers
its own order.</p>

<h2>Prices and VAT</h2>
<ul>
  <li>Prices are shown in UAE Dirhams (AED).</li>
  <li>VAT is shown separately at checkout where it applies, at the rate configured on the marketplace.</li>
  <li>Each vendor sets its own prices and delivery charge. The delivery charge, if any, is shown at checkout before you confirm.</li>
</ul>

<h2>Placing an order</h2>
<ul>
  <li>The only payment method is Cash on Delivery. There is no online payment on AnNoor.</li>
  <li>When you open checkout, the stock for your items is held for 15 minutes. If checkout is not completed in that time the hold is released.</li>
  <li>An order is placed when you confirm it at checkout and you receive an order reference.</li>
  <li>Please give an accurate name, phone number and delivery address. Delivery cannot be completed without them.</li>
</ul>

<h2>Delivery</h2>
<p>Each vendor delivers its own orders. See the Shipping &amp; Delivery Policy for details.</p>

<h2>Cancellations, returns and refunds</h2>
<p>An order can be cancelled only before the vendor dispatches it, by contacting support. AnNoor does not operate a
returns or refunds process. See the Cancellation Policy.</p>

<h2>Your responsibilities</h2>
<ul>
  <li>Provide accurate information and be available to receive and pay for your order on delivery.</li>
  <li>Do not misuse the website, attempt to access systems or data you are not allowed to, or place orders you do not intend to accept.</li>
</ul>

<h2>Content and ownership</h2>
<p>The AnNoor name, logo and website design belong to the operator. Product listings and images are provided by vendors.</p>

<h2>Liability</h2>
<p>Vendors are responsible for the products they sell and for delivering them. To the extent permitted by law,
AnNoor is not liable for losses caused by events outside its reasonable control.</p>

<h2>Privacy and cookies</h2>
<p>How we handle personal data is described in the Privacy Policy and the Cookie Policy.</p>

<h2>Changes to these terms</h2>
<p>We may update these terms. The version and effective date are shown at the top of this page.</p>

<h2>Governing law</h2>
<p>These terms are governed by the laws of the United Arab Emirates.</p>
"""
        + REVIEW_NOTE,
    ),
    (
        "privacy-policy",
        "Privacy Policy",
        "privacy",
        "What personal information AnNoor collects, why, and who it is shared with.",
        """
<h2>Who we are</h2>
<p>ANNOOR E-COM CREATIONS TRADING LLC operates the AnNoor marketplace and is responsible for the personal
information described in this policy.</p>

<h2>Information we collect</h2>
<ul>
  <li>Account details: name, email address and phone number.</li>
  <li>Order details: products ordered, delivery name, phone number, emirate and address, and your order reference.</li>
  <li>Messages you send us through the contact form or to support.</li>
  <li>Technical data needed to run the site, such as your session and cart (see the Cookie Policy).</li>
</ul>
<p>We do not collect card or bank details, because payment is Cash on Delivery only.</p>

<h2>How we use it</h2>
<ul>
  <li>To process your order and pass it to the vendor who will deliver it.</li>
  <li>To contact you about your order and to answer your questions.</li>
  <li>To keep the marketplace secure and prevent misuse.</li>
  <li>To meet legal and accounting obligations.</li>
</ul>

<h2>Who we share it with</h2>
<p>The vendor fulfilling your order receives the details it needs to deliver it: your name, phone number and
delivery address, and the items ordered. We may also disclose information when required by law. We do not sell your personal information.</p>

<h2>Tracking your order as a guest</h2>
<p>You can look up an order with its reference, without an account. Keep your order reference private.</p>

<h2>How long we keep it</h2>
<p>We keep information for as long as needed to run your orders and to meet legal and record-keeping obligations.</p>

<h2>Your choices</h2>
<p>You can ask us to access, correct or delete your personal information, subject to legal requirements, by
using the Contact Us page.</p>

<h2>Security</h2>
<p>We use reasonable technical and organisational measures to protect personal information. No online service can
guarantee complete security.</p>

<h2>Changes to this policy</h2>
<p>We may update this policy. The version and effective date are shown at the top of this page.</p>
"""
        + REVIEW_NOTE,
    ),
    (
        "shipping-and-delivery-policy",
        "Shipping & Delivery Policy",
        "shipping",
        "How delivery works on AnNoor: vendor delivery, delivery charges, tracking and addresses.",
        """
<h2>Who delivers your order</h2>
<p>Every order is delivered by the vendor you bought from. If your cart has items from more than one vendor, you
receive one order, with its own delivery, from each of them.</p>

<h2>Where we deliver</h2>
<p>AnNoor serves customers in the United Arab Emirates. Choose your emirate at checkout.</p>

<h2>Delivery charges</h2>
<p>Each vendor sets its own flat delivery charge. A charge of zero is shown as free delivery. The charge for each
vendor is shown at checkout before you place the order.</p>

<h2>Delivery time</h2>
<p>Delivery times depend on the vendor and your location, so we do not promise a fixed time. Any estimate shown is
an estimate only.</p>

<h2>Paying on delivery</h2>
<p>You pay the delivery person in cash when you receive your order. Please have the amount ready.</p>

<h2>Tracking your order</h2>
<p>Use your order reference on the Track an order page, with or without an account, to see the current status of each part of your order.</p>

<h2>Address accuracy</h2>
<p>Please check your address and phone number. If the vendor cannot reach you or deliver to the address given, the delivery may be delayed or cancelled.</p>

<h2>Checking your delivery</h2>
<p>Please check your items when they arrive. If something is wrong, contact support as described in the Cancellation Policy.</p>
"""
        + REVIEW_NOTE,
    ),
    (
        "cancellation-policy",
        "Cancellation Policy",
        "cancellation",
        "When and how an AnNoor order can be cancelled. AnNoor has no returns or refunds process.",
        """
<h2>Cancelling an order</h2>
<p>You can ask to cancel an order only before the vendor dispatches it. To cancel, contact support as soon as
possible and quote your order reference.</p>

<h2>After dispatch</h2>
<p>Once the vendor has dispatched an order it can no longer be cancelled through AnNoor.</p>

<h2>No returns and no refunds</h2>
<p>AnNoor does not operate a returns or refunds process. Because payment is Cash on Delivery only, no money is
taken from you when you place an order, so there is nothing to refund for an order cancelled before dispatch.</p>

<h2>If something is wrong with your order</h2>
<p>If an item arrives damaged or is not what you ordered, contact support with your order reference. We will pass
your message to the vendor. This is not a promise of a replacement or any payment.</p>

<h2>Orders we or the vendor cannot fulfil</h2>
<p>A vendor or AnNoor may cancel an order that cannot be fulfilled, for example when an item is out of stock or the
delivery details are incomplete. We will let you know.</p>
"""
        + REVIEW_NOTE,
    ),
    (
        "payment-policy-cod",
        "Payment Policy (Cash on Delivery)",
        "payment",
        "AnNoor accepts Cash on Delivery only. How payment works.",
        """
<h2>Cash on Delivery only</h2>
<p>The only payment method on AnNoor is Cash on Delivery (COD). There is no online payment, and we never ask for
card or bank details.</p>

<h2>When you pay</h2>
<p>You pay in cash when your order is delivered. The amount due is the total shown at checkout: the items, VAT where it applies, and the vendor&rsquo;s delivery charge.</p>

<h2>Orders with several vendors</h2>
<p>An order with items from several vendors is delivered separately by each vendor, and you pay each vendor&rsquo;s
delivery for its own part of the order.</p>

<h2>Stock hold at checkout</h2>
<p>When you open checkout, the stock for your items is held for 15 minutes. After that the hold is released and
the items may be bought by others.</p>

<h2>Please be available</h2>
<p>Please be reachable on the phone number you gave and ready to pay on delivery.</p>
"""
        + REVIEW_NOTE,
    ),
    (
        "vendor-policy",
        "Vendor Policy",
        "vendor",
        "The rules for vendors selling on the AnNoor marketplace.",
        """
<h2>Who this applies to</h2>
<p>This policy applies to businesses that apply to sell on AnNoor and to approved vendors.</p>

<h2>Applying and approval</h2>
<p>Vendors apply with accurate business details and are reviewed by AnNoor before their store goes live. AnNoor may
approve, reject or suspend a vendor account.</p>

<h2>Listings</h2>
<p>Vendors are responsible for the accuracy of their product information, images, prices and stock, and for
selling only items they are allowed to sell in the United Arab Emirates.</p>

<h2>Fulfilment and delivery</h2>
<p>Each vendor delivers its own orders, sets its own flat delivery charge (zero means free delivery) and collects
the cash payment on delivery. Orders must be prepared and dispatched promptly, and their status kept up to date.</p>

<h2>Cancellations</h2>
<p>There is no returns or refunds process on AnNoor. An order can be cancelled only before the vendor dispatches it.</p>

<h2>VAT</h2>
<p>Vendors are responsible for their own VAT obligations. VAT is shown at checkout at the rate configured on the marketplace.</p>

<h2>Commission and settlements</h2>
<p>AnNoor earns a commission on an order once it has been delivered and paid for in cash. Commission and amounts
owed between a vendor and AnNoor are settled manually, and the details are agreed with each vendor.</p>

<h2>Conduct</h2>
<p>Vendors must treat customers fairly and must not misuse customer information. Customer details are to be used
only to fulfil the customer&rsquo;s order.</p>
"""
        + REVIEW_NOTE,
    ),
    (
        "cookie-policy",
        "Cookie Policy",
        "cookies",
        "The cookies AnNoor uses and what they are for.",
        """
<h2>What are cookies</h2>
<p>Cookies are small files stored in your browser. We use them to make the site work and to remember your choices.</p>

<h2>Cookies we use</h2>
<ul>
  <li><strong>Session:</strong> keeps you signed in and remembers your checkout and delivery emirate.</li>
  <li><strong>Cart:</strong> remembers the items in your cart.</li>
  <li><strong>Language:</strong> remembers whether you chose English or Arabic.</li>
  <li><strong>Security (CSRF):</strong> protects forms from being submitted by other sites.</li>
</ul>

<h2>Optional measurement</h2>
<p>If the operator has configured a Meta Pixel, the site may send events about how it is used (for example page views) to Meta. If no pixel is configured, this does not happen.</p>

<h2>Your choices</h2>
<p>You can block or delete cookies in your browser settings. The site may not work properly, for example the cart
and checkout, without the session, cart and security cookies.</p>
"""
        + REVIEW_NOTE,
    ),
)

POLICY_SLUG_ORDER = tuple(slug for slug, *_ in DEFAULT_POLICIES)
