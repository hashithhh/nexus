"""Answers about long real documents: five software licences, 17,700 words.

    python -m evals.long_documents --live --gateway-url http://127.0.0.1:8080 --out report.json

The texts are read from a Debian or Ubuntu system and are not copied here. The
facts are matched by spelling, which is only a first pass: read the answers.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals import quality_gate

if TYPE_CHECKING:
    from app.attribution.engine import CausalAttributionEngine
    from app.models.attribution import AttributionRetrieval

FILES = {
    "gpl-3.txt": "GPL-3",
    "apache-2.txt": "Apache-2.0",
    "mpl-2.txt": "MPL-2.0",
    "gfdl-1.3.txt": "GFDL-1.3",
    "lgpl-2.1.txt": "LGPL-2.1",
}
# (file, question, accepted spellings of each fact, sentence that holds the answer)
QUESTIONS: list[tuple[str, str, list[list[str]], str]] = [
    (
        "gpl-3.txt",
        "Under GPL version 3, for how many years must a written offer for source code be valid?",
        [["three", "3 years"]],
        "valid for at least three years",
    ),
    (
        "gpl-3.txt",
        "Under GPL version 3, within how many days of the first violation notice must you cure it to have your license reinstated permanently?",
        [["30"]],
        "you cure the violation prior to 30 days after your receipt of the notice",
    ),
    (
        "gpl-3.txt",
        'In GPL version 3, what does "propagate" exclude?',
        [["executing", "computer", "private"]],
        "except executing it on a computer or modifying a private copy",
    ),
    (
        "gpl-3.txt",
        "Does GPL version 3 allow charging a price for each copy conveyed?",
        [["any price", "yes", "may charge"]],
        "You may charge any price or no price for each copy that you convey",
    ),
    (
        "gpl-3.txt",
        "What does GPL version 3 call a product which is normally used for personal, family, or household purposes?",
        [["consumer product", "user product"]],
        "normally used for personal, family, or household purposes",
    ),
    (
        "apache-2.txt",
        "Under the Apache License 2.0, what happens to your patent licenses if you institute patent litigation over the Work?",
        [["terminate"]],
        "shall terminate as of the date such litigation is filed",
    ),
    (
        "apache-2.txt",
        "Does the Apache License 2.0 grant permission to use the trade names of the Licensor?",
        [["not"]],
        "This License does not grant permission to use the trade names, trademarks, service marks, or product names of the Licensor",
    ),
    (
        "apache-2.txt",
        "Under the Apache License 2.0, what must modified files carry?",
        [["notices", "notice"]],
        "You must cause any modified files to carry prominent notices stating that You changed the files",
    ),
    (
        "apache-2.txt",
        "In the Apache License 2.0, what share of outstanding shares counts as control?",
        [["fifty percent", "50%"]],
        "fifty percent (50%) or more of the outstanding shares",
    ),
    (
        "mpl-2.txt",
        "In the Mozilla Public License 2.0, who is the license steward?",
        [["Mozilla Foundation"]],
        "Mozilla Foundation is the license steward",
    ),
    (
        "mpl-2.txt",
        "Under the Mozilla Public License 2.0, where must litigation be brought?",
        [["principal place of business"]],
        "may be brought only in the courts of a jurisdiction where the defendant maintains its principal place of business",
    ),
    (
        "mpl-2.txt",
        "Under the Mozilla Public License 2.0, what may you charge recipients for a copy of the Source Code Form?",
        [["cost"]],
        "at a charge no more than the cost of distribution to the recipient",
    ),
    (
        "gfdl-1.3.txt",
        "Under the GNU Free Documentation License, how many opaque copies trigger the duty to provide a transparent copy?",
        [["100"]],
        "Opaque copies of the Document numbering more than 100",
    ),
    (
        "gfdl-1.3.txt",
        "In the GNU Free Documentation License, how long may a Front-Cover Text be at most?",
        [["5 words", "five words"]],
        "A Front-Cover Text may be at most 5 words",
    ),
    (
        "gfdl-1.3.txt",
        "In the GNU Free Documentation License, how long may a Back-Cover Text be at most?",
        [["25"]],
        "a Back-Cover Text may be at most 25 words",
    ),
    (
        "gfdl-1.3.txt",
        "Under the GNU Free Documentation License, how many principal authors must a modified version list?",
        [["five", "5"]],
        "at least five of the principal authors of the Document",
    ),
    (
        "lgpl-2.1.txt",
        "Under LGPL version 2.1, how small may inline functions be for the object file use to be unrestricted?",
        [["ten lines", "10 lines"]],
        "small inline functions (ten lines or less in length)",
    ),
    (
        "lgpl-2.1.txt",
        "What does LGPL version 2.1 call a program that contains no derivative of the Library but is designed to work with it?",
        [["work that uses the library"]],
        'is called a "work that uses the Library"',
    ),
    (
        "lgpl-2.1.txt",
        "Why does LGPL version 2.1 say the GNU C Library permission matters?",
        [["GNU", "operating system"]],
        "permission to use the GNU C Library in non-free programs enables many more people to use the whole GNU operating system",
    ),
]
UNANSWERABLE = [
    ("gpl-3.txt", "What fine must a company pay for breaking GPL version 3?"),
    ("apache-2.txt", "How many projects use the Apache License 2.0?"),
    ("mpl-2.txt", "Who wrote the Mozilla Public License 2.0?"),
    (
        "gfdl-1.3.txt",
        "How much does it cost to register a document under the GNU Free Documentation License?",
    ),
    ("lgpl-2.1.txt", "Which court first enforced LGPL version 2.1?"),
]


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


async def run(args: argparse.Namespace) -> dict[str, Any]:
    documents = {name: (args.licences / file).read_text() for name, file in FILES.items()}
    golden = {
        "documents": documents,
        "off_topic_claims": dict.fromkeys(documents, "None."),
        "answerable": [
            {"id": f"q{i}", "source": s, "question": q, "facts": f, "evidence": e}
            for i, (s, q, f, e) in enumerate(QUESTIONS, 1)
        ],
        "unanswerable": [
            {"id": f"u{i}", "source": s, "question": q} for i, (s, q) in enumerate(UNANSWERABLE, 1)
        ],
    }
    evidence = {case["id"]: flat(case["evidence"]) for case in golden["answerable"]}
    found: dict[str, bool] = {}

    async def measure(
        question_id: str, _: CausalAttributionEngine, passages: list[AttributionRetrieval]
    ) -> None:
        text = flat(" ".join(p.content for p in passages))
        found[question_id] = evidence[question_id] in text

    report = await quality_gate.run(args, on_answerable=measure, golden=golden)
    answerable = [c for c in report["cases"] if c["kind"] == "answerable"]
    unanswerable = [c for c in report["cases"] if c["kind"] == "unanswerable"]
    return {
        "mode": "live" if args.live else "offline",
        "words": sum(len(text.split()) for text in documents.values()),
        "documents_sha256": {
            name: hashlib.sha256(text.encode()).hexdigest() for name, text in documents.items()
        },
        "questions": len(answerable),
        "answer_passage_in_context": sum(found.values()),
        "facts_matched_by_spelling": sum(bool(c["facts_found"]) for c in answerable),
        "answerable_refused": sum(c["refused"] for c in answerable),
        "unanswerable_refused": sum(c["refused"] for c in unanswerable),
        "unanswerable": len(unanswerable),
        "sentences_checked": sum(c["claims"] for c in answerable),
        "sentences_supported": sum(c["claims_supported"] for c in answerable),
        "cases": report["cases"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--licences", type=Path, default=Path("/usr/share/common-licenses"))
    parser.add_argument("--live", action="store_true", help="answer with a real model")
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8080")
    parser.add_argument("--gateway-api-key", default="")
    parser.add_argument("--model", default="default")
    parser.add_argument("--max-tokens", type=int, default=200)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    args.embedder = "minilm"
    os.environ.update(
        EMBEDDING_PROVIDER="minilm", CLAIM_CHECK="entailment", VECTOR_BACKEND="pgvector"
    )
    quality_gate._configure_environment(args)
    report = asyncio.run(run(args))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))


if __name__ == "__main__":
    main()
