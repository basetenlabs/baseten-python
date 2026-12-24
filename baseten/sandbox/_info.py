from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal, TypeAlias

import baseten.client.managementapi
from baseten.sandbox._common import format_duration, parse_duration

SandboxStatus: TypeAlias = (
    Literal[
        "DEPLOYING",
        "DEPLOYED",
        "FAILED",
        "DEACTIVATING",
        "DEACTIVATED",
        "DELETING",
        "TERMINATED",
        "ARCHIVING",
        "ARCHIVED",
        "UNARCHIVING",
        "BUILDING",
        "UPLOADING",
    ]
    | str
)
"""Deployment status of a sandbox. Only ``DEPLOYED`` sandboxes run commands.

Other values may be added, so do not treat this list as exhaustive.
"""

SandboxExpirationAction: TypeAlias = Literal["DELETE"] | str
"""What an expiration policy does when met.

Other values may be added, so do not treat this list as exhaustive.
"""

SandboxPortProtocol: TypeAlias = Literal["HTTP", "TCP", "UDP", "TLS"] | str
"""Protocol of a sandbox port.

Other values may be added, so do not treat this list as exhaustive.
"""

SandboxNetworkFirewallRuleset: TypeAlias = Literal["default", "proxy"] | str
"""Firewall ruleset applied to a sandbox's outbound traffic.

``default`` applies no restriction. ``proxy`` allows outbound traffic only to
the platform proxy, plus DNS and the platform's own traffic, and requires
proxy settings. Other values may be added, so do not treat this list as
exhaustive.
"""


@dataclass(kw_only=True)
class SandboxEnvValue:
    """Value of an environment variable in a sandbox."""

    value: str

    secret: bool | None = None
    """Whether the value is a secret. Defaults to true.

    Secret values come back masked as ``"****"``.
    """


@dataclass(kw_only=True)
class SandboxExpirationPolicyIdle:
    """Expires a sandbox after a period without activity."""

    after: timedelta
    """How long the sandbox may go without activity."""

    action: SandboxExpirationAction | None = None
    """What happens when the policy is met. ``DELETE`` when unset."""


@dataclass(kw_only=True)
class SandboxExpirationPolicyMaxAge:
    """Expires a sandbox a period after its creation, regardless of activity."""

    after: timedelta
    """How long after creation the sandbox expires."""

    action: SandboxExpirationAction | None = None
    """What happens when the policy is met. ``DELETE`` when unset."""


@dataclass(kw_only=True)
class SandboxExpirationPolicyDate:
    """Expires a sandbox at a fixed time."""

    at: datetime
    """When the sandbox expires. Must be timezone-aware."""

    action: SandboxExpirationAction | None = None
    """What happens when the policy is met. ``DELETE`` when unset."""


@dataclass(kw_only=True)
class SandboxExpirationPolicyUnknown:
    """An expiration policy of a kind this SDK does not know.

    Kept as the server sent it, and sent back unchanged when given in a
    lifecycle, so updating a sandbox does not lose it.
    """

    type: str | None
    """The policy's type, when the server sent one as a string."""

    raw: dict[str, Any]
    """The policy exactly as the server sent it."""


SandboxExpirationPolicy: TypeAlias = (
    SandboxExpirationPolicyIdle
    | SandboxExpirationPolicyMaxAge
    | SandboxExpirationPolicyDate
    | SandboxExpirationPolicyUnknown
)
"""A condition for acting on a sandbox automatically.

Durations the server reports in days or weeks convert at 24 hours per day.
"""


@dataclass(kw_only=True)
class SandboxLifecycle:
    """When a sandbox is deleted automatically, and how long its record stays after."""

    expiration_policies: Sequence[SandboxExpirationPolicy] | None = None
    """Conditions for deleting the sandbox. Whichever is met first applies.

    Replaces all previous policies when updated.
    """

    terminated_retention: timedelta | None = None
    """How long the record stays after the sandbox terminates, for log access.

    The server defaults to 5 minutes.
    """


@dataclass(kw_only=True)
class SandboxPort:
    """A port the sandbox exposes."""

    target: int
    """Port number in the sandbox, 1 to 65535."""

    name: str | None = None

    protocol: SandboxPortProtocol | None = None


@dataclass(kw_only=True)
class SandboxFileSystemOptions:
    """Filesystem configuration of a sandbox, fixed at creation.

    The filesystem is held in memory, so files written count against the
    sandbox's memory.
    """

    max_memory_usage: str | int | None = None
    """Maximum memory the filesystem can use.

    A percentage of the sandbox's memory such as ``"80%"``, a size such as
    ``"2Gi"``, or a number of megabytes. The server defaults to 80%.
    """


@dataclass(kw_only=True)
class SandboxVolumeMount:
    """A persistent volume mounted in a sandbox, fixed at creation."""

    name: str
    """Name of the volume."""

    mount_path: str
    """Absolute path the volume is mounted at."""

    read_only: bool = False
    """Whether the volume is mounted read-only."""


@dataclass(kw_only=True)
class SandboxNetworkFirewall:
    """Firewall on a sandbox's outbound traffic, enforced on the host.

    Processes that ignore the proxy settings cannot bypass it.
    """

    rulesets: Sequence[SandboxNetworkFirewallRuleset] | None = None
    """Rulesets to apply, at least one when set."""


@dataclass(kw_only=True)
class SandboxNetworkProxyRoutingRule:
    """Headers and body fields the proxy injects into requests to some destinations.

    Header and body values may reference this rule's secrets as
    ``{{SECRET:name}}``.
    """

    destinations: Sequence[str]
    """Destination domains the rule applies to. ``["*"]`` matches all."""

    headers: Mapping[str, str] = field(default_factory=dict)
    """Headers to inject, by name."""

    body: Mapping[str, str] = field(default_factory=dict)
    """Body fields to inject, by name."""

    secrets: Mapping[str, str] = field(default_factory=dict, repr=False)
    """Secret values, by name, for headers and body to reference.

    Write-only: the API never returns them, so they are always empty in a
    :class:`SandboxInfo`, even when the rule has secrets.
    """


@dataclass(kw_only=True)
class SandboxNetworkProxy:
    """Routing of a sandbox's HTTP traffic through the platform proxy.

    The domain filters apply only to traffic that goes through the proxy, which
    a process can avoid by ignoring the proxy environment variables. To enforce
    them on every process, also set the ``proxy`` firewall ruleset.
    """

    allowed_domains: Sequence[str] = field(default_factory=list)
    """When not empty, only these domains are reachable through the proxy.

    Supports wildcards such as ``*.example.com``.
    """

    forbidden_domains: Sequence[str] = field(default_factory=list)
    """Domains not reachable through the proxy.

    Supports wildcards. Cannot be combined with *allowed_domains*.
    """

    bypass: Sequence[str] = field(default_factory=list)
    """Domains reached directly rather than through the proxy.

    Supports wildcards. Localhost, private ranges, ``.local`` and
    ``.internal`` always bypass it. Do not combine with the ``proxy`` firewall
    ruleset, which blocks direct connections to these domains.
    """

    routing: Sequence[SandboxNetworkProxyRoutingRule] = field(default_factory=list)
    """Headers and body fields injected per destination."""


@dataclass(kw_only=True)
class SandboxNetwork:
    """Network configuration of a sandbox, fixed at creation.

    Creating a sandbox with a network requires the sandbox network feature
    for the team; without it, creation raises :class:`SandboxAPIError` with
    status 403.

    To let a sandbox reach only one API, with a key it never sees::

        client.create(
            network=SandboxNetwork(
                firewall=SandboxNetworkFirewall(rulesets=["proxy"]),
                proxy=SandboxNetworkProxy(
                    allowed_domains=["api.example.com"],
                    routing=[
                        SandboxNetworkProxyRoutingRule(
                            destinations=["api.example.com"],
                            headers={"Authorization": "Bearer {{SECRET:key}}"},
                            secrets={"key": "my-api-key"},
                        )
                    ],
                ),
            )
        )
    """

    firewall: SandboxNetworkFirewall | None = None

    proxy: SandboxNetworkProxy | None = None


@dataclass(kw_only=True)
class SandboxInfo:
    """A sandbox as last reported by the control plane."""

    name: str
    """Unique name of the sandbox, assigned by the server when not given at creation."""

    url: str
    """Base URL of the sandbox's execution API."""

    status: SandboxStatus

    image: str | None
    """Image reference, including its tag."""

    memory: int | None
    """Memory in megabytes."""

    cpu: int | None
    """Number of vCPUs the sandbox runs with."""

    region: str | None

    envs: dict[str, SandboxEnvValue]
    """Environment variables, by name.

    Secret values are masked, so passing these back to an update overwrites
    their real values with the masks.
    """

    labels: dict[str, str]

    external_id: str | None
    """Caller-owned identifier for external lookups."""

    lifecycle: SandboxLifecycle | None

    ports: list[SandboxPort]

    filesystem: SandboxFileSystemOptions | None

    volumes: list[SandboxVolumeMount]
    """Persistent volumes mounted in the sandbox."""

    network: SandboxNetwork | None
    """Network configuration, without the routing rules' secrets."""

    created_at: datetime

    updated_at: datetime | None

    created_by: str | None

    updated_by: str | None

    last_used_at: datetime | None

    expires_in: timedelta | None
    """Time left before automatic deletion, when expiration is configured."""


def sandbox_info_from_api(sandbox: baseten.client.managementapi.Sandbox) -> SandboxInfo:
    """Convert the control plane's sandbox record."""
    return SandboxInfo(
        name=sandbox.name,
        url=str(sandbox.url),
        status=sandbox.status,
        image=sandbox.image,
        memory=sandbox.memory,
        cpu=sandbox.cpu,
        region=sandbox.region,
        envs=envs_from_api(sandbox.envs),
        labels=dict(sandbox.labels or {}),
        external_id=sandbox.external_id,
        lifecycle=None
        if sandbox.lifecycle is None
        else _lifecycle_from_api(sandbox.lifecycle),
        ports=ports_from_api(sandbox.ports),
        filesystem=None
        if sandbox.filesystem is None
        else SandboxFileSystemOptions(
            max_memory_usage=sandbox.filesystem.max_memory_usage
        ),
        volumes=[
            SandboxVolumeMount(
                name=volume.name,
                mount_path=volume.mount_path,
                read_only=volume.read_only,
            )
            for volume in sandbox.volumes or []
        ],
        network=None if sandbox.network is None else _network_from_api(sandbox.network),
        created_at=sandbox.created_at,
        updated_at=sandbox.updated_at,
        created_by=sandbox.created_by,
        updated_by=sandbox.updated_by,
        last_used_at=sandbox.last_used_at,
        expires_in=None
        if sandbox.expires_in is None
        else timedelta(seconds=sandbox.expires_in),
    )


def ports_from_api(
    ports: Sequence[baseten.client.managementapi.SandboxPort] | None,
) -> list[SandboxPort]:
    """Convert the control plane's ports, ``None`` meaning none."""
    return [
        SandboxPort(target=port.target, name=port.name, protocol=port.protocol)
        for port in ports or []
    ]


def envs_to_api(
    envs: Mapping[str, SandboxEnvValue],
) -> list[baseten.client.managementapi.SandboxEnv]:
    """Convert environment variables to the control plane's form."""
    return [
        baseten.client.managementapi.SandboxEnv(
            **set_fields(name=name, value=env.value, secret=env.secret)
        )
        for name, env in envs.items()
    ]


def lifecycle_to_api(
    lifecycle: SandboxLifecycle,
) -> baseten.client.managementapi.SandboxLifecycle:
    """Convert a lifecycle to the control plane's form."""
    return baseten.client.managementapi.SandboxLifecycle(
        **set_fields(
            expiration_policies=None
            if lifecycle.expiration_policies is None
            else [_policy_to_api(policy) for policy in lifecycle.expiration_policies],
            terminated_retention=None
            if lifecycle.terminated_retention is None
            else format_duration(lifecycle.terminated_retention),
        )
    )


def ports_to_api(
    ports: Sequence[SandboxPort],
) -> list[baseten.client.managementapi.SandboxPort]:
    """Convert ports to the control plane's form."""
    return [
        baseten.client.managementapi.SandboxPort(
            **set_fields(target=port.target, name=port.name, protocol=port.protocol)
        )
        for port in ports
    ]


def filesystem_to_api(
    filesystem: SandboxFileSystemOptions,
) -> baseten.client.managementapi.SandboxFilesystem:
    """Convert a filesystem configuration to the control plane's form."""
    return baseten.client.managementapi.SandboxFilesystem(
        **set_fields(max_memory_usage=filesystem.max_memory_usage)
    )


def volumes_to_api(
    volumes: Sequence[SandboxVolumeMount],
) -> list[baseten.client.managementapi.SandboxVolumeAttachment]:
    """Convert volume mounts to the control plane's form."""
    return [
        baseten.client.managementapi.SandboxVolumeAttachment(
            name=volume.name,
            mount_path=volume.mount_path,
            read_only=volume.read_only,
        )
        for volume in volumes
    ]


def network_to_api(
    network: SandboxNetwork,
) -> baseten.client.managementapi.SandboxNetwork:
    """Convert a network configuration to the control plane's form."""
    firewall = network.firewall
    proxy = network.proxy
    return baseten.client.managementapi.SandboxNetwork(
        **set_fields(
            firewall=None
            if firewall is None
            else baseten.client.managementapi.SandboxFirewallConfig(
                **set_fields(
                    rulesets=None
                    if firewall.rulesets is None
                    else list(firewall.rulesets)
                )
            ),
            proxy=None if proxy is None else _proxy_to_api(proxy),
        )
    )


def set_fields(**fields: Any) -> dict[str, Any]:
    """Return the fields that are not ``None``.

    Passing only these to a generated model leaves the rest unset, so they are
    left out of the request rather than sent as null or as the model's default.
    """
    return {name: value for name, value in fields.items() if value is not None}


def _policy_to_api(
    policy: SandboxExpirationPolicy,
) -> (
    baseten.client.managementapi.SandboxTTLIdleExpirationPolicy
    | baseten.client.managementapi.SandboxTTLMaxAgeExpirationPolicy
    | baseten.client.managementapi.SandboxDateExpirationPolicy
    | dict[str, Any]
):
    """Convert an expiration policy to the control plane's form."""
    if isinstance(policy, SandboxExpirationPolicyUnknown):
        return policy.raw
    action = "DELETE" if policy.action is None else policy.action
    match policy:
        case SandboxExpirationPolicyIdle():
            return baseten.client.managementapi.SandboxTTLIdleExpirationPolicy(
                type="TTL_IDLE", action=action, value=format_duration(policy.after)
            )
        case SandboxExpirationPolicyMaxAge():
            return baseten.client.managementapi.SandboxTTLMaxAgeExpirationPolicy(
                type="TTL_MAX_AGE", action=action, value=format_duration(policy.after)
            )
        case SandboxExpirationPolicyDate():
            return baseten.client.managementapi.SandboxDateExpirationPolicy(
                type="DATE", action=action, value=policy.at
            )


def _proxy_to_api(
    proxy: SandboxNetworkProxy,
) -> baseten.client.managementapi.SandboxProxyConfig:
    # The API treats an empty collection as an absent one.
    return baseten.client.managementapi.SandboxProxyConfig(
        **set_fields(
            allowed_domains=list(proxy.allowed_domains) or None,
            forbidden_domains=list(proxy.forbidden_domains) or None,
            bypass=list(proxy.bypass) or None,
            routing=[
                baseten.client.managementapi.SandboxProxyTarget(
                    **set_fields(
                        destinations=list(rule.destinations),
                        headers=dict(rule.headers) or None,
                        body=dict(rule.body) or None,
                        secrets=dict(rule.secrets) or None,
                    )
                )
                for rule in proxy.routing
            ]
            or None,
        )
    )


def _network_from_api(
    network: baseten.client.managementapi.SandboxNetwork,
) -> SandboxNetwork:
    firewall = network.firewall
    proxy = network.proxy
    return SandboxNetwork(
        firewall=None
        if firewall is None
        else SandboxNetworkFirewall(
            rulesets=None if firewall.rulesets is None else list(firewall.rulesets)
        ),
        proxy=None
        if proxy is None
        else SandboxNetworkProxy(
            allowed_domains=list(proxy.allowed_domains or []),
            forbidden_domains=list(proxy.forbidden_domains or []),
            bypass=list(proxy.bypass or []),
            routing=[
                SandboxNetworkProxyRoutingRule(
                    destinations=list(rule.destinations or []),
                    headers=dict(rule.headers or {}),
                    body=dict(rule.body or {}),
                    secrets=dict(rule.secrets or {}),
                )
                for rule in proxy.routing or []
            ],
        ),
    )


def _lifecycle_from_api(
    lifecycle: baseten.client.managementapi.SandboxLifecycle,
) -> SandboxLifecycle:
    retention = lifecycle.terminated_retention
    return SandboxLifecycle(
        expiration_policies=None
        if lifecycle.expiration_policies is None
        else [_policy_from_api(policy) for policy in lifecycle.expiration_policies],
        terminated_retention=None
        if retention is None
        else parse_duration(retention, "lifecycle terminated retention"),
    )


def _policy_from_api(
    policy: baseten.client.managementapi.SandboxTTLIdleExpirationPolicy
    | baseten.client.managementapi.SandboxTTLMaxAgeExpirationPolicy
    | baseten.client.managementapi.SandboxDateExpirationPolicy
    | dict[str, Any],
) -> SandboxExpirationPolicy:
    match policy:
        case baseten.client.managementapi.SandboxTTLIdleExpirationPolicy():
            return SandboxExpirationPolicyIdle(
                after=parse_duration(policy.value, "TTL_IDLE expiration policy"),
                action=policy.action,
            )
        case baseten.client.managementapi.SandboxTTLMaxAgeExpirationPolicy():
            return SandboxExpirationPolicyMaxAge(
                after=parse_duration(policy.value, "TTL_MAX_AGE expiration policy"),
                action=policy.action,
            )
        case baseten.client.managementapi.SandboxDateExpirationPolicy():
            return SandboxExpirationPolicyDate(at=policy.value, action=policy.action)
        case _:
            policy_type = policy.get("type")
            return SandboxExpirationPolicyUnknown(
                type=policy_type if isinstance(policy_type, str) else None,
                raw=dict(policy),
            )


def envs_from_api(
    envs: list[baseten.client.managementapi.SandboxEnv] | None,
) -> dict[str, SandboxEnvValue]:
    """Convert the control plane's environment variables, ``None`` meaning none."""
    result: dict[str, SandboxEnvValue] = {}
    for env in envs or []:
        if env.name is None:
            continue
        result[env.name] = SandboxEnvValue(
            value="" if env.value is None else env.value, secret=env.secret
        )
    return result
