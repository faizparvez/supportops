"""The checkpointer boundary (spec 06, AC2, ADR-0011).

LangGraph's checkpoint tables sit outside row-level security, so the only protection is that
every path to them goes through the ownership guard. These tests make that structural: one
module touches the checkpointer, its public methods take an `OwnedConversation`, and the one
method that takes raw ids has a single caller.
"""

import ast
import inspect
import re
import typing
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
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


# ---- phase C: the resume path and the refund executor (AC2, AC14)


def call_names(tree: ast.AST) -> Iterator[str]:
    """The name of everything called in a file, for `f(...)` and `obj.f(...)` alike."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            yield func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def depends_on(dependant: Any, target: object) -> bool:
    """True if a route's dependency tree includes this function, at any depth."""
    return any(dep.call is target or depends_on(dep, target) for dep in dependant.dependencies)


# The routes that reach the graph, and the file whose code runs the graph for each. Adding a
# route that depends on the runner fails this test until it is listed here and checked.
RUNNER_ROUTES = {
    ("POST", "/chat/{conversation_id}/messages"): "api/chat.py",
    ("POST", "/admin/approvals/{approval_id}/decision"): "refunds/decisions.py",
}


def test_every_route_that_reaches_the_runner_loads_the_owned_conversation_first() -> None:
    from fastapi.routing import APIRoute

    from support.settings import make_settings
    from supportops.api.chat import get_graph_runner
    from supportops.main import create_app

    app = create_app(make_settings(app_database_url=None))
    # include_router keeps each router's routes inside one wrapper; each router's own prefix is
    # already part of its route paths, and the app includes them with no extra prefix.
    routes = [
        route
        for included in app.routes
        for route in getattr(getattr(included, "original_router", None), "routes", [])
        if isinstance(route, APIRoute)
    ]
    found = {
        (method, route.path)
        for route in routes
        if depends_on(route.dependant, get_graph_runner)
        for method in route.methods
    }

    assert found == set(RUNNER_ROUTES)
    for path in set(RUNNER_ROUTES.values()):
        source = (SRC / path).read_text(encoding="utf-8")
        guard = source.find("load_owned_conversation(")
        graph = min(i for i in (source.find(".run_turn("), source.find(".resume(")) if i != -1)
        assert guard != -1 and guard < graph, f"{path} must call the ownership guard first"


def test_executed_is_written_only_by_the_mock_refund_executor() -> None:
    """No other module sets a refund's status to `executed`, in Python or in SQL text."""
    writers = set()
    for path in source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            sets_status = (
                isinstance(node, ast.keyword)
                and node.arg == "status"
                and isinstance(node.value, ast.Constant)
                and node.value.value == "executed"
            )
            sql_update = (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.search(r"SET[^;]*status\s*=\s*'executed'", node.value, re.IGNORECASE)
            )
            if sets_status or sql_update:
                writers.add(path.relative_to(SRC).as_posix())

    assert writers == {"refunds/service.py"}


def test_decided_approval_is_built_only_by_the_decision_service() -> None:
    builders = {
        path.relative_to(SRC).as_posix()
        for path in source_files()
        if "DecidedApproval" in call_names(ast.parse(path.read_text(encoding="utf-8")))
    }

    assert builders == {"refunds/decisions.py"}
