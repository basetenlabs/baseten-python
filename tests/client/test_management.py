from __future__ import annotations

import json

import pytest

import baseten.client.managementapi
from baseten.client import AsyncManagementClient, ManagementClient
from tests.conftest import FakeTransport

MINIMAL_MODEL = {
    "id": "model-1",
    "name": "my-model",
    "created_at": "2024-01-01T00:00:00Z",
    "deployments_count": 2,
    "production_deployment_id": "dep-1",
    "development_deployment_id": "dep-2",
    "instance_type_name": "A10G",
    "team_name": "my-team",
}

MINIMAL_SECRET = {
    "id": "sec123",
    "name": "MY_SECRET",
    "created_at": "2024-01-01T00:00:00Z",
    "team_name": "my-team",
}

MINIMAL_TELEMETRY_EXPORT_CONFIG = {
    "id": "config-1",
    "export_type": "LOGS",
    "endpoint": "https://otel.example.com:4318",
    "protocol": "OTLP_HTTP",
    "metrics_temporality": None,
    "auth_header_name": "DD-API-KEY",
    "additional_headers": {},
    "enabled": True,
    "sample_percentage": 100,
    "created_at": "2024-01-01T00:00:00Z",
}


def make_sync_client(fake: FakeTransport) -> ManagementClient:
    client = ManagementClient(api_key="test-key")
    client.http_client._transport = fake.sync_transport  # type: ignore[attr-defined]
    return client


def make_async_client(fake: FakeTransport) -> AsyncManagementClient:
    client = AsyncManagementClient(api_key="test-key")
    client.http_client._transport = fake.async_transport  # type: ignore[attr-defined]
    return client


def test_get_models_sync() -> None:
    fake = FakeTransport(200, {"models": [MINIMAL_MODEL]})
    client = make_sync_client(fake)

    resp = client.api.get_models()
    assert resp.models is not None
    assert len(resp.models) == 1
    assert resp.models[0].name == "my-model"
    assert fake.capture.method == "GET"
    assert fake.capture.path == "/v1/models"
    assert fake.capture.headers["authorization"] == "Bearer test-key"
    client.close()


def test_response_error_sync() -> None:
    fake = FakeTransport(500, {"detail": "boom"})
    client = make_sync_client(fake)

    with pytest.raises(baseten.client.managementapi.ResponseError) as exc_info:
        client.api.get_models()
    assert exc_info.value.status_code == 500
    assert "boom" in exc_info.value.body
    client.close()


@pytest.mark.asyncio
async def test_get_models() -> None:
    fake = FakeTransport(200, {"models": [MINIMAL_MODEL]})
    client = make_async_client(fake)

    resp = await client.api.get_models()
    assert resp.models is not None
    assert len(resp.models) == 1
    assert resp.models[0].name == "my-model"
    assert fake.capture.method == "GET"
    assert fake.capture.path == "/v1/models"
    assert fake.capture.headers["authorization"] == "Bearer test-key"
    await client.close()


def test_get_with_query_params() -> None:
    fake = FakeTransport(200, {"items": [], "pagination": {"has_more": False}})
    client = make_sync_client(fake)

    client.api.get_model_apis(
        params=baseten.client.managementapi.GetModelApisParams(added_only=True)
    )

    path, _, query = fake.capture.path.partition("?")
    assert path == "/v1/model_apis"
    # The set field serializes, the bool as a lowercase literal. Fields the
    # caller left unset are dropped so the server applies its own defaults,
    # even `limit`, which has a non-None default on the model.
    assert query == "added_only=true"
    client.close()


def test_get_query_params_omitted_when_absent() -> None:
    fake = FakeTransport(200, {"items": [], "pagination": {"has_more": False}})
    client = make_sync_client(fake)

    client.api.get_model_apis()
    assert fake.capture.path == "/v1/model_apis"
    client.close()


def test_enum_values_open() -> None:
    fake = FakeTransport(
        200,
        {
            "name": "my-sandbox",
            "url": "https://sandbox.example.com",
            "status": "SOME_NEW_STATUS",
            "created_at": "2024-01-01T00:00:00Z",
            "lifecycle": {
                "expiration_policies": [
                    {"type": "TTL_IDLE", "action": "SOME_NEW_ACTION", "value": "1h"},
                    {
                        "type": "DATE",
                        "action": "DELETE",
                        "value": "2024-02-01T00:00:00Z",
                    },
                ]
            },
        },
    )
    client = make_sync_client(fake)

    # Values the server adds after generation come through as strings, while
    # discriminators still pick their union member.
    resp = client.api.get_sandbox(sandbox_name="my-sandbox")
    assert resp.status == "SOME_NEW_STATUS"
    assert resp.lifecycle is not None
    assert resp.lifecycle.expiration_policies is not None
    idle, date = resp.lifecycle.expiration_policies
    assert isinstance(idle, baseten.client.managementapi.SandboxTTLIdleExpirationPolicy)
    assert idle.action == "SOME_NEW_ACTION"
    assert isinstance(date, baseten.client.managementapi.SandboxDateExpirationPolicy)
    assert date.action == "DELETE"
    client.close()


def test_tagged_union_unknown_variant() -> None:
    entry = {
        "id": "entry-1",
        "created": "2024-01-01T00:00:00Z",
        "actor": {"type": "USER"},
    }
    known = baseten.client.managementapi.AuditLogEntry.model_validate(
        {
            **entry,
            "event_type": "API_KEY_DELETED",
            "event_data": {
                "event_type": "API_KEY_DELETED",
                "api_key_id": "key-1",
                "api_key_type": "PERSONAL",
                "prefix": "abc",
            },
        }
    )
    unknown = baseten.client.managementapi.AuditLogEntry.model_validate(
        {
            **entry,
            "event_type": "SOME_NEW_EVENT",
            "event_data": {"event_type": "SOME_NEW_EVENT", "detail": 1},
        }
    )

    # A known tag still picks its member, and a variant the server adds after
    # generation comes through as the raw dict.
    assert isinstance(
        known.event_data, baseten.client.managementapi.AuditLogEventApiKeyDeleted
    )
    assert unknown.event_type == "SOME_NEW_EVENT"
    assert unknown.event_data == {"event_type": "SOME_NEW_EVENT", "detail": 1}


@pytest.mark.asyncio
async def test_path_params_escaped() -> None:
    fake = FakeTransport(200, MINIMAL_MODEL)
    client = make_async_client(fake)

    await client.api.get_models_model_id(model_id="abc/def")
    assert fake.capture.path == "/v1/models/abc%2Fdef"
    await client.close()


@pytest.mark.asyncio
async def test_post_with_body() -> None:
    fake = FakeTransport(200, MINIMAL_SECRET)
    client = make_async_client(fake)

    resp = await client.api.post_secrets(
        request=baseten.client.managementapi.UpsertSecretRequest(
            name="MY_SECRET",
            value="s3cret",
        ),
    )

    assert resp.name == "MY_SECRET"
    assert fake.capture.method == "POST"
    assert fake.capture.headers["content-type"] == "application/json"
    body = json.loads(fake.capture.body)
    assert body["name"] == "MY_SECRET"
    assert body["value"] == "s3cret"
    await client.close()


def test_credentials_sent_but_hidden_in_repr() -> None:
    fake = FakeTransport(200, MINIMAL_TELEMETRY_EXPORT_CONFIG)
    client = make_sync_client(fake)

    create = baseten.client.managementapi.CreateTelemetryExportConfigRequest(
        export_type="LOGS",
        endpoint="https://otel.example.com:4318",
        auth_header_name="DD-API-KEY",
        auth_header_value="s3cret",
        enabled=True,
    )
    client.api.post_telemetry_export_configs(request=create)
    assert json.loads(fake.capture.body)["auth_header_value"] == "s3cret"
    assert "s3cret" not in repr(create)

    update = baseten.client.managementapi.UpdateTelemetryExportConfigRequest(
        auth_header_value="s3cret"
    )
    client.api.patch_telemetry_export_configs(id="config-1", request=update)
    assert json.loads(fake.capture.body) == {"auth_header_value": "s3cret"}
    assert "s3cret" not in repr(update)

    rule = baseten.client.managementapi.SandboxProxyTarget(secrets={"key": "s3cret"})
    assert "s3cret" not in repr(rule)
    client.close()


@pytest.mark.asyncio
async def test_response_error() -> None:
    fake = FakeTransport(500, {"detail": "boom"})
    client = make_async_client(fake)

    with pytest.raises(baseten.client.managementapi.ResponseError) as exc_info:
        await client.api.get_models()
    assert exc_info.value.status_code == 500
    assert "boom" in exc_info.value.body
    await client.close()


@pytest.mark.asyncio
async def test_unexpected_content_type() -> None:
    fake = FakeTransport(200, None)
    client = make_async_client(fake)

    with pytest.raises(ValueError, match="content type"):
        await client.api.get_models()
    await client.close()
