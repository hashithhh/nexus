"""Fixed BEIR SciFact test queries. No fitting, no network or LLM calls."""

import argparse
import asyncio
import csv
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import numpy as np
from rank_bm25 import BM25Okapi

from app.rag.embeddings.minilm import ASSETS, load_model
from app.rag.embeddings.service import LocalHashEmbeddingProvider
from app.rag.retrieval.onnx_ranker import ASSETS as RANKER
from app.rag.retrieval.onnx_ranker import OnnxReranker

SEED = 20261219


def metrics(order, relevant):
    rows = []
    for ranking, gold in zip(order, relevant, strict=True):
        hits = np.isin(ranking[:10], list(gold)).astype(float)
        ranks = np.flatnonzero(hits)
        discounts = 1 / np.log2(np.arange(2, 12))
        rows.append(
            [
                hits[:5].mean(),
                hits.sum() / len(gold),
                1 / (ranks[0] + 1) if ranks.size else 0,
                hits @ discounts / discounts[: len(gold)].sum(),
            ]
        )
    return np.array(rows)


def rank(scores):
    return np.argsort(-scores, axis=1, kind="stable")


async def evaluate(folder, rerank=False):
    archive = folder / "scifact.zip"
    with zipfile.ZipFile(archive) as z:

        def read(name):
            return [json.loads(line) for line in z.read("scifact/" + name + ".jsonl").splitlines()]

        docs = read("corpus")
        queries = {q["_id"]: q["text"] for q in read("queries")}
        ids = {d["_id"]: i for i, d in enumerate(docs)}
        gold = {}
        for q, d, score in list(
            csv.reader(io.StringIO(z.read("scifact/qrels/test.tsv").decode()), delimiter="\t")
        )[1:]:
            if int(score) > 0:
                gold.setdefault(q, set()).add(ids[d])
    corpus = [(d["title"] + " " + d["text"]).strip() for d in docs]
    questions = [queries[q] for q in gold]
    if (len(corpus), len(questions)) != (5183, 300):
        raise ValueError("Unexpected SciFact split")

    def tokens(t):
        return re.findall(r"[a-z0-9]+", t.lower())

    bm = BM25Okapi([tokens(t) for t in corpus])
    lexical = rank(np.stack([bm.get_scores(tokens(t)) for t in questions]))

    async def dense(provider):
        vectors = np.asarray(await provider.embed(corpus + questions), dtype="float32")
        return rank(vectors[len(corpus) :] @ vectors[: len(corpus)].T)

    hashed = await dense(LocalHashEmbeddingProvider("hash", 384))
    semantic = await dense(load_model(str(folder)))

    def rrf(left, right):
        return rank(1 / (61 + np.argsort(left)) + 1 / (61 + np.argsort(right)))

    methods = {
        "hash": hashed,
        "bm25": lexical,
        "minilm": semantic,
        "bm25_hash_rrf": rrf(lexical, hashed),
        "bm25_minilm_rrf": rrf(lexical, semantic),
    }
    if rerank:
        encoder = OnnxReranker(folder / "ranker")
        order = methods["bm25_minilm_rrf"].copy()
        for query, row in zip(questions, order, strict=True):
            pool = row[:20]
            values = encoder.score(query, [corpus[idx] for idx in pool])
            row[:20] = pool[np.argsort(-np.asarray(values), kind="stable")]
        methods["reranked_top20"] = order
    scores = {name: metrics(order, gold.values()) for name, order in methods.items()}
    sample = np.random.default_rng(SEED).integers(0, len(gold), size=(10000, len(gold)))
    comparison = {}
    for baseline in ["bm25", "bm25_hash_rrf", "minilm"]:
        diff = scores["bm25_minilm_rrf"][:, -1] - scores[baseline][:, -1]
        comparison[baseline] = {
            "mean": float(diff.mean()),
            "ci95": np.quantile(diff[sample].mean(axis=1), [0.025, 0.975]).tolist(),
        }
    keys = ["precision@5", "recall@10", "mrr@10", "ndcg@10"]
    report = {
        "dataset": "BEIR SciFact test",
        "documents": len(docs),
        "queries": len(gold),
        "seed": SEED,
        "model": ASSETS,
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "metrics": {
            name: dict(zip(keys, arr.mean(axis=0).tolist(), strict=True))
            for name, arr in scores.items()
        },
        "hybrid_minus_baseline_ndcg@10": comparison,
    }
    if rerank:
        diff = scores["reranked_top20"][:, -1] - scores["bm25_minilm_rrf"][:, -1]
        report["reranker"] = RANKER
        report["reranked_minus_hybrid_ndcg@10"] = {
            "mean": float(diff.mean()),
            "ci95": np.quantile(diff[sample].mean(axis=1), [0.025, 0.975]).tolist(),
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--rerank", action="store_true")
    args = parser.parse_args()
    asyncio.run(evaluate(args.directory, args.rerank))
