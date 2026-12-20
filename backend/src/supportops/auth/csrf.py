"""Signed double-submit CSRF tokens, bound to one session (R20, ADR-0024)."""

import hashlib
import hmac
import secrets

# Binding for a visitor who isn't signed in yet: the login routes need a token too.
ANONYMOUS = "anon"


def _signature(secret: str, binding: str, nonce: str) -> str:
    # The "csrf:" prefix keeps this use of the key apart from JWTs, which never contain a colon.
    message = f"csrf:{binding}:{nonce}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def issue_csrf_token(secret: str, binding: str) -> str:
    """Create a token that only works together with the session named by `binding`."""
    nonce = secrets.token_urlsafe(32)
    return f"{nonce}.{_signature(secret, binding, nonce)}"


def csrf_token_is_valid(token: str, secret: str, binding: str) -> bool:
    """Check that this server issued the token for this session."""
    nonce, _, signature = token.partition(".")
    return tokens_match(signature, _signature(secret, binding, nonce))


def tokens_match(a: str, b: str) -> bool:
    """Compare in constant time. As bytes, because compare_digest raises on non-ASCII text."""
    return hmac.compare_digest(a.encode(), b.encode())
