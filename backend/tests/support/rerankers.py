"""A fake reranker: instant, scripted, and countable, so chat tests never load MiniLM."""

from collections.abc import Mapping, Sequence

FAKE_RERANK_MODEL_ID = "test/fake-reranker"


class FakeReranker:
    """Scores texts from a script, or reverses the incoming order when there is no script.

    Reversing makes the reranker's effect visible: with it on, the last candidate comes first.
    """

    model_id = FAKE_RERANK_MODEL_ID

    def __init__(self, scores: Mapping[str, float] | None = None, *, default: float = 0.0) -> None:
        self.scores = scores
        self.default = default
        self.calls = 0

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        self.calls += 1
        if self.scores is None:
            return [float(position) for position in range(len(texts))]
        return [self.scores.get(text, self.default) for text in texts]
