"""Run strict backend type checking from the API root, including in CI."""

import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.exit(
        subprocess.call(
            [sys.executable, "-m", "mypy", "app"], cwd=Path(__file__).resolve().parent.parent
        )
    )
