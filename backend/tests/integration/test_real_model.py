"""The real bge-small model, end to end (spec 03, R26, R28, R29, R42; AC24).

Seeds the database, then runs the real command, `python -m supportops.jobs --drain`, as a
subprocess, exactly as an author would. It checks what the fake embedder can't: the real vectors
are 384 long and every chunk fits the model's 512-token limit with its own tokenizer.

Locally it skips when the model files are missing (`bash scripts/download_models.sh`). CI sets
REQUIRE_REAL_MODEL=1, so there a missing model fails instead of silently skipping.
"""

import asyncio
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import psycopg
import pytest

from support.tenants import set_tenant
from supportops.config import get_settings
from supportops.retrieval.embedder import EMBEDDING_DIMENSION, INDEX_MODEL_ID
from supportops.retrieval.reranker import FastembedReranker
from supportops.seed.data import TENANTS

pytestmark = [pytest.mark.integration, pytest.mark.real_model]

MAX_TOKENS = 512  # bge-small's limit (ADR-0009)
SeedDatabase = Callable[..., Awaitable[None]]


def tokenizer_file() -> Path:
    """The tokenizer fastembed downloaded with the model; skip (or fail in CI) if absent."""
    found = sorted(
        get_settings().models_dir.glob("models--*bge-small-en-v1.5*/snapshots/*/tokenizer.json")
    )
    if found:
        return found[0]
    reason = "bge-small model files missing: run `bash scripts/download_models.sh`"
    if os.environ.get("REQUIRE_REAL_MODEL") == "1":
        pytest.fail(f"REQUIRE_REAL_MODEL=1 but {reason}")
    pytest.skip(reason)


def require_reranker_files() -> None:
    """Skip (or fail in CI) when the MiniLM-L6 files haven't been downloaded."""
    if any(get_settings().models_dir.glob("models--Xenova--ms-marco-MiniLM-L-6-v2/snapshots/*")):
        return
    reason = "MiniLM-L6 model files missing: run `bash scripts/download_models.sh`"
    if os.environ.get("REQUIRE_REAL_MODEL") == "1":
        pytest.fail(f"REQUIRE_REAL_MODEL=1 but {reason}")
    pytest.skip(reason)


# Spec 04, AC9 (the real cross-encoder ranks the obviously relevant text first)
def test_real_reranker_puts_the_relevant_text_first() -> None:
    require_reranker_files()
    settings = get_settings()
    reranker = FastembedReranker(settings.models_dir, settings.onnx_threads)
    texts = [
        "Our sneakers are made from vegan leather.",
        "Returns are accepted within 30 days of delivery for a full refund.",
        "Standard delivery takes three to five business days.",
    ]

    scores = reranker.rerank("How long do I have to return an item?", texts)

    assert len(scores) == 3
    assert max(range(3), key=lambda i: scores[i]) == 1


async def test_real_model_indexes_the_seed_corpus(
    seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(tokenizer_file()))
    tokenizer.no_truncation()  # otherwise a long chunk would be cut to 512 and look fine
    await seed_database()

    # The environment already points at the test database (conftest.py), and the worker reads
    # only APP_DATABASE_URL from it.
    # In a thread: Windows' selector loop can't start subprocesses, and this keeps the loop free.
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "supportops.jobs", "--drain"],
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]

    chunks: list[tuple[int, str, str]] = []
    statuses: list[str] = []
    for tenant in TENANTS:
        with owner_conn.transaction():
            set_tenant(owner_conn, tenant.id)
            statuses += [
                row[0]
                for row in owner_conn.execute(
                    "SELECT status FROM documents WHERE tenant_id = %s", (tenant.id,)
                ).fetchall()
            ]
            chunks += owner_conn.execute(
                "SELECT vector_dims(embedding), embedding_model, text FROM chunks"
                " WHERE tenant_id = %s",
                (tenant.id,),
            ).fetchall()

    assert statuses and set(statuses) == {"indexed"}
    assert chunks
    for dims, model, text in chunks:
        assert dims == EMBEDDING_DIMENSION
        assert model == INDEX_MODEL_ID
        assert len(tokenizer.encode(text).ids) <= MAX_TOKENS, text[:80]

    report_to_ci(len(chunks))


def report_to_ci(chunk_count: int) -> None:
    """Show in the GitHub job summary that the test ran rather than skipped (AC24)."""
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as out:
            out.write(f"\nReal-model test: ran, {chunk_count} chunks\n")
