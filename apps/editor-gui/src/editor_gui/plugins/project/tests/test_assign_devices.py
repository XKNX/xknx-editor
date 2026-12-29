""" "Add > Existing Devices…" of a room: devices in no room are ticked with the mouse, one by one,
as a range or all shown, and go into the room together."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.buildings_actions_support import _device
from editor_gui.plugins.project.tests.buildings_view_support import _panel
from editor_gui.plugins.project.ui import assign_devices
from editor_gui.plugins.project.ui.spaces import SpacesPanel
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService


class _Window:
    """The Buildings view with its dialog open, used with a real mouse."""

    def __init__(
        self, project: ProjectService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.project = project
        self.notes: list[str] = []
        self.panel: SpacesPanel = _panel(project, self.notes)
        # What was drawn in the last frame: the checkboxes (label -> center, on the text), their
        # state, and the labels of the buttons with whether they can be clicked.
        self.boxes: dict[str, tuple[float, float]] = {}
        self.ticked: dict[str, bool] = {}
        self.buttons: dict[str, bool] = {}
        self._press: int | None = None
        real_checkbox, real_buttons = (
            assign_devices.checkbox,
            assign_devices.dialog_buttons,
        )

        def checkbox(label: str, value: bool) -> tuple[bool, bool]:
            result = real_checkbox(label, value)
            text = label.split("###")[0]
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            # On the text, not on the box.
            self.boxes[text] = (high.x - 4, (low.y + high.y) / 2)
            self.ticked[text] = value
            return result

        def dialog_buttons(*labels: str, enabled: list[bool], **kwargs: Any) -> Any:
            self.buttons = dict(zip(labels, enabled, strict=True))
            result = real_buttons(*labels, enabled=enabled, **kwargs)
            if self._press is not None and enabled[self._press]:
                result, self._press = self._press, None
            return result

        monkeypatch.setattr(assign_devices, "checkbox", checkbox)
        monkeypatch.setattr(assign_devices, "dialog_buttons", dialog_buttons)

    @property
    def dialog(self) -> assign_devices.AssignDevicesDialog:
        dialog = self.panel._assign_devices  # pyright: ignore[reportPrivateUsage]
        assert dialog is not None
        return dialog

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.boxes, self.ticked, self.buttons = {}, {}, {}
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(900, 700))
            imgui.begin("Buildings")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    def open(self, room: int) -> None:
        self.dialog.open(room)
        self.frames(4)

    def click(self, text: str, *, shift: bool = False) -> None:
        io = imgui.get_io()
        io.add_key_event(imgui.Key.mod_shift, shift)
        io.add_mouse_pos_event(*self.boxes[text])
        self.frames(2)
        io.add_mouse_button_event(0, True)
        self.frames(1)
        io.add_mouse_button_event(0, False)
        self.frames(2)
        io.add_key_event(imgui.Key.mod_shift, False)
        self.frames(1)

    def filter(self, text: str) -> None:
        self.dialog._filter = text  # pyright: ignore[reportPrivateUsage]
        self.frames(1)

    def press(self, button: int) -> None:
        self._press = button
        self.frames(2)

    def chosen(self) -> set[str]:
        """The rows ticked, without the checkbox of all."""
        return {
            text
            for text, ticked in self.ticked.items()
            if ticked and not text.startswith("All (")
        }


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    yield proj
    proj.close()


@pytest.fixture
def window(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Window]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Window(project, monkeypatch)
    imgui.destroy_context(ctx)


def _room(project: ProjectService, name: str = "Kitchen") -> int:
    room = project.create_space(project.get_space_tree()[0].id, "Room", name)
    assert room is not None
    return room


def _in(project: ProjectService, room: int) -> list[str]:
    space = project.find_space(room)
    assert space is not None
    return [device.name for device in space.devices]


def _row(number: int) -> str:
    return f"1.1.{number}  D{number}"


def test_the_ticked_devices_go_into_the_room_in_one_undo_step(
    project: ProjectService, window: _Window
) -> None:
    room = _room(project)
    for number in range(1, 6):
        _device(project, number)
    window.open(room)
    assert window.buttons == {"Add 0 Devices": False, S.ML_CANCEL: True}
    # A click on the name ticks a row, a second one unticks it.
    for number in (1, 2, 4):
        window.click(_row(number))
    window.click(_row(2))
    assert window.chosen() == {_row(1), _row(4)}
    # The button counts also what the filter hides.
    window.filter("D4")
    assert window.buttons["Add 2 Devices"]
    window.press(0)
    assert _in(project, room) == ["D1", "D4"]
    assert not window.notes and not window.buttons
    project.undo()
    assert _in(project, room) == []
    project.redo()
    assert _in(project, room) == ["D1", "D4"]


def test_a_single_device_takes_one_click_more(
    project: ProjectService, window: _Window
) -> None:
    room = _room(project)
    _device(project, 1)
    window.open(room)
    window.click(_row(1))
    assert window.buttons["Add 1 Device"]
    window.press(0)
    assert _in(project, room) == ["D1"]


def test_shift_takes_the_range_from_the_row_clicked_last(
    project: ProjectService, window: _Window
) -> None:
    for number in range(1, 8):
        _device(project, number)
    window.open(_room(project))
    # Without a row clicked before only the row itself.
    window.click(_row(6), shift=True)
    assert window.chosen() == {_row(6)}
    window.click(_row(3), shift=True)
    assert window.chosen() == {_row(n) for n in (3, 4, 5, 6)}
    # Unticking takes the range out again.
    window.click(_row(5))
    window.click(_row(4), shift=True)
    assert window.chosen() == {_row(n) for n in (3, 6)}


def test_a_range_leaves_out_what_the_filter_hides(
    project: ProjectService, window: _Window
) -> None:
    for number in (1, 2, 11, 12):
        _device(project, number)
    window.open(_room(project))
    window.click(_row(2))
    window.filter("D1")
    # The row clicked last is hidden: only the clicked one, from which the next range goes.
    window.click(_row(12), shift=True)
    assert window.chosen() == {_row(12)}
    window.click(_row(1), shift=True)
    window.filter("")
    assert window.chosen() == {_row(n) for n in (1, 2, 11, 12)}
    window.click(_row(2))
    window.filter("D1")
    window.click(_row(1))
    window.click(_row(12), shift=True)
    window.filter("")
    assert window.chosen() == set()


def test_one_checkbox_takes_all_rows_shown(
    project: ProjectService, window: _Window
) -> None:
    for number in (1, 2, 11, 12):
        _device(project, number)
    window.open(_room(project))
    window.filter("D1")
    window.click("All (3)")
    window.filter("")
    assert window.chosen() == {_row(n) for n in (1, 11, 12)}
    # Not all are ticked: the rest is too, then none.
    window.click("All (4)")
    assert len(window.chosen()) == 4 and window.ticked["All (4)"]
    window.click("All (4)")
    assert window.chosen() == set()


def test_the_filter_finds_several_words_in_any_order(
    project: ProjectService, window: _Window
) -> None:
    first, second = _device(project, 1), _device(project, 2)
    project.set_device_name(first, "D1", "Blind actuator hall")
    project.set_device_name(second, "D2", "Dimmer hall")
    window.open(_room(project))
    window.filter("HALL blind 1.1.1")
    assert set(window.boxes) == {"All (1)", "1.1.1  Blind actuator hall"}
    window.filter("hall nothing")
    assert set(window.boxes) == {"All (0)"}


def test_a_device_moved_or_deleted_meanwhile_is_left_out(
    project: ProjectService, window: _Window
) -> None:
    room, hall = _room(project), _room(project, "Hall")
    devices = [_device(project, number) for number in (1, 2, 3)]
    window.open(room)
    window.click("All (3)")
    project.set_device_space(devices[0], hall)
    project.remove_device(devices[1])
    window.frames(1)
    assert set(window.boxes) == {"All (1)", _row(3)}
    window.press(0)
    assert _in(project, room) == ["D3"] and _in(project, hall) == ["D1"]
    assert window.notes == [M.SPACES_ASSIGN_LEFT_OUT(2).format(count=2)]


def test_a_room_deleted_meanwhile_gets_nothing(
    project: ProjectService, window: _Window
) -> None:
    room = _room(project)
    _device(project, 1)
    window.open(room)
    window.click(_row(1))
    project.remove_space(room)
    window.press(0)
    assert window.notes == [M.ELEMENT_DELETED]
    assert len(project.get_unassigned_devices()) == 1


def test_cancel_forgets_what_was_ticked(
    project: ProjectService, window: _Window
) -> None:
    room = _room(project)
    _device(project, 1)
    window.open(room)
    window.click(_row(1))
    window.press(1)
    assert not window.buttons and _in(project, room) == []
    window.open(room)
    assert window.chosen() == set()


def test_only_the_rows_in_view_are_drawn(
    project: ProjectService, window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(1, 251):
        _device(project, number)
    labels: list[int] = []
    label = window.panel._device_label  # pyright: ignore[reportPrivateUsage]
    dialog = window.dialog
    monkeypatch.setattr(
        dialog,
        "_device_label",
        lambda device: labels.append(device.id) or label(device),
    )
    room = _room(project)
    window.open(room)
    assert 5 < len(window.boxes) < 50
    # The texts are put together once, not in every frame.
    window.frames(5)
    assert len(labels) == 250
    window.click("All (250)")
    window.press(0)
    assert len(_in(project, room)) == 250
    project.undo()
    assert _in(project, room) == []


def test_while_another_thread_holds_the_project_the_rows_stay(
    project: ProjectService, window: _Window
) -> None:
    _device(project, 1)
    window.open(_room(project))
    window.click(_row(1))
    real = window.dialog.render
    window.dialog.render = lambda devices, real_: real([], False)  # type: ignore[method-assign]
    window.frames(2)
    assert window.chosen() >= {_row(1)}
    assert window.buttons == {"Add 1 Device": False, S.ML_CANCEL: True}


def test_without_a_device_the_dialog_says_so(
    project: ProjectService, window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[str] = []
    real = imgui.text_disabled
    monkeypatch.setattr(
        imgui, "text_disabled", lambda text: said.append(text) or real(text)
    )
    room = _room(project)
    window.open(room)
    assert S.SPACES_ASSIGN_EMPTY in said
    _device(project, 1)
    said.clear()
    window.filter("nothing")
    assert S.CONFIGURE_NO_DEVICES in said and S.SPACES_ASSIGN_EMPTY not in said


def test_the_dialog_fits_a_phone(project: ProjectService, window: _Window) -> None:
    imgui.get_io().display_size = imgui.ImVec2(375, 667)
    room = _room(project)
    for number in range(1, 40):
        _device(project, number)
    window.open(room)
    dialog = internal.find_window_by_name(assign_devices._dialog(room))  # pyright: ignore[reportPrivateUsage]
    assert dialog.pos.x >= 0 and dialog.pos.x + dialog.size.x <= 375
    assert dialog.pos.y >= 0 and dialog.pos.y + dialog.size.y <= 667
    # Nothing is cut off at the side.
    assert dialog.scroll_max.x == 0
    # A tap on a name ticks it, as a click does.
    window.click(_row(2))
    assert window.chosen() == {_row(2)}
