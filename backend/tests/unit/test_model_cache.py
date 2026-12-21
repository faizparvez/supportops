"""Each model loads once per process, even when the first callers arrive together (R12, R14)."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from support.embedders import FakeEmbedder
from support.rerankers import FakeReranker
from support.settings import make_settings
from supportops.retrieval.models import ModelCache


class Counting:
    """A slow factory that counts its calls, so a race between threads would build twice."""

    def __init__(self, build: type) -> None:
        self.build = build
        self.calls = 0
        self._lock = threading.Lock()

    def __call__(self) -> object:
        with self._lock:
            self.calls += 1
        time.sleep(0.05)
        return self.build()


def cache() -> tuple[ModelCache, Counting, Counting]:
    embedders, rerankers = Counting(FakeEmbedder), Counting(FakeReranker)
    models = ModelCache(
        make_settings(),
        embedder_factory=embedders,  # type: ignore[arg-type]
        reranker_factory=rerankers,  # type: ignore[arg-type]
    )
    return models, embedders, rerankers


def test_nothing_loads_until_first_use() -> None:
    _, embedders, rerankers = cache()

    assert (embedders.calls, rerankers.calls) == (0, 0)


def test_each_model_is_built_once() -> None:
    models, embedders, rerankers = cache()

    assert models.embedder() is models.embedder()
    assert models.reranker() is models.reranker()
    assert (embedders.calls, rerankers.calls) == (1, 1)


def test_eight_threads_at_once_still_build_each_model_once() -> None:
    models, embedders, rerankers = cache()
    start = threading.Barrier(8)

    def first_use(index: int) -> object:
        start.wait()
        return models.embedder() if index % 2 else models.reranker()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(first_use, range(8)))

    assert (embedders.calls, rerankers.calls) == (1, 1)
    assert len({id(result) for result in results}) == 2


def test_the_app_holds_one_cache_for_chat_and_worker() -> None:
    from supportops.main import create_app

    app = create_app(make_settings())

    assert isinstance(app.state.models, ModelCache)
