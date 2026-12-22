"""Pinned CPU cross-encoder. Batch query/passage pairs with bounded padding."""

from pathlib import Path
from threading import Lock

from app.model_assets import RERANKER, load_model


class OnnxReranker:
    def __init__(self, directory: Path):
        self.tokenizer, self.session = load_model(directory, RERANKER, max_length=256)
        self.lock = Lock()

    def score(self, query: str, texts: list[str]) -> list[float]:
        import numpy as np

        scores: list[float] = []
        for start in range(0, len(texts), 8):
            with self.lock:
                batch = self.tokenizer.encode_batch([(query, t) for t in texts[start : start + 8]])
                tensors = {
                    "input_ids": np.asarray([x.ids for x in batch], dtype=np.int64),
                    "attention_mask": np.asarray([x.attention_mask for x in batch], dtype=np.int64),
                    "token_type_ids": np.asarray([x.type_ids for x in batch], dtype=np.int64),
                }
                logits = np.asarray(self.session.run(["logits"], tensors)[0]).reshape(-1)
                scores.extend(float(v) for v in 1 / (1 + np.exp(-np.clip(logits, -40, 40))))
        return scores
