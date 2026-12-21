"""Split a document into ordered chunks small enough to embed (R26, R27).

Markdown is cut at headings first, so a chunk never mixes two sections, and each chunk records
its heading path. PDFs are cut one page at a time, so each chunk records its page. Both then go
through a recursive character splitter that keeps chunks under the size setting.
"""

from dataclasses import dataclass
from typing import Any

from supportops.ingestion import errors
from supportops.ingestion.errors import DocumentError
from supportops.ingestion.filetypes import SourceType
from supportops.ingestion.loaders import load_markdown, load_pdf_pages

# (markdown prefix, metadata key) pairs for MarkdownHeaderTextSplitter.
HEADING_LEVELS = [("#", "h1"), ("##", "h2"), ("###", "h3")]


@dataclass(frozen=True)
class ChunkDraft:
    """A chunk before embedding: its place in the document, its text and where it came from."""

    ordinal: int
    text: str
    metadata: dict[str, Any]  # {"headings": ["Returns", "Window"]} or {"page": 2}


@dataclass(frozen=True)
class SplitSettings:
    """The settings that shape chunks, passed in so this module never reads Settings itself."""

    chunk_size: int
    chunk_overlap: int
    max_pdf_pages: int
    max_chunks: int


def _markdown_pieces(text: str, limits: SplitSettings) -> list[tuple[str, dict[str, Any]]]:
    from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

    # strip_headers=False keeps "## Window" in the text, so embeddings and full-text search
    # both see the section title (Q3).
    sections = MarkdownHeaderTextSplitter(HEADING_LEVELS, strip_headers=False).split_text(text)
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=limits.chunk_size, chunk_overlap=limits.chunk_overlap
    )
    pieces: list[tuple[str, dict[str, Any]]] = []
    for section in sections:
        headings = [section.metadata[key] for _, key in HEADING_LEVELS if key in section.metadata]
        pieces.extend(
            (part, {"headings": headings}) for part in splitter.split_text(section.page_content)
        )
    return pieces


def _pdf_pieces(data: bytes, limits: SplitSettings) -> list[tuple[str, dict[str, Any]]]:
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=limits.chunk_size, chunk_overlap=limits.chunk_overlap
    )
    pieces: list[tuple[str, dict[str, Any]]] = []
    for page_number, page_text in enumerate(load_pdf_pages(data, limits.max_pdf_pages), start=1):
        pieces.extend((part, {"page": page_number}) for part in splitter.split_text(page_text))
    return pieces


def split_document(source_type: SourceType, data: bytes, limits: SplitSettings) -> list[ChunkDraft]:
    """Load, split, drop blank chunks and number the rest 0..n-1; refuse past the chunk cap."""
    if source_type == "md":
        pieces = _markdown_pieces(load_markdown(data), limits)
    else:
        pieces = _pdf_pieces(data, limits)

    kept = [(text, metadata) for text, metadata in pieces if text.strip()]
    # Any source type with nothing left to index is a document error, not an empty "indexed" (R24).
    if not kept:
        raise DocumentError(errors.NO_TEXT)
    # Checked here, before any embedding work is spent on the document (R27).
    if len(kept) > limits.max_chunks:
        raise DocumentError(errors.TOO_LARGE)
    return [
        ChunkDraft(ordinal=i, text=text, metadata=metadata)
        for i, (text, metadata) in enumerate(kept)
    ]
