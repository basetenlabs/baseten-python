from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import pytest_timeout

# How long the cleanups registered with cleanup_on_timeout may take in all
# before a timed out test's process exits anyway.
_TIMEOUT_CLEANUP_BUDGET = 120.0

# Cleanups to run if a test times out, by registration. A timeout exits the
# process at once, skipping fixture teardown and finally blocks.
_timeout_cleanups: dict[object, Callable[[], object]] = {}
_timeout_cleanups_lock = threading.Lock()

_timeout_timer_key = pytest.StashKey[threading.Timer]()


@contextlib.contextmanager
def cleanup_on_timeout(cleanup: Callable[[], object]) -> Iterator[None]:
    """Runs cleanup if a test times out while inside the block."""
    key = object()
    with _timeout_cleanups_lock:
        _timeout_cleanups[key] = cleanup
    try:
        yield
    finally:
        with _timeout_cleanups_lock:
            del _timeout_cleanups[key]


# Replaces pytest-timeout's timer, which on timeout dumps every thread's stack
# and exits the process, with one that first runs the cleanups registered with
# cleanup_on_timeout, most recent first. It works the same on every platform,
# unlike pytest-timeout's signal method, which needs SIGALRM.
def pytest_timeout_set_timer(
    item: pytest.Item, settings: pytest_timeout.Settings
) -> bool:
    def timed_out() -> None:
        # pytest-timeout leaves a test under a debugger running, so its
        # resources are left too.
        if settings.disable_debugger_detection or not pytest_timeout.is_debugging():
            with _timeout_cleanups_lock:
                cleanups = list(reversed(_timeout_cleanups.values()))

            def run(cleanup: Callable[[], object]) -> None:
                # Any failure, of any kind, is printed rather than raised.
                try:
                    cleanup()
                except Exception as err:  # noqa: BLE001
                    print(f"cleanup after timeout failed: {err!r}")

            # A cleanup can hang like the test did, so each runs on a thread
            # that is abandoned once its share of the budget is spent. Each gets
            # an even share of what is left, so one that stalls cannot take the
            # others' time, and what one leaves unused goes to the rest.
            deadline = time.monotonic() + _TIMEOUT_CLEANUP_BUDGET
            for i, cleanup in enumerate(cleanups):
                runner = threading.Thread(
                    target=run, args=(cleanup,), name="timeout cleanup", daemon=True
                )
                runner.start()
                runner.join((deadline - time.monotonic()) / (len(cleanups) - i))
        pytest_timeout.timeout_timer(item, settings)

    timer = threading.Timer(settings.timeout, timed_out)
    timer.name = f"timeout {item.nodeid}"
    item.stash[_timeout_timer_key] = timer
    timer.start()
    return True


def pytest_timeout_cancel_timer(item: pytest.Item) -> bool:
    # Called with no timer set when a test is skipped during setup.
    timer = item.stash.get(_timeout_timer_key, None)
    if timer is not None:
        timer.cancel()
        # Waits out a timeout already firing, which ends the process.
        timer.join()
    return True


@dataclass
class CapturedRequest:
    method: str = ""
    path: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""
    body_bytes: bytes = b""


class FakeTransport:
    """Mock HTTP transport that captures requests and returns fixed responses.

    Set *response* for a JSON body, or *raw_content* (with *content_type*)
    for a non-JSON body.
    """

    def __init__(
        self,
        status_code: int = 200,
        response: Any = None,
        raw_content: bytes | None = None,
        content_type: str = "",
    ) -> None:
        self.status_code = status_code
        self.response = response
        self.raw_content = raw_content
        self.content_type = content_type
        self.capture = CapturedRequest()

    def _build_response(self, request: httpx.Request) -> httpx.Response:
        self.capture = CapturedRequest(
            method=request.method,
            path=str(request.url.raw_path, "ascii"),
            headers={k: v for k, v in request.headers.items()},
            body=request.content.decode(errors="replace") if request.content else "",
            body_bytes=request.content,
        )
        body = b""
        headers: dict[str, str] = {}
        if self.raw_content is not None:
            body = self.raw_content
            if self.content_type:
                headers["content-type"] = self.content_type
        elif self.response is not None:
            body = json.dumps(self.response).encode()
            headers["content-type"] = "application/json"
        return httpx.Response(
            status_code=self.status_code,
            content=body,
            headers=headers,
        )

    @property
    def sync_transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._build_response)

    @property
    def async_transport(self) -> httpx.MockTransport:
        async def handler(request: httpx.Request) -> httpx.Response:
            return self._build_response(request)

        return httpx.MockTransport(handler)
