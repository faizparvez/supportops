"""The embedding model behind a small interface (R28, R29).

The worker only needs `model_id`, `dimension` and `embed()`. Tests swap in a fake with the same
shape, so the pipeline is tested in milliseconds without loading a 130 MB model.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

# The one model of the index (R29): vectors from different models can't be compared, so the
# worker refuses to mix them. A unit test checks this equals the M0b spike's model.
INDEX_MODEL_ID = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIMENSION = 384


class Embedder(Protocol):
    """Anything that turns texts into fixed-length vectors and says which model made them."""

    model_id: str
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class FastembedEmbedder:
    """bge-small via fastembed (ONNX on CPU). Slow to build: the worker builds it once, lazily."""

    model_id = INDEX_MODEL_ID
    dimension = EMBEDDING_DIMENSION

    def __init__(self, models_dir: Path, threads: int) -> None:
        # Imported here so importing the API never loads fastembed or onnxruntime (R31).
        from fastembed import TextEmbedding

        self._model: Any = TextEmbedding(INDEX_MODEL_ID, cache_dir=str(models_dir), threads=threads)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """fastembed yields numpy arrays; plain lists are what the Vector column writes."""
        return [vector.tolist() for vector in self._model.embed(list(texts))]


EmbedderFactory = Callable[[], Embedder]
