"""What the editor shows of a device while its parameters load: its group objects at once, the
notice only after a moment, and the open tab stays."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.ui import configure
from xknxeditor.app.device import ComObject, Device

from ._parameter_window import (
    MODE,
    OTHER,
    TIME,
    ParameterWindow,
    application,
    open_window,
)


@pytest.fixture
def window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ParameterWindow]:
    with open_window(tmp_path, monkeypatch) as opened:
        yield opened


@pytest.fixture
def nodes(window: ParameterWindow) -> list[int]:
    app = application()
    return [window.add(name, app) for name in ("A", "B", "C")]


class _Loading:
    """Devices that are loading until ``done``, and what the window shows of them."""

    def __init__(
        self, window: ParameterWindow, monkeypatch: pytest.MonkeyPatch, *nodes: int
    ) -> None:
        self.done = False
        self.now = 100.0
        self.notices = 0
        self.objects: list[tuple[str, int]] = []
        table = window.panel._group_objects_table
        render = table.render

        def rendered(device: Device, objects: list[ComObject], *args: Any) -> None:
            self.objects.append((device.name, len(objects)))
            render(device, objects, *args)

        def notice() -> None:
            self.notices += 1

        def ready(device: Device) -> bool:
            return self.done or device.node_id not in nodes

        for node in nodes:
            window.device(node).release_dynamic_ui()
        monkeypatch.setattr(table, "render", rendered)
        monkeypatch.setattr(window.panel, "_application_ready", ready)
        monkeypatch.setattr(configure, "_render_loading_application", notice)
        clock = SimpleNamespace(monotonic=lambda: self.now)
        monkeypatch.setattr(configure, "time", clock)


def test_a_device_that_loads_shows_no_fields_and_soon_a_notice(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _c = nodes
    window.select(a)
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    assert window.shown_fields(b) == set()
    assert "editor_tab_params" in window.rects
    # Not at once: most devices are ready before anyone could read it.
    assert loading.notices == 0
    loading.now += 0.2
    window.frames(1)
    assert loading.notices == 1
    assert not window.device(b).evaluated
    loading.done = True
    window.frames(2)
    assert window.shown_fields(b) == {MODE, TIME, OTHER}


def test_the_group_objects_show_while_the_parameters_load(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _c = nodes
    window.project.set_param(window.device(b), MODE, "1")
    window.select(a)
    window.click("editor_tab_gos")
    window.frames(2)
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    loading.now += 0.2
    window.frames(2)
    name = window.device(b).name
    assert loading.objects and set(loading.objects) == {(name, 1)}
    assert not window.device(b).evaluated
    # The notice belongs to the parameters.
    assert loading.notices == 0
    window.click("editor_tab_params")
    window.frames(2)
    assert loading.notices > 0
    window.click("editor_tab_gos")
    loading.done = True
    loading.objects.clear()
    window.frames(2)
    assert set(loading.objects) == {(name, 1)}


def test_the_search_in_the_group_objects_stays_when_the_device_is_loaded(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when what was calculated for it builds the device again."""
    a, b, _c = nodes
    window.project.set_param(window.device(b), MODE, "1")
    window.select(a)
    window.click("editor_tab_gos")
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    table = window.panel._group_objects_table
    table._object_search = "Swi"
    window.frames(1)
    loading.done = True
    window.project._refresh_device(b)
    window.frames(2)
    assert table._object_search == "Swi"
    window.select(a)
    assert table._object_search == ""


def test_another_open_tab_stays_open_over_a_load(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _c = nodes
    window.select(a)
    window.open_channels()
    window.frames(2)
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    loading.now += 0.2
    window.frames(2)
    assert loading.notices > 0 and "editor_tab_params" not in window.rects
    loading.done = True
    window.frames(3)
    assert window.panel._tab == ""
    assert "editor_tab_modules" in window.rects and window.shown_fields(b) == set()
