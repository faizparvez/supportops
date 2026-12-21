"""The cross-encoder reranker behind a small interface (R12, ADR-0010).

A cross-encoder reads the question and a chunk together, so it judges relevance better than
comparing two separately made vectors. It is slower, so it only reorders the top candidates.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

# The model the M0b spike measured; a unit test checks the spike and the download script agree.
RERANK_MODEL_ID = "Xenova/ms-marco-MiniLM-L-6-v2"


class Reranker(Protocol):
    """Anything that scores (question, text) pairs; higher means more relevant."""

    model_id: str

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]: ...


class FastembedReranker:
    """MiniLM-L6 via fastembed (ONNX on CPU). Its scores are raw logits, about -11 to +11."""

    model_id = RERANK_MODEL_ID

    def __init__(self, models_dir: Path, threads: int) -> None:
        # Imported here so importing the API never loads fastembed or onnxruntime (R14).
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self._model: Any = TextCrossEncoder(
            RERANK_MODEL_ID, cache_dir=str(models_dir), threads=threads
        )

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        """One score per text, in the order given."""
        return [float(score) for score in self._model.rerank(query, list(texts))]
