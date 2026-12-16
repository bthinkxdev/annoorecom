"""HTTP views for the payments app (gateway webhook receivers)."""

from __future__ import annotations

import logging

from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from payments.adapters.base import PaymentGatewayError
from payments.registry import PAYMENT_GATEWAYS, get_payment_adapter
from payments.services import handle_payment_webhook

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def stripe_webhook_view(request: HttpRequest) -> HttpResponse:
    """Stripe events. Unsigned or tampered requests get 400; a processing failure gets 500 so Stripe retries."""
    from payments.stripe_services import GATEWAY_KEY, handle_event

    try:
        event = get_payment_adapter(gateway_key=GATEWAY_KEY).verify_webhook(
            payload=request.body, signature=request.headers.get("Stripe-Signature", "")
        )
    except PaymentGatewayError as exc:
        logger.warning("Rejected a Stripe webhook: %s", exc)
        return JsonResponse({"status": "invalid"}, status=400)
    try:
        handle_event(event)
    except Exception:
        logger.exception("Stripe webhook %s (%s) failed; Stripe will redeliver it", event.get("id"), event.get("type"))
        return JsonResponse({"status": "error"}, status=500)
    return JsonResponse({"status": "ok"})


@csrf_exempt
@require_POST
def payment_webhook_view(request: HttpRequest, gateway_key: str) -> HttpResponse:
    """CSRF-exempt webhook receiver — signature verified per adapter."""
    if gateway_key not in PAYMENT_GATEWAYS:
        raise Http404("Unknown gateway.")
    try:
        payment_tx = handle_payment_webhook(
            gateway_key=gateway_key,
            payload=request.body,
            signature=request.headers.get("X-Payment-Signature", ""),
        )
    except NotImplementedError:
        return JsonResponse({"status": "unsupported"}, status=404)
    except Exception:
        return JsonResponse({"status": "invalid"}, status=400)
    if payment_tx is None:
        return JsonResponse({"status": "ignored"}, status=404)
    return JsonResponse({"status": payment_tx.status})
