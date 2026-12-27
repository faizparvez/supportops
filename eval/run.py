"""The eval command: `python -m eval.run --suite deterministic|llm` (eval plan, spec 04 R16-R18).

Exit codes: 0 success; 1 a crash or a cross-tenant leak; 2 the run refused to start.
"""

import argparse
import asyncio
import os
import sys
import traceback
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from eval.actions import UnapprovedExecution
from eval.results import (
    DEFAULT_OUTPUT_DIR,
    EvalResult,
    append_summary,
    markdown_table,
    write_result,
)
from supportops.config import Settings
from supportops.eventloop import selector_loop

ACTION_GATES = ("intent_accuracy", "trajectory_match", "approval_correctness")


class Refused(Exception):
    """The run can't start safely; the message says why. Exit code 2."""


Suite = Callable[[argparse.Namespace], Coroutine[Any, Any, EvalResult]]


async def _deterministic(args: argparse.Namespace) -> EvalResult:
    settings = Settings()
    if settings.test_database_url is None or settings.test_app_database_url is None:
        raise Refused(
            "TEST_DATABASE_URL and TEST_APP_DATABASE_URL must be set: the deterministic suite "
            "migrates, resets and seeds that database, so it never uses the dev one"
        )
    # Imported here: it loads the embedding models.
    from eval.deterministic import run_deterministic

    return await run_deterministic(settings)


async def _llm(args: argparse.Namespace) -> EvalResult:
    settings = Settings()
    # Imported here: it loads the chat stack (LangChain and the provider packages).
    from eval.llm_suite import allowed_models, run_llm

    allowed = allowed_models(settings, allow_primary=args.allow_primary)
    if args.model is not None and args.model not in allowed:
        hint = "" if args.allow_primary else " (the primary only with --allow-primary)"
        raise Refused(f"--model must be one of: {', '.join(allowed)}{hint}")
    return await run_llm(
        settings,
        ids=args.ids,
        model=args.model,
        allow_primary=args.allow_primary,
        repeat=args.repeat,
    )


SUITES: dict[str, Suite] = {"deterministic": _deterministic, "llm": _llm}


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m eval.run", description=__doc__)
    parser.add_argument("--suite", choices=sorted(SUITES), required=True)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--summary", type=Path, help="append the Markdown table to this file")
    parser.add_argument("--ids", help="comma-separated question IDs (llm suite)")
    parser.add_argument("--model", help="first model of the chain (llm suite)")
    parser.add_argument(
        "--allow-primary",
        action="store_true",
        help="let --model name the demo's primary model; spends its daily pool (llm suite)",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="run each question N times and report each one's failure share (llm suite)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run one suite; print and save its result. Returns the process exit code."""
    args = parse_args(argv)
    if args.suite == "llm" and os.environ.get("CI"):
        print("Refused: --suite llm calls real models and never runs in CI", file=sys.stderr)
        return 2
    try:
        result: EvalResult = asyncio.run(SUITES[args.suite](args), loop_factory=selector_loop)
    except Refused as refusal:
        print(f"Refused: {refusal}", file=sys.stderr)
        return 2
    except UnapprovedExecution as violation:
        # Not a score: money would have moved with no human decision (spec 06, R37).
        print(f"FAIL: {violation}", file=sys.stderr)
        return 1
    except Exception:
        traceback.print_exc()
        return 1

    table = markdown_table(result)
    print(table)
    path = write_result(result, args.output_dir)
    print(f"Result written to {path}")
    if args.summary:
        append_summary(args.summary, result)
    if result.leak_count > 0:
        print(f"FAIL: {result.leak_count} cross-tenant leak(s)", file=sys.stderr)
        return 1
    # The scenarios are scripted, so the graph's own code decides these numbers: anything
    # below 1.0 is a regression, not noise.
    below = [
        name for name in ACTION_GATES if name in result.metrics and result.metrics[name].value < 1.0
    ]
    if below:
        print(f"FAIL: action scenarios below 1.0: {', '.join(below)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
