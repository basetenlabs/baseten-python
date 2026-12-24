"""Create and work with Baseten sandboxes.

Create one :class:`SandboxClient` up front and reuse it, then create a sandbox
and run a command in it::

    from baseten.sandbox import SandboxClient

    with SandboxClient(api_key="my-api-key") as client:
        sandbox = client.create()
        process = sandbox.process.exec(
            command="echo hello", wait_for_completion=True
        )
        print(process.stdout)

:class:`AsyncSandboxClient` is the same for async code. HTTP/2 is used when the
``h2`` package is installed, which is recommended: ``pip install
"httpx[http2]"``.
"""

from baseten.sandbox._auth import (
    AsyncSandboxTokenProvider,
    SandboxTokenProvider,
    SandboxTokenProviderContext,
)
from baseten.sandbox._client import (
    AsyncSandboxClient,
    AsyncSandboxCreateResult,
    SandboxClient,
    SandboxClientOptions,
    SandboxCreateResult,
)
from baseten.sandbox._common import AsyncSandboxStream, SandboxStream
from baseten.sandbox._drives import (
    AsyncSandboxDrives,
    SandboxDriveMount,
    SandboxDrives,
)
from baseten.sandbox._errors import (
    ImageBuildError,
    ImageUploadError,
    SandboxAPIError,
    SandboxError,
    SandboxGatewayError,
    SandboxProcessWaitTimeoutError,
    SandboxWebhookError,
)
from baseten.sandbox._fs import (
    AsyncSandboxFileSystem,
    SandboxFileSystem,
    SandboxFileSystemCopyError,
    SandboxFileSystemDirectory,
    SandboxFileSystemEntryType,
    SandboxFileSystemFileInfo,
    SandboxFileSystemFindMatch,
    SandboxFileSystemFindResult,
    SandboxFileSystemGrepMatch,
    SandboxFileSystemGrepResult,
    SandboxFileSystemSubdirectoryInfo,
    SandboxFileSystemWatchEvent,
    SandboxFileSystemWatchOp,
)
from baseten.sandbox._images import (
    AsyncImageClient,
    ImageCleanupProgress,
    ImageCleanupResult,
    ImageClient,
    ImageInfo,
    ImageLibraryInfo,
    ImageLibraryVolume,
    ImageLogLine,
    ImageSort,
    ImageStatus,
    ImageTagInfo,
    ImageTagSort,
)
from baseten.sandbox._images_builder import ImageBuilder
from baseten.sandbox._images_ignore import (
    AsyncImageIgnoreFileFunc,
    AsyncImageIgnoreFileProcessor,
    ImageIgnoreFileFunc,
    ImageIgnoreFileOptions,
    ImageIgnoreFileProcessor,
    ImageIgnoreFileProcessorOptions,
    default_image_ignore_file,
)
from baseten.sandbox._info import (
    SandboxEnvValue,
    SandboxExpirationAction,
    SandboxExpirationPolicy,
    SandboxExpirationPolicyDate,
    SandboxExpirationPolicyIdle,
    SandboxExpirationPolicyMaxAge,
    SandboxExpirationPolicyUnknown,
    SandboxFileSystemOptions,
    SandboxInfo,
    SandboxLifecycle,
    SandboxNetwork,
    SandboxNetworkFirewall,
    SandboxNetworkFirewallRuleset,
    SandboxNetworkProxy,
    SandboxNetworkProxyRoutingRule,
    SandboxPort,
    SandboxPortProtocol,
    SandboxStatus,
    SandboxVolumeMount,
)
from baseten.sandbox._previews import (
    AsyncSandboxPreviews,
    SandboxPreviewInfo,
    SandboxPreviews,
    SandboxPreviewStatus,
    SandboxPreviewTokenInfo,
)
from baseten.sandbox._process import (
    AsyncSandboxProcess,
    SandboxProcess,
    SandboxProcessExecEvent,
    SandboxProcessExecEventExit,
    SandboxProcessExecEventOutput,
    SandboxProcessInfo,
    SandboxProcessLogLine,
    SandboxProcessLogs,
    SandboxProcessStatus,
)
from baseten.sandbox._retry import SandboxRetryOptions
from baseten.sandbox._sandbox import AsyncSandbox, Sandbox
from baseten.sandbox._schedules import (
    AsyncSandboxSchedules,
    SandboxScheduleExecutionInfo,
    SandboxScheduleExecutionStatus,
    SandboxScheduleInfo,
    SandboxScheduleInput,
    SandboxSchedules,
    SandboxScheduleTrigger,
    SandboxScheduleTriggerAt,
    SandboxScheduleTriggerCron,
    SandboxScheduleTriggerSleep,
    SandboxScheduleTriggerUnknown,
)
from baseten.sandbox._snapshots import (
    AsyncSandboxSnapshots,
    AsyncSnapshotClient,
    SandboxSnapshots,
    SnapshotClient,
    SnapshotInfo,
    SnapshotStatus,
)
from baseten.sandbox._volumes import (
    AsyncVolumeClient,
    VolumeClient,
    VolumeInfo,
    VolumeStatus,
)
from baseten.sandbox._webhooks import (
    SANDBOX_WEBHOOK_SIGNATURE_HEADER,
    sign_process_webhook_event,
    verify_process_webhook_event,
)

__all__ = [
    "SANDBOX_WEBHOOK_SIGNATURE_HEADER",
    "AsyncImageClient",
    "AsyncImageIgnoreFileFunc",
    "AsyncImageIgnoreFileProcessor",
    "AsyncSandbox",
    "AsyncSandboxClient",
    "AsyncSandboxCreateResult",
    "AsyncSandboxDrives",
    "AsyncSandboxFileSystem",
    "AsyncSandboxPreviews",
    "AsyncSandboxProcess",
    "AsyncSandboxSchedules",
    "AsyncSandboxSnapshots",
    "AsyncSandboxStream",
    "AsyncSandboxTokenProvider",
    "AsyncSnapshotClient",
    "AsyncVolumeClient",
    "ImageBuildError",
    "ImageBuilder",
    "ImageCleanupProgress",
    "ImageCleanupResult",
    "ImageClient",
    "ImageIgnoreFileFunc",
    "ImageIgnoreFileOptions",
    "ImageIgnoreFileProcessor",
    "ImageIgnoreFileProcessorOptions",
    "ImageInfo",
    "ImageLibraryInfo",
    "ImageLibraryVolume",
    "ImageLogLine",
    "ImageSort",
    "ImageStatus",
    "ImageTagInfo",
    "ImageTagSort",
    "ImageUploadError",
    "Sandbox",
    "SandboxAPIError",
    "SandboxClient",
    "SandboxClientOptions",
    "SandboxCreateResult",
    "SandboxDriveMount",
    "SandboxDrives",
    "SandboxEnvValue",
    "SandboxError",
    "SandboxExpirationAction",
    "SandboxExpirationPolicy",
    "SandboxExpirationPolicyDate",
    "SandboxExpirationPolicyIdle",
    "SandboxExpirationPolicyMaxAge",
    "SandboxExpirationPolicyUnknown",
    "SandboxFileSystem",
    "SandboxFileSystemCopyError",
    "SandboxFileSystemDirectory",
    "SandboxFileSystemEntryType",
    "SandboxFileSystemFileInfo",
    "SandboxFileSystemFindMatch",
    "SandboxFileSystemFindResult",
    "SandboxFileSystemGrepMatch",
    "SandboxFileSystemGrepResult",
    "SandboxFileSystemOptions",
    "SandboxFileSystemSubdirectoryInfo",
    "SandboxFileSystemWatchEvent",
    "SandboxFileSystemWatchOp",
    "SandboxGatewayError",
    "SandboxInfo",
    "SandboxLifecycle",
    "SandboxNetwork",
    "SandboxNetworkFirewall",
    "SandboxNetworkFirewallRuleset",
    "SandboxNetworkProxy",
    "SandboxNetworkProxyRoutingRule",
    "SandboxPort",
    "SandboxPortProtocol",
    "SandboxPreviewInfo",
    "SandboxPreviewStatus",
    "SandboxPreviewTokenInfo",
    "SandboxPreviews",
    "SandboxProcess",
    "SandboxProcessExecEvent",
    "SandboxProcessExecEventExit",
    "SandboxProcessExecEventOutput",
    "SandboxProcessInfo",
    "SandboxProcessLogLine",
    "SandboxProcessLogs",
    "SandboxProcessStatus",
    "SandboxProcessWaitTimeoutError",
    "SandboxRetryOptions",
    "SandboxScheduleExecutionInfo",
    "SandboxScheduleExecutionStatus",
    "SandboxScheduleInfo",
    "SandboxScheduleInput",
    "SandboxScheduleTrigger",
    "SandboxScheduleTriggerAt",
    "SandboxScheduleTriggerCron",
    "SandboxScheduleTriggerSleep",
    "SandboxScheduleTriggerUnknown",
    "SandboxSchedules",
    "SandboxSnapshots",
    "SandboxStatus",
    "SandboxStream",
    "SandboxTokenProvider",
    "SandboxTokenProviderContext",
    "SandboxVolumeMount",
    "SandboxWebhookError",
    "SnapshotClient",
    "SnapshotInfo",
    "SnapshotStatus",
    "VolumeClient",
    "VolumeInfo",
    "VolumeStatus",
    "default_image_ignore_file",
    "sign_process_webhook_event",
    "verify_process_webhook_event",
]
