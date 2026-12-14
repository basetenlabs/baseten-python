from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import pydantic

from baseten.client import sandboxapi
from baseten.sandbox._common import parse_timestamp
from baseten.sandbox._errors import SandboxError, SandboxWebhookError
from baseten.sandbox._process import SandboxProcessStatus

SANDBOX_WEBHOOK_SIGNATURE_HEADER = "X-BASETEN-SIGNATURE"
"""Header holding a sandbox webhook's signature, as Baseten async inference
webhooks do."""

_SIGNATURE_SCHEME = "v1="

_DEFAULT_MAX_AGE = timedelta(minutes=5)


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
    event = _exited_event(raw)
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


def _exited_event(raw: bytes) -> SandboxProcessExitedEvent:
    """Convert a verified webhook body into its event.

    The body is validated strictly against the generated
    :class:`baseten.client.sandboxapi.ProcessExitedEvent`, so a malformed
    body raises rather than becoming a misleading event.
    """
    try:
        wire = sandboxapi.ProcessExitedEvent.model_validate_json(raw, strict=True)
    except pydantic.ValidationError as err:
        raise SandboxWebhookError(
            f"webhook is not a valid process.exited event: {err}"
        ) from err
    if wire.type != "process.exited":
        raise SandboxWebhookError("webhook is not a process.exited event")
    try:
        return SandboxProcessExitedEvent(
            type="process.exited",
            sandbox=wire.sandbox or None,
            pid=wire.pid,
            name=wire.name,
            command=wire.command,
            exit_code=wire.exitCode,
            status=wire.status,
            started_at=parse_timestamp(wire.startedAt, "webhook startedAt"),
            completed_at=parse_timestamp(wire.completedAt, "webhook completedAt")
            if wire.completedAt
            else None,
            timestamp=datetime.fromtimestamp(wire.timestamp, UTC),
        )
    except (OverflowError, OSError, ValueError, SandboxError) as err:
        raise SandboxWebhookError(
            f"webhook is not a valid process.exited event: {err}"
        ) from err
