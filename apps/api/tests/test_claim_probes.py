import json
from collections import Counter

from app.attribution.claims import ClaimDecomposer
from evals import claim_probes, quality_gate


def test_probe_shape() -> None:
    probes = json.loads(claim_probes.PROBES.read_text())
    golden = json.loads(quality_gate.GOLDEN.read_text())
    questions = {case["id"] for case in golden["answerable"]}
    counts = Counter(p["kind"] for p in probes)
    assert set(counts) == {"negation", "entity_swap", "direction", "paraphrase"}
    assert min(counts.values()) >= 10
    assert len({p["claim"] for p in probes}) == len(probes)
    for probe in probes:
        assert probe["question_id"] in questions
        assert probe["expected_supported"] is (probe["kind"] == "paraphrase")
        (claim,) = ClaimDecomposer().decompose(probe["claim"])
        assert claim.text == probe["claim"]


async def test_offline_probe_runner_is_deterministic() -> None:
    first = await claim_probes.run()
    assert first == await claim_probes.run()
    assert len(first["results"]) == len(json.loads(claim_probes.PROBES.read_text()))
