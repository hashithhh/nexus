"""The committed OpenAPI schema must match the app.

apps/api/openapi.json is the contract the frontend generates its types from.
If a route or response model changes without regenerating it, the frontend
silently keeps compiling against the old shape; this test turns that into a
failure with the fix in the message.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "export_openapi.py"


def _load_exporter():
    spec = importlib.util.spec_from_file_location("export_openapi", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_openapi_schema_matches_app() -> None:
    exporter = _load_exporter()
    committed = exporter.SCHEMA_PATH.read_text(encoding="utf-8")
    current = exporter.render_schema()
    assert json.loads(current) == json.loads(committed), (
        "apps/api/openapi.json is out of date. Run `python scripts/export_openapi.py` "
        "in apps/api, then `npm run gen:api` in apps/web, and commit both files."
    )


def test_every_route_declares_a_response_schema() -> None:
    """A route without a response model generates an untyped `unknown` client type."""
    exporter = _load_exporter()
    schema = json.loads(exporter.render_schema())
    untyped: list[str] = []
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            for status, response in operation.get("responses", {}).items():
                if not status.startswith("2") or status == "204":
                    continue
                content = response.get("content", {})
                json_body = content.get("application/json")
                if json_body is not None and json_body.get("schema") in ({}, None):
                    untyped.append(f"{method.upper()} {path}")
    assert not untyped, f"routes with an untyped JSON response: {untyped}"
