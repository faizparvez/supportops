"""The upload type check (spec 03, R8, AC7): extension and content must both agree."""

import pytest

from supportops.ingestion import errors
from supportops.ingestion.errors import DocumentError
from supportops.ingestion.filetypes import UnsupportedFileType, detect_source_type


@pytest.mark.parametrize("filename", ["notes.md", "notes.markdown", "NOTES.MD", "Guide.Markdown"])
def test_markdown_extensions_with_utf8_give_md(filename: str) -> None:
    assert detect_source_type(filename, b"# Returns\n\nWithin 30 days.") == "md"


def test_markdown_with_a_bom_gives_md() -> None:
    assert detect_source_type("faq.md", b"\xef\xbb\xbf# FAQ\n") == "md"


@pytest.mark.parametrize("filename", ["policy.pdf", "POLICY.PDF"])
def test_pdf_with_the_magic_bytes_gives_pdf(filename: str) -> None:
    assert detect_source_type(filename, b"%PDF-1.7\n...") == "pdf"


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        pytest.param("notes.txt", b"plain text", id="txt-extension"),
        pytest.param("no-extension", b"# heading", id="no-extension"),
        pytest.param("fake.pdf", b"# actually markdown", id="pdf-without-magic"),
        pytest.param("bad.md", b"\xff\xfe\xfa not utf-8", id="invalid-utf8"),
        pytest.param("nul.md", b"# title\x00hidden", id="nul-byte"),
        pytest.param("doc.pdf.exe", b"%PDF-1.7", id="wrong-final-extension"),
    ],
)
def test_other_files_are_refused(filename: str, data: bytes) -> None:
    with pytest.raises(UnsupportedFileType):
        detect_source_type(filename, data)


def test_document_error_carries_its_fixed_message() -> None:
    error = DocumentError(errors.ENCRYPTED_PDF)

    assert error.message == "Encrypted PDFs aren't supported"
    assert str(error) == error.message


def test_the_six_fixed_messages() -> None:
    assert errors.COULD_NOT_READ_PDF == "Could not read this PDF"
    assert errors.ENCRYPTED_PDF == "Encrypted PDFs aren't supported"
    assert errors.NO_TEXT == "No extractable text: scanned PDFs aren't supported"
    assert errors.TOO_LARGE == "Document too large"
    assert errors.MODEL_MISMATCH == "Embedding model mismatch"
    assert errors.CONTENT_MISSING == "Could not read this document"
