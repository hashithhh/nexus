"""Write the API's OpenAPI schema to apps/api/openapi.json.

    python scripts/export_openapi.py            # rewrite the committed schema
    python scripts/export_openapi.py --check    # exit 1 if it is out of date

The committed schema is the API contract. The frontend generates its types
from it (`npm run gen:api` in apps/web), and tests/test_openapi_contract.py
fails when a route or model changes without the schema being regenerated, so
a contract change always shows up in review as a diff to this file.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "openapi.json"


def render_schema() -> str:
    """Return the app's OpenAPI schema as stable, diff-friendly JSON."""
    # Building the app reads settings; give it a minimal offline config when
    # run outside the test suite so the export needs no .env or services.
    os.environ.setdefault("ENV", "test")
    os.environ.setdefault("JWT_SECRET", "openapi-export-only-not-a-real-secret-0000")
    os.environ.setdefault("EMBEDDING_PROVIDER", "local")

    from app.main import app

    schema: dict[str, Any] = app.openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the file is stale")
    args = parser.parse_args()

    rendered = render_schema()
    current = SCHEMA_PATH.read_text(encoding="utf-8") if SCHEMA_PATH.exists() else ""
    if args.check:
        if rendered != current:
            print(
                f"{SCHEMA_PATH.name} is out of date: run `python scripts/export_openapi.py`",
                file=sys.stderr,
            )
            return 1
        print(f"{SCHEMA_PATH.name} is up to date")
        return 0
    SCHEMA_PATH.write_text(rendered, encoding="utf-8")
    print(f"wrote {SCHEMA_PATH}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(SCHEMA_PATH.parent))
    sys.exit(main())
