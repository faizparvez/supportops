"""Prove each answer model accepts the factory's parameters: one tiny live call per slot.

Usage:  venv/Scripts/python scripts/smoke_llm_chain.py
Local only (spec 04, author addition D3): it spends real free-tier requests, so it refuses to
run when CI is set. It calls each slot directly (no fallbacks, no budget, no database) with a
one-word prompt, and prints the model, OK or the error, whether any reasoning leaked into the
reply, and the reported usage. Exit 0 only if every configured slot answered; 2 if it refuses.
"""

import os
import sys
from typing import Any

from supportops.config import get_settings
from supportops.llm.factory import build_answer_models

PROMPT = "Reply with the single word OK."
MAX_TOKENS = 16


def status_code(exc: Exception) -> int | None:
    """The HTTP status of a provider error, if the exception carries one."""
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if code is None and getattr(exc, "response", None) is not None:
        code = getattr(exc.response, "status_code", None)  # type: ignore[attr-defined]
    return code if isinstance(code, int) else None


def reasoning_seen(reply: Any) -> bool:
    """True if any reasoning reached the message: <think> text, a field or a content block."""
    if "<think>" in reply.text:
        return True
    if reply.additional_kwargs.get("reasoning_content"):
        return True
    blocks = reply.content if isinstance(reply.content, list) else []
    return any(
        isinstance(block, dict) and block.get("type") in {"reasoning", "thinking"}
        for block in blocks
    )


def main() -> int:
    """Call every slot once and return the exit code."""
    if os.environ.get("CI"):
        print("Refusing: this script makes live provider calls and never runs in CI.")
        return 2
    settings = get_settings()
    if settings.groq_api_key is None:
        print("Refusing: GROQ_API_KEY is not set.")
        return 2
    slots = build_answer_models(settings)
    if settings.google_api_key is None:
        print("note: GOOGLE_API_KEY is not set, so the Gemini slot is skipped.")

    failures = 0
    for pool, model in slots:
        field = "max_tokens" if pool.provider == "groq" else "max_output_tokens"
        small = model.model_copy(update={field: MAX_TOKENS})
        try:
            reply = small.invoke(PROMPT)
        except Exception as exc:
            failures += 1
            print(f"{pool.model}: FAILED {type(exc).__name__} status={status_code(exc)}")
            continue
        print(
            f"{pool.model}: OK text={reply.text.strip()[:40]!r}"
            f" reasoning_leaked={reasoning_seen(reply)}"
            f" usage={getattr(reply, 'usage_metadata', None)}"
        )
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
