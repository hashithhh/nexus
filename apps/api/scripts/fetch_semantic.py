"""Download verified model files. The API itself never downloads model code."""

import argparse
import hashlib
import tempfile
from pathlib import Path
from urllib.request import urlopen

from app.attribution.entailment import ASSETS as ENTAILMENT
from app.rag.embeddings.minilm import ASSETS
from app.rag.retrieval.onnx_ranker import ASSETS as RANKER

SCIFACT = "536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165"


def fetch(path: Path, url: str, digest: str) -> None:
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Existing file differs from the pinned asset: {path}")
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / path.name
        with urlopen(url, timeout=90) as response, target.open("wb") as stream:
            while part := response.read(1024 * 1024):
                stream.write(part)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch: {path.name}")
        target.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=Path.home() / ".cache/nexus/minilm")
    parser.add_argument("--scifact", action="store_true")
    args = parser.parse_args()
    for model, folder, assets in [
        ("Xenova/all-MiniLM-L6-v2", args.directory, ASSETS),
        ("Xenova/ms-marco-MiniLM-L-6-v2", args.directory / "ranker", RANKER),
        ("cross-encoder/nli-deberta-v3-xsmall", args.directory / "entailment", ENTAILMENT),
    ]:
        for name, digest in assets.items():
            remote = ("onnx/" if name.endswith(".onnx") else "") + name
            fetch(folder / name, f"https://huggingface.co/{model}/resolve/main/{remote}", digest)
    if args.scifact:
        fetch(
            args.directory / "scifact.zip",
            "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip",
            SCIFACT,
        )
    print(f"Verified assets in {args.directory}")


if __name__ == "__main__":
    main()
