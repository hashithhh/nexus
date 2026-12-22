"""Archive retired data in place. Keep the original revision ID.

A database that already applied the earlier destructive migration has no
archive. In that case downgrade can only reconstruct the empty schema.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "0018_drop_recalibration"
down_revision = "0017_job_events"
branch_labels = depends_on = None


def upgrade() -> None:
    op.rename_table("retrieval_document_priors", "legacy_retrieval_document_priors")
    op.rename_table("retrieval_weight_sets", "legacy_retrieval_weight_sets")


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT to_regclass('legacy_retrieval_document_priors') IS NOT NULL")
    ):
        op.rename_table("legacy_retrieval_document_priors", "retrieval_document_priors")
        op.rename_table("legacy_retrieval_weight_sets", "retrieval_weight_sets")
        return
    path = Path(__file__).with_name("0009_retrieval_recalibration.py")
    spec = importlib.util.spec_from_file_location("_recalibration_0009", path)
    assert spec is not None and spec.loader is not None
    original = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(original)
    original.upgrade()
