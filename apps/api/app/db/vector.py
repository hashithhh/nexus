"""Vector column compatibility helpers.

Postgres uses pgvector through Alembic migrations. SQLite tests store the same
payload as JSON text and compute similarity in Python.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Dialect
from sqlalchemy.types import Text, TypeDecorator


class VectorJSON(TypeDecorator[list[float]]):
    """Stores vectors as JSON text for ORM portability.

    In PostgreSQL the migration creates this column as `vector(n)`, and the JSON
    string representation is accepted by pgvector as vector input.
    """

    impl = Text
    cache_ok = True

    @property
    def python_type(self) -> type:
        return list

    def process_bind_param(self, value: list[float] | None, dialect: Dialect) -> Any:
        if value is None:
            return None
        return json.dumps([float(v) for v in value], separators=(",", ":"))

    def process_result_value(self, value: Any, dialect: Dialect) -> list[float] | None:
        if value is None:
            return None
        if isinstance(value, list):
            return [float(v) for v in value]
        text = str(value).strip()
        if text.startswith("["):
            return [float(v) for v in json.loads(text)]
        return [float(part) for part in text.strip("[]").split(",") if part]
