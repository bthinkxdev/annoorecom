"""Audit trail: who did what, when — financial, order and configuration changes.

Usage:
    from core.audit import record
    record(category="financial", action="settlement.recorded", obj=settlement, changes={...})

The acting user and IP are taken from the current request via ``AuditContextMiddleware``
when not passed explicitly, so service-layer code does not need to thread ``request`` through.

Configuration models are audited automatically by ``register_config_audit`` (field-level
before/after diffs on every save and a record on delete).
"""

from __future__ import annotations

import threading
from decimal import Decimal
from typing import Any, Iterable, Optional

from django.db import models
from django.db.models.signals import post_delete, post_save, pre_save

_state = threading.local()


def set_context(*, user=None, ip: Optional[str] = None) -> None:
    _state.user = user
    _state.ip = ip


def clear_context() -> None:
    _state.user = None
    _state.ip = None


def current_user():
    user = getattr(_state, "user", None)
    return user if getattr(user, "is_authenticated", False) else None


def current_ip() -> Optional[str]:
    return getattr(_state, "ip", None)


class AuditContextMiddleware:
    """Stash the acting user / IP for the duration of a request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")
        set_context(user=getattr(request, "user", None), ip=ip or None)
        try:
            return self.get_response(request)
        finally:
            clear_context()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return str(value)


def record(
    *,
    category: str,
    action: str,
    obj: Any = None,
    actor=None,
    changes: Optional[dict] = None,
    note: str = "",
    object_type: str = "",
    object_id: Any = "",
    object_repr: str = "",
):
    """Write one immutable audit row. Never raises into business logic."""
    from core.models import AuditLog

    actor = actor if getattr(actor, "is_authenticated", False) else (actor or current_user())
    if actor is not None and not getattr(actor, "pk", None):
        actor = None
    if obj is not None:
        object_type = object_type or obj._meta.label
        object_id = object_id or getattr(obj, "pk", "") or ""
        object_repr = object_repr or str(obj)
    try:
        return AuditLog.objects.create(
            category=category,
            action=action,
            actor=actor,
            actor_label=(getattr(actor, "email", "") or getattr(actor, "username", "")) if actor else "system",
            object_type=object_type,
            object_id=str(object_id),
            object_repr=str(object_repr)[:255],
            changes=_jsonable(changes or {}),
            note=note,
            ip_address=current_ip(),
        )
    except Exception:  # pragma: no cover - audit must never break the operation
        import logging

        logging.getLogger(__name__).exception("Audit log write failed for %s", action)
        return None


def _diff(old: Any, new: Any, fields: Iterable[str]) -> dict:
    out = {}
    for name in fields:
        before, after = getattr(old, name, None), getattr(new, name, None)
        if before != after:
            out[name] = {"from": _jsonable(before), "to": _jsonable(after)}
    return out


def register_config_audit(
    model: type[models.Model],
    *,
    category: str = "config",
    exclude: Iterable[str] = ("updated_at", "created_at"),
    label: str = "",
) -> None:
    """Audit every create / update / delete of ``model`` with field-level diffs."""
    label = label or model._meta.model_name
    skip = set(exclude)

    def field_names(instance) -> list[str]:
        return [
            f.attname if f.is_relation else f.name
            for f in instance._meta.concrete_fields
            if f.name not in skip and f.name != "id"
        ]

    def on_pre_save(sender, instance, raw=False, **kwargs):
        if raw or not instance.pk:
            instance._audit_before = None
            return
        instance._audit_before = sender._base_manager.filter(pk=instance.pk).first()

    def on_post_save(sender, instance, created, raw=False, **kwargs):
        if raw:
            return
        names = field_names(instance)
        if created:
            record(
                category=category,
                action=f"{label}.created",
                obj=instance,
                changes={n: _jsonable(getattr(instance, n, None)) for n in names},
            )
            return
        before = getattr(instance, "_audit_before", None)
        changes = _diff(before, instance, names) if before is not None else {}
        if changes:
            record(category=category, action=f"{label}.updated", obj=instance, changes=changes)

    def on_post_delete(sender, instance, **kwargs):
        record(category=category, action=f"{label}.deleted", obj=instance)

    uid = f"audit:{model._meta.label}"
    pre_save.connect(on_pre_save, sender=model, weak=False, dispatch_uid=uid + ":pre")
    post_save.connect(on_post_save, sender=model, weak=False, dispatch_uid=uid + ":post")
    post_delete.connect(on_post_delete, sender=model, weak=False, dispatch_uid=uid + ":del")
