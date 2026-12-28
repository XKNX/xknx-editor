"""Guardrails for the Playwright browser UI tests: every browser test carries the ``playwright``
marker so CI runs it in its dedicated job without duplication, and ``XKNX_REQUIRE_PLAYWRIGHT=1``
prevents silent skips."""

from __future__ import annotations

import ast
import contextlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.tests import web_support

_TESTS_DIR = Path(__file__).resolve().parent


def _has_playwright_marker(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        if (
            isinstance(decorator, ast.Attribute)
            and decorator.attr == "playwright"
            and isinstance(decorator.value, ast.Attribute)
            and decorator.value.attr == "mark"
        ):
            return True
    return False


def _calls_chromium(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == "_chromium"
        for child in ast.walk(node)
    )


def test_every_chromium_test_carries_the_playwright_marker() -> None:
    unmarked: list[str] = []
    found = 0
    for path in sorted(_TESTS_DIR.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and node.name.startswith("test_")
                and _calls_chromium(node)
            ):
                found += 1
                if not _has_playwright_marker(node):
                    unmarked.append(f"{path.name}::{node.name}")
    assert found >= 16
    assert unmarked == []


def test_playwright_import_skips_locally_and_fails_when_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(_name: str) -> Any:
        raise ModuleNotFoundError("No module named 'playwright'")

    monkeypatch.setattr(web_support, "import_module", missing)
    monkeypatch.setattr(
        pytest,
        "importorskip",
        lambda name: pytest.skip(f"missing {name}"),
    )

    monkeypatch.delenv("XKNX_REQUIRE_PLAYWRIGHT", raising=False)
    with pytest.raises(pytest.skip.Exception):
        web_support._playwright()

    monkeypatch.setenv("XKNX_REQUIRE_PLAYWRIGHT", "1")
    with pytest.raises(ModuleNotFoundError):
        web_support._playwright()


def test_chromium_launch_failure_skips_locally_and_fails_when_required(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class FakeError(Exception):
        pass

    class FakeChromium:
        executable_path = str(tmp_path / "missing-chromium")

        def launch(self, **_kwargs: Any) -> Any:
            raise FakeError("browser executable missing")

    @contextlib.contextmanager
    def sync_playwright() -> Iterator[Any]:
        yield SimpleNamespace(chromium=FakeChromium())

    fake_api = SimpleNamespace(Error=FakeError, sync_playwright=sync_playwright)
    monkeypatch.setattr(web_support, "_playwright", lambda: fake_api)

    monkeypatch.delenv("XKNX_REQUIRE_PLAYWRIGHT", raising=False)
    with pytest.raises(pytest.skip.Exception), web_support._chromium():
        pass

    monkeypatch.setenv("XKNX_REQUIRE_PLAYWRIGHT", "1")
    with pytest.raises(FakeError), web_support._chromium():
        pass
