import json

from scripts.apigen.preprocess import preprocess_spec


def _schemas(spec: dict) -> dict:
    out = json.loads(preprocess_spec(json.dumps(spec).encode()))
    return out["components"]["schemas"]


def test_keeps_webhook_bodies_and_prunes_other_unreferenced_schemas() -> None:
    spec = {
        "openapi": "3.0.1",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/a": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Used"}
                                }
                            },
                        }
                    }
                }
            }
        },
        "components": {
            "schemas": {
                "Used": {"type": "object", "properties": {"a": {"type": "string"}}},
                "Orphan": {"type": "object", "properties": {"b": {"type": "string"}}},
                "Event": {
                    "type": "object",
                    "x-webhook": "thing.happened",
                    "properties": {"detail": {"$ref": "#/components/schemas/Detail"}},
                },
                "Detail": {"type": "object", "properties": {"c": {"type": "string"}}},
            }
        },
    }
    schemas = _schemas(spec)
    assert {"Used", "Event", "Detail"} <= set(schemas)
    assert "Orphan" not in schemas
