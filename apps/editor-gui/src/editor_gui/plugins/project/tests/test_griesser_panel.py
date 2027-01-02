"""The Griesser tab drawn headless: each channel's product and motor, a choice made in a
drop-down, the copy to the other channels and a refused change."""

from __future__ import annotations

from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.smarttouch_panel_support import imgui_context
from editor_gui.plugins.project.ui import tab_blocks as ui
from editor_gui.plugins.project.ui.griesser import GriesserPanel
from packages.vendor.tests.griesser_fixtures import synthetic
from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.app.plugins.project.tests.griesser_support import (
    device,
    set_value,
    value,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.vendor.griesser import MOTOR, PRODUCT, parameter
from xknxeditor.vendor.griesser.library import PRODUCT_PARAMETERS

# pyright: reportPrivateUsage=false


@pytest.fixture
def griesser(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    yield proj, node_id
    proj.close()


class Combos:
    """Records the drop-downs of the last frame, opens the ones of ``open`` (by their order:
    channel 1 product, channel 1 motor, channel 2 product, ...) and picks the entries of
    ``pick``; the buttons of ``press`` report a click once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.previews: list[str] = []
        self.entries: list[str] = []
        self.open: set[int] = set()
        self.pick: set[str] = set()
        self.press: list[str] = []

        real_new_frame = imgui.new_frame

        def new_frame() -> None:
            self.previews.clear()
            self.entries.clear()
            real_new_frame()

        def begin(_label: str, preview: str, *_a: Any, **_k: Any) -> bool:
            self.previews.append(preview)
            return len(self.previews) - 1 in self.open

        def selectable(label: str, selected: bool, *_a: Any, **_k: Any):
            self.entries.append(label)
            return label in self.pick, selected

        real_button = imgui.button

        def button(label: str, *args: Any, **kwargs: Any) -> bool:
            real_button(label, *args, **kwargs)
            if label in self.press:
                self.press.remove(label)
                return True
            return False

        monkeypatch.setattr(imgui, "new_frame", new_frame)
        monkeypatch.setattr(ui, "begin_combo", begin)
        monkeypatch.setattr(ui, "end_combo", lambda: None)
        monkeypatch.setattr(imgui, "selectable", selectable)
        monkeypatch.setattr(imgui, "button", button)


def draw(panel: GriesserPanel, proj, node_id) -> None:
    imgui.new_frame()
    imgui.set_next_window_size(imgui.get_io().display_size)
    imgui.begin("Configuration")
    panel.render(device(proj, node_id))
    imgui.end()
    imgui.end_frame()


def test_each_channel_shows_its_product_and_motor(griesser, monkeypatch):
    proj, node_id = griesser
    combos = Combos(monkeypatch)
    set_value(proj, node_id, parameter(PRODUCT_PARAMETERS[0], 2), "7")
    with imgui_context():
        draw(GriesserPanel(proj), proj, node_id)
    assert combos.previews == [
        "General: Venetian blind open",
        "Standard",
        f"General: Venetian blind open {S.CHANGED}",
        "Standard",
    ]


def test_an_unknown_product_is_shown_with_its_value(griesser, monkeypatch):
    proj, node_id = griesser
    combos = Combos(monkeypatch)
    set_value(proj, node_id, parameter(PRODUCT, 1), "OTHER\\5")
    with imgui_context():
        draw(GriesserPanel(proj), proj, node_id)
    assert combos.previews[0] == "Unknown (OTHER\\5)"


def test_a_hidden_product_is_listed_only_where_it_is_chosen(griesser, monkeypatch):
    proj, node_id = griesser
    combos = Combos(monkeypatch)
    combos.open = {0, 2}
    set_value(proj, node_id, parameter(PRODUCT, 2), "GRIESSER\\2066")
    with imgui_context():
        draw(GriesserPanel(proj), proj, node_id)
    hidden = "Lamisol (2066)##GRIESSER:2066"
    assert combos.entries.count(hidden) == 1
    assert combos.entries.count("Lamisol open##GRIESSER:2001") == 2
    # Only the product value is set: its settings are not the product's.
    assert combos.previews[2] == f"Griesser: Lamisol (2066) {S.CHANGED}"


def test_a_product_and_a_motor_are_chosen_in_their_drop_downs(griesser, monkeypatch):
    proj, node_id = griesser
    combos = Combos(monkeypatch)
    panel = GriesserPanel(proj)
    with imgui_context():
        combos.open, combos.pick = {0}, {"Lamisol open##GRIESSER:2001"}
        draw(panel, proj, node_id)
        assert value(proj, node_id, parameter(PRODUCT, 1)) == "GRIESSER\\2001"
        assert value(proj, node_id, parameter(PRODUCT, 2)) == ""
        combos.open, combos.pick = {1}, {"Griesser EKxx.51-01##2"}
        draw(panel, proj, node_id)
    assert value(proj, node_id, parameter(MOTOR, 1)) == "2"
    assert value(proj, node_id, parameter(MOTOR, 2)) == "1"


def test_a_channel_is_copied_to_the_others(griesser, monkeypatch):
    proj, node_id = griesser
    combos = Combos(monkeypatch)
    proj.griesser_set(node_id, [1], library="GRIESSER", product=2001, motor=2)
    set_value(proj, node_id, parameter("PID_PR_WIPPDAUER", 1), "8")
    combos.press = [S.COPY_TO_ALL]
    with imgui_context():
        draw(GriesserPanel(proj), proj, node_id)
    assert value(proj, node_id, parameter(PRODUCT, 2)) == "GRIESSER\\2001"
    assert value(proj, node_id, parameter(MOTOR, 2)) == "2"
    assert value(proj, node_id, parameter("PID_PR_WIPPDAUER", 2)) == "8"


def test_a_refused_change_is_shown(griesser, monkeypatch):
    proj, node_id = griesser
    combos = Combos(monkeypatch)
    panel = GriesserPanel(proj)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("refused")

    monkeypatch.setattr(proj, "griesser_set", refuse)
    with imgui_context():
        combos.open, combos.pick = {1}, {"Standard##1"}
        draw(panel, proj, node_id)
        assert panel.sessions.of(node_id).error == "refused"
        draw(panel, proj, node_id)
        monkeypatch.setattr(proj, "griesser_set", lambda *_a, **_k: None)
        draw(panel, proj, node_id)
    assert not panel.sessions.of(node_id).error


def test_a_device_without_choices_shows_why(griesser, monkeypatch):
    proj, node_id = griesser
    shown: list[str] = []

    def not_an_actuator(_node_id: int) -> None:
        raise ValueError(S.NOT_AN_ACTUATOR)

    monkeypatch.setattr(proj, "griesser_view", not_an_actuator)
    monkeypatch.setattr(imgui, "text_wrapped", shown.append)
    with imgui_context():
        draw(GriesserPanel(proj), proj, node_id)
    assert shown == [S.NOT_AN_ACTUATOR]


def test_a_narrow_table_keeps_the_whole_product_text(griesser, monkeypatch):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT_PARAMETERS[0], 1), "7")
    widths: list[tuple[str, float]] = []
    real_begin = ui.begin_combo

    def begin(label: str, preview: str, *args: Any, **kwargs: Any) -> bool:
        widths.append((preview, imgui.calc_item_width()))
        return real_begin(label, preview, *args, **kwargs)

    monkeypatch.setattr(ui, "begin_combo", begin)
    panel = GriesserPanel(proj)
    with imgui_context(375, 700):
        for _ in range(3):
            widths.clear()
            draw(panel, proj, node_id)
        style = imgui.get_style()
        arrow = imgui.get_frame_height() + 2 * style.frame_padding.x
        for preview, width in widths:
            assert width >= imgui.calc_text_size(preview).x + arrow, preview
    assert widths[0][0].endswith(S.CHANGED)
