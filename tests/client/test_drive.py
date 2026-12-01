from __future__ import annotations

import dataclasses
import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

import baseten.client.managementapi
from baseten.client import (
    AsyncDriveClient,
    AsyncManagementClient,
    DriveClient,
    DriveInfo,
    ManagementClient,
)

_DRIVES = "/v1/drives/instances"

_DRIVE = {
    "name": "shared-data",
    "region": "us-pdx-1",
    "status": "DEPLOYED",
    "labels": {"project": "api-review"},
    "created_at": "2026-10-12T12:00:00Z",
    "updated_at": "2026-10-12T12:30:00Z",
    "created_by": "creator",
    "updated_by": "updater",
}


class _Api:
    """Fake management API minting numbered tokens, answering the rest with the handler."""

    def __init__(self, handler: Callable[[httpx.Request, int], httpx.Response]) -> None:
        self.handler = handler
        self.mints: list[httpx.Request] = []
        self.requests: list[httpx.Request] = []
        # Recorded as sent, since a resend reuses the request with a new header.
        self.authorizations: list[str | None] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/token":
            self.mints.append(request)
            return httpx.Response(
                200,
                json={
                    "token": f"token-{len(self.mints)}",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
                },
            )
        self.requests.append(request)
        self.authorizations.append(request.headers.get("Authorization"))
        return self.handler(request, len(self.requests) - 1)

    def drives(self) -> DriveClient:
        def handle(request: httpx.Request) -> httpx.Response:
            request.read()
            return self._handle(request)

        return ManagementClient(
            api_key="key",
            http_client_override=httpx.Client(
                base_url="https://api.test",
                headers={"Authorization": "Bearer key"},
                transport=httpx.MockTransport(handle),
            ),
        ).drives

    def async_drives(self) -> AsyncDriveClient:
        async def handle(request: httpx.Request) -> httpx.Response:
            await request.aread()
            return self._handle(request)

        return AsyncManagementClient(
            api_key="key",
            http_client_override=httpx.AsyncClient(
                base_url="https://api.test",
                headers={"Authorization": "Bearer key"},
                transport=httpx.MockTransport(handle),
            ),
        ).drives


def _json(
    body: Any, status: int = 200
) -> Callable[[httpx.Request, int], httpx.Response]:
    return lambda _request, _index: httpx.Response(status, json=body)


class TestDriveClient:
    def test_creates(self) -> None:
        api = _Api(_json(_DRIVE, status=201))
        info = api.drives().create(
            team_id="team-1",
            name="shared-data",
            region="us-pdx-1",
            labels={"project": "api-review"},
        )
        assert info == DriveInfo(
            name="shared-data",
            region="us-pdx-1",
            status="DEPLOYED",
            labels={"project": "api-review"},
            created_at=datetime(2026, 10, 12, 12, 0, tzinfo=UTC),
            updated_at=datetime(2026, 10, 12, 12, 30, tzinfo=UTC),
            created_by="creator",
            updated_by="updater",
        )
        request = api.requests[0]
        assert request.method == "POST"
        assert request.url.path == _DRIVES
        assert request.url.params["team_id"] == "team-1"
        assert json.loads(request.content) == {
            "name": "shared-data",
            "region": "us-pdx-1",
            "labels": {"project": "api-review"},
        }

    def test_creates_sending_only_set_fields(self) -> None:
        api = _Api(_json(_DRIVE, status=201))
        api.drives().create()
        assert api.requests[0].url.query == b""
        assert json.loads(api.requests[0].content) == {}

    def test_sends_a_minted_token_instead_of_the_api_key(self) -> None:
        api = _Api(_json(_DRIVE))
        drives = api.drives()
        drives.get_info(name="shared-data")
        drives.get_info(name="shared-data")
        # One token, minted with the API key for the sandboxes scope, serves
        # both requests in place of the API key.
        assert len(api.mints) == 1
        assert api.mints[0].headers["Authorization"] == "Bearer key"
        assert json.loads(api.mints[0].content) == {"scopes": ["sandboxes"]}
        assert api.authorizations == [
            "Bearer token-1",
            "Bearer token-1",
        ]

    def test_resends_with_a_new_token_when_the_token_is_revoked(self) -> None:
        def handle(_request: httpx.Request, index: int) -> httpx.Response:
            if index == 0:
                return httpx.Response(
                    401,
                    headers={"x-blaxel-error-code": "TOKEN_REVOKED"},
                    json={"code": "TOKEN_REVOKED"},
                )
            return httpx.Response(201, json=_DRIVE)

        api = _Api(handle)
        api.drives().create(name="shared-data")
        assert api.authorizations == [
            "Bearer token-1",
            "Bearer token-2",
        ]
        assert json.loads(api.requests[1].content) == {"name": "shared-data"}

    def test_gets_info(self) -> None:
        api = _Api(_json(_DRIVE))
        info = api.drives().get_info(name="shared-data", team_id="team-1")
        assert info.name == "shared-data"
        request = api.requests[0]
        assert request.method == "GET"
        assert request.url.path == f"{_DRIVES}/shared-data"
        assert request.url.params["team_id"] == "team-1"

    def test_fails_getting_info_not_found(self) -> None:
        api = _Api(_json({"code": "NOT_FOUND", "message": "not found"}, status=404))
        with pytest.raises(baseten.client.managementapi.ResponseError) as raised:
            api.drives().get_info(name="missing")
        assert raised.value.status_code == 404

    def test_lists_every_page(self) -> None:
        def handle(_request: httpx.Request, index: int) -> httpx.Response:
            if index == 0:
                return httpx.Response(
                    200,
                    json={
                        "items": [{**_DRIVE, "name": "a"}],
                        "pagination": {"has_more": True, "cursor": "c1"},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": [{**_DRIVE, "name": "b"}],
                    "pagination": {"has_more": False},
                },
            )

        api = _Api(handle)
        names = [
            info.name
            for info in api.drives().list(
                team_id="team-1",
                query="shared",
                statuses=["DEPLOYED", "FAILED"],
                page_size=1,
            )
        ]
        assert names == ["a", "b"]
        first = api.requests[0].url.params
        assert first["team_id"] == "team-1"
        assert first["q"] == "shared"
        assert first.get_list("status") == ["DEPLOYED", "FAILED"]
        assert first["limit"] == "1"
        assert "cursor" not in first
        assert api.requests[1].url.params["cursor"] == "c1"

    def test_fails_listing_on_a_repeated_cursor(self) -> None:
        api = _Api(
            _json({"items": [], "pagination": {"has_more": True, "cursor": "same"}})
        )
        with pytest.raises(RuntimeError, match="repeated cursor"):
            list(api.drives().list())

    def test_updates(self) -> None:
        api = _Api(_json(_DRIVE))
        api.drives().update(name="shared-data", labels={}, team_id="team-1")
        request = api.requests[0]
        assert request.method == "PATCH"
        assert request.url.path == f"{_DRIVES}/shared-data"
        assert request.url.params["team_id"] == "team-1"
        assert json.loads(request.content) == {"labels": {}}

    def test_deletes(self) -> None:
        api = _Api(_json({**_DRIVE, "status": "DELETING"}, status=202))
        info = api.drives().delete(name="shared-data", team_id="team-1")
        assert info.status == "DELETING"
        request = api.requests[0]
        assert request.method == "DELETE"
        assert request.url.path == f"{_DRIVES}/shared-data"
        assert request.url.params["team_id"] == "team-1"

    @pytest.mark.asyncio
    async def test_async_creates_and_lists(self) -> None:
        def handle(request: httpx.Request, _index: int) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(201, json=_DRIVE)
            return httpx.Response(
                200, json={"items": [_DRIVE], "pagination": {"has_more": False}}
            )

        api = _Api(handle)
        drives = api.async_drives()
        created = await drives.create(name="shared-data")
        assert created.name == "shared-data"
        assert [info.name async for info in drives.list()] == ["shared-data"]
        assert api.authorizations == [
            "Bearer token-1",
            "Bearer token-1",
        ]

    @pytest.mark.asyncio
    async def test_async_resends_with_a_new_token_when_the_token_is_revoked(
        self,
    ) -> None:
        def handle(_request: httpx.Request, index: int) -> httpx.Response:
            if index == 0:
                return httpx.Response(
                    401, headers={"x-blaxel-error-code": "TOKEN_REVOKED"}, json={}
                )
            return httpx.Response(200, json=_DRIVE)

        api = _Api(handle)
        await api.async_drives().get_info(name="shared-data")
        assert api.authorizations == [
            "Bearer token-1",
            "Bearer token-2",
        ]


def test_drive_info_matches_the_generated_drive() -> None:
    ours = {field.name for field in dataclasses.fields(DriveInfo)}
    assert ours == set(baseten.client.managementapi.Drive.model_fields)


def test_create_matches_the_generated_request() -> None:
    ours = _kwargs(DriveClient.create) - {"team_id"}
    assert ours == set(baseten.client.managementapi.CreateDriveRequest.model_fields)


def test_sync_and_async_drive_clients_match() -> None:
    sync_methods = _public_methods(DriveClient)
    async_methods = _public_methods(AsyncDriveClient)
    assert sync_methods.keys() == async_methods.keys()
    for name, sync_method in sync_methods.items():
        async_method = async_methods[name]
        assert _parameters(sync_method) == _parameters(async_method), name
        if inspect.isgeneratorfunction(sync_method):
            assert inspect.isasyncgenfunction(async_method), name
        else:
            assert inspect.iscoroutinefunction(async_method), name


def _kwargs(method: Callable[..., Any]) -> set[str]:
    return {
        name
        for name, parameter in inspect.signature(method).parameters.items()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
    }


def _public_methods(cls: type) -> dict[str, Any]:
    return {
        name: member
        for name, member in inspect.getmembers(cls, inspect.isfunction)
        if not name.startswith("_")
    }


def _parameters(method: Callable[..., Any]) -> list[tuple[str, Any, Any]]:
    # Annotations differ between the two forms, so only names, kinds, and
    # defaults are compared.
    return [
        (parameter.name, parameter.kind, parameter.default)
        for parameter in inspect.signature(method).parameters.values()
    ]
