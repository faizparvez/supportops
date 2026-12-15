"""One function per spike step: build each heavy object, or run each operation, once.

No heavy library is imported at module level. Each function imports what it needs inside its
body, so importing this module (or the app) never loads spaCy, onnxruntime or LangGraph (R10).
The runner calls these through the module (`steps.build_embedder(...)`), so tests can swap any
of them for a fake.
"""

import importlib
from pathlib import Path
from typing import Any, TypedDict

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
SPACY_MODEL = "en_core_web_sm"

# Synthetic inputs only: a made-up name, an example.com email and a fake order id.
SAMPLE_TEXT = "Hi, I'm Jane Doe (jane.doe@example.com). Where is order VO-10423?"
RERANK_QUERY = "Where is my order?"
RERANK_DOCS = ["Orders ship within 2 business days.", "Our sneakers are vegan leather."]

HEAVY_IMPORTS = (
    "langgraph.graph",
    "langgraph.checkpoint.postgres.aio",
    "langchain_core",
    "presidio_analyzer",
    "presidio_anonymizer",
    "spacy",
    "fastembed",
    "langchain_groq",
    "langchain_google_genai",
    "psycopg",
)


class _SpikeState(TypedDict):
    text: str


def import_libraries() -> None:
    """Import the whole real dependency set, so its import-time memory is measured on its own."""
    for name in HEAVY_IMPORTS:
        importlib.import_module(name)


def build_graph() -> Any:
    """Compile a one-node LangGraph StateGraph, the shape the M2 conversation graph builds on."""
    from langgraph.graph import END, START, StateGraph

    def noop(state: _SpikeState) -> _SpikeState:
        return state

    graph = StateGraph(_SpikeState)
    graph.add_node("noop", noop)
    graph.add_edge(START, "noop")
    graph.add_edge("noop", END)
    return graph.compile()


def build_analyzer() -> Any:
    """Presidio analyzer on the small spaCy model, set explicitly (the default is the large one)."""
    from presidio_analyzer import AnalyzerEngine
    from presidio_analyzer.nlp_engine import NlpEngineProvider

    provider = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
        }
    )
    return AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])


def build_embedder(models_dir: Path, threads: int) -> Any:
    """bge-small embedder (ADR-0009), loaded from the baked-in model directory."""
    from fastembed import TextEmbedding

    return TextEmbedding(EMBED_MODEL, cache_dir=str(models_dir), threads=threads)


def build_reranker(models_dir: Path, threads: int) -> Any:
    """MiniLM-L6 cross-encoder (ADR-0010), the optional RAM cost behind RERANKER_ENABLED."""
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    return TextCrossEncoder(RERANK_MODEL, cache_dir=str(models_dir), threads=threads)


def build_llm_clients() -> tuple[Any, Any]:
    """Construct both chat clients with placeholder keys and never call them (no network, no cost).

    The model ids are labels needed for construction, not a provider decision.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_groq import ChatGroq
    from pydantic import SecretStr

    # `model_name` is the field; `model` is only its alias, which mypy can't see.
    groq = ChatGroq(model_name="llama-3.3-70b-versatile", api_key=SecretStr("spike-placeholder"))
    gemini = ChatGoogleGenerativeAI(
        model="gemini-2.5-flash-lite", google_api_key=SecretStr("spike-placeholder")
    )
    return groq, gemini


def embed_once(embedder: Any) -> int:
    """Embed one sentence; returns the vector length (384 for bge-small)."""
    return len(next(iter(embedder.embed([SAMPLE_TEXT]))))


def rerank_once(reranker: Any) -> list[float]:
    """Score two documents against one query."""
    return list(reranker.rerank(RERANK_QUERY, RERANK_DOCS))


def analyze_once(analyzer: Any) -> int:
    """Run PII detection on the synthetic text; only the count is kept, never the matches."""
    return len(analyzer.analyze(text=SAMPLE_TEXT, language="en"))


async def db_round_trip(libpq_url: str) -> None:
    """Open a real connection, build the LangGraph checkpointer on it, and run `SELECT 1`.

    `setup()` is never called, so no checkpoint table is created and no graph state is read.
    The connection is closed afterwards, so the spike holds no idle Neon connection.
    """
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    async with await AsyncConnection.connect(
        libpq_url, autocommit=True, row_factory=dict_row, connect_timeout=3
    ) as conn:
        AsyncPostgresSaver(conn)
        await conn.execute("SELECT 1")
