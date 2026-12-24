from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, TypeAlias

import baseten.client.managementapi
from baseten.sandbox._common import (
    AsyncSandboxContext,
    SandboxContext,
    format_duration,
    paginate,
    paginate_async,
    parse_duration,
    parse_timestamp,
    require_sandbox_name,
)
from baseten.sandbox._info import (
    SandboxEnvValue,
    envs_from_api,
    envs_to_api,
    set_fields,
)

SandboxScheduleExecutionStatus: TypeAlias = Literal["SUCCEEDED", "FAILED"] | str
"""Whether the sandbox accepted a scheduled command, not whether the command succeeded.

Other values may be added, so do not treat this list as exhaustive.
"""


@dataclass(kw_only=True)
class SandboxScheduleTriggerCron:
    """Runs repeatedly, on a cron expression in UTC."""

    expression: str
    """5-field cron expression in UTC, such as ``"0 8 * * 1-5"``."""


@dataclass(kw_only=True)
class SandboxScheduleTriggerAt:
    """Runs once, at a future time."""

    at: datetime
    """When the schedule runs. Must be timezone-aware."""


@dataclass(kw_only=True)
class SandboxScheduleTriggerSleep:
    """Runs once, a delay after the schedule is created or updated.

    Stored as the time it resolves to, so it reads back as
    :class:`SandboxScheduleTriggerAt`.
    """

    after: timedelta
    """How long after the request the schedule runs, rounded to whole milliseconds."""


@dataclass(kw_only=True)
class SandboxScheduleTriggerUnknown:
    """A trigger of a type this SDK does not know, which a newer server can send.

    It can be read but not sent back in a create or update.
    """

    type: str
    """The type the server sent."""

    value: str
    """The trigger's value as the server sent it."""


SandboxScheduleTrigger: TypeAlias = (
    SandboxScheduleTriggerCron | SandboxScheduleTriggerAt | SandboxScheduleTriggerSleep
)
"""When a schedule runs its command."""


@dataclass(kw_only=True)
class SandboxScheduleInput:
    """The command a schedule runs in the sandbox."""

    command: str
    """Shell command to run."""

    name: str | None = None
    """Name of the process each run starts, suffixed with the run's id.

    The server defaults it to the schedule's id.
    """

    envs: Mapping[str, SandboxEnvValue] | None = None
    """Environment variables of the process, by name.

    Every value is stored encrypted and comes back as ``"****"`` with
    ``secret`` true, whatever ``secret`` was sent. In an update, a variable
    sent back as ``"****"`` keeps its stored value.
    """

    working_dir: str | None = None
    """Directory to run the command in."""

    keep_alive: bool | None = None
    """Keep the sandbox from going on standby while the process runs.

    The server defaults to true.
    """

    timeout: timedelta | None = None
    """How long until the process is killed, rounded up to whole seconds.

    Zero means never. The server defaults to 600 seconds.
    """


@dataclass(kw_only=True)
class SandboxScheduleInfo:
    """A command that runs in a sandbox on a schedule, as last reported by the control plane."""

    id: str
    """Identifier of the schedule, unique in its sandbox."""

    sandbox_name: str
    """Name of the sandbox the schedule runs in."""

    trigger: SandboxScheduleTrigger | SandboxScheduleTriggerUnknown

    input: SandboxScheduleInput
    """The command the schedule runs.

    Environment variable values come back masked; sending a masked value back
    in :meth:`SandboxSchedules.update` keeps the stored one.
    """

    max_executions_retained: int | None
    """How many past executions of this schedule are kept and listed.

    It does not limit how many times the schedule runs.
    """

    created_at: datetime | None

    updated_at: datetime | None

    created_by: str | None
    """Who created the schedule."""

    updated_by: str | None
    """Who last created or changed the schedule."""


@dataclass(kw_only=True)
class SandboxScheduleExecutionInfo:
    """One run of a schedule."""

    id: str
    """Identifier of the run, unique in its schedule."""

    schedule_id: str
    """Schedule the run belongs to."""

    sandbox_name: str
    """Sandbox the command ran in."""

    status: SandboxScheduleExecutionStatus

    status_code: int | None
    """HTTP status the sandbox answered when the command was submitted.

    0 when it could not be reached.
    """

    executed_at: datetime | None
    """When the command was submitted."""

    process_name: str | None
    """Name of the process the run started.

    Read its outcome with :meth:`SandboxProcess.get` or
    :meth:`SandboxProcess.logs`.
    """

    error: str | None
    """Why the command was not accepted. ``None`` when it was."""

    timeout: timedelta | None
    """How long until the run's process is killed. Zero or ``None`` when never."""


class SandboxSchedules:
    """Commands the platform runs in a sandbox on a schedule.

    Repeatedly on a cron expression, or once at a time or after a delay. The
    sandbox is started if it is on standby. Obtained from
    :attr:`Sandbox.schedules`. Schedules need the sandbox's name, so every call
    fails on a sandbox from :meth:`SandboxClient.sandbox_from_url`.
    """

    def __init__(self, context: SandboxContext) -> None:
        """Internal. Use :attr:`Sandbox.schedules` instead.

        :meta private:
        """
        self._context = context

    def create(
        self,
        *,
        trigger: SandboxScheduleTrigger,
        input: SandboxScheduleInput,
        max_executions_retained: int | None = None,
    ) -> SandboxScheduleInfo:
        """Create a schedule.

        A one-time schedule is removed once it has run, and its executions stay
        listed. A sandbox holds at most 100 schedules.

        Args:
            trigger: When the schedule runs.
            input: The command it runs.
            max_executions_retained: How many past executions are kept and
                listed, from 1 to 1000; recording a new run beyond it deletes
                the oldest. It does not limit how many times the schedule
                runs. The server defaults to 100, which suits most schedules.
        """
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        request = _create_request(
            trigger=trigger,
            input=input,
            max_executions_retained=max_executions_retained,
        )
        with self._context.control_api() as api:
            schedule = api.create_sandbox_schedule(
                sandbox_name=sandbox_name,
                params=baseten.client.managementapi.CreateSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
                request=request,
            )
        return _schedule_info_from_api(schedule)

    def get_info(self, *, id: str) -> SandboxScheduleInfo:
        """Get a schedule's current record.

        Args:
            id: Identifier of the schedule.
        """
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        with self._context.control_api() as api:
            schedule = api.get_sandbox_schedule(
                sandbox_name=sandbox_name,
                schedule_id=id,
                params=baseten.client.managementapi.GetSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return _schedule_info_from_api(schedule)

    def list(self, *, page_size: int | None = None) -> Iterator[SandboxScheduleInfo]:
        """List the sandbox's schedules, newest first, fetching further pages as iteration reaches them.

        Args:
            page_size: How many schedules to fetch per underlying request.
        """
        sandbox_name = require_sandbox_name(self._context.name, "schedules")

        def fetch_page(
            cursor: str | None,
        ) -> baseten.client.managementapi.ListSandboxSchedulesResponse:
            with self._context.control_api() as api:
                return api.list_sandbox_schedules(
                    sandbox_name=sandbox_name,
                    params=baseten.client.managementapi.ListSandboxSchedulesParams(
                        **set_fields(
                            team_id=self._context.team_id,
                            cursor=cursor,
                            limit=page_size,
                        )
                    ),
                )

        for schedule in paginate("schedule list", fetch_page):
            yield _schedule_info_from_api(schedule)

    def update(
        self,
        *,
        id: str,
        trigger: SandboxScheduleTrigger | None = None,
        input: SandboxScheduleInput | None = None,
        max_executions_retained: int | None = None,
    ) -> SandboxScheduleInfo:
        """Update a schedule, returning its record after the change.

        Arguments left ``None`` stay unchanged.

        Args:
            id: Identifier of the schedule.
            trigger: When the schedule runs.
            input: The command, replacing the whole previous one, so fields
                left ``None`` are reset to their defaults. An environment
                variable sent with its masked value from
                :attr:`SandboxScheduleInfo.input` keeps its stored value.
            max_executions_retained: How many past executions are kept, from
                1 to 1000. Lowering it deletes the oldest runs beyond it.
        """
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        request = _update_request(
            trigger=trigger,
            input=input,
            max_executions_retained=max_executions_retained,
        )
        with self._context.control_api() as api:
            schedule = api.update_sandbox_schedule(
                sandbox_name=sandbox_name,
                schedule_id=id,
                params=baseten.client.managementapi.UpdateSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
                request=request,
            )
        return _schedule_info_from_api(schedule)

    def delete(self, *, id: str) -> SandboxScheduleInfo:
        """Stop and delete a schedule, returning its record.

        Its executions stay listed until they expire.

        Args:
            id: Identifier of the schedule.
        """
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        with self._context.control_api() as api:
            schedule = api.delete_sandbox_schedule(
                sandbox_name=sandbox_name,
                schedule_id=id,
                params=baseten.client.managementapi.DeleteSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return _schedule_info_from_api(schedule)

    def list_executions(
        self, *, schedule_id: str | None = None, page_size: int | None = None
    ) -> Iterator[SandboxScheduleExecutionInfo]:
        """List the runs of the sandbox's schedules, newest first, fetching further pages as iteration reaches them.

        Args:
            schedule_id: Only the runs of this schedule. A schedule with no
                runs, or no such schedule, lists none.
            page_size: How many executions to fetch per underlying request.
        """
        sandbox_name = require_sandbox_name(self._context.name, "schedules")

        def fetch_page(
            cursor: str | None,
        ) -> baseten.client.managementapi.ListSandboxScheduleExecutionsResponse:
            with self._context.control_api() as api:
                return api.list_sandbox_schedule_executions(
                    sandbox_name=sandbox_name,
                    params=_list_executions_params(
                        team_id=self._context.team_id,
                        cursor=cursor,
                        schedule_id=schedule_id,
                        page_size=page_size,
                    ),
                )

        for execution in paginate("schedule execution list", fetch_page):
            yield _execution_info_from_api(execution)


class AsyncSandboxSchedules:
    """Async form of :class:`SandboxSchedules`."""

    def __init__(self, context: AsyncSandboxContext) -> None:
        """Internal. Use :attr:`AsyncSandbox.schedules` instead.

        :meta private:
        """
        self._context = context

    async def create(
        self,
        *,
        trigger: SandboxScheduleTrigger,
        input: SandboxScheduleInput,
        max_executions_retained: int | None = None,
    ) -> SandboxScheduleInfo:
        """Create a schedule. As :meth:`SandboxSchedules.create`."""
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        request = _create_request(
            trigger=trigger,
            input=input,
            max_executions_retained=max_executions_retained,
        )
        with self._context.control_api() as api:
            schedule = await api.create_sandbox_schedule(
                sandbox_name=sandbox_name,
                params=baseten.client.managementapi.CreateSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
                request=request,
            )
        return _schedule_info_from_api(schedule)

    async def get_info(self, *, id: str) -> SandboxScheduleInfo:
        """Get a schedule's current record. As :meth:`SandboxSchedules.get_info`."""
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        with self._context.control_api() as api:
            schedule = await api.get_sandbox_schedule(
                sandbox_name=sandbox_name,
                schedule_id=id,
                params=baseten.client.managementapi.GetSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return _schedule_info_from_api(schedule)

    async def list(
        self, *, page_size: int | None = None
    ) -> AsyncIterator[SandboxScheduleInfo]:
        """List the sandbox's schedules. As :meth:`SandboxSchedules.list`."""
        sandbox_name = require_sandbox_name(self._context.name, "schedules")

        async def fetch_page(
            cursor: str | None,
        ) -> baseten.client.managementapi.ListSandboxSchedulesResponse:
            with self._context.control_api() as api:
                return await api.list_sandbox_schedules(
                    sandbox_name=sandbox_name,
                    params=baseten.client.managementapi.ListSandboxSchedulesParams(
                        **set_fields(
                            team_id=self._context.team_id,
                            cursor=cursor,
                            limit=page_size,
                        )
                    ),
                )

        async for schedule in paginate_async("schedule list", fetch_page):
            yield _schedule_info_from_api(schedule)

    async def update(
        self,
        *,
        id: str,
        trigger: SandboxScheduleTrigger | None = None,
        input: SandboxScheduleInput | None = None,
        max_executions_retained: int | None = None,
    ) -> SandboxScheduleInfo:
        """Update a schedule. As :meth:`SandboxSchedules.update`."""
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        request = _update_request(
            trigger=trigger,
            input=input,
            max_executions_retained=max_executions_retained,
        )
        with self._context.control_api() as api:
            schedule = await api.update_sandbox_schedule(
                sandbox_name=sandbox_name,
                schedule_id=id,
                params=baseten.client.managementapi.UpdateSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
                request=request,
            )
        return _schedule_info_from_api(schedule)

    async def delete(self, *, id: str) -> SandboxScheduleInfo:
        """Delete a schedule. As :meth:`SandboxSchedules.delete`."""
        sandbox_name = require_sandbox_name(self._context.name, "schedules")
        with self._context.control_api() as api:
            schedule = await api.delete_sandbox_schedule(
                sandbox_name=sandbox_name,
                schedule_id=id,
                params=baseten.client.managementapi.DeleteSandboxScheduleParams(
                    **set_fields(team_id=self._context.team_id)
                ),
            )
        return _schedule_info_from_api(schedule)

    async def list_executions(
        self, *, schedule_id: str | None = None, page_size: int | None = None
    ) -> AsyncIterator[SandboxScheduleExecutionInfo]:
        """List the runs of the sandbox's schedules. As :meth:`SandboxSchedules.list_executions`."""
        sandbox_name = require_sandbox_name(self._context.name, "schedules")

        async def fetch_page(
            cursor: str | None,
        ) -> baseten.client.managementapi.ListSandboxScheduleExecutionsResponse:
            with self._context.control_api() as api:
                return await api.list_sandbox_schedule_executions(
                    sandbox_name=sandbox_name,
                    params=_list_executions_params(
                        team_id=self._context.team_id,
                        cursor=cursor,
                        schedule_id=schedule_id,
                        page_size=page_size,
                    ),
                )

        async for execution in paginate_async("schedule execution list", fetch_page):
            yield _execution_info_from_api(execution)


def _create_request(
    *,
    trigger: SandboxScheduleTrigger,
    input: SandboxScheduleInput,
    max_executions_retained: int | None,
) -> baseten.client.managementapi.CreateSandboxScheduleRequest:
    """Build a create request, checking every value before any call."""
    trigger_type, trigger_value = _trigger_to_api(trigger)
    return baseten.client.managementapi.CreateSandboxScheduleRequest(
        type=trigger_type,
        value=trigger_value,
        input=_input_to_api(input),
        **set_fields(max_executions_retained=max_executions_retained),
    )


def _update_request(
    *,
    trigger: SandboxScheduleTrigger | None,
    input: SandboxScheduleInput | None,
    max_executions_retained: int | None,
) -> baseten.client.managementapi.UpdateSandboxScheduleRequest:
    """Build an update request with only the set fields, checking them before any call."""
    trigger_type, trigger_value = (
        (None, None) if trigger is None else _trigger_to_api(trigger)
    )
    return baseten.client.managementapi.UpdateSandboxScheduleRequest(
        **set_fields(
            type=trigger_type,
            value=trigger_value,
            input=None if input is None else _input_to_api(input),
            max_executions_retained=max_executions_retained,
        )
    )


def _list_executions_params(
    *,
    team_id: str | None,
    cursor: str | None,
    schedule_id: str | None,
    page_size: int | None,
) -> baseten.client.managementapi.ListSandboxScheduleExecutionsParams:
    """Build an execution list page's query parameters."""
    return baseten.client.managementapi.ListSandboxScheduleExecutionsParams(
        **set_fields(
            team_id=team_id, cursor=cursor, limit=page_size, schedule_id=schedule_id
        )
    )


def _check_not_negative(value: timedelta, what: str) -> timedelta:
    """Fail on a negative duration, which would otherwise be sent and rejected or rounded."""
    if value < timedelta(0):
        raise ValueError(f"{what} must not be negative, got {value!r}")
    return value


def _trigger_to_api(trigger: SandboxScheduleTrigger) -> tuple[str, str]:
    """Convert a trigger to the control plane's type and value."""
    match trigger:
        case SandboxScheduleTriggerCron():
            return "CRON", trigger.expression
        case SandboxScheduleTriggerAt():
            if trigger.at.tzinfo is None:
                raise ValueError("trigger.at must be timezone-aware")
            return "AT", trigger.at.isoformat()
        case SandboxScheduleTriggerSleep():
            return "SLEEP", format_duration(
                _check_not_negative(trigger.after, "trigger.after")
            )
    # Reached only with a value outside the declared types, such as an unknown
    # trigger read from the server, which cannot be sent back.
    raise TypeError(f"unsupported schedule trigger: {trigger!r}")


def _input_to_api(
    input: SandboxScheduleInput,
) -> baseten.client.managementapi.SandboxScheduleInput:
    """Convert a schedule's command to the control plane's form."""
    timeout = input.timeout
    return baseten.client.managementapi.SandboxScheduleInput(
        command=input.command,
        **set_fields(
            name=input.name,
            envs=None if input.envs is None else envs_to_api(input.envs),
            working_dir=input.working_dir,
            keep_alive=input.keep_alive,
            # Rounded up, so a timeout under a second does not become "never".
            timeout=None
            if timeout is None
            else -(
                -_check_not_negative(timeout, "input.timeout") // timedelta(seconds=1)
            ),
        ),
    )


def _schedule_info_from_api(
    schedule: baseten.client.managementapi.SandboxSchedule,
) -> SandboxScheduleInfo:
    """Convert the control plane's schedule record."""
    api_input = schedule.input
    return SandboxScheduleInfo(
        id=schedule.id,
        sandbox_name=schedule.sandbox_name,
        trigger=_trigger_from_api(schedule.id, schedule.type, schedule.value),
        input=SandboxScheduleInput(
            command=api_input.command,
            name=api_input.name,
            envs=envs_from_api(api_input.envs),
            working_dir=api_input.working_dir,
            keep_alive=api_input.keep_alive,
            timeout=_optional_seconds(api_input.timeout),
        ),
        max_executions_retained=schedule.max_executions_retained,
        created_at=schedule.created_at,
        updated_at=schedule.updated_at,
        created_by=schedule.created_by,
        updated_by=schedule.updated_by,
    )


def _trigger_from_api(
    schedule_id: str, trigger_type: str, value: str
) -> SandboxScheduleTrigger | SandboxScheduleTriggerUnknown:
    """Convert the control plane's trigger type and value."""
    match trigger_type:
        case "CRON":
            return SandboxScheduleTriggerCron(expression=value)
        case "AT":
            return SandboxScheduleTriggerAt(
                at=parse_timestamp(value, f"schedule {schedule_id} time")
            )
        case "SLEEP":
            return SandboxScheduleTriggerSleep(
                after=parse_duration(value, f"schedule {schedule_id} sleep")
            )
    # The generated type lists every type the spec knows; a newer server may
    # send another, kept as is so one such schedule does not break a list.
    return SandboxScheduleTriggerUnknown(type=trigger_type, value=value)


def _execution_info_from_api(
    execution: baseten.client.managementapi.SandboxScheduleExecution,
) -> SandboxScheduleExecutionInfo:
    """Convert the control plane's schedule execution record."""
    return SandboxScheduleExecutionInfo(
        id=execution.id,
        schedule_id=execution.schedule_id,
        sandbox_name=execution.sandbox_name,
        status=execution.status,
        status_code=execution.status_code,
        executed_at=execution.executed_at,
        process_name=execution.process_name,
        error=execution.error,
        timeout=_optional_seconds(execution.timeout),
    )


def _optional_seconds(seconds: int | None) -> timedelta | None:
    """Convert a number of seconds, keeping ``None``."""
    return None if seconds is None else timedelta(seconds=seconds)
