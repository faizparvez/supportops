"""Prove each answer model accepts the factory's parameters: one tiny live call per slot.

Usage:  venv/Scripts/python scripts/smoke_llm_chain.py [--structured]
Local only (spec 04, author addition D3): it spends real free-tier requests, so it refuses to
run when CI is set. It calls each slot directly (no fallbacks, no budget, no database) with a
one-word prompt, and prints the model, OK or the error, whether any reasoning leaked into the
reply, and the reported usage. Exit 0 only if every configured slot answered; 2 if it refuses.

`--structured` is the E4 measurement (spec 06, T19): it makes exactly one real structured-output
call per graph role (the classifier and the refund-details extractor) on `openai/gpt-oss-20b`,
with no output cap, and prints how many completion tokens each used (reasoning included), the
`finish_reason` and whether the schema parsed. The two role caps in `llm/factory.py` come from
these numbers. Exit 0 only if both calls finished (`stop`) and parsed.
"""

import os
import sys
from typing import Any

from langchain_core.messages import HumanMessage

from supportops.config import get_settings
from supportops.graph.nodes.classify import IntentResult, classifier_messages
from supportops.graph.nodes.refund import RefundDetails, details_messages
from supportops.llm.factory import build_answer_models

STRUCTURED_MODEL = "openai/gpt-oss-20b"
# One sample message per role. They are the shape of real traffic, so the measured tokens are too.
CLASSIFIER_SAMPLE = "I want a refund for order VO-10023, the sneakers were too small."
DETAILS_SAMPLE = "I want a refund for order VO-10023, the sneakers were too small."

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


def structured_check() -> int:
    """One real structured-output call per role, uncapped; report tokens, finish and parsing."""
    settings = get_settings()
    slots = {pool.model: model for pool, model in build_answer_models(settings)}
    # No cap: the provider's default output limit, so a reasoning model's JSON is never cut off
    # and the number printed is what the role really needs.
    model = slots[STRUCTURED_MODEL].model_copy(update={"max_tokens": None})
    sample = [HumanMessage(CLASSIFIER_SAMPLE)]
    roles: list[tuple[str, Any, Any]] = [
        (
            "classifier",
            IntentResult,
            classifier_messages(sample, human_offered=False, pending_action=None, window=10),
        ),
        (
            "collect_details",
            RefundDetails,
            details_messages([HumanMessage(DETAILS_SAMPLE)], window=10),
        ),
    ]
    print(f"model={STRUCTURED_MODEL} reasoning_effort={settings.groq_reasoning_effort}")
    failures = 0
    for role, schema, messages in roles:
        structured = model.with_structured_output(schema, method="json_schema", include_raw=True)
        try:
            result = structured.invoke(messages)
        except Exception as exc:
            failures += 1
            print(f"{role}: FAILED {type(exc).__name__} status={status_code(exc)}")
            continue
        raw = result["raw"]
        usage = getattr(raw, "usage_metadata", None) or {}
        finish = raw.response_metadata.get("finish_reason")
        parsed = result["parsed"] is not None
        print(
            f"{role}: completion_tokens={usage.get('output_tokens')}"
            f" finish_reason={finish} parsed={parsed} value={result['parsed']!r}"
        )
        if finish != "stop" or not parsed:
            failures += 1
    return 0 if failures == 0 else 1


def main() -> int:
    """Call every slot once and return the exit code."""
    if os.environ.get("CI"):
        print("Refusing: this script makes live provider calls and never runs in CI.")
        return 2
    settings = get_settings()
    if settings.groq_api_key is None:
        print("Refusing: GROQ_API_KEY is not set.")
        return 2
    if "--structured" in sys.argv[1:]:
        return structured_check()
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
