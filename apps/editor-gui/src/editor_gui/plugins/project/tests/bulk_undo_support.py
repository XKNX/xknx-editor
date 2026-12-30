from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log, run_short=None)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


@contextmanager
def _hold_io_lock(proj: ProjectService) -> Iterator[None]:
    # The lock is reentrant, so a background thread must own it.
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(proj.io_lock.acquire, timeout=60).result()
        try:
            yield
        finally:
            worker.submit(proj.io_lock.release).result()


def _reserve(proj: ProjectService, node_id: int) -> list[str]:
    refused: list[str] = []
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, node_id) else None, refused.append
    )
    return refused


def _loaded_groups(proj: ProjectService, *nodes: int) -> list[bool]:
    infos = [proj.get_device_info(node) for node in nodes]
    return [info is not None and info.communication_part_loaded for info in infos]


def _refused_both_ways(
    proj: ProjectService, peer: int, step: Callable[[], object]
) -> None:
    """``step`` is refused while ``peer`` is programmed, and so are its undo and redo."""
    before, history = proj.cursor, proj.history()
    refused = _reserve(proj, peer)
    step()
    assert refused == ["busy"]
    assert (proj.cursor, proj.history()) == (before, history)
    proj.set_programming_guard(lambda _: None)
    step()
    after = proj.cursor
    assert after != before
    refused = _reserve(proj, peer)
    assert not proj.undo()
    proj.jump_to(before)
    assert refused == ["busy", "busy"] and proj.cursor == after
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    refused = _reserve(proj, peer)
    assert not proj.redo()
    assert refused == ["busy"] and proj.cursor == before
    # Programming that cannot reach the step does not stop it.
    proj.set_programming_guard(lambda node: "busy" if node is None else None)
    assert proj.redo()
    assert proj.undo()
