"""Shared schema building blocks."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class APIModel(BaseModel):
    """Base for every API schema.

    A field with a default is always present in a serialized response, so the
    OpenAPI response schema marks it required. Without this, generated client
    types would make every defaulted response field optional. Request schemas
    are unaffected: there a default still means the client may omit the field.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Message(APIModel):
    """Generic message envelope."""

    message: str


class Readiness(APIModel):
    """`GET /ready` body, returned with 200 when ready and 503 when degraded."""

    status: Literal["ready", "degraded"]
    checks: dict[str, Literal["ok", "fail"]]
