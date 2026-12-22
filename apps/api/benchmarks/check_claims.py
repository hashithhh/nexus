"""Compare a held-out claim rerun with the recorded one, allowing two flips per
group for quantized CPU variation. This catches a regression. It is not a target
to tune towards."""

import json
import sys
from pathlib import Path

RECORDED = Path(__file__).resolve().parents[3] / "docs/evidence/quality/heldout2-entailment.json"
baseline = json.loads(RECORDED.read_text())
observed = json.loads(Path(sys.argv[1]).read_text())
for field in ("heldout_sha256", "claim_check", "embedder", "context_token_budget"):
    if baseline[field] != observed[field]:
        raise SystemExit(f"Cannot compare different {field}")
for view in ("claims_against_retrieved_passages", "claims_against_whole_document"):
    for name in ("true_accepted", "false_flagged"):
        if observed[view][name] < baseline[view][name] - 2:
            raise SystemExit(f"{view} {name}: {baseline[view][name]} -> {observed[view][name]}")
print("Claim verdicts match the recorded run within two claims per group.")
