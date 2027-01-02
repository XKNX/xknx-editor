"""The B.E.G. DALI tab drawn headless: the gateway, the list of DALI devices, a selected device's
groups, scenes and parameters, the warning on the binding, and the changes made in it."""

from __future__ import annotations

from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.smarttouch_panel_support import imgui_context
from editor_gui.plugins.project.ui import beg_dali as ui
from editor_gui.plugins.project.ui.beg_dali import BegDaliPanel, view_of
from editor_gui.widgets.number_field import range_text
from xknxeditor.app.plugins.project.beg_dali.strings import S
from xknxeditor.app.plugins.project.tests.beg_dali_support import (
    beg_project,
    gateway_project,
    store,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import current

_MAX_LEVEL = "LNG_PARAM_VALUELNG_PARAM_MAX_LEVEL"
_FADE_TIME = "LNG_PARAM_VALUELNG_PARAM_FADE_TIME"


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    proj, node_id = beg_project(tmp_path, monkeypatch)
    yield proj, node_id
    proj.close()


@pytest.fixture
def configured(gateway):
    proj, node_id = gateway
    store(proj, node_id, gateway_project())
    return proj, node_id


class Drawn:
    """Opens every header, records the texts, headers and selectables drawn, and lets the
    widgets named in ``changes`` report a change to the value given."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        self.headers: list[str] = []
        self.selectables: list[str] = []
        self.checkboxes: list[str] = []
        self.combos: dict[str, list[str]] = {}
        # The entry each drop-down shows, and whether it is grayed.
        self.selected: dict[str, tuple[int, bool]] = {}
        self.changes: dict[str, Any] = {}
        self._grayed = 0

        def header(label: str, _flags: int = 0) -> bool:
            self.headers.append(label.split("###", 1)[0])
            return True

        def recording(real: Any) -> Any:
            def draw(text: str, *args: Any) -> None:
                self.texts.append(text)
                real(text, *args)

            return draw

        real_selectable = imgui.selectable

        def selectable(label: str, selected: bool, *args: Any) -> tuple[bool, bool]:
            self.selectables.append(label)
            real_selectable(label, selected, *args)
            return label in self.changes, selected

        def checkbox(label: str, value: bool, **_kwargs: Any) -> tuple[bool, bool]:
            self.checkboxes.append(label)
            if label in self.changes:
                return True, self.changes.pop(label)
            return False, value

        def combo(label: str, current: int, items: list[str]) -> tuple[bool, int]:
            self.combos[label] = items
            self.selected[label] = current, self._grayed > 0
            if label in self.changes:
                return True, self.changes.pop(label)
            return False, current

        real_begin, real_end = imgui.begin_disabled, imgui.end_disabled

        def begin_disabled(disabled: bool = True) -> None:
            self._grayed += disabled
            real_begin(disabled)

        def end_disabled() -> None:
            self._grayed = max(0, self._grayed - 1)
            real_end()

        monkeypatch.setattr(imgui, "begin_disabled", begin_disabled)
        monkeypatch.setattr(imgui, "end_disabled", end_disabled)
        monkeypatch.setattr(ui, "collapsing_header", header)
        monkeypatch.setattr(ui, "checkbox", checkbox)
        monkeypatch.setattr(ui, "combo", combo)
        for name in ("text", "text_wrapped", "text_disabled"):
            monkeypatch.setattr(imgui, name, recording(getattr(imgui, name)))
        monkeypatch.setattr(imgui, "selectable", selectable)


def draw(panel: BegDaliPanel, proj, node_id, frames: int = 1) -> None:
    with imgui_context():
        for _ in range(frames):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.get_io().display_size)
            imgui.begin("Configuration")
            panel.render(current(proj, node_id), proj)
            imgui.end()
            imgui.end_frame()


def _parameter(proj, node_id: int, key: str):
    """A parameter of the lamp (DALI device 1)."""
    return next(p for p in proj.beg_dali(node_id).devices[0].parameters if p.key == key)


def _select(panel: BegDaliPanel, node_id: int, dali_device: int) -> None:
    panel._selected[node_id] = dali_device  # pyright: ignore[reportPrivateUsage]


def test_a_gateway_without_a_configuration(gateway, monkeypatch):
    proj, node_id = gateway
    drawn = Drawn(monkeypatch)

    draw(BegDaliPanel(), proj, node_id)

    assert S.NOTHING_STORED in drawn.texts
    assert drawn.headers == [S.GATEWAY, f"{S.DEVICES} (0)"]
    assert S.NO_DEVICES in drawn.texts
    assert "DA64-230/KNX REG" in drawn.texts


def test_the_list_of_devices(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)

    draw(BegDaliPanel(), proj, node_id)

    assert drawn.selectables == [
        "Fluorescent lamp##1",
        "Colour control##2",
        "B.E.G. DALI-LINK Sensor##3",
        "B.E.G. PBM-4W##4",
    ]
    assert S.SELECT_DEVICE in drawn.texts
    assert S.NOTHING_STORED not in drawn.texts
    # The lamp is bound to device number 0, which the parameters leave off.
    assert S.mismatches("0", 1) in drawn.texts


def test_a_click_selects_a_device(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    drawn.changes["Colour control##2"] = True
    panel = BegDaliPanel()

    draw(panel, proj, node_id)
    drawn.changes.clear()
    drawn.headers.clear()
    drawn.checkboxes.clear()
    draw(panel, proj, node_id)

    assert "Colour control (Colour control)" in drawn.texts
    count = len(proj.beg_dali(node_id).devices[1].parameters)
    assert drawn.headers[2:] == [S.GROUPS, S.SCENES, f"{S.PARAMETERS} ({count})"]
    assert [f"{S.GROUP.format(number=n)}##{n}" for n in range(16)] == [
        label for label in drawn.checkboxes if label.startswith(S.GROUP[:3])
    ]


@pytest.mark.parametrize(
    ("dali_device", "hint", "scenes"),
    [(3, S.TARGET_GROUP_HINT, False), (4, S.CHANNEL_GROUPS_HINT, False), (1, "", True)],
)
def test_what_each_kind_of_device_shows(
    configured, monkeypatch, dali_device: int, hint: str, scenes: bool
):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, dali_device)

    draw(panel, proj, node_id)

    assert (S.SCENES in drawn.headers) is scenes
    if hint:
        assert hint in drawn.texts
    # The sections of the parameters in the vendor's texts, never its keys.
    assert not any(text.startswith("LNG_") for text in drawn.texts)


def test_a_group_ticked(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    drawn.changes[f"{S.GROUP.format(number=3)}##3"] = True
    panel = BegDaliPanel()
    _select(panel, node_id, 1)

    draw(panel, proj, node_id)

    assert proj.beg_dali(node_id).devices[0].groups == (3,)


def test_a_lamp_put_into_a_scene(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    drawn.changes["##in_scene"] = True
    panel = BegDaliPanel()
    _select(panel, node_id, 1)

    draw(panel, proj, node_id)

    # The first scene drawn: the change ends the frame's checkbox for it.
    assert proj.beg_dali(node_id).devices[0].scenes[0] == 100


def test_a_choice(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 1)
    fade = _parameter(proj, node_id, _FADE_TIME)
    drawn.changes[f"##{_FADE_TIME}"] = 2

    draw(panel, proj, node_id)

    assert _parameter(proj, node_id, _FADE_TIME).value == fade.choices[2].value


def test_a_device_number_chosen(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 3)
    # "Not bound", then device number 0, 1, 2, ...
    drawn.changes["##device_number"] = 3

    draw(panel, proj, node_id)

    choices = drawn.combos["##device_number"]
    assert (choices[0], choices[3], len(choices)) == (
        S.NOT_BOUND,
        S.device_slot(2),
        65,
    )
    assert proj.beg_dali(node_id).devices[2].device_number == 2


def test_a_device_number_released(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 1)
    drawn.changes["##device_number"] = 0

    draw(panel, proj, node_id)

    assert proj.beg_dali(node_id).devices[0].device_number is None


def test_a_device_number_taken_is_refused(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 2)
    drawn.changes["##device_number"] = 1

    draw(panel, proj, node_id, frames=2)

    taken = S.NUMBER_TAKEN.format(number=0, device="Fluorescent lamp")
    assert any(taken in text for text in drawn.texts)
    assert proj.beg_dali(node_id).devices[1].device_number is None


def test_a_switch(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 1)
    key = "LNG_PARAM_GROUPLNG_PARAM_GROUP_7"
    drawn.changes[f"##{key}"] = True

    draw(panel, proj, node_id)

    assert _parameter(proj, node_id, key).value == 1
    assert proj.beg_dali(node_id).devices[0].groups == (7,)


def test_a_number_typed(configured, monkeypatch):
    proj, node_id = configured
    Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 1)
    typed = {f"##{node_id}_1_{_MAX_LEVEL}": "80"}

    def input_text(label: str, text: str, *_args: Any) -> tuple[bool, str]:
        return label in typed, typed.get(label, text)

    monkeypatch.setattr(imgui, "input_text", input_text)
    monkeypatch.setattr(ui, "finished_edit", lambda before, after: before != after)

    draw(panel, proj, node_id)

    assert _parameter(proj, node_id, _MAX_LEVEL).value == 80


def test_a_number_out_of_range_is_refused(configured, monkeypatch):
    proj, node_id = configured
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 1)
    typed = {f"##{node_id}_1_{_MAX_LEVEL}": "0"}

    def input_text(label: str, text: str, *_args: Any) -> tuple[bool, str]:
        return label in typed, typed.get(label, text)

    monkeypatch.setattr(imgui, "input_text", input_text)
    monkeypatch.setattr(ui, "finished_edit", lambda before, after: before != after)

    draw(panel, proj, node_id, frames=2)

    assert range_text(1, 100) in drawn.texts
    assert _parameter(proj, node_id, _MAX_LEVEL).value == 100


def test_the_texts_are_made_once_per_summary(configured, monkeypatch):
    proj, node_id = configured
    made: list[object] = []

    def counted(summary: Any) -> Any:
        made.append(summary)
        return view_of(summary)

    monkeypatch.setattr(ui, "view_of", counted)
    panel = BegDaliPanel()

    draw(panel, proj, node_id, frames=3)
    assert len(made) == 1
    proj.beg_dali_set_location(node_id, 3, "Hall")
    draw(panel, proj, node_id)

    assert len(made) == 2


def test_a_device_that_is_no_gateway(tmp_path, monkeypatch):
    from xknxeditor.app.plugins.project.tests.beg_dali_support import synthetic

    proj, node_id = beg_project(
        tmp_path, monkeypatch, synthetic("M-00C8_A-7415-10-0000")
    )
    drawn = Drawn(monkeypatch)
    try:
        draw(BegDaliPanel(), proj, node_id)
    finally:
        proj.close()
    assert drawn.texts == [S.NOT_A_GATEWAY]


_CHANNEL = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_ENABLE_CH1"
_MODE = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_MASTER_OPERATING_MODE"


def _sensor_drawn(proj, node_id, monkeypatch, changes: dict[str, Any] | None = None):
    drawn = Drawn(monkeypatch)
    drawn.changes.update(changes or {})
    panel = BegDaliPanel()
    _select(panel, node_id, 3)
    draw(panel, proj, node_id)
    return drawn


def _sensor(proj, node_id: int, key: str) -> int:
    return next(
        p for p in proj.beg_dali(node_id).devices[2].parameters if p.key == key
    ).value


def test_channel_1_and_the_operating_mode(configured, monkeypatch):
    proj, node_id = configured
    channel, mode = f"##{_CHANNEL}", f"##{_MODE}"

    # Semi-automatic: channel 1 shows "on" (its first entry).
    proj.beg_dali_set_parameter(node_id, 3, _MODE, 1)
    drawn = _sensor_drawn(proj, node_id, monkeypatch)
    assert (drawn.selected[channel], drawn.selected[mode]) == ((0, False), (1, False))
    # Choosing "on" again keeps the mode.
    _sensor_drawn(proj, node_id, monkeypatch, {channel: 0})
    assert _sensor(proj, node_id, _MODE) == 1

    # Channel 1 off: the mode shows that (an entry after the modes) and is grayed.
    _sensor_drawn(proj, node_id, monkeypatch, {channel: 1})
    drawn = _sensor_drawn(proj, node_id, monkeypatch)
    assert (drawn.selected[channel], drawn.selected[mode]) == ((1, False), (3, True))

    _sensor_drawn(proj, node_id, monkeypatch, {channel: 0})
    _sensor_drawn(proj, node_id, monkeypatch, {mode: 2})
    drawn = _sensor_drawn(proj, node_id, monkeypatch)
    assert (drawn.selected[channel], drawn.selected[mode]) == ((0, False), (2, False))
    assert (_sensor(proj, node_id, _CHANNEL), _sensor(proj, node_id, _MODE)) == (2, 2)


def test_values_are_shown_with_their_units_and_labels_in_title_case(
    gateway, monkeypatch
):
    from xknxeditor.dali.beg import editing

    proj, node_id = gateway
    store(proj, node_id, editing.add_virtual_devices(gateway_project(), 1))
    drawn = Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 5)
    draw(panel, proj, node_id)
    assert {"7 days", "52 weeks", "100%"} <= set(drawn.texts)
    assert "Emergency Light" in drawn.texts

    drawn = _sensor_drawn(proj, node_id, monkeypatch)
    assert {"2500Lux", "Target Group", "Basic Settings"} <= set(drawn.texts)


def test_nothing_typed_or_selected_reaches_another_project(configured, monkeypatch):
    proj, node_id = configured
    Drawn(monkeypatch)
    panel = BegDaliPanel()
    _select(panel, node_id, 1)
    draw(panel, proj, node_id)
    panel._error = "refused"
    ids: list[object] = []
    push_id = imgui.push_id
    monkeypatch.setattr(imgui, "push_id", lambda key: (ids.append(key), push_id(key)))
    draw(panel, proj, node_id)
    assert panel._selected == {node_id: 1} and panel._error

    # The same file again counts as another project: it may have been changed.
    first = ids[0]
    ids.clear()
    panel._buffers["left over"] = "typed"
    proj.open(proj.path)
    draw(panel, proj, node_id)
    assert not panel._selected and not panel._error and not panel._buffers
    # The id imgui keeps the text being typed by.
    assert ids[0] != first
