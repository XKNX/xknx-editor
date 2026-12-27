"""One of several operations of the same device, named by its ``operation_id``."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from editor_mcp import tools as tools_package
from editor_mcp.tests.server_support import _FIXTURE
from xknxeditor.app.plugins.project.program_queue import (
    ProgramQueue,
    QueueItem,
)

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


def _calls(function: ast.FunctionDef) -> set[str]:
    return {
        node.func.id
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }


def test_every_tool_that_starts_an_operation_returns_its_id() -> None:
    """Each tool that comes to ``note_operation``, also through helpers, is registered with
    ``queued=True``, and no other one."""
    functions: dict[str, dict[str, ast.FunctionDef]] = {}
    for path in Path(tools_package.__path__[0]).glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions[path.stem] = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name != "register"
        }
    shared = {
        name: functions["connection"][name]
        for name in ("wait_for_operation", "run_queued_action")
    }
    starting: set[str] = set()
    declared: set[str] = set()
    for module in functions.values():
        known = shared | module

        def reaches(name: str, known: Any = known, seen: Any = None) -> bool:
            seen = set() if seen is None else seen
            if name == "note_operation":
                return True
            if name in seen or name not in known:
                return False
            seen.add(name)
            return any(reaches(n, known, seen) for n in _calls(known[name]))

        for name, function in module.items():
            for decorator in function.decorator_list:
                if (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Name)
                    and decorator.func.id == "tool"
                ):
                    if reaches(name):
                        starting.add(name)
                    if any(k.arg == "queued" for k in decorator.keywords):
                        declared.add(name)
    assert len(starting) > 40
    assert starting == declared


def test_a_second_click_keeps_the_id_of_the_waiting_download() -> None:
    queue = ProgramQueue(is_busy=lambda: True, start=lambda _item: None)
    first, second = (QueueItem(1, "1.1.5", "D", None) for _ in range(2))
    queue.enqueue(first)
    queue.enqueue(second)
    assert queue.active == [first]
    assert queue.find(first.operation_id) is first
    assert queue.find(second.operation_id) is None
