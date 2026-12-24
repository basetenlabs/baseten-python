from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pydantic
import pytest

from baseten.sandbox import (
    AsyncSandbox,
    AsyncSandboxClient,
    Sandbox,
    SandboxAPIError,
    SandboxClient,
    SandboxEnvValue,
    SandboxError,
    SandboxScheduleExecutionInfo,
    SandboxScheduleInfo,
    SandboxScheduleInput,
    SandboxScheduleTriggerAt,
    SandboxScheduleTriggerCron,
    SandboxScheduleTriggerSleep,
    SandboxScheduleTriggerUnknown,
)

_SCHEDULES = "/v1/sandboxes/instances/sbx/schedules"
_EXECUTIONS = "/v1/sandboxes/instances/sbx/schedule_executions"

_SCHEDULE = {
    "id": "schedule-0",
    "sandbox_name": "sbx",
    "type": "CRON",
    "value": "0 8 * * 1-5",
    "input": {
        "command": "python train.py",
        "name": "training-job",
        "envs": [{"name": "EPOCHS", "value": "****", "secret": True}],
        "working_dir": "/app",
        "keep_alive": False,
        "timeout": 3600,
    },
    "max_executions_retained": 50,
    "created_at": "2026-12-01T12:00:00Z",
    "updated_at": "2026-12-02T12:00:00Z",
    "created_by": "me",
    "updated_by": "you",
}

_SCHEDULE_INFO = SandboxScheduleInfo(
    id="schedule-0",
    sandbox_name="sbx",
    trigger=SandboxScheduleTriggerCron(expression="0 8 * * 1-5"),
    input=SandboxScheduleInput(
        command="python train.py",
        name="training-job",
        envs={"EPOCHS": SandboxEnvValue(value="****", secret=True)},
        working_dir="/app",
        keep_alive=False,
        timeout=timedelta(hours=1),
    ),
    max_executions_retained=50,
    created_at=datetime(2026, 12, 1, 12, tzinfo=UTC),
    updated_at=datetime(2026, 12, 2, 12, tzinfo=UTC),
    created_by="me",
    updated_by="you",
)

_EXECUTION = {
    "id": "00000000000000000042",
    "schedule_id": "schedule-0",
    "sandbox_name": "sbx",
    "status": "SUCCEEDED",
    "status_code": 200,
    "executed_at": "2026-12-03T08:00:00Z",
    "process_name": "training-job-42",
    "timeout": 3600,
}


class _Api:
    """Fake control plane and token exchange, recording requests."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[
            tuple[str, str], Callable[[httpx.Request], httpx.Response]
        ] = {}

    def route(self, method: str, path: str, body: Any, *, status: int = 200) -> None:
        self.routes[(method, path)] = lambda request: httpx.Response(status, json=body)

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

    def client(self) -> SandboxClient:
        return SandboxClient(
            api_key="key",
            team_id="team-1",
            base_url_override="https://api.test",
            http_client_override=httpx.Client(
                transport=httpx.MockTransport(self.handle)
            ),
        )

    def named_sandbox(self) -> Sandbox:
        self._route_sandbox()
        sandbox = self.client().get(name="sbx")
        self.requests.clear()
        return sandbox

    async def async_named_sandbox(self) -> AsyncSandbox:
        self._route_sandbox()

        async def handle(request: httpx.Request) -> httpx.Response:
            return self.handle(request)

        client = AsyncSandboxClient(
            api_key="key",
            team_id="team-1",
            base_url_override="https://api.test",
            http_client_override=httpx.AsyncClient(
                transport=httpx.MockTransport(handle)
            ),
        )
        sandbox = await client.get(name="sbx")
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


class TestSandboxSchedules:
    def test_creates_with_every_field_mapped(self) -> None:
        api = _Api()
        api.route("POST", _SCHEDULES, _SCHEDULE, status=201)
        info = api.named_sandbox().schedules.create(
            trigger=SandboxScheduleTriggerCron(expression="0 8 * * 1-5"),
            input=SandboxScheduleInput(
                command="python train.py",
                name="training-job",
                envs={"EPOCHS": SandboxEnvValue(value="10", secret=False)},
                working_dir="/app",
                keep_alive=False,
                # Rounded up to whole seconds.
                timeout=timedelta(minutes=59, seconds=59, milliseconds=1),
            ),
            max_executions_retained=50,
        )
        request = api.requests[0]
        assert dict(request.url.params) == {"team_id": "team-1"}
        assert _body(request) == {
            "type": "CRON",
            "value": "0 8 * * 1-5",
            "input": {
                "command": "python train.py",
                "name": "training-job",
                "envs": [{"name": "EPOCHS", "value": "10", "secret": False}],
                "working_dir": "/app",
                "keep_alive": False,
                "timeout": 3600,
            },
            "max_executions_retained": 50,
        }
        assert info == _SCHEDULE_INFO

    def test_creates_sending_only_set_fields(self) -> None:
        api = _Api()
        api.route("POST", _SCHEDULES, _SCHEDULE, status=201)
        api.named_sandbox().schedules.create(
            trigger=SandboxScheduleTriggerAt(at=datetime(2027, 1, 1, 9, tzinfo=UTC)),
            input=SandboxScheduleInput(command="echo hi"),
        )
        assert _body(api.requests[0]) == {
            "type": "AT",
            "value": "2027-01-01T09:00:00+00:00",
            "input": {"command": "echo hi"},
        }

    def test_sends_a_sleep_as_a_duration(self) -> None:
        api = _Api()
        api.route("POST", _SCHEDULES, _SCHEDULE, status=201)
        api.named_sandbox().schedules.create(
            trigger=SandboxScheduleTriggerSleep(after=timedelta(minutes=30)),
            input=SandboxScheduleInput(command="echo hi", timeout=timedelta(0)),
        )
        body = _body(api.requests[0])
        assert (body["type"], body["value"]) == ("SLEEP", "1800000ms")
        # Zero means never, and is sent rather than left to the default.
        assert body["input"]["timeout"] == 0

    @pytest.mark.parametrize(
        ("trigger", "schedule_input", "match"),
        [
            (
                SandboxScheduleTriggerSleep(after=timedelta(seconds=-1)),
                SandboxScheduleInput(command="x"),
                "trigger.after must not be negative",
            ),
            (
                SandboxScheduleTriggerCron(expression="* * * * *"),
                SandboxScheduleInput(command="x", timeout=timedelta(seconds=-1)),
                "input.timeout must not be negative",
            ),
            (
                # A time without a zone, which the server would read as UTC.
                SandboxScheduleTriggerAt(
                    at=datetime(2027, 1, 1, tzinfo=UTC).replace(tzinfo=None)
                ),
                SandboxScheduleInput(command="x"),
                "timezone-aware",
            ),
        ],
    )
    def test_rejects_invalid_values_before_any_call(
        self,
        trigger: Any,
        schedule_input: SandboxScheduleInput,
        match: str,
    ) -> None:
        api = _Api()
        schedules = api.named_sandbox().schedules
        with pytest.raises(ValueError, match=match):
            schedules.create(trigger=trigger, input=schedule_input)
        assert api.requests == []

    def test_rejects_out_of_range_retention_before_any_call(self) -> None:
        api = _Api()
        schedules = api.named_sandbox().schedules
        for retained in (0, 1001):
            with pytest.raises(pydantic.ValidationError):
                schedules.create(
                    trigger=SandboxScheduleTriggerCron(expression="* * * * *"),
                    input=SandboxScheduleInput(command="x"),
                    max_executions_retained=retained,
                )
        assert api.requests == []

    def test_rejects_sending_back_an_unknown_trigger(self) -> None:
        api = _Api()
        schedules = api.named_sandbox().schedules
        with pytest.raises(TypeError, match="unsupported schedule trigger"):
            schedules.update(
                id="schedule-0",
                trigger=SandboxScheduleTriggerUnknown(type="EVERY", value="5m"),  # ty: ignore[invalid-argument-type]
            )
        assert api.requests == []

    def test_gets_info(self) -> None:
        api = _Api()
        api.route("GET", f"{_SCHEDULES}/schedule-0", _SCHEDULE)
        assert api.named_sandbox().schedules.get_info(id="schedule-0") == (
            _SCHEDULE_INFO
        )

    def test_maps_every_trigger_type_and_keeps_unknown_ones(self) -> None:
        api = _Api()
        minimal = {"id": "s", "sandbox_name": "sbx", "input": {"command": "x"}}
        api.route(
            "GET",
            _SCHEDULES,
            _page(
                {**minimal, "type": "AT", "value": "2027-01-01T09:00:00Z"},
                {**minimal, "type": "SLEEP", "value": "30m"},
                {**minimal, "type": "EVERY", "value": "5m"},
            ),
        )
        triggers = [s.trigger for s in api.named_sandbox().schedules.list()]
        assert triggers == [
            SandboxScheduleTriggerAt(at=datetime(2027, 1, 1, 9, tzinfo=UTC)),
            SandboxScheduleTriggerSleep(after=timedelta(minutes=30)),
            SandboxScheduleTriggerUnknown(type="EVERY", value="5m"),
        ]

    def test_fails_on_an_invalid_at_time(self) -> None:
        api = _Api()
        api.route(
            "GET",
            f"{_SCHEDULES}/s",
            {
                "id": "s",
                "sandbox_name": "sbx",
                "type": "AT",
                "value": "soon",
                "input": {"command": "x"},
            },
        )
        with pytest.raises(SandboxError, match="schedule s time"):
            api.named_sandbox().schedules.get_info(id="s")

    def test_lists_across_pages(self) -> None:
        api = _Api()
        pages = iter(
            [
                _page(_SCHEDULE, cursor="c1"),
                _page({**_SCHEDULE, "id": "schedule-1"}),
            ]
        )
        api.routes[("GET", _SCHEDULES)] = lambda request: httpx.Response(
            200, json=next(pages)
        )
        schedules = list(api.named_sandbox().schedules.list(page_size=1))
        assert [s.id for s in schedules] == ["schedule-0", "schedule-1"]
        first, second = api.requests
        assert dict(first.url.params) == {"team_id": "team-1", "limit": "1"}
        assert second.url.params["cursor"] == "c1"

    def test_updates_sending_only_set_fields(self) -> None:
        api = _Api()
        api.route("PATCH", f"{_SCHEDULES}/schedule-0", _SCHEDULE)
        schedules = api.named_sandbox().schedules
        schedules.update(
            id="schedule-0",
            trigger=SandboxScheduleTriggerCron(expression="0 9 * * *"),
            max_executions_retained=5,
        )
        schedules.update(
            id="schedule-0",
            input=SandboxScheduleInput(
                command="echo", envs={"EPOCHS": SandboxEnvValue(value="****")}
            ),
        )
        schedules.update(id="schedule-0")
        assert [_body(request) for request in api.requests] == [
            {"type": "CRON", "value": "0 9 * * *", "max_executions_retained": 5},
            {
                "input": {
                    "command": "echo",
                    "envs": [{"name": "EPOCHS", "value": "****"}],
                }
            },
            {},
        ]

    def test_deletes_returning_record(self) -> None:
        api = _Api()
        api.route("DELETE", f"{_SCHEDULES}/schedule-0", _SCHEDULE)
        deleted = api.named_sandbox().schedules.delete(id="schedule-0")
        assert deleted == _SCHEDULE_INFO

    def test_lists_executions_filtered_by_schedule(self) -> None:
        api = _Api()
        api.route("GET", _EXECUTIONS, _page(_EXECUTION))
        schedules = api.named_sandbox().schedules
        executions = list(
            schedules.list_executions(schedule_id="schedule-0", page_size=10)
        )
        assert executions == [
            SandboxScheduleExecutionInfo(
                id="00000000000000000042",
                schedule_id="schedule-0",
                sandbox_name="sbx",
                status="SUCCEEDED",
                status_code=200,
                executed_at=datetime(2026, 12, 3, 8, tzinfo=UTC),
                process_name="training-job-42",
                error=None,
                timeout=timedelta(hours=1),
            )
        ]
        assert dict(api.requests[0].url.params) == {
            "team_id": "team-1",
            "limit": "10",
            "schedule_id": "schedule-0",
        }
        list(schedules.list_executions())
        assert "schedule_id" not in api.requests[1].url.params

    def test_raises_api_errors(self) -> None:
        api = _Api()
        api.route(
            "GET",
            f"{_SCHEDULES}/gone",
            {"code": "NOT_FOUND", "message": "no schedule"},
            status=404,
        )
        with pytest.raises(SandboxAPIError) as raised:
            api.named_sandbox().schedules.get_info(id="gone")
        assert raised.value.status == 404

    def test_fails_every_call_on_sandbox_from_url(self) -> None:
        api = _Api()
        schedules = api.client().sandbox_from_url(url="https://sbx.example").schedules
        cron = SandboxScheduleTriggerCron(expression="* * * * *")
        calls: dict[str, Callable[[], object]] = {
            "create": lambda: schedules.create(
                trigger=cron, input=SandboxScheduleInput(command="x")
            ),
            "get_info": lambda: schedules.get_info(id="s"),
            "list": lambda: next(schedules.list()),
            "update": lambda: schedules.update(id="s"),
            "delete": lambda: schedules.delete(id="s"),
            "list_executions": lambda: next(schedules.list_executions()),
        }
        for name, call in calls.items():
            with pytest.raises(ValueError, match="schedules need the sandbox's name"):
                call()
            assert api.requests == [], name


class TestAsyncSandboxSchedules:
    @pytest.mark.asyncio
    async def test_creates_gets_lists_updates_deletes_and_lists_executions(
        self,
    ) -> None:
        api = _Api()
        api.route("POST", _SCHEDULES, _SCHEDULE, status=201)
        api.route("GET", f"{_SCHEDULES}/schedule-0", _SCHEDULE)
        api.route("GET", _SCHEDULES, _page(_SCHEDULE))
        api.route("PATCH", f"{_SCHEDULES}/schedule-0", _SCHEDULE)
        api.route("DELETE", f"{_SCHEDULES}/schedule-0", _SCHEDULE)
        api.route("GET", _EXECUTIONS, _page(_EXECUTION))
        schedules = (await api.async_named_sandbox()).schedules
        cron = SandboxScheduleTriggerCron(expression="0 8 * * 1-5")
        created = await schedules.create(
            trigger=cron, input=SandboxScheduleInput(command="x")
        )
        assert created == _SCHEDULE_INFO
        assert await schedules.get_info(id="schedule-0") == _SCHEDULE_INFO
        assert [s.id async for s in schedules.list()] == ["schedule-0"]
        await schedules.update(id="schedule-0", max_executions_retained=3)
        assert _body(api.requests[3]) == {"max_executions_retained": 3}
        assert (await schedules.delete(id="schedule-0")).id == "schedule-0"
        executions = [
            e.id async for e in schedules.list_executions(schedule_id="schedule-0")
        ]
        assert executions == ["00000000000000000042"]
        assert api.requests[5].url.params["schedule_id"] == "schedule-0"
