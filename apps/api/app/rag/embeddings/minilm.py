"""Offline 384-dimensional semantic embeddings. No model downloads at startup."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.rag.embeddings.service import EmbeddingError

ASSETS = {
    "model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}


class MiniLM:
    model = "all-MiniLM-L6-v2-onnx-q8-afdb6f1a-256"
    dimension = 384

    def __init__(self, directory: Path) -> None:
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise EmbeddingError("Install research-api[semantic] for MiniLM") from exc
        for name, digest in ASSETS.items():
            path = directory / name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise EmbeddingError(f"Missing or incorrect MiniLM asset: {path}")
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(directory / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._lock = threading.Lock()

    def _batch(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        with self._lock:
            tokens = self.tokenizer.encode_batch(texts)
            mask = np.asarray([t.attention_mask for t in tokens], dtype=np.int64)
            inputs = {
                "input_ids": np.asarray([t.ids for t in tokens], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(mask),
            }
            hidden: Any = self.session.run(["last_hidden_state"], inputs)[0]
            pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True).clip(
                min=1
            )
            unit = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            return [list(map(float, row)) for row in unit]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        result: list[list[float]] = []
        for start in range(0, len(texts), 16):
            result.extend(await asyncio.to_thread(self._batch, texts[start : start + 16]))
        return result


@lru_cache(maxsize=1)
def load_model(directory: str) -> MiniLM:
    return MiniLM(Path(directory).expanduser())
