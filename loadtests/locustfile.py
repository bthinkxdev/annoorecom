"""
Locust load test for the Annoor marketplace.

    locust -f loadtests/locustfile.py --host=http://127.0.0.1:8000

Covers the hot read paths (home, marketplace, vendor storefront, product page) and the
guest COD checkout, which exercises the stock-reservation and order-placement locks.
Run it against PostgreSQL, not SQLite, to get meaningful concurrency numbers.
"""

from __future__ import annotations

import re
import uuid

from locust import HttpUser, between, task


class Shopper(HttpUser):
    wait_time = between(1, 3)

    @task(5)
    def browse(self) -> None:
        self.client.get("/", name="GET /")
        self.client.get("/shop/", name="GET /shop/")
        self.client.get("/stores/", name="GET /stores/")

    @task(2)
    def storefront(self) -> None:
        page = self.client.get("/stores/", name="GET /stores/")
        match = re.search(r'href="(/store/[a-z0-9-]+/)"', page.text)
        if match:
            self.client.get(match.group(1), name="GET /store/<slug>/")

    @task(1)
    def guest_checkout(self) -> None:
        page = self.client.get("/shop/", name="GET /shop/")
        match = re.search(r'data-product-id="(\d+)"', page.text)
        token = self.client.cookies.get("csrftoken", "")
        if not match:
            return
        self.client.post("/cart/add/", data={"product_id": match.group(1), "quantity": 1},
                         headers={"X-CSRFToken": token, "HX-Request": "true"}, name="POST /cart/add/")
        self.client.get("/checkout/", name="GET /checkout/ (reserves stock)")
        self.client.post("/checkout/place-order/", data={
            "guest_name": "Load Test", "guest_email": f"load-{uuid.uuid4().hex[:8]}@example.com", "guest_phone": "50 123 4567",
            "guest_address_line1": "Load Street 1", "guest_city": "Dubai", "guest_state": "Dubai",
            "gateway_key": "cod", "idempotency_key": uuid.uuid4().hex,
        }, headers={"X-CSRFToken": token, "HX-Request": "true"}, name="POST /checkout/place-order/")
