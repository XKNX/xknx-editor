"""The Device Overview draws only the rows that show; the others keep their room."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from unittest.mock import Mock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.cockpit import ui as cockpit_ui
from editor_gui.plugins.cockpit.service import CockpitRow, CockpitService
from editor_gui.plugins.cockpit.ui import CockpitPanel
from editor_gui.plugins.health.service import Severity

_COUNT = 500


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1200, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Table:
    """A panel with ``rows``, and what its last frame drew."""

    def __init__(self, rows: list[CockpitRow], monkeypatch: pytest.MonkeyPatch) -> None:
        self.service = Mock(spec=CockpitService)
        self.service.skipped_count.return_value = 0
        self.service.rows.return_value = rows
        self.selected: list[int] = []
        self.panel = CockpitPanel(self.service, self.selected.append, lambda: True)
        # The addresses drawn, with the top of their rows.
        self.drawn: dict[str, float] = {}
        self.scroll_max = 0.0
        self.scroll_to: float | None = None
        row_selectable, end_table = cockpit_ui.row_selectable, imgui.end_table

        def record_row(label: str, *args: int) -> tuple[bool, bool]:
            self.drawn[label.split("##")[0]] = imgui.get_cursor_pos_y()
            return row_selectable(label, bool(args[0]), *args[1:])

        def record_table() -> None:
            self.scroll_max = imgui.get_scroll_max_y()
            if self.scroll_to is not None:
                imgui.set_scroll_y(self.scroll_to)
            end_table()

        monkeypatch.setattr(cockpit_ui, "row_selectable", record_row)
        monkeypatch.setattr(imgui, "end_table", record_table)

    def frame(self) -> list[str]:
        for _ in range(3):
            self.drawn.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1100, 400))
            imgui.begin("Device Overview")
            self.panel.render()
            imgui.end()
            imgui.end_frame()
        return list(self.drawn)


def _row(i: int, **more: object) -> CockpitRow:
    row = CockpitRow(i, f"1.{i // 250 + 1}.{i % 250}", f"Device {i}", "Actuator", "")
    for name, value in more.items():
        setattr(row, name, value)
    return row


@pytest.mark.usefixtures("context")
def test_only_the_rows_that_show_are_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(i) for i in range(_COUNT)]
    table = _Table(rows, monkeypatch)
    first = table.frame()
    assert first == [r.individual_address for r in rows[: len(first)]]
    assert 5 < len(first) < 50

    # Every row keeps its room: the last ones are at the end of the scroll range.
    tops = list(table.drawn.values())
    height = tops[1] - tops[0]
    assert table.scroll_max > height * (_COUNT - 50)
    table.scroll_to = table.scroll_max
    last = table.frame()
    assert last[-1] == rows[-1].individual_address
    assert len(last) < 50
    assert table.drawn[last[-1]] == pytest.approx(tops[0] + height * (_COUNT - 1))


@pytest.mark.usefixtures("context")
def test_the_filters_find_rows_out_of_view(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(i) for i in range(_COUNT)]
    rows[400].issues = [(Severity.ERROR, "No address")]
    table = _Table(rows, monkeypatch)
    table.panel._filter = "Device 49"  # pyright: ignore[reportPrivateUsage]
    assert table.frame() == [rows[i].individual_address for i in (49, *range(490, 500))]
    table.panel._filter = ""  # pyright: ignore[reportPrivateUsage]
    table.panel._attention_only = True  # pyright: ignore[reportPrivateUsage]
    assert table.frame() == [rows[400].individual_address]
    # Another project.
    table.panel._attention_only = False  # pyright: ignore[reportPrivateUsage]
    table.service.rows.return_value = [_row(7)]
    assert table.frame() == [_row(7).individual_address]


@pytest.mark.usefixtures("context")
def test_line_breaks_do_not_make_a_row_higher(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(i) for i in range(6)]
    rows[0].description = "\n\nHall\n"
    rows[1].name = "Switch\nactuator"
    rows[2].description = "First line\nsecond line"
    rows[3].product_name = "Push button\n4-gang"
    rows[4].issues = [(Severity.WARNING, "Not\nloaded")]
    table = _Table(rows, monkeypatch)
    table.frame()
    tops = list(table.drawn.values())
    heights = {round(b - a, 2) for a, b in pairwise(tops)}
    assert len(heights) == 1
