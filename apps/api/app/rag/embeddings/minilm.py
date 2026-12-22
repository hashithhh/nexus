"""Offline 384-dimensional semantic embeddings. No model downloads at startup."""

from __future__ import annotations

import asyncio
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.model_assets import EMBEDDER
from app.model_assets import load_model as load_files
from app.rag.embeddings.service import EmbeddingError


class MiniLM:
    model = "all-MiniLM-L6-v2-onnx-q8-afdb6f1a-256"
    dimension = 384

    def __init__(self, directory: Path) -> None:
        try:
            self.tokenizer, self.session = load_files(directory, EMBEDDER, max_length=256)
        except ImportError as exc:
            raise EmbeddingError("Install research-api[semantic] for MiniLM") from exc
        except ValueError as exc:
            raise EmbeddingError(str(exc)) from exc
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
