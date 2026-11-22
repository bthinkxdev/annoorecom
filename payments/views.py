"""HTTP views for the payments app (generic gateway webhook receiver)."""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from payments.registry import PAYMENT_GATEWAYS
from payments.services import handle_payment_webhook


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
