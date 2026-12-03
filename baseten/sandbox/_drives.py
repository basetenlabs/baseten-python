from __future__ import annotations

from dataclasses import dataclass

import baseten.client.sandboxapi
from baseten.sandbox._common import AsyncSandboxContext, SandboxContext
from baseten.sandbox._errors import SandboxError
from baseten.sandbox._info import set_fields


@dataclass(kw_only=True)
class SandboxDriveMount:
    """A drive mounted in a sandbox."""

    drive_name: str
    """Name of the mounted drive."""

    drive_path: str
    """Folder of the drive that is mounted, ``"/"`` for the whole drive."""

    mount_path: str
    """Where the drive is mounted in the sandbox."""

    read_only: bool
    """Whether the mount is read-only."""


class SandboxDrives:
    """Mounts drives in a running sandbox.

    Drives are created and managed with :attr:`baseten.client.ManagementClient.drives`.
    Obtained from :attr:`Sandbox.drives`.

    Drives are in pre-release and may change.
    """

    def __init__(self, context: SandboxContext) -> None:
        """Internal. Obtained from :attr:`Sandbox.drives`.

        :meta private:
        """
        self._context = context

    def mount(
        self,
        *,
        name: str,
        mount_path: str,
        drive_path: str | None = None,
        read_only: bool | None = None,
    ) -> SandboxDriveMount:
        """Mount a drive in the sandbox.

        The mount lasts until it is unmounted, and survives standby.

        Args:
            name: Name of the drive to mount, in the sandbox's region.
            mount_path: Absolute path in the sandbox to mount the drive at,
                such as ``"/mnt/data"``.
            drive_path: Folder of the drive to mount. ``None`` mounts the whole
                drive.
            read_only: Whether to mount the drive read-only.
        """
        # Not retried, since a repeat of a mount whose response was lost would
        # fail for a path that is already mounted.
        with self._context.api() as api:
            mounted = api.post_drives_mount(
                request=_mount_request(
                    name=name,
                    mount_path=mount_path,
                    drive_path=drive_path,
                    read_only=read_only,
                )
            )
        return _mounted(mounted, name=name, mount_path=mount_path)

    def unmount(self, *, mount_path: str) -> None:
        """Unmount a drive from the sandbox. The drive and its data are kept.

        Args:
            mount_path: Path in the sandbox the drive is mounted at.
        """
        # Not retried, since a repeat of an unmount whose response was lost
        # would fail for a path that is no longer mounted.
        with self._context.api() as api:
            unmounted = api.delete_drives_mount(mount_path=mount_path)
        _check_unmounted(unmounted, mount_path=mount_path)

    def list_mounts(self) -> list[SandboxDriveMount]:
        """List the drives mounted in the sandbox.

        The sandbox's record does not report its mounts, so this is the only
        way to find them.
        """
        listed = self._context.call_read(lambda api: api.get_drives_mount())
        return [_mount(mount) for mount in listed.mounts or []]


class AsyncSandboxDrives:
    """Async form of :class:`SandboxDrives`."""

    def __init__(self, context: AsyncSandboxContext) -> None:
        """Internal. Obtained from :attr:`AsyncSandbox.drives`.

        :meta private:
        """
        self._context = context

    async def mount(
        self,
        *,
        name: str,
        mount_path: str,
        drive_path: str | None = None,
        read_only: bool | None = None,
    ) -> SandboxDriveMount:
        """Mount a drive in the sandbox. As :meth:`SandboxDrives.mount`."""
        with self._context.api() as api:
            mounted = await api.post_drives_mount(
                request=_mount_request(
                    name=name,
                    mount_path=mount_path,
                    drive_path=drive_path,
                    read_only=read_only,
                )
            )
        return _mounted(mounted, name=name, mount_path=mount_path)

    async def unmount(self, *, mount_path: str) -> None:
        """Unmount a drive from the sandbox. As :meth:`SandboxDrives.unmount`."""
        with self._context.api() as api:
            unmounted = await api.delete_drives_mount(mount_path=mount_path)
        _check_unmounted(unmounted, mount_path=mount_path)

    async def list_mounts(self) -> list[SandboxDriveMount]:
        """List the drives mounted in the sandbox. As :meth:`SandboxDrives.list_mounts`."""
        listed = await self._context.call_read(lambda api: api.get_drives_mount())
        return [_mount(mount) for mount in listed.mounts or []]


def _mount_request(
    *, name: str, mount_path: str, drive_path: str | None, read_only: bool | None
) -> baseten.client.sandboxapi.DriveMountRequest:
    """Build a mount request."""
    return baseten.client.sandboxapi.DriveMountRequest(
        driveName=name,
        mountPath=mount_path,
        **set_fields(drivePath=drive_path, readOnly=read_only),
    )


def _mounted(
    mounted: baseten.client.sandboxapi.DriveMountResponse, *, name: str, mount_path: str
) -> SandboxDriveMount:
    """Convert a mount response, raising when it reports failure."""
    if mounted.success is False:
        raise SandboxError(
            f"mounting drive {name} at {mount_path} failed: {mounted.message or ''}"
        )
    return SandboxDriveMount(
        drive_name=mounted.driveName or "",
        drive_path=mounted.drivePath or "",
        mount_path=mounted.mountPath or "",
        read_only=bool(mounted.readOnly),
    )


def _check_unmounted(
    unmounted: baseten.client.sandboxapi.DriveUnmountResponse, *, mount_path: str
) -> None:
    """Raise when an unmount response reports failure."""
    if unmounted.success is False:
        raise SandboxError(
            f"unmounting the drive at {mount_path} failed: {unmounted.message or ''}"
        )


def _mount(mount: baseten.client.sandboxapi.DriveMountInfo) -> SandboxDriveMount:
    """Convert a listed mount."""
    return SandboxDriveMount(
        drive_name=mount.driveName or "",
        drive_path=mount.drivePath or "",
        mount_path=mount.mountPath or "",
        read_only=bool(mount.readOnly),
    )
