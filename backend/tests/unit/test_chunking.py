"""Splitting documents into chunks (spec 03, R26, R27; AC9, AC10, AC11)."""

import pytest

from support.pdfs import build_pdf, two_page_pdf
from supportops.ingestion import errors
from supportops.ingestion.chunking import SplitSettings, split_document
from supportops.ingestion.errors import DocumentError

LIMITS = SplitSettings(chunk_size=200, chunk_overlap=20, max_pdf_pages=10, max_chunks=500)

MARKDOWN = b"""Intro before any heading.

# Returns

Items can be returned within 30 days of delivery.

## Window

The window starts on the delivery date.

### Final sale

Final-sale items can't be returned.

## Refunds

Refunds go back to the original payment method.
"""


def test_markdown_chunks_keep_headings_in_text_and_metadata() -> None:
    chunks = split_document("md", MARKDOWN, LIMITS)

    by_text = {c.text.splitlines()[0].strip(): c for c in chunks}
    assert by_text["Intro before any heading."].metadata == {"headings": []}
    assert by_text["# Returns"].metadata == {"headings": ["Returns"]}
    assert by_text["## Window"].metadata == {"headings": ["Returns", "Window"]}
    assert by_text["### Final sale"].metadata == {"headings": ["Returns", "Window", "Final sale"]}
    assert by_text["## Refunds"].metadata == {"headings": ["Returns", "Refunds"]}


def test_ordinals_run_from_zero_in_document_order() -> None:
    chunks = split_document("md", MARKDOWN, LIMITS)

    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert chunks[0].text.startswith("Intro")
    assert chunks[-1].text.startswith("## Refunds")


def test_long_sections_are_split_to_the_chunk_size() -> None:
    long_section = ("# Care\n\n" + "Wash cold and dry flat. " * 100).encode()

    chunks = split_document("md", long_section, LIMITS)

    assert len(chunks) > 1
    assert all(len(c.text) <= LIMITS.chunk_size for c in chunks)
    assert all(c.metadata == {"headings": ["Care"]} for c in chunks)


def test_blank_chunks_are_dropped() -> None:
    chunks = split_document("md", b"# Empty\n\n   \n\n# Full\n\ntext", LIMITS)

    assert all(c.text.strip() for c in chunks)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"   \n\n", id="whitespace"),
        pytest.param(b"\n", id="newline"),
        pytest.param(b"\x00 \t\x00", id="nul-and-space"),
    ],
)
def test_markdown_with_no_text_is_a_document_error(data: bytes) -> None:
    # R24: no text after extraction is NO_TEXT for Markdown too, never "indexed" with 0 chunks.
    with pytest.raises(DocumentError) as raised:
        split_document("md", data, LIMITS)

    assert raised.value.message == errors.NO_TEXT


def test_pdf_chunks_carry_their_one_based_page() -> None:
    chunks = split_document("pdf", two_page_pdf(), LIMITS)

    assert {c.metadata["page"] for c in chunks} == {1, 2}
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))


def test_blank_pdf_pages_add_no_chunks() -> None:
    chunks = split_document("pdf", build_pdf(["first", "", "third"]), LIMITS)

    assert [c.metadata["page"] for c in chunks] == [1, 3]


def test_nul_characters_are_removed_before_splitting() -> None:
    chunks = split_document("md", b"# T\n\nbe\x00fore", LIMITS)

    assert "\x00" not in "".join(c.text for c in chunks)


def test_more_chunks_than_the_cap_is_too_large() -> None:
    many_sections = b"".join(f"# Section {i}\n\ntext {i}\n\n".encode() for i in range(6))
    limits = SplitSettings(chunk_size=200, chunk_overlap=20, max_pdf_pages=10, max_chunks=5)

    with pytest.raises(DocumentError) as caught:
        split_document("md", many_sections, limits)
    assert caught.value.message == errors.TOO_LARGE


def test_exactly_the_cap_is_accepted() -> None:
    sections = b"".join(f"# Section {i}\n\ntext {i}\n\n".encode() for i in range(5))
    limits = SplitSettings(chunk_size=200, chunk_overlap=20, max_pdf_pages=10, max_chunks=5)

    assert len(split_document("md", sections, limits)) == 5
