"""One embedder and one reranker per process, loaded on first use (R12, R13, R14).

The chat and the in-process ingestion worker share this cache, so the API never holds two
copies of bge-small. Loading takes seconds and must not block the event loop, so callers
reach these methods through asyncio.to_thread.
"""

import threading
from collections.abc import Callable

from supportops.config import Settings
from supportops.retrieval.embedder import Embedder, EmbedderFactory, FastembedEmbedder
from supportops.retrieval.reranker import FastembedReranker, Reranker


class ModelCache:
    """Loads each model once per process, on first use, under a threading.Lock."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder_factory: EmbedderFactory | None = None,
        reranker_factory: Callable[[], Reranker] | None = None,
    ) -> None:
        self._embedder_factory: EmbedderFactory = embedder_factory or (
            lambda: FastembedEmbedder(settings.models_dir, settings.onnx_threads)
        )
        self._reranker_factory: Callable[[], Reranker] = reranker_factory or (
            lambda: FastembedReranker(settings.models_dir, settings.onnx_threads)
        )
        # A thread lock, not an asyncio one: the loading happens in worker threads.
        self._lock = threading.Lock()
        self._embedder: Embedder | None = None
        self._reranker: Reranker | None = None

    def embedder(self) -> Embedder:
        """The shared embedder. Call through asyncio.to_thread: the first call loads the model."""
        with self._lock:
            if self._embedder is None:
                self._embedder = self._embedder_factory()
            return self._embedder

    def reranker(self) -> Reranker:
        """The shared reranker. Call through asyncio.to_thread: the first call loads the model."""
        with self._lock:
            if self._reranker is None:
                self._reranker = self._reranker_factory()
            return self._reranker
