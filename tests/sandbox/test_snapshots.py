from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from baseten.sandbox import (
    AsyncSandbox,
    AsyncSandboxClient,
    Sandbox,
    SandboxAPIError,
    SandboxClient,
    SnapshotInfo,
)

_SNAPSHOTS = "/v1/sandboxes/snapshots"
_INSTANCE_SNAPSHOTS = "/v1/sandboxes/instances/sbx/snapshots"

_SNAPSHOT = {
    "id": "6f1c2b9e",
    "name": "before-migration",
    "sandbox_name": "sbx",
    "sandbox_deleted": False,
    "status": "READY",
    "region": "us-was-1",
    "image": "baseten/base-image:latest",
    "memory": 4096,
    "created_at": "2026-12-01T12:00:00Z",
    "created_by": "me",
}

_SNAPSHOT_INFO = SnapshotInfo(
    id="6f1c2b9e",
    name="before-migration",
    sandbox_name="sbx",
    sandbox_deleted=False,
    status="READY",
    region="us-was-1",
    image="baseten/base-image:latest",
    memory=4096,
    created_at=datetime(2026, 12, 1, 12, tzinfo=UTC),
    created_by="me",
)


class _Api:
    """Fake control plane and token exchange, recording requests."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[
            tuple[str, str], Callable[[httpx.Request], httpx.Response]
        ] = {}

    def route(
        self, method: str, path: str, body: Any = None, *, status: int = 200
    ) -> None:
        self.routes[(method, path)] = lambda request: (
            httpx.Response(status)
            if body is None
            else httpx.Response(status, json=body)
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/token":
            return httpx.Response(
                200,
                json={
                    "token": "token",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
                },
            )
        self.requests.append(request)
        return self.routes[(request.method, request.url.path)](request)

    def client(self, **options: Any) -> SandboxClient:
        return SandboxClient(
            api_key="key",
            base_url_override="https://api.test",
            http_client_override=httpx.Client(
                transport=httpx.MockTransport(self.handle)
            ),
            **options,
        )

    def async_client(self, **options: Any) -> AsyncSandboxClient:
        async def handle(request: httpx.Request) -> httpx.Response:
            return self.handle(request)

        return AsyncSandboxClient(
            api_key="key",
            base_url_override="https://api.test",
            http_client_override=httpx.AsyncClient(
                transport=httpx.MockTransport(handle)
            ),
            **options,
        )

    def named_sandbox(self) -> Sandbox:
        self._route_sandbox()
        sandbox = self.client(team_id="team-1").get(name="sbx")
        self.requests.clear()
        return sandbox

    async def async_named_sandbox(self) -> AsyncSandbox:
        self._route_sandbox()
        sandbox = await self.async_client(team_id="team-1").get(name="sbx")
        self.requests.clear()
        return sandbox

    def _route_sandbox(self) -> None:
        self.route(
            "GET",
            "/v1/sandboxes/instances/sbx",
            {
                "name": "sbx",
                "url": "https://sbx.example",
                "status": "DEPLOYED",
                "created_at": "2026-12-01T12:00:00Z",
            },
        )


def _body(request: httpx.Request) -> Any:
    return json.loads(request.content)


def _page(*items: dict[str, Any], cursor: str | None = None) -> dict[str, Any]:
    pagination: dict[str, Any] = {"has_more": cursor is not None}
    if cursor is not None:
        pagination["cursor"] = cursor
    return {"items": list(items), "pagination": pagination}


class TestSnapshotClient:
    def test_gets_info_and_maps_record(self) -> None:
        api = _Api()
        api.route("GET", f"{_SNAPSHOTS}/6f1c2b9e", _SNAPSHOT)
        info = api.client(team_id="team-1").snapshots.get_info(id="6f1c2b9e")
        assert info == _SNAPSHOT_INFO
        assert dict(api.requests[0].url.params) == {"team_id": "team-1"}

    def test_maps_a_minimal_record_with_sandbox_deleted_defaulting_to_false(
        self,
    ) -> None:
        api = _Api()
        api.route(
            "GET",
            f"{_SNAPSHOTS}/s1",
            {"id": "s1", "name": "s1", "status": "PENDING"},
        )
        info = api.client().snapshots.get_info(id="s1")
        assert info == SnapshotInfo(
            id="s1",
            name="s1",
            sandbox_name=None,
            sandbox_deleted=False,
            status="PENDING",
            region=None,
            image=None,
            memory=None,
            created_at=None,
            created_by=None,
        )
        assert "team_id" not in api.requests[0].url.params

    def test_lists_across_pages(self) -> None:
        api = _Api()
        pages = iter(
            [
                _page(_SNAPSHOT, cursor="c1"),
                _page({**_SNAPSHOT, "id": "s2", "sandbox_deleted": True}),
            ]
        )
        api.routes[("GET", _SNAPSHOTS)] = lambda request: httpx.Response(
            200, json=next(pages)
        )
        snapshots = list(api.client().snapshots.list(page_size=1))
        assert [(s.id, s.sandbox_deleted) for s in snapshots] == [
            ("6f1c2b9e", False),
            ("s2", True),
        ]
        first, second = api.requests
        assert dict(first.url.params) == {"limit": "1"}
        assert dict(second.url.params) == {"limit": "1", "cursor": "c1"}

    def test_deletes(self) -> None:
        api = _Api()
        api.route("DELETE", f"{_SNAPSHOTS}/6f1c2b9e", _SNAPSHOT)
        assert api.client().snapshots.delete(id="6f1c2b9e") is None
        assert api.requests[0].method == "DELETE"

    def test_raises_api_errors(self) -> None:
        api = _Api()
        api.route(
            "GET",
            f"{_SNAPSHOTS}/gone",
            {"code": "NOT_FOUND", "message": "no snapshot"},
            status=404,
        )
        with pytest.raises(SandboxAPIError) as raised:
            api.client().snapshots.get_info(id="gone")
        assert raised.value.status == 404


class TestSandboxSnapshots:
    def test_creates_with_a_name_and_maps_record(self) -> None:
        api = _Api()
        api.route("POST", _INSTANCE_SNAPSHOTS, _SNAPSHOT, status=201)
        info = api.named_sandbox().snapshots.create(name="before-migration")
        request = api.requests[0]
        assert dict(request.url.params) == {"team_id": "team-1"}
        assert _body(request) == {"name": "before-migration"}
        assert info == _SNAPSHOT_INFO

    def test_creates_without_a_name_sending_an_empty_body(self) -> None:
        api = _Api()
        api.route("POST", _INSTANCE_SNAPSHOTS, _SNAPSHOT, status=201)
        api.named_sandbox().snapshots.create()
        assert _body(api.requests[0]) == {}

    def test_lists_the_one_page(self) -> None:
        api = _Api()
        api.route("GET", _INSTANCE_SNAPSHOTS, _page(_SNAPSHOT))
        snapshots = list(api.named_sandbox().snapshots.list())
        assert snapshots == [_SNAPSHOT_INFO]
        assert dict(api.requests[0].url.params) == {"team_id": "team-1"}

    def test_deletes_by_id_or_name(self) -> None:
        api = _Api()
        api.route("DELETE", f"{_INSTANCE_SNAPSHOTS}/before-migration", _SNAPSHOT)
        api.named_sandbox().snapshots.delete(id="before-migration")
        assert api.requests[0].url.path == f"{_INSTANCE_SNAPSHOTS}/before-migration"

    def test_restores_returning_the_snapshot(self) -> None:
        api = _Api()
        api.route(
            "POST",
            f"{_INSTANCE_SNAPSHOTS}/before-migration/restore",
            _SNAPSHOT,
            status=202,
        )
        result = api.named_sandbox().snapshots.restore(id="before-migration")
        assert result == _SNAPSHOT_INFO
        assert api.requests[0].content == b""

    def test_fails_every_call_on_sandbox_from_url(self) -> None:
        api = _Api()
        snapshots = api.client().sandbox_from_url(url="https://sbx.example").snapshots
        calls: dict[str, Callable[[], object]] = {
            "create": lambda: snapshots.create(),
            "list": lambda: next(snapshots.list()),
            "delete": lambda: snapshots.delete(id="s1"),
            "restore": lambda: snapshots.restore(id="s1"),
        }
        for name, call in calls.items():
            with pytest.raises(ValueError, match="snapshots need the sandbox's name"):
                call()
            assert api.requests == [], name


class TestAsyncSnapshots:
    @pytest.mark.asyncio
    async def test_team_client_gets_lists_and_deletes(self) -> None:
        api = _Api()
        api.route("GET", f"{_SNAPSHOTS}/6f1c2b9e", _SNAPSHOT)
        api.route("GET", _SNAPSHOTS, _page(_SNAPSHOT))
        api.route("DELETE", f"{_SNAPSHOTS}/6f1c2b9e", _SNAPSHOT)
        snapshots = api.async_client().snapshots
        assert await snapshots.get_info(id="6f1c2b9e") == _SNAPSHOT_INFO
        assert [s.id async for s in snapshots.list()] == ["6f1c2b9e"]
        assert await snapshots.delete(id="6f1c2b9e") is None
        assert [r.method for r in api.requests] == ["GET", "GET", "DELETE"]

    @pytest.mark.asyncio
    async def test_sandbox_creates_lists_deletes_and_restores(self) -> None:
        api = _Api()
        api.route("POST", _INSTANCE_SNAPSHOTS, _SNAPSHOT, status=201)
        api.route("GET", _INSTANCE_SNAPSHOTS, _page(_SNAPSHOT))
        api.route("DELETE", f"{_INSTANCE_SNAPSHOTS}/6f1c2b9e", _SNAPSHOT)
        api.route(
            "POST",
            f"{_INSTANCE_SNAPSHOTS}/6f1c2b9e/restore",
            _SNAPSHOT,
            status=202,
        )
        snapshots = (await api.async_named_sandbox()).snapshots
        assert await snapshots.create(name="n") == _SNAPSHOT_INFO
        assert _body(api.requests[0]) == {"name": "n"}
        assert [s.id async for s in snapshots.list()] == ["6f1c2b9e"]
        await snapshots.delete(id="6f1c2b9e")
        restored = await snapshots.restore(id="6f1c2b9e")
        assert restored == _SNAPSHOT_INFO
        assert [r.url.params["team_id"] for r in api.requests] == ["team-1"] * 4

    @pytest.mark.asyncio
    async def test_fails_on_sandbox_from_url(self) -> None:
        api = _Api()
        snapshots = api.async_client().sandbox_from_url(url="https://x").snapshots
        with pytest.raises(ValueError, match="sandbox_from_url"):
            await snapshots.create()
        with pytest.raises(ValueError, match="sandbox_from_url"):
            await anext(snapshots.list())
        assert api.requests == []
