from __future__ import annotations

import asyncio
import builtins
import time
from collections.abc import AsyncGenerator, AsyncIterator, Generator, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, TypeAlias

import httpx

import baseten.client.managementapi
from baseten.client._token_auth import (
    AccessToken,
    AsyncTokenCache,
    TokenCache,
    _set_authorization,
)

DriveStatus: TypeAlias = Literal["DEPLOYING", "DEPLOYED", "FAILED", "DELETING"] | str
"""Status of a drive.

Other values may be added, so do not treat this list as exhaustive.
"""


@dataclass(kw_only=True)
class DriveInfo:
    """A drive's record."""

    name: str
    """Unique name of the drive in its team."""

    region: str
    """Region of the drive. Only sandboxes in the same region can mount it."""

    status: DriveStatus

    labels: dict[str, str] | None
    """Key-value pairs for organizing and filtering."""

    created_at: datetime | None

    updated_at: datetime | None

    created_by: str | None
    """Who created the drive."""

    updated_by: str | None
    """Who last updated the drive."""


class DriveClient:
    """Drives: shared storage that outlives sandboxes and that many sandboxes can mount at once.

    Mount one in a running sandbox with :attr:`baseten.sandbox.Sandbox.drives`.
    Obtained from :attr:`ManagementClient.drives`.

    Drives are in pre-release and may change.
    """

    def __init__(
        self,
        *,
        http_client: httpx.Client,
        management_auth: httpx.Auth | None,
    ) -> None:
        """Internal. Obtained from :attr:`ManagementClient.drives`.

        :meta private:
        """
        # The token is minted the way any management call is authenticated.
        mint_api = baseten.client.managementapi.ApiClient(
            http_client,
            auth=management_auth,
            timeout=httpx.Timeout(_DRIVE_TOKEN_MINT_TIMEOUT),
        )
        self._api = baseten.client.managementapi.ApiClient(
            http_client,
            auth=_DriveTokenAuth(
                TokenCache(
                    mint=lambda: _access_token(
                        mint_api.post_token(
                            request=baseten.client.managementapi.CreateTokenRequest(
                                scopes=["sandboxes"]
                            )
                        )
                    ),
                    refresh_leeway=_DRIVE_TOKEN_EXPIRY_LEEWAY,
                )
            ),
        )

    def create(
        self,
        *,
        team_id: str | None = None,
        name: str | None = None,
        region: str | None = None,
        labels: Mapping[str, str] | None = None,
    ) -> DriveInfo:
        """Create a drive.

        Args:
            team_id: Team to create the drive in. ``None`` uses the caller's
                only team, and is an error for callers in more than one team.
            name: Unique name of the drive in its team. The server assigns one
                when ``None``.
            region: Region of the drive. Defaults to the default sandbox
                region. Only sandboxes in the same region can mount it.
            labels: Key-value pairs for organizing and filtering.
        """
        drive = self._api.create_drive(
            params=baseten.client.managementapi.CreateDriveParams(team_id=team_id),
            request=_create_request(name=name, region=region, labels=labels),
        )
        return _drive_info(drive)

    def get_info(self, *, name: str, team_id: str | None = None) -> DriveInfo:
        """Get a drive's record.

        Args:
            name: Name of the drive.
            team_id: Team the drive is in. ``None`` uses the caller's only
                team, and is an error for callers in more than one team.
        """
        drive = self._api.get_drive(
            drive_name=name,
            params=baseten.client.managementapi.GetDriveParams(team_id=team_id),
        )
        return _drive_info(drive)

    def list(
        self,
        *,
        team_id: str | None = None,
        query: str | None = None,
        statuses: builtins.list[DriveStatus] | None = None,
        page_size: int | None = None,
    ) -> Iterator[DriveInfo]:
        """List drives, newest first, fetching further pages as iteration reaches them.

        Args:
            team_id: Team to list drives in. ``None`` uses the caller's only
                team, and is an error for callers in more than one team.
            query: Searches drive names.
            statuses: Only drives with one of these statuses.
            page_size: How many drives to fetch per underlying request.
        """
        # A server repeating a cursor would otherwise page forever.
        seen_cursors: set[str] = set()
        cursor: str | None = None
        while True:
            page = self._api.list_drives(
                params=_list_params(
                    team_id=team_id,
                    cursor=cursor,
                    query=query,
                    statuses=statuses,
                    page_size=page_size,
                )
            )
            for drive in page.items:
                yield _drive_info(drive)
            cursor = _next_cursor(page, seen_cursors)
            if cursor is None:
                return

    def update(
        self, *, name: str, labels: Mapping[str, str], team_id: str | None = None
    ) -> DriveInfo:
        """Replace a drive's labels, returning its new record.

        Args:
            name: Name of the drive.
            labels: Labels replacing all current ones, including when empty.
            team_id: Team the drive is in. ``None`` uses the caller's only
                team, and is an error for callers in more than one team.
        """
        drive = self._api.update_drive(
            drive_name=name,
            params=baseten.client.managementapi.UpdateDriveParams(team_id=team_id),
            request=baseten.client.managementapi.UpdateDriveRequest(
                labels=dict(labels)
            ),
        )
        return _drive_info(drive)

    def delete(self, *, name: str, team_id: str | None = None) -> DriveInfo:
        """Delete a drive and its data.

        Deletion continues after this returns, so the record shows the drive as
        deleting.

        Args:
            name: Name of the drive.
            team_id: Team the drive is in. ``None`` uses the caller's only
                team, and is an error for callers in more than one team.
        """
        drive = self._api.delete_drive(
            drive_name=name,
            params=baseten.client.managementapi.DeleteDriveParams(team_id=team_id),
        )
        return _drive_info(drive)


class AsyncDriveClient:
    """Async form of :class:`DriveClient`."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        management_auth: httpx.Auth | None,
    ) -> None:
        """Internal. Obtained from :attr:`AsyncManagementClient.drives`.

        :meta private:
        """
        mint_api = baseten.client.managementapi.AsyncApiClient(
            http_client,
            auth=management_auth,
            timeout=httpx.Timeout(_DRIVE_TOKEN_MINT_TIMEOUT),
        )

        async def mint() -> AccessToken:
            return _access_token(
                await mint_api.post_token(
                    request=baseten.client.managementapi.CreateTokenRequest(
                        scopes=["sandboxes"]
                    )
                )
            )

        self._api = baseten.client.managementapi.AsyncApiClient(
            http_client,
            auth=_AsyncDriveTokenAuth(
                AsyncTokenCache(mint=mint, refresh_leeway=_DRIVE_TOKEN_EXPIRY_LEEWAY)
            ),
        )

    async def create(
        self,
        *,
        team_id: str | None = None,
        name: str | None = None,
        region: str | None = None,
        labels: Mapping[str, str] | None = None,
    ) -> DriveInfo:
        """Create a drive. As :meth:`DriveClient.create`."""
        drive = await self._api.create_drive(
            params=baseten.client.managementapi.CreateDriveParams(team_id=team_id),
            request=_create_request(name=name, region=region, labels=labels),
        )
        return _drive_info(drive)

    async def get_info(self, *, name: str, team_id: str | None = None) -> DriveInfo:
        """Get a drive's record. As :meth:`DriveClient.get_info`."""
        drive = await self._api.get_drive(
            drive_name=name,
            params=baseten.client.managementapi.GetDriveParams(team_id=team_id),
        )
        return _drive_info(drive)

    async def list(
        self,
        *,
        team_id: str | None = None,
        query: str | None = None,
        statuses: builtins.list[DriveStatus] | None = None,
        page_size: int | None = None,
    ) -> AsyncIterator[DriveInfo]:
        """List drives. As :meth:`DriveClient.list`."""
        seen_cursors: set[str] = set()
        cursor: str | None = None
        while True:
            page = await self._api.list_drives(
                params=_list_params(
                    team_id=team_id,
                    cursor=cursor,
                    query=query,
                    statuses=statuses,
                    page_size=page_size,
                )
            )
            for drive in page.items:
                yield _drive_info(drive)
            cursor = _next_cursor(page, seen_cursors)
            if cursor is None:
                return

    async def update(
        self, *, name: str, labels: Mapping[str, str], team_id: str | None = None
    ) -> DriveInfo:
        """Replace a drive's labels. As :meth:`DriveClient.update`."""
        drive = await self._api.update_drive(
            drive_name=name,
            params=baseten.client.managementapi.UpdateDriveParams(team_id=team_id),
            request=baseten.client.managementapi.UpdateDriveRequest(
                labels=dict(labels)
            ),
        )
        return _drive_info(drive)

    async def delete(self, *, name: str, team_id: str | None = None) -> DriveInfo:
        """Delete a drive and its data. As :meth:`DriveClient.delete`."""
        drive = await self._api.delete_drive(
            drive_name=name,
            params=baseten.client.managementapi.DeleteDriveParams(team_id=team_id),
        )
        return _drive_info(drive)


def _create_request(
    *, name: str | None, region: str | None, labels: Mapping[str, str] | None
) -> baseten.client.managementapi.CreateDriveRequest:
    """Build a create request."""
    return baseten.client.managementapi.CreateDriveRequest(
        **_set_fields(
            name=name, region=region, labels=None if labels is None else dict(labels)
        )
    )


def _list_params(
    *,
    team_id: str | None,
    cursor: str | None,
    query: str | None,
    statuses: list[DriveStatus] | None,
    page_size: int | None,
) -> baseten.client.managementapi.ListDrivesParams:
    """Build a list page's query parameters."""
    return baseten.client.managementapi.ListDrivesParams(
        **_set_fields(
            team_id=team_id, cursor=cursor, limit=page_size, q=query, status=statuses
        )
    )


def _set_fields(**fields: Any) -> dict[str, Any]:
    """Return the fields that are not ``None``."""
    # Passing only these to a generated model leaves the rest unset, so they
    # are left out of the request rather than sent as null or as the model's
    # default. As the sandbox package's set_fields.
    return {name: value for name, value in fields.items() if value is not None}


def _next_cursor(
    page: baseten.client.managementapi.ListDrivesResponse, seen_cursors: set[str]
) -> str | None:
    """Return the cursor of the next page, or ``None`` after the last one."""
    cursor = page.pagination.cursor if page.pagination.has_more else None
    if cursor is None:
        return None
    if cursor in seen_cursors:
        raise RuntimeError("drive list returned a repeated cursor")
    seen_cursors.add(cursor)
    return cursor


def _drive_info(drive: baseten.client.managementapi.Drive) -> DriveInfo:
    """Convert a drive record."""
    return DriveInfo(
        name=drive.name,
        region=drive.region,
        status=drive.status,
        labels=drive.labels,
        created_at=drive.created_at,
        updated_at=drive.updated_at,
        created_by=drive.created_by,
        updated_by=drive.updated_by,
    )


# The drive routes do not accept API keys directly, so their requests carry a
# token minted through the management API. This mirrors the token source in
# the sandbox package; keep the two in sync.
#
# TODO: Mint with a drive scope once the token endpoint has one.

# Refresh this long before the token's stated expiry, to allow for clock skew
# between this machine and the server, and for time spent in flight. Capped at
# half the token's lifetime.
_DRIVE_TOKEN_EXPIRY_LEEWAY = timedelta(seconds=60)

# A few retries cover a new token being invalidated in the same event as the
# old one. Past that, the rejection is returned, since tokens that keep getting
# rejected point at something a new token cannot fix.
_DRIVE_TOKEN_INVALIDATION_MAX_RETRIES = 2

# Revocation rejects every token issued before a cutoff, the time of the
# revoking event rounded up to the next whole second. A token minted right
# after the event can fall before the cutoff and be rejected too, so after the
# first resend, each one waits this long to be minted past it. A module
# variable so tests can shorten it.
_drive_token_revoked_retry_delay_sec = 1.0

# Seconds that one token exchange may take. No caller's cancellation reaches a
# shared exchange, so this keeps a stalled one from holding up every later
# caller.
_DRIVE_TOKEN_MINT_TIMEOUT = 30.0


class _DriveTokenAuth(httpx.Auth):
    """Authenticates every request with a minted token, sent again with a new one when revoked."""

    def __init__(self, cache: TokenCache) -> None:
        """Create the auth."""
        self._cache = cache

    def sync_auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response, None]:
        """Send the request, again with a new token if its token was revoked."""
        replayable = _is_replayable(request)
        for retry in range(_DRIVE_TOKEN_INVALIDATION_MAX_RETRIES + 1):
            token = self._cache.token().token
            # Replaces the API key the management headers carry.
            _set_authorization(request, token)
            response = yield request
            if not _is_token_revoked(response):
                return
            # Dropped even when the request is not sent again, so later
            # requests do not reuse it.
            self._cache.invalidate(token)
            if not replayable or retry == _DRIVE_TOKEN_INVALIDATION_MAX_RETRIES:
                return
            # Read before minting the replacement, which goes through the same
            # client and would otherwise wait on this response's connection.
            response.read()
            if retry > 0:
                time.sleep(_drive_token_revoked_retry_delay_sec)


class _AsyncDriveTokenAuth(httpx.Auth):
    """Async form of :class:`_DriveTokenAuth`."""

    def __init__(self, cache: AsyncTokenCache) -> None:
        """Create the auth."""
        self._cache = cache

    async def async_auth_flow(
        self, request: httpx.Request
    ) -> AsyncGenerator[httpx.Request, httpx.Response]:
        """Send the request, again with a new token if its token was revoked."""
        replayable = _is_replayable(request)
        for retry in range(_DRIVE_TOKEN_INVALIDATION_MAX_RETRIES + 1):
            token = (await self._cache.token()).token
            _set_authorization(request, token)
            response = yield request
            if not _is_token_revoked(response):
                return
            self._cache.invalidate(token)
            if not replayable or retry == _DRIVE_TOKEN_INVALIDATION_MAX_RETRIES:
                return
            await response.aread()
            if retry > 0:
                await asyncio.sleep(_drive_token_revoked_retry_delay_sec)


def _is_token_revoked(response: httpx.Response) -> bool:
    """Report whether the server rejected a request's token as revoked."""
    # It can do so before the token's stated expiry, for example after a role
    # change. The request was rejected before any work was done, so sending it
    # again with a new token is safe even when it has side effects.
    return (
        response.status_code == 401
        and response.headers.get("x-blaxel-error-code") == "TOKEN_REVOKED"
    )


def _is_replayable(request: httpx.Request) -> bool:
    """Report whether a request's body can be sent again."""
    # A stream body can be read only once, so a request carrying one is never
    # sent again. The SDK itself never sends one; only raw API calls can.
    return isinstance(request.stream, httpx.ByteStream)


def _access_token(minted: baseten.client.managementapi.Token) -> AccessToken:
    """Convert a minted token."""
    return AccessToken(token=minted.token, expires_at=minted.expires_at)
