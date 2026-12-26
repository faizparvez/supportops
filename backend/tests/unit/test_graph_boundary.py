"""The checkpointer boundary (spec 06, AC2, ADR-0011).

LangGraph's checkpoint tables sit outside row-level security, so the only protection is that
every path to them goes through the ownership guard. These tests make that structural: one
module touches the checkpointer, its public methods take an `OwnedConversation`, and the one
method that takes raw ids has a single caller.
"""

import ast
import inspect
import typing
from collections.abc import Iterator, Sequence
from pathlib import Path
from uuid import UUID

from supportops.chat.ownership import OwnedConversation

SRC = Path(__file__).resolve().parents[2] / "src" / "supportops"
RUNNER = SRC / "graph" / "runner.py"


def source_files() -> Iterator[Path]:
    yield from (p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)


def imported_modules(tree: ast.AST) -> Iterator[str]:
    """Every module a file imports, wherever the import statement sits (also inside functions)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


# The M0b memory spike measures the saver with its own throwaway tables. It is off by default
# (SPIKE_ENABLED), runs nothing for customers and reads no conversation, so it is the one
# exception. Remove it from here when the spike is retired.
SPIKE_EXCEPTION = {"spike/steps.py"}


def test_only_the_runner_imports_the_checkpointer() -> None:
    importers = {
        path.relative_to(SRC).as_posix()
        for path in source_files()
        if any(
            module == "langgraph.checkpoint" or module.startswith("langgraph.checkpoint.")
            for module in imported_modules(ast.parse(path.read_text(encoding="utf-8")))
        )
    }

    assert importers - SPIKE_EXCEPTION == {"graph/runner.py"}


def holds_raw_ids(annotation: object) -> bool:
    """True for UUID and for any generic over UUID, such as Sequence[UUID] or list[UUID]."""
    return annotation is UUID or UUID in typing.get_args(annotation)


def test_runner_methods_take_an_owned_conversation_not_ids() -> None:
    from supportops.graph.runner import GraphRunner

    public = {
        name: method
        for name, method in inspect.getmembers(GraphRunner, inspect.isfunction)
        if not name.startswith("_")
    }
    assert {"run_turn", "is_finished", "delete_threads"} <= set(public)

    for name, method in public.items():
        hints = typing.get_type_hints(method)
        parameters = [p for p in inspect.signature(method).parameters if p != "self"]
        raw = [p for p in parameters if holds_raw_ids(hints.get(p))]
        if name == "delete_threads":
            assert hints["conversation_ids"] == Sequence[UUID]
            continue
        assert raw == [], f"{name} takes raw ids: {raw}"
        assert hints[parameters[0]] is OwnedConversation, (
            f"{name} must take OwnedConversation first"
        )


def test_delete_threads_is_called_only_by_demo_cleanup() -> None:
    callers = set()
    for path in source_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name == "delete_threads":
                callers.add(path.relative_to(SRC).as_posix())

    assert callers == {"demo/cleanup.py"}
