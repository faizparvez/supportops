"""Turn an upload's bytes into text (R24, R25, R27).

Every failure here becomes a `DocumentError` with a fixed message, because the admin should see
"Could not read this PDF", never a parser's stack trace.
"""

import io

from supportops.ingestion import errors
from supportops.ingestion.errors import DocumentError


def _without_nul(text: str) -> str:
    """Postgres `text` can't store NUL characters, so they are dropped (R25)."""
    return text.replace("\x00", "")


def load_markdown(data: bytes) -> str:
    """Decode Markdown; `utf-8-sig` also drops a leading byte-order mark."""
    return _without_nul(data.decode("utf-8-sig"))


def load_pdf_pages(data: bytes, max_pages: int) -> list[str]:
    """Extract one string per page, refusing broken, encrypted, oversized or text-less PDFs."""
    # Imported here so importing the API never loads pypdf (R31).
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentError(errors.ENCRYPTED_PDF)
        # The cap is checked before extraction, which is the expensive part (R27).
        if len(reader.pages) > max_pages:
            raise DocumentError(errors.TOO_LARGE)
        pages = [_without_nul(page.extract_text() or "") for page in reader.pages]
    except DocumentError:
        raise
    # pypdf documents no fixed set of exception types, so any failure means "can't read" (R24).
    except Exception as exc:
        raise DocumentError(errors.COULD_NOT_READ_PDF) from exc

    if not any(page.strip() for page in pages):
        raise DocumentError(errors.NO_TEXT)
    return pages
