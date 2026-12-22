"""Pinned CPU cross-encoder. Batch query/passage pairs with bounded padding."""

import hashlib
from pathlib import Path
from threading import Lock

ASSETS = {
    "model_quantized.onnx": "e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}


class OnnxReranker:
    def __init__(self, directory: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        for name, digest in ASSETS.items():
            path = directory / name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Missing or incorrect reranker asset: {path}")
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(directory / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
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
