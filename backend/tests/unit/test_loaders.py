"""Loaders (spec 03, R24, R25, R27; AC10, AC11): bytes to text, with fixed messages on failure."""

import pytest

from support.pdfs import blank_pdf, broken_pdf, build_pdf, encrypted_pdf, two_page_pdf
from supportops.ingestion import errors
from supportops.ingestion.errors import DocumentError
from supportops.ingestion.loaders import load_markdown, load_pdf_pages


def test_markdown_strips_the_bom() -> None:
    assert load_markdown(b"\xef\xbb\xbf# FAQ\n") == "# FAQ\n"


def test_markdown_removes_nul_characters() -> None:
    assert load_markdown(b"a\x00b") == "ab"


def test_pdf_gives_one_string_per_page() -> None:
    pages = load_pdf_pages(two_page_pdf(), max_pages=10)

    assert len(pages) == 2
    assert "Returns are accepted within 30 days." in pages[0]
    assert "Shipping takes 3 to 5 days." in pages[1]


def test_pdf_removes_nul_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    from pypdf import PageObject

    monkeypatch.setattr(PageObject, "extract_text", lambda self, *a, **k: "be\x00fore")

    assert load_pdf_pages(two_page_pdf(), max_pages=10) == ["before", "before"]


def test_page_cap_is_checked_before_any_text_is_extracted(monkeypatch: pytest.MonkeyPatch) -> None:
    from pypdf import PageObject

    def must_not_run(self: object, *args: object, **kwargs: object) -> str:
        raise AssertionError("text was extracted past the page cap")

    monkeypatch.setattr(PageObject, "extract_text", must_not_run)

    with pytest.raises(DocumentError) as caught:
        load_pdf_pages(build_pdf(["a", "b", "c"]), max_pages=2)
    assert caught.value.message == errors.TOO_LARGE


def test_pdf_at_the_page_cap_is_accepted() -> None:
    assert len(load_pdf_pages(build_pdf(["a", "b"]), max_pages=2)) == 2


@pytest.mark.parametrize(
    ("data", "message"),
    [
        pytest.param(broken_pdf(), errors.COULD_NOT_READ_PDF, id="broken"),
        pytest.param(encrypted_pdf(), errors.ENCRYPTED_PDF, id="encrypted"),
        pytest.param(blank_pdf(), errors.NO_TEXT, id="no-text"),
    ],
)
def test_unreadable_pdfs_fail_with_their_fixed_message(data: bytes, message: str) -> None:
    with pytest.raises(DocumentError) as caught:
        load_pdf_pages(data, max_pages=10)
    assert caught.value.message == message


def test_any_pypdf_exception_becomes_could_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from pypdf import PageObject

    def explode(self: object, *args: object, **kwargs: object) -> str:
        raise KeyError("/Font")  # pypdf doesn't promise which exception types it raises

    monkeypatch.setattr(PageObject, "extract_text", explode)

    with pytest.raises(DocumentError) as caught:
        load_pdf_pages(two_page_pdf(), max_pages=10)
    assert caught.value.message == errors.COULD_NOT_READ_PDF
