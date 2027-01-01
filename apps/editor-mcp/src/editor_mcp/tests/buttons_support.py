from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest

from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.project import button_runner
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0001-01-0000"
ONLINE = f"{APP}_B-2"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent
            / "packages"
            / "prod"
            / "tests"
            / "fixtures"
            / "calculations_application.xml"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("calculations_application.xml not found")


@pytest.fixture(autouse=True)
def _offline_handlers_end_in_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """An offline handler that is not done within ``ButtonRunner.WAIT`` ends when the app's
    frame loop polls the runner; there is no frame loop here, so the press waits until the
    handler has ended (on a busy machine 0.2 s is not always enough)."""
    monkeypatch.setattr(button_runner.ButtonRunner, "WAIT", 30.0)


def _setup(
    tmp_path: Path, change: Callable[[str], str] = lambda application: application
) -> tuple[Any, OperationsService, int]:
    """A project with one device of the made-up application (its XML after ``change``)."""
    ctx = _build_ctx(tmp_path)
    assert ctx.api.operations is not None
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    text = change(_fixture().read_text(encoding="utf-8"))
    app = parse_application_xml(text.encode(), "M-00FA")[0]
    node_id = project.add_device("P-1", "HP-1", "Calc", app, address=5)
    assert node_id is not None
    return ctx, ctx.api.operations, node_id


def _queue(
    operations: OperationsService, start: Callable[[QueueItem], Future[Any]]
) -> None:
    operations.program_queue = ProgramQueue(is_busy=lambda: False, start=start)
