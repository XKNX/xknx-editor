"""The Write Value dialog of a group address without a data point type: the user chooses one."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from imgui_bundle import imgui
from xknx.dpt import DPTArray, DPTBinary

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.ui import group_value
from editor_gui.plugins.project.ui.group_value import GroupValueActions
from editor_gui.widgets import dpt_value, type_choice
from editor_gui.widgets.dpt_value import GroupValueBus
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests.typing_support import Typist
from xknxeditor.app.dpt_formats import DptFormat

# pyright: reportPrivateUsage=false

# The same object each time: an entered value belongs to it.
_NO_FORMATS: dict[str, DptFormat] = {}
_NAMES = {"DPST-1-1": "switch", "DPST-9-1": "temperature (°C)"}


class Dialog:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.types: dict[str, str | None] = {"1/1/1": None, "1/1/2": None}
        self.names = _NAMES
        self.session = 1
        self.written: list[tuple[str, object]] = []
        self.shown: str | None = None  # by the drop-down; None without one
        self.texts: list[str] = []
        self.write: bool | None = None
        self._pick: str | None = None
        self._press = False
        self.actions = GroupValueActions(
            GroupValueBus(
                connected=lambda: True,
                read=lambda _: None,
                write=lambda address, value: self.written.append((address, value)),
                formats=lambda: _NO_FORMATS,
                names=lambda: self.names,
                project_type=lambda address: self.types.get(address),
                session=lambda: self.session,
            ),
            "value",
        )
        real_buttons = group_value.dialog_buttons
        real_disabled = imgui.text_disabled
        real_wrapped = imgui.text_wrapped

        def combo(_id: str, token: str, *_args: Any) -> tuple[bool, str]:
            self.shown = token
            pick, self._pick = self._pick, None
            return (False, token) if pick is None else (True, pick)

        def buttons(*labels: str, enabled: list[bool]) -> int | None:
            real_buttons(*labels, enabled=enabled)
            self.write = enabled[0]
            return 0 if self._press else None

        def noted(real: Any) -> Any:
            def text(value: str) -> None:
                self.texts.append(value)
                real(value)

            return text

        monkeypatch.setattr(type_choice, "dpt_combo", combo)
        monkeypatch.setattr(group_value, "dialog_buttons", buttons)
        monkeypatch.setattr(imgui, "text_disabled", noted(real_disabled))
        monkeypatch.setattr(imgui, "text_wrapped", noted(real_wrapped))
        self.clicks = Clicks(monkeypatch, group_value)
        self.menu: tuple[str, str | None] | None = None

    def frame(self) -> None:
        self.shown = self.write = None
        self.texts.clear()
        imgui.get_io().delta_time = 1 / 60
        imgui.new_frame()
        imgui.begin("Host")
        if self.menu is not None:
            address, dpt = self.menu
            self.actions.render_menu_items(address, "Lamp", dpt)
        self.actions.render()
        imgui.end()
        imgui.end_frame()

    def open(self, address: str, dpt: str | None = None) -> None:
        """Write Value… in the context menu of ``address``."""
        self.menu = (address, dpt)
        self.clicks.items = {S.GA_WRITE_VALUE}
        self.frame()
        self.menu = None
        self.clicks.items = set()
        self.frame()
        self.frame()

    def choose(self, token: str) -> None:
        self._pick = token
        self.frame()
        assert self._pick is None, "no drop-down"
        self.frame()

    def press_write(self) -> None:
        self._press = True
        self.frame()
        self._press = False
        self.frame()


@pytest.fixture
def dialog(monkeypatch: pytest.MonkeyPatch) -> Iterator[Dialog]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Dialog(monkeypatch)
    imgui.destroy_context(ctx)


def test_a_value_is_written_once_a_type_is_chosen(dialog: Dialog) -> None:
    dialog.open("1/1/1")
    assert dialog.shown == "" and dialog.write is False
    assert WIDGET_S.DPT_CHOOSE_TYPE in dialog.texts
    dialog.press_write()
    assert dialog.written == []
    dialog.choose("DPST-1-1")
    assert dialog.write is True and WIDGET_S.DPT_CHOOSE_TYPE not in dialog.texts
    dialog.press_write()
    assert dialog.written == [("1/1/1", DPTBinary(0))]
    assert dialog.types["1/1/1"] is None
    assert dialog.write is None  # closed


def test_the_type_given_is_used_without_a_drop_down(dialog: Dialog) -> None:
    """That of the address, or of the group object where the address has none."""
    dialog.open("1/1/1", "DPST-1-1")
    assert dialog.shown is None
    dialog.press_write()
    assert dialog.written == [("1/1/1", DPTBinary(0))]


def test_the_type_is_kept_for_its_address_only(dialog: Dialog) -> None:
    dialog.open("1/1/1")
    dialog.choose("DPST-9-1")
    dialog.open("1/1/1")
    assert dialog.shown == "DPST-9-1"
    dialog.open("1/1/2")
    assert dialog.shown == "" and dialog.write is False
    dialog.open("1/1/1")
    assert dialog.shown == ""


def test_the_type_is_dropped_after_an_address_with_one(dialog: Dialog) -> None:
    dialog.open("1/1/1")
    dialog.choose("DPST-9-1")
    dialog.open("1/1/2", "DPST-1-1")
    dialog.open("1/1/1")
    assert dialog.shown == ""


def test_the_type_of_the_project_counts(dialog: Dialog) -> None:
    dialog.open("1/1/1")
    dialog.choose("DPST-1-1")
    dialog.types["1/1/1"] = "DPST-9-1"
    # Pressed for the chosen type, in the frame in which the project has one.
    dialog.press_write()
    assert dialog.written == [] and dialog.shown is None
    editor = dialog.actions._value._editor
    assert isinstance(editor, dpt_value._Number)
    editor.text = "21"
    dialog.press_write()
    assert dialog.written == [("1/1/1", DPTArray((0x0C, 0x1A)))]


@pytest.mark.parametrize("before", [None, "DPST-9-1"], ids=["chosen", "project"])
def test_a_press_in_the_frame_of_another_type_writes_nothing(
    dialog: Dialog, before: str | None
) -> None:
    """Also where that type has a value from the start."""
    dialog.open("1/1/1")
    dialog.choose("DPST-1-1" if before else "DPST-9-1")
    dialog.types["1/1/1"] = before
    dialog.frame()
    dialog.types["1/1/1"] = None if before else "DPST-1-1"
    dialog.press_write()
    assert dialog.written == [] and dialog.write is True
    dialog.press_write()
    assert dialog.written == [("1/1/1", DPTBinary(0))]


@pytest.mark.parametrize("at_once", [True, False], ids=["same_frame", "later"])
@pytest.mark.parametrize("undone", [False, True], ids=["given", "undone"])
def test_a_value_typed_for_one_type_is_not_written_as_another(
    dialog: Dialog, monkeypatch: pytest.MonkeyPatch, undone: bool, at_once: bool
) -> None:
    before, after = ("DPST-9-1", None) if undone else (None, "DPST-9-1")
    dialog.open("1/1/1")
    dialog.choose("DPST-5-1")
    dialog.types["1/1/1"] = before
    typist = Typist(monkeypatch, dialog.frame, "value")
    typist.type("50")
    # As over MCP or by an undo, while the cursor is in the field.
    dialog.types["1/1/1"] = after
    if not at_once:
        typist.frame()
    typist.enter()
    assert dialog.written == [] and dialog.write is not None
    # What is typed now is written as the type shown.
    typist.type("21")
    typist.enter()
    payload = (0x36,) if undone else (0x0C, 0x1A)
    assert dialog.written == [("1/1/1", DPTArray(payload))]


def test_another_project_closes_the_dialog_and_drops_the_type(dialog: Dialog) -> None:
    dialog.open("1/1/1")
    dialog.choose("DPST-1-1")
    dialog.session += 1
    dialog.press_write()
    assert dialog.written == [] and dialog.write is None
    dialog.open("1/1/1")
    assert dialog.shown == ""


def test_a_project_switched_in_between_does_not_stop_the_next_write(
    dialog: Dialog,
) -> None:
    dialog.session += 1
    dialog.open("1/1/1", "DPST-1-1")
    assert dialog.write is True


def test_without_master_data_it_says_that_there_are_no_types(dialog: Dialog) -> None:
    dialog.names = {}
    dialog.open("1/1/1")
    assert WIDGET_S.DPT_TYPES_MISSING in dialog.texts and dialog.write is False
