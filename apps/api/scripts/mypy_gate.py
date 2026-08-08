"""Fail CI when mypy errors increase; nudge when they drop.

`mypy app` is not clean — the repo carries a long-standing baseline of
pre-existing errors, and fixing all of them is not a release blocker. The
previous CI step ran `mypy app || true`, which meant a change could add
twenty new errors and still go green: the check cost build minutes and
gated nothing.

This gate keeps the pragmatic part (a nonzero baseline is allowed) and
drops the useless part (regressions passing). Errors above BASELINE fail.
Errors below it fail too, with instructions to lower the number — a
ratchet, so cleanups stick instead of quietly re-filling.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

# Lower this when you fix errors; the gate tells you the new number.
# Never raise it to make a red build green — fix the file you touched.
BASELINE = 60

API_DIR = Path(__file__).resolve().parent.parent
SUMMARY = re.compile(r"^Found (\d+) error", re.MULTILINE)


def count_errors(output: str) -> int:
    """Read mypy's own summary rather than counting matching lines.

    Error bodies can span several lines (notes, multi-line signatures), so
    grepping for ': error:' miscounts in both directions.
    """
    if "Success: no issues found" in output:
        return 0
    match = SUMMARY.search(output)
    if match is None:
        raise SystemExit(f"could not parse mypy output:\n{output}")
    return int(match.group(1))


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "app"],
        cwd=API_DIR,
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    print(output)

    errors = count_errors(output)

    if errors > BASELINE:
        print(
            f"FAIL: mypy reports {errors} errors, above the baseline of {BASELINE}.\n"
            f"      This change added {errors - BASELINE}. Fix them, or say in review\n"
            f"      why the baseline has to move."
        )
        return 1

    if errors < BASELINE:
        print(
            f"FAIL: mypy reports {errors} errors, below the baseline of {BASELINE}.\n"
            f"      Nice — now set BASELINE to {errors} in scripts/mypy_gate.py so the\n"
            f"      improvement is locked in."
        )
        return 1

    print(f"OK: mypy at its {BASELINE}-error baseline, no regression.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
