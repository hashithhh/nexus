"""The small local ONNX models: their pinned files (name to SHA-256) and loader.

Only the standard library is imported here, so scripts/fetch_semantic.py runs on
plain Python and inside the Docker build before the API is installed.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

EMBEDDER = {
    "model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}
RERANKER = {
    "model_quantized.onnx": "e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
ENTAILMENT = {
    "model_quint8_avx2.onnx": "21b14751a95520953bfcc607ceeb617de7cbeaeb6d60f4c8966716c743985337",
    "tokenizer.json": "5124ef2ead1a10a717703bc436de7f353da76d6340e4587719b42b1693707964",
}


def load_model(directory: Path, assets: dict[str, str], max_length: int) -> tuple[Any, Any]:
    """Verify the files, then return the tokenizer and the CPU session."""
    # Official ONNX Runtime builds send usage events to Microsoft unless this is
    # set before the library loads. Local models must not phone home.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import onnxruntime as ort
    from tokenizers import Tokenizer

    for name, digest in assets.items():
        path = directory / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Missing or incorrect model file: {path}")
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=max_length)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    model = next(name for name in assets if name.endswith(".onnx"))
    session = ort.InferenceSession(
        str(directory / model), options, providers=["CPUExecutionProvider"]
    )
    return tokenizer, session
