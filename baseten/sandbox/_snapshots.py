from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypeAlias

import baseten.client.managementapi
from baseten.sandbox._common import (
    AsyncSandboxContext,
    SandboxContext,
    paginate,
    paginate_async,
    require_sandbox_name,
)
from baseten.sandbox._errors import converted_errors
from baseten.sandbox._info import set_fields

SnapshotStatus: TypeAlias = Literal["READY", "PENDING", "FAILED"] | str
"""State of a snapshot. Only a ``READY`` snapshot can be forked or restored.

Other values may be added, so do not treat this list as exhaustive.
"""


@dataclass(kw_only=True)
class SnapshotInfo:
    """A snapshot of a sandbox's memory and filesystem, as last reported by the control plane.

    It belongs to the team and outlives the sandbox it was taken from.
    """

    id: str
    """Identifier of the snapshot, unique in the team."""

    name: str
    """Name of the snapshot, unique among the snapshots of its sandbox."""

    sandbox_name: str | None
    """Name of the sandbox the snapshot was taken from."""

    sandbox_deleted: bool
    """Whether the sandbox the snapshot was taken from has since been deleted.

    The snapshot can still be forked.
    """

    status: SnapshotStatus

    region: str | None
    """Region the snapshot is stored in. Sandboxes forked from it run there."""

    image: str | None
    """Image the snapshot's sandbox ran."""

    memory: int | None
    """Memory of the snapshot's sandbox, in megabytes."""

    created_at: datetime | None
    """When the snapshot was taken."""

    created_by: str | None
    """Who took the snapshot."""


@dataclass(kw_only=True)
class SnapshotClientContext:
    """What a :class:`SnapshotClient` uses from the client that made it."""

    raw_api: baseten.client.managementapi.ApiClient
    team_id: str | None

    @contextmanager
    def api(self) -> Iterator[baseten.client.managementapi.ApiClient]:
        """Give the generated client, raising its error responses as ours."""
        with converted_errors("control"):
            yield self.raw_api


@dataclass(kw_only=True)
class AsyncSnapshotClientContext:
    """Async form of :class:`SnapshotClientContext`."""

    raw_api: baseten.client.managementapi.AsyncApiClient
    team_id: str | None

    @contextmanager
    def api(self) -> Iterator[baseten.client.managementapi.AsyncApiClient]:
        """Give the generated client, raising its error responses as ours."""
        with converted_errors("control"):
            yield self.raw_api


class SnapshotClient:
    """The team's sandbox snapshots, whichever sandbox they were taken from.

    Take one with :meth:`SandboxSnapshots.create`, and start a new sandbox from
    one with :meth:`SandboxClient.fork`. Obtained from
    :attr:`SandboxClient.snapshots`.
    """

    def __init__(self, context: SnapshotClientContext) -> None:
        """Internal. Obtained from :attr:`SandboxClient.snapshots`.

        :meta private:
        """
        self._context = context

    def get_info(self, *, id: str) -> SnapshotInfo:
        """Get a snapshot's current record.

        Args:
            id: Identifier of the snapshot.
        """
        with self._context.api() as api:
            snapshot = api.get_sandbox_snapshot(
                snapshot_id=id,
                params=baseten.client.managementapi.GetSandboxSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return snapshot_info_from_api(snapshot)

    def list(self, *, page_size: int | None = None) -> Iterator[SnapshotInfo]:
        """List the team's snapshots, newest first, fetching further pages as iteration reaches them.

        Includes snapshots whose sandbox was deleted.

        Args:
            page_size: How many snapshots to fetch per underlying request.
        """

        def fetch_page(
            cursor: str | None,
        ) -> baseten.client.managementapi.ListSandboxSnapshotsResponse:
            with self._context.api() as api:
                return api.list_sandbox_snapshots(
                    params=_list_params(
                        team_id=self._context.team_id,
                        cursor=cursor,
                        page_size=page_size,
                    )
                )

        for snapshot in paginate("snapshot list", fetch_page):
            yield snapshot_info_from_api(snapshot)

    def delete(self, *, id: str) -> None:
        """Delete a snapshot. Sandboxes already forked from it keep running.

        Args:
            id: Identifier of the snapshot.
        """
        with self._context.api() as api:
            api.delete_sandbox_snapshot(
                snapshot_id=id,
                params=baseten.client.managementapi.DeleteSandboxSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )


class AsyncSnapshotClient:
    """Async form of :class:`SnapshotClient`."""

    def __init__(self, context: AsyncSnapshotClientContext) -> None:
        """Internal. Obtained from :attr:`AsyncSandboxClient.snapshots`.

        :meta private:
        """
        self._context = context

    async def get_info(self, *, id: str) -> SnapshotInfo:
        """Get a snapshot's current record. As :meth:`SnapshotClient.get_info`."""
        with self._context.api() as api:
            snapshot = await api.get_sandbox_snapshot(
                snapshot_id=id,
                params=baseten.client.managementapi.GetSandboxSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return snapshot_info_from_api(snapshot)

    async def list(
        self, *, page_size: int | None = None
    ) -> AsyncIterator[SnapshotInfo]:
        """List the team's snapshots. As :meth:`SnapshotClient.list`."""

        async def fetch_page(
            cursor: str | None,
        ) -> baseten.client.managementapi.ListSandboxSnapshotsResponse:
            with self._context.api() as api:
                return await api.list_sandbox_snapshots(
                    params=_list_params(
                        team_id=self._context.team_id,
                        cursor=cursor,
                        page_size=page_size,
                    )
                )

        async for snapshot in paginate_async("snapshot list", fetch_page):
            yield snapshot_info_from_api(snapshot)

    async def delete(self, *, id: str) -> None:
        """Delete a snapshot. As :meth:`SnapshotClient.delete`."""
        with self._context.api() as api:
            await api.delete_sandbox_snapshot(
                snapshot_id=id,
                params=baseten.client.managementapi.DeleteSandboxSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )


class SandboxSnapshots:
    """Snapshots of a sandbox's memory and filesystem.

    Obtained from :attr:`Sandbox.snapshots`. A snapshot belongs to the team and
    outlives the sandbox; :attr:`SandboxClient.snapshots` reads and deletes any
    of the team's, and :meth:`SandboxClient.fork` starts a new sandbox from
    one. Snapshots need the sandbox's name, so every call fails on a sandbox
    from :meth:`SandboxClient.sandbox_from_url`.
    """

    def __init__(self, context: SandboxContext) -> None:
        """Internal. Use :attr:`Sandbox.snapshots` instead.

        :meta private:
        """
        self._context = context

    def create(self, *, name: str | None = None) -> SnapshotInfo:
        """Capture the sandbox's current memory and filesystem as a snapshot.

        The sandbox keeps running unchanged. A team holds at most 20 snapshots
        and a sandbox at most 5. A sandbox that mounts a persistent volume
        cannot be snapshotted, and the server answers 409.

        Args:
            name: Name of the snapshot, unique among the sandbox's snapshots:
                lowercase letters, digits, and hyphens, starting and ending
                with a letter or digit, at most 63 characters. The server
                names it after its id when ``None``.
        """
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            snapshot = api.create_sandbox_instance_snapshot(
                sandbox_name=sandbox_name,
                params=baseten.client.managementapi.CreateSandboxInstanceSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
                request=baseten.client.managementapi.CreateSandboxSnapshotRequest(
                    **set_fields(name=name)
                ),
            )
        return snapshot_info_from_api(snapshot)

    def list(self) -> Iterator[SnapshotInfo]:
        """List the snapshots taken from the sandbox.

        A sandbox holds few enough that the server returns them all at once.
        Fails with a 404 when no sandbox has this name.
        """
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        # The endpoint takes no cursor and always answers one whole page.
        with self._context.control_api() as api:
            page = api.list_sandbox_instance_snapshots(
                sandbox_name=sandbox_name,
                params=baseten.client.managementapi.ListSandboxInstanceSnapshotsParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        for snapshot in page.items:
            yield snapshot_info_from_api(snapshot)

    def delete(self, *, id: str) -> None:
        """Delete one of the sandbox's snapshots for the whole team.

        As :meth:`SnapshotClient.delete`, but also by name. Sandboxes already
        forked from it keep running.

        Args:
            id: Identifier of the snapshot, or its name among the sandbox's
                snapshots.
        """
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            api.delete_sandbox_instance_snapshot(
                sandbox_name=sandbox_name,
                snapshot_id=id,
                params=baseten.client.managementapi.DeleteSandboxInstanceSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )

    def restore(self, *, id: str) -> SnapshotInfo:
        """Put the sandbox back in the state a snapshot holds, in place.

        The sandbox keeps its name, URL, and previews, and loses everything it
        did since the snapshot was taken. A stopped or archived sandbox cannot
        be restored, and the server answers 409. Returns the snapshot restored
        from, also when given by name, once the restore is requested, so check
        the sandbox's status before using it. To start a new sandbox from a
        snapshot instead, use :meth:`SandboxClient.fork`.

        Args:
            id: Identifier of the snapshot, or its name among the sandbox's
                snapshots. A snapshot of another sandbox of the team, taken in
                the same region, can be restored by its identifier.
        """
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            restored = api.restore_sandbox_instance_snapshot(
                sandbox_name=sandbox_name,
                snapshot_id=id,
                params=baseten.client.managementapi.RestoreSandboxInstanceSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return snapshot_info_from_api(restored)


class AsyncSandboxSnapshots:
    """Async form of :class:`SandboxSnapshots`."""

    def __init__(self, context: AsyncSandboxContext) -> None:
        """Internal. Use :attr:`AsyncSandbox.snapshots` instead.

        :meta private:
        """
        self._context = context

    async def create(self, *, name: str | None = None) -> SnapshotInfo:
        """Snapshot the sandbox. As :meth:`SandboxSnapshots.create`."""
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            snapshot = await api.create_sandbox_instance_snapshot(
                sandbox_name=sandbox_name,
                params=baseten.client.managementapi.CreateSandboxInstanceSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
                request=baseten.client.managementapi.CreateSandboxSnapshotRequest(
                    **set_fields(name=name)
                ),
            )
        return snapshot_info_from_api(snapshot)

    async def list(self) -> AsyncIterator[SnapshotInfo]:
        """List the sandbox's snapshots. As :meth:`SandboxSnapshots.list`."""
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            page = await api.list_sandbox_instance_snapshots(
                sandbox_name=sandbox_name,
                params=baseten.client.managementapi.ListSandboxInstanceSnapshotsParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        for snapshot in page.items:
            yield snapshot_info_from_api(snapshot)

    async def delete(self, *, id: str) -> None:
        """Delete one of the sandbox's snapshots. As :meth:`SandboxSnapshots.delete`."""
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            await api.delete_sandbox_instance_snapshot(
                sandbox_name=sandbox_name,
                snapshot_id=id,
                params=baseten.client.managementapi.DeleteSandboxInstanceSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )

    async def restore(self, *, id: str) -> SnapshotInfo:
        """Restore the sandbox from a snapshot. As :meth:`SandboxSnapshots.restore`."""
        sandbox_name = require_sandbox_name(self._context.name, "snapshots")
        with self._context.control_api() as api:
            restored = await api.restore_sandbox_instance_snapshot(
                sandbox_name=sandbox_name,
                snapshot_id=id,
                params=baseten.client.managementapi.RestoreSandboxInstanceSnapshotParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return snapshot_info_from_api(restored)


def snapshot_info_from_api(
    snapshot: baseten.client.managementapi.SandboxSnapshot,
) -> SnapshotInfo:
    """Convert the control plane's snapshot record."""
    return SnapshotInfo(
        id=snapshot.id,
        name=snapshot.name,
        sandbox_name=snapshot.sandbox_name,
        sandbox_deleted=bool(snapshot.sandbox_deleted),
        status=snapshot.status,
        region=snapshot.region,
        image=snapshot.image,
        memory=snapshot.memory,
        created_at=snapshot.created_at,
        created_by=snapshot.created_by,
    )


def _list_params(
    *, team_id: str | None, cursor: str | None, page_size: int | None
) -> baseten.client.managementapi.ListSandboxSnapshotsParams:
    """Build a team snapshot list page's query parameters."""
    return baseten.client.managementapi.ListSandboxSnapshotsParams(
        **set_fields(team_id=team_id, cursor=cursor, limit=page_size)
    )
