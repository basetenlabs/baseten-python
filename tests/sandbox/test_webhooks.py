from __future__ import annotations

import json
import time
from datetime import timedelta
from typing import Any

import pytest

import baseten.client.sandboxapi
from baseten.sandbox import (
    SANDBOX_WEBHOOK_SIGNATURE_HEADER,
    SandboxWebhookError,
    sign_process_webhook_event,
    verify_process_webhook_event,
)

_SECRET = "s" * 32


def _body(**fields: Any) -> bytes:
    # Shaped and serialized as sandbox-api sends it.
    return json.dumps(
        {
            "type": "process.exited",
            "sandbox": "my-sandbox",
            "pid": "42",
            "name": "job",
            "command": "exit 3",
            "exitCode": 3,
            "status": "failed",
            "startedAt": "2026-12-14T10:00:00.123456789Z",
            "completedAt": "2026-12-14T10:00:01Z",
            "timestamp": int(time.time()),
            **fields,
        },
        separators=(",", ":"),
    ).encode()


def test_header_name_matches_sandbox() -> None:
    assert SANDBOX_WEBHOOK_SIGNATURE_HEADER == "X-BASETEN-SIGNATURE"


def test_signature_matches_sandbox_format() -> None:
    # HMAC-SHA256 of the raw body, hex, with the v1= prefix, as sandbox-api's
    # signCallback computes it. Well-known test vector.
    assert sign_process_webhook_event(
        body="The quick brown fox jumps over the lazy dog", secret="key"
    ) == ("v1=f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8")


def test_verifies_and_parses() -> None:
    body = _body(timestamp=1_800_000_000)
    event = verify_process_webhook_event(
        body=body,
        signature=sign_process_webhook_event(body=body, secret=_SECRET),
        secret=_SECRET,
        max_age=None,
    )
    assert event.root == baseten.client.sandboxapi.ProcessExitedEvent(
        type="process.exited",
        sandbox="my-sandbox",
        pid="42",
        name="job",
        command="exit 3",
        exitCode=3,
        status="failed",
        startedAt="2026-12-14T10:00:00.123456789Z",
        completedAt="2026-12-14T10:00:01Z",
        timestamp=1_800_000_000,
    )
    # The generated model serializes back to the JSON it came from.
    assert json.loads(event.model_dump_json()) == json.loads(body)


def test_accepts_str_body_and_null_completion() -> None:
    body = _body(completedAt=None).decode()
    event = verify_process_webhook_event(
        body=body,
        signature=sign_process_webhook_event(body=body, secret=_SECRET),
        secret=_SECRET,
    )
    assert isinstance(event.root, baseten.client.sandboxapi.ProcessExitedEvent)
    assert event.root.completedAt is None


def test_unknown_event_type_parses_as_dict() -> None:
    # A newer sandbox may send event types this SDK does not model yet.
    body = json.dumps(
        {"type": "process.started", "pid": "42", "timestamp": int(time.time())}
    ).encode()
    event = verify_process_webhook_event(
        body=body,
        signature=sign_process_webhook_event(body=body, secret=_SECRET),
        secret=_SECRET,
    )
    assert event.root == json.loads(body)


def test_accepts_any_matching_signature_of_several() -> None:
    body = _body()
    signature = sign_process_webhook_event(body=body, secret=_SECRET)
    event = verify_process_webhook_event(
        body=body, signature=f"v1={'0' * 64}, {signature}", secret=_SECRET
    )
    assert isinstance(event.root, baseten.client.sandboxapi.ProcessExitedEvent)
    assert event.root.pid == "42"


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(
            lambda body, sig: (body.replace(b'"exitCode":3', b'"exitCode":0'), sig),
            id="body",
        ),
        pytest.param(
            lambda body, sig: (body, sig[:-1] + ("0" if sig[-1] != "0" else "1")),
            id="signature",
        ),
        pytest.param(lambda body, sig: (body, sig.removeprefix("v1=")), id="no-scheme"),
        pytest.param(lambda body, sig: (body, None), id="missing"),
        pytest.param(lambda body, sig: (body, ""), id="empty"),
    ],
)
def test_rejects_tampered_webhook(tamper: Any) -> None:
    body = _body()
    body, signature = tamper(
        body, sign_process_webhook_event(body=body, secret=_SECRET)
    )
    with pytest.raises(SandboxWebhookError, match="signature"):
        verify_process_webhook_event(body=body, signature=signature, secret=_SECRET)


def test_rejects_wrong_secret() -> None:
    body = _body()
    with pytest.raises(SandboxWebhookError, match="signature"):
        verify_process_webhook_event(
            body=body,
            signature=sign_process_webhook_event(body=body, secret="t" * 32),
            secret=_SECRET,
        )


@pytest.mark.parametrize("offset", [-600, 600])
def test_rejects_stale_or_future_timestamp(offset: int) -> None:
    body = _body(timestamp=int(time.time()) + offset)
    signature = sign_process_webhook_event(body=body, secret=_SECRET)
    with pytest.raises(SandboxWebhookError, match="timestamp"):
        verify_process_webhook_event(body=body, signature=signature, secret=_SECRET)
    # A wider window, or none, accepts it.
    verify_process_webhook_event(
        body=body, signature=signature, secret=_SECRET, max_age=timedelta(minutes=15)
    )


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"type": "process.started"}).encode(),
        _body(timestamp="1800000000"),
        _body(timestamp=True),
    ],
)
def test_rejects_signed_body_without_timestamp(body: bytes) -> None:
    with pytest.raises(SandboxWebhookError):
        verify_process_webhook_event(
            body=body,
            signature=sign_process_webhook_event(body=body, secret=_SECRET),
            secret=_SECRET,
        )


def test_checks_age_before_parsing() -> None:
    # Too old and malformed: the age check answers first, so a replayed body
    # is never parsed.
    body = _body(timestamp=int(time.time()) - 600, exitCode="x")
    with pytest.raises(SandboxWebhookError, match="timestamp"):
        verify_process_webhook_event(
            body=body,
            signature=sign_process_webhook_event(body=body, secret=_SECRET),
            secret=_SECRET,
        )


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        _body(exitCode="x"),
        # Fractional, so not truncated to another exit code.
        _body(exitCode=3.7),
        _body(exitCode=True),
        _body(sandbox={"name": "x"}),
        _body(pid=42),
        _body(completedAt=1),
        _body(timestamp="1800000000"),
        json.dumps({"type": "process.exited"}).encode(),
        json.dumps({"timestamp": 1}).encode(),
    ],
)
def test_rejects_signed_body_that_is_not_a_valid_event(body: bytes) -> None:
    with pytest.raises(SandboxWebhookError):
        verify_process_webhook_event(
            body=body,
            signature=sign_process_webhook_event(body=body, secret=_SECRET),
            secret=_SECRET,
            max_age=None,
        )
