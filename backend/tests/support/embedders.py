"""A fake embedder for worker tests: deterministic, instant, and able to misbehave on request."""

import hashlib
import math
import struct
from collections.abc import Sequence

FAKE_MODEL_ID = "test/fake-384"


class FakeEmbedder:
    """Unit vectors derived from sha256(salt + text), so two workers with different salts write
    different embeddings and a test can tell whose chunks survived (AC14)."""

    def __init__(
        self,
        *,
        salt: str = "",
        model_id: str = FAKE_MODEL_ID,
        dimension: int = 384,
        error: Exception | None = None,
    ) -> None:
        self.salt = salt
        self.model_id = model_id
        self.dimension = dimension
        self.error = error
        self.calls = 0

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return [fake_vector(text, salt=self.salt, dimension=self.dimension) for text in texts]


def fake_vector(text: str, *, salt: str = "", dimension: int = 384) -> list[float]:
    """A unit-length vector from repeated SHA-256 blocks of salt + text."""
    values: list[float] = []
    counter = 0
    while len(values) < dimension:
        block = hashlib.sha256(f"{salt}|{counter}|{text}".encode()).digest()
        # 8 unsigned 32-bit ints per block, mapped into [-1, 1).
        values.extend(n / 2**31 - 1 for n in struct.unpack("<8I", block))
        counter += 1
    values = values[:dimension]
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]
