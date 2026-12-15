from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from typing import Any, get_args

import pydantic

import baseten.client.sandboxapi
from baseten.sandbox._errors import SandboxWebhookError

SANDBOX_WEBHOOK_SIGNATURE_HEADER = "X-BASETEN-SIGNATURE"
"""Header holding a sandbox webhook's signature, as Baseten async inference
webhooks do."""

_SIGNATURE_SCHEME = "v1="

_DEFAULT_MAX_AGE = timedelta(minutes=5)


def verify_process_webhook_event(
    *,
    body: bytes | str,
    signature: str | None,
    secret: str,
    max_age: timedelta | None = _DEFAULT_MAX_AGE,
) -> baseten.client.sandboxapi.ProcessWebhookEvent:
    """Check a sandbox webhook's signature and age, then parse it.

    Pass the request body exactly as received, before any JSON parsing, since
    the signature covers its bytes.

    The result's ``root`` is the typed event, such as
    :class:`baseten.client.sandboxapi.ProcessExitedEvent`, or a plain dict for
    an event type this version of the SDK does not know yet. Being the
    generated model, it serializes back to JSON with ``model_dump_json``.

    Args:
        body: Raw request body. A string is taken as UTF-8.
        signature: Value of the :data:`SANDBOX_WEBHOOK_SIGNATURE_HEADER`
            header, ``None`` when the request has none. Several comma
            separated ``v1=`` signatures are accepted if any one matches.
        secret: The *callback_secret* the process was started with.
        max_age: Reject a webhook whose timestamp is further than this from
            now, in either direction, so a captured request cannot be
            replayed later. ``None`` skips the check.

    Raises:
        SandboxWebhookError: The signature is missing or does not match, the
            webhook is too old, or the body is not a valid event.
    """
    raw = body.encode() if isinstance(body, str) else body
    if not _signature_matches(raw, signature, secret):
        raise SandboxWebhookError("webhook signature does not match")
    try:
        payload = json.loads(raw)
    except ValueError as err:
        raise SandboxWebhookError(f"webhook body is not JSON: {err}") from err
    if max_age is not None:
        _check_age(payload, max_age)
    try:
        event = baseten.client.sandboxapi.ProcessWebhookEvent.model_validate(
            payload, strict=True
        )
    except pydantic.ValidationError as err:
        raise SandboxWebhookError(f"webhook is not a valid event: {err}") from err
    # The union falls back to a dict so new event types still parse. A known
    # type landing there failed its own model, so it is malformed.
    if isinstance(event.root, dict):
        kind = event.root.get("type")
        if not isinstance(kind, str):
            raise SandboxWebhookError("webhook has no event type")
        if kind in _KNOWN_TYPES:
            raise SandboxWebhookError(f"webhook is not a valid {kind} event")
    return event


def sign_process_webhook_event(*, body: bytes | str, secret: str) -> str:
    """Return the signature header value the sandbox sends for *body*.

    For tests of a webhook receiver.
    """
    raw = body.encode() if isinstance(body, str) else body
    return _SIGNATURE_SCHEME + _hex_hmac(raw, secret)


def _check_age(payload: Any, max_age: timedelta) -> None:
    # Every event carries a signed Unix timestamp. Only that field is read
    # here, so an old or replayed webhook is rejected before it is parsed.
    timestamp = payload.get("timestamp") if isinstance(payload, dict) else None
    if not isinstance(timestamp, int) or isinstance(timestamp, bool):
        raise SandboxWebhookError("webhook has no integer timestamp")
    age = abs(time.time() - timestamp)
    if age > max_age.total_seconds():
        raise SandboxWebhookError(
            f"webhook timestamp is {age:.0f}s from now, over the "
            f"{max_age.total_seconds():.0f}s allowed"
        )


def _hex_hmac(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _signature_matches(body: bytes, signature: str | None, secret: str) -> bool:
    if not signature or not secret:
        return False
    expected = _hex_hmac(body, secret).encode()
    matched = False
    for candidate in signature.split(","):
        candidate = candidate.strip()
        if not candidate.startswith(_SIGNATURE_SCHEME):
            continue
        # Every candidate is compared, in constant time, so timing reveals
        # neither which one matched nor how much of it.
        matched |= hmac.compare_digest(
            expected, candidate[len(_SIGNATURE_SCHEME) :].encode()
        )
    return matched


def _event_types(annotation: Any) -> frozenset[str]:
    """Values of ``type`` that the generated event models accept."""
    if isinstance(annotation, type) and issubclass(annotation, pydantic.BaseModel):
        field = annotation.model_fields.get("type")
        if field is None:
            return frozenset()
        return frozenset(v for v in get_args(field.annotation) if isinstance(v, str))
    return frozenset().union(*(_event_types(arg) for arg in get_args(annotation)))


_KNOWN_TYPES = _event_types(
    baseten.client.sandboxapi.ProcessWebhookEvent.model_fields["root"].annotation
)
