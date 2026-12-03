from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from baseten.sandbox import (
    AsyncSandbox,
    AsyncSandboxClient,
    Sandbox,
    SandboxAPIError,
    SandboxClient,
    SandboxDriveMount,
    SandboxError,
)

_SANDBOX_URL = "https://sbx.test"


class _Fake:
    """Fake sandbox answering every request with the handler, recording each."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/token":
            return httpx.Response(
                200,
                json={
                    "token": "token",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
                },
            )
        self.requests.append(request)
        return self.handler(request)

    def sandbox(self) -> Sandbox:
        def handle(request: httpx.Request) -> httpx.Response:
            request.read()
            return self._handle(request)

        client = SandboxClient(
            api_key="key",
            base_url_override="https://api.test",
            http_client_override=httpx.Client(transport=httpx.MockTransport(handle)),
        )
        return client.sandbox_from_url(url=_SANDBOX_URL)

    def async_sandbox(self) -> AsyncSandbox:
        async def handle(request: httpx.Request) -> httpx.Response:
            await request.aread()
            return self._handle(request)

        client = AsyncSandboxClient(
            api_key="key",
            base_url_override="https://api.test",
            http_client_override=httpx.AsyncClient(
                transport=httpx.MockTransport(handle)
            ),
        )
        return client.sandbox_from_url(url=_SANDBOX_URL)


def _json(body: object, status: int = 200) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: httpx.Response(status, json=body)


class TestSandboxDrives:
    def test_mounts_sending_only_set_fields(self) -> None:
        fake = _Fake(
            _json(
                {
                    "success": True,
                    "driveName": "data",
                    "drivePath": "/sub",
                    "mountPath": "/mnt/data",
                    "readOnly": True,
                }
            )
        )
        mount = fake.sandbox().drives.mount(
            name="data", mount_path="/mnt/data", drive_path="/sub", read_only=True
        )
        request = fake.requests[0]
        assert request.method == "POST"
        assert request.url.path == "/drives/mount"
        assert json.loads(request.content) == {
            "driveName": "data",
            "drivePath": "/sub",
            "mountPath": "/mnt/data",
            "readOnly": True,
        }
        assert mount == SandboxDriveMount(
            drive_name="data", drive_path="/sub", mount_path="/mnt/data", read_only=True
        )

    def test_mounts_omitting_defaults(self) -> None:
        fake = _Fake(
            _json(
                {
                    "success": True,
                    "driveName": "data",
                    "drivePath": "/",
                    "mountPath": "/mnt/data",
                }
            )
        )
        mount = fake.sandbox().drives.mount(name="data", mount_path="/mnt/data")
        assert json.loads(fake.requests[0].content) == {
            "driveName": "data",
            "mountPath": "/mnt/data",
        }
        assert not mount.read_only

    def test_fails_an_unsuccessful_mount(self) -> None:
        fake = _Fake(_json({"success": False, "message": "blfs exited"}))
        with pytest.raises(SandboxError, match="blfs exited"):
            fake.sandbox().drives.mount(name="data", mount_path="/mnt/data")

    def test_fails_a_mount_the_api_rejects_without_retrying(self) -> None:
        fake = _Fake(_json({"error": "bad mount path"}, status=400))
        with pytest.raises(SandboxAPIError):
            fake.sandbox().drives.mount(name="data", mount_path="relative")
        # Not retried, since a repeat could fail for an already mounted path.
        assert len(fake.requests) == 1

    def test_unmounts_escaping_the_mount_path(self) -> None:
        fake = _Fake(_json({"success": True, "mountPath": "/mnt/data"}))
        fake.sandbox().drives.unmount(mount_path="/mnt/data")
        request = fake.requests[0]
        assert request.method == "DELETE"
        # The mount path is one escaped segment.
        assert request.url.raw_path == b"/drives/mount/%2Fmnt%2Fdata"

    def test_fails_an_unsuccessful_unmount(self) -> None:
        fake = _Fake(_json({"success": False, "message": "not mounted"}))
        with pytest.raises(SandboxError, match="not mounted"):
            fake.sandbox().drives.unmount(mount_path="/mnt/data")

    def test_lists_mounts(self) -> None:
        fake = _Fake(
            _json(
                {
                    "mounts": [
                        {
                            "driveName": "a",
                            "drivePath": "/",
                            "mountPath": "/mnt/a",
                            "readOnly": False,
                        },
                        {
                            "driveName": "b",
                            "drivePath": "/sub",
                            "mountPath": "/mnt/b",
                            "readOnly": True,
                        },
                    ]
                }
            )
        )
        mounts = fake.sandbox().drives.list_mounts()
        assert fake.requests[0].method == "GET"
        assert fake.requests[0].url.path == "/drives/mount"
        assert mounts == [
            SandboxDriveMount(
                drive_name="a", drive_path="/", mount_path="/mnt/a", read_only=False
            ),
            SandboxDriveMount(
                drive_name="b", drive_path="/sub", mount_path="/mnt/b", read_only=True
            ),
        ]

    def test_lists_no_mounts(self) -> None:
        assert _Fake(_json({})).sandbox().drives.list_mounts() == []

    @pytest.mark.asyncio
    async def test_async_mounts_lists_and_unmounts(self) -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "driveName": "data",
                        "mountPath": "/mnt/data",
                    },
                )
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={"mounts": [{"driveName": "data", "mountPath": "/mnt/data"}]},
                )
            return httpx.Response(200, json={"success": True})

        fake = _Fake(handle)
        drives = fake.async_sandbox().drives
        mount = await drives.mount(name="data", mount_path="/mnt/data")
        assert mount.drive_name == "data"
        mounts = await drives.list_mounts()
        assert [m.mount_path for m in mounts] == ["/mnt/data"]
        await drives.unmount(mount_path="/mnt/data")
        assert [r.method for r in fake.requests] == ["POST", "GET", "DELETE"]

    @pytest.mark.asyncio
    async def test_async_fails_an_unsuccessful_mount(self) -> None:
        fake = _Fake(_json({"success": False, "message": "blfs exited"}))
        with pytest.raises(SandboxError, match="blfs exited"):
            await fake.async_sandbox().drives.mount(name="data", mount_path="/mnt/data")
