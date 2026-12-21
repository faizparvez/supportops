"""Problems with the document itself, and the only messages an admin ever sees for them (R22).

A `DocumentError` is never retried: the same bytes would fail the same way. Its message is
always one of the constants below, so no exception text or document content reaches the UI.
"""

COULD_NOT_READ_PDF = "Could not read this PDF"
ENCRYPTED_PDF = "Encrypted PDFs aren't supported"
NO_TEXT = "No extractable text: scanned PDFs aren't supported"
TOO_LARGE = "Document too large"
MODEL_MISMATCH = "Embedding model mismatch"
# The bytes were already cleared: only reachable by a bug or manual SQL.
CONTENT_MISSING = "Could not read this document"


class DocumentError(Exception):
    """A permanent failure caused by the document, shown to the admin as `message`."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
