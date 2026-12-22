"""Compare like-for-like reruns. Tolerance accommodates quantized CPU variation."""

import json
import math
import sys
from pathlib import Path

baseline = json.loads(
    (Path(__file__).resolve().parents[3] / "docs/evidence/scifact.json").read_text()
)
observed = json.loads(Path(sys.argv[1]).read_text())
for field in ("model", "reranker", "archive_sha256", "documents", "queries", "seed"):
    if baseline[field] != observed[field]:
        raise SystemExit(f"Cannot compare different {field}")
for method, metrics in baseline["metrics"].items():
    for name, score in metrics.items():
        current = observed["metrics"][method][name]
        if not math.isfinite(current) or not 0 <= current <= 1 or current < score - 0.01:
            raise SystemExit(
                f"{method} {name}: expected at least {score - 0.01:.4f}, got {current}"
            )
print("All six methods are within the 0.01 absolute regression budget.")
