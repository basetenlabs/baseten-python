from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeVar

from baseten.sandbox._common import parse_timestamp
from baseten.sandbox._errors import SandboxError, SandboxWebhookError
from baseten.sandbox._process import SandboxProcessStatus

SANDBOX_WEBHOOK_SIGNATURE_HEADER = "X-BASETEN-SIGNATURE"
"""Header holding a sandbox webhook's signature, as Baseten async inference
webhooks do."""

_SIGNATURE_SCHEME = "v1="

_DEFAULT_MAX_AGE = timedelta(minutes=5)

_T = TypeVar("_T")


@dataclass(kw_only=True)
class SandboxProcessExitedEvent:
    """A ``process.exited`` webhook, sent when a process started with a
    callback URL ends for good.

    Not sent when the process is restarted after a failure, only after its
    last run.
    """

    type: Literal["process.exited"]

    sandbox: str | None
    """Name of the sandbox the process ran in, when the sandbox reports it."""

    pid: str

    name: str

    command: str

    exit_code: int

    status: SandboxProcessStatus

    started_at: datetime

    completed_at: datetime | None

    timestamp: datetime
    """When the sandbox built the webhook. Retries send the same value."""


def verify_process_exited_webhook(
    *,
    body: bytes | str,
    signature: str | None,
    secret: str,
    max_age: timedelta | None = _DEFAULT_MAX_AGE,
) -> SandboxProcessExitedEvent:
    """Check a ``process.exited`` webhook's signature and parse it.

    Pass the request body exactly as received, before any JSON parsing, since
    the signature covers its bytes.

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
            webhook is too old, or the body is not a ``process.exited``
            event.
    """
    raw = body.encode() if isinstance(body, str) else body
    if not _signature_matches(raw, signature, secret):
        raise SandboxWebhookError("webhook signature does not match")
    try:
        record = json.loads(raw)
    except ValueError as err:
        raise SandboxWebhookError("webhook body is not JSON") from err
    event = _exited_event(record)
    if max_age is not None:
        age = abs(time.time() - event.timestamp.timestamp())
        if age > max_age.total_seconds():
            raise SandboxWebhookError(
                f"webhook timestamp is {age:.0f}s from now, over the "
                f"{max_age.total_seconds():.0f}s allowed"
            )
    return event


def sign_sandbox_webhook(*, body: bytes | str, secret: str) -> str:
    """Return the signature header value the sandbox sends for *body*.

    For tests of a webhook receiver.
    """
    raw = body.encode() if isinstance(body, str) else body
    return _SIGNATURE_SCHEME + _hex_hmac(raw, secret)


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


def _exited_event(record: Any) -> SandboxProcessExitedEvent:
    """Convert a verified webhook body into its event.

    Every field must have its wire type, so a malformed body raises rather
    than becoming a misleading event.
    """
    if not isinstance(record, dict) or record.get("type") != "process.exited":
        raise SandboxWebhookError("webhook is not a process.exited event")
    sandbox = _optional_field(record, "sandbox", str)
    completed_at = _optional_field(record, "completedAt", str)
    try:
        return SandboxProcessExitedEvent(
            type="process.exited",
            sandbox=sandbox or None,
            pid=_field(record, "pid", str),
            name=_field(record, "name", str),
            command=_field(record, "command", str),
            exit_code=_field(record, "exitCode", int),
            status=_field(record, "status", str),
            started_at=parse_timestamp(
                _field(record, "startedAt", str), "webhook startedAt"
            ),
            completed_at=parse_timestamp(completed_at, "webhook completedAt")
            if completed_at
            else None,
            timestamp=datetime.fromtimestamp(_field(record, "timestamp", int), UTC),
        )
    except (OverflowError, OSError, ValueError, SandboxError) as err:
        if isinstance(err, SandboxWebhookError):
            raise
        raise SandboxWebhookError(
            f"webhook is not a valid process.exited event: {err}"
        ) from err


def _field(record: dict[str, Any], key: str, kind: type[_T]) -> _T:
    """Return ``record[key]`` if it has type *kind*, else raise."""
    value = record.get(key)
    # bool is an int subclass, but never a valid int field here.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise SandboxWebhookError(
            f"webhook field {key} is not a {kind.__name__}: {value!r}"
        )
    return value


def _optional_field(record: dict[str, Any], key: str, kind: type[_T]) -> _T | None:
    """As :func:`_field`, but a missing or null field gives ``None``."""
    return None if record.get(key) is None else _field(record, key, kind)
