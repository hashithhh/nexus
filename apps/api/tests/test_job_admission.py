"""Admission locking for the durable job queue.

The suite runs on SQLite, which ignores row locks, so this checks the SQL
that PostgreSQL receives.
"""

from __future__ import annotations

import uuid

from sqlalchemy.dialects import postgresql

from app.services.jobs import owner_admission_lock


def test_admission_lock_does_not_conflict_with_foreign_key_checks() -> None:
    """Workers inserting rows that reference the owner take FOR KEY SHARE on
    the user row. FOR UPDATE conflicts with that, so admissions starved behind
    busy workers until the API ran out of connections. FOR NO KEY UPDATE still
    serializes admissions against each other but lets those inserts through.
    """
    sql = str(owner_admission_lock(uuid.uuid4()).compile(dialect=postgresql.dialect()))

    assert sql.rstrip().endswith("FOR NO KEY UPDATE")


def test_no_code_takes_a_full_row_lock_on_an_account() -> None:
    """The dead-letter retry endpoint once locked the account with FOR UPDATE
    before calling admit(), reintroducing the starvation fixed above. Every
    account-row lock must go through owner_admission_lock()."""
    import re
    from pathlib import Path

    app_dir = Path(__file__).resolve().parent.parent / "app"
    pattern = re.compile(r"select\(User[^)]*\)[^\n]*\.with_for_update\((?!key_share=True)")
    offenders = [
        f"{path.relative_to(app_dir)}:{n}"
        for path in app_dir.rglob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert not offenders, f"full row lock on the users table: {offenders}"
