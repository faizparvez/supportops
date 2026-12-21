"""Decide whether an upload is Markdown or PDF (R8).

The extension says what the uploader claims; the content check makes sure it is true. Both must
agree, so a renamed binary is refused at the door instead of failing later in the worker.
"""

from pathlib import PurePosixPath
from typing import Literal

SourceType = Literal["md", "pdf"]

MARKDOWN_EXTENSIONS = {".md", ".markdown"}
PDF_MAGIC = b"%PDF-"


class UnsupportedFileType(Exception):
    """The file is not Markdown or PDF, or its content doesn't match its extension."""


def detect_source_type(filename: str, data: bytes) -> SourceType:
    """Return "md" or "pdf" for an accepted upload; raise UnsupportedFileType otherwise."""
    extension = PurePosixPath(filename).suffix.lower()
    if extension in MARKDOWN_EXTENSIONS:
        # A NUL byte means binary data, even when it happens to decode as UTF-8.
        if b"\x00" in data:
            raise UnsupportedFileType("Markdown contains a NUL byte")
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UnsupportedFileType("Markdown is not valid UTF-8") from exc
        return "md"
    if extension == ".pdf":
        if not data.startswith(PDF_MAGIC):
            raise UnsupportedFileType("PDF does not start with %PDF-")
        return "pdf"
    raise UnsupportedFileType(f"Unsupported extension {extension!r}")
