"""The embedder interface and its fake (spec 03, R28, R29, R31)."""

import math
import re
from pathlib import Path

import pytest

from support.embedders import FAKE_MODEL_ID, FakeEmbedder
from supportops.retrieval.embedder import (
    EMBEDDING_DIMENSION,
    INDEX_MODEL_ID,
    Embedder,
    FastembedEmbedder,
)
from supportops.retrieval.reranker import RERANK_MODEL_ID
from supportops.spike.steps import EMBED_MODEL, RERANK_MODEL

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_index_model_is_the_one_the_spike_measured() -> None:
    assert INDEX_MODEL_ID == EMBED_MODEL == "BAAI/bge-small-en-v1.5"
    assert EMBEDDING_DIMENSION == 384
    assert FastembedEmbedder.model_id == INDEX_MODEL_ID
    assert FastembedEmbedder.dimension == EMBEDDING_DIMENSION


def test_fake_is_deterministic_and_unit_length() -> None:
    first = FakeEmbedder().embed(["refunds", "shipping"])
    second = FakeEmbedder().embed(["refunds", "shipping"])

    assert first == second
    assert first[0] != first[1]
    assert all(len(v) == 384 for v in first)
    assert math.isclose(sum(x * x for x in first[0]), 1.0)


def test_salt_changes_the_vectors() -> None:
    assert FakeEmbedder(salt="a").embed(["x"]) != FakeEmbedder(salt="b").embed(["x"])


def test_fake_counts_calls_and_can_misbehave() -> None:
    fake = FakeEmbedder(dimension=383, model_id="other/model")
    fake.embed(["x"])

    assert fake.calls == 1
    assert len(fake.embed(["x"])[0]) == 383
    assert fake.model_id == "other/model"

    failing = FakeEmbedder(error=RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        failing.embed(["x"])
    assert failing.calls == 1


def test_fake_satisfies_the_protocol() -> None:
    embedder: Embedder = FakeEmbedder()
    assert embedder.model_id == FAKE_MODEL_ID


# Spec 04, R12: the chat reranks with the model the spike measured and the script downloads
def test_rerank_model_is_the_one_the_spike_measured_and_the_script_downloads() -> None:
    script = (REPO_ROOT / "scripts" / "download_models.sh").read_text(encoding="utf-8")
    downloaded = re.search(r'^RERANK_MODEL="([^"]+)"', script, re.MULTILINE)

    assert downloaded is not None
    assert RERANK_MODEL_ID == RERANK_MODEL == downloaded.group(1)
