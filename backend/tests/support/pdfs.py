"""Tiny PDFs built in code, so the tests need no binary fixtures and no extra library.

A PDF is a list of numbered objects plus a cross-reference table of their byte offsets. Writing
one by hand for a few lines of Helvetica text takes ~30 lines; pypdf then reads it like any other.
"""

import io


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[str]) -> bytes:
    """A valid PDF with one page per string; an empty string makes a page with no text."""
    page_count = len(pages)
    # Objects: 1 catalog, 2 page tree, 3 font, then a (page, content stream) pair per page.
    page_ids = [4 + 2 * i for i in range(page_count)]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] "
            f"/Count {page_count} >>"
        ).encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for page_id, text in zip(page_ids, pages, strict=True):
        content_id = page_id + 1
        stream = f"BT /F1 12 Tf 72 720 Td ({_escape(text)}) Tj ET".encode() if text else b""
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode()
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = out.tell()
        out.write(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    xref_at = out.tell()
    size = max(objects) + 1
    out.write(f"xref\n0 {size}\n0000000000 65535 f \n".encode())
    for number in range(1, size):
        out.write(f"{offsets[number]:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode())
    return out.getvalue()


def two_page_pdf() -> bytes:
    """Text on pages 1 and 2, for the page-metadata checks (AC10)."""
    return build_pdf(["Returns are accepted within 30 days.", "Shipping takes 3 to 5 days."])


def blank_pdf() -> bytes:
    """A page with no text at all, like a scanned image (AC11)."""
    return build_pdf([""])


def broken_pdf() -> bytes:
    """Starts like a PDF, so it passes the upload check, but pypdf can't open it (AC11)."""
    return b"%PDF-1.4\nthis is not a real pdf body\n%%EOF\n"


def encrypted_pdf() -> bytes:
    """An RC4-128 copy of the two-page PDF: RC4 needs no crypto extra, AES would (AC11)."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(two_page_pdf())))
    writer.encrypt(user_password="secret", owner_password="owner", algorithm="RC4-128")  # noqa: S106
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
