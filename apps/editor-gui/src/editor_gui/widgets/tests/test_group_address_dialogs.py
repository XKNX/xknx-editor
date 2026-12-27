"""The dialogs that create group addresses close once they are created, and stay open for another
address when the one entered is refused."""

from __future__ import annotations

from typing import Any

import pytest

from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.strings import S
from xknxeditor.app.device import ComObject, ComObjectFlags, Device
from xknxeditor.app.dpt import DPT_UNKNOWN


def _device() -> tuple[Device, ComObject]:
    device = Device(node_id=1, name="Button", app=None, individual_address="1.1.1")
    return device, ComObject("o", "Switch", DPT_UNKNOWN, ComObjectFlags())


def _table(answer: str | None, asked: list[Any]) -> widgets.GroupObjectsTable:
    def create(*args: Any) -> str | None:
        asked.append(args[1:])
        return answer

    return widgets.GroupObjectsTable(
        lambda *_: None,
        lambda *_: None,
        lambda *_: None,
        on_auto_create_gas=create,
        on_create_and_link=create,
    )


@pytest.fixture
def closed(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """The popups closed; every dialog is open and its first button is clicked."""
    closed: list[bool] = []

    def text(_label: str, *args: str) -> tuple[bool, str]:
        return False, args[-1]

    for name in ("text_disabled", "set_next_item_width", "same_line", "separator"):
        monkeypatch.setattr(widgets.imgui, name, lambda *_: None)
    monkeypatch.setattr(widgets.imgui, "input_text", text)
    monkeypatch.setattr(widgets.imgui, "input_text_with_hint", text)
    monkeypatch.setattr(
        widgets, "limited_input", lambda _label, name, *_: (False, name)
    )
    monkeypatch.setattr(widgets.imgui, "get_style", lambda: widgets.imgui.Style())
    monkeypatch.setattr(
        widgets.imgui, "get_content_region_avail", lambda: widgets.imgui.ImVec2(400, 9)
    )
    monkeypatch.setattr(
        widgets.imgui, "button", lambda label, _size: label == S.GA_CREATE_BUTTON
    )
    monkeypatch.setattr(
        widgets.imgui, "close_current_popup", lambda: closed.append(True)
    )
    monkeypatch.setattr(widgets, "button_width", lambda _label: 60.0)
    monkeypatch.setattr(widgets, "tree_node", lambda _label: False)
    monkeypatch.setattr(widgets, "begin_dialog", lambda *_, **__: True)
    monkeypatch.setattr(widgets, "end_dialog", lambda: None)
    monkeypatch.setattr(widgets, "dialog_buttons", lambda *_: 0)
    return closed


@pytest.mark.usefixtures("closed")
@pytest.mark.parametrize("refused", [None, "Address 1/1/1 Light is already in use."])
def test_the_plus_dialog_stays_open_when_refused(refused: str | None) -> None:
    asked: list[Any] = []
    table: Any = _table(refused, asked)
    device, co = _device()
    table._add_open = True
    table._create_addr, table._create_name = "1/1/1", "Blind"
    table._render_create_new(device, co)
    assert asked == [(co, "1/1/1", "Blind")]
    assert table._add_open is (refused is not None)
    assert (table._create_addr, table._create_name) == ("1/1/1", "Blind")


@pytest.mark.parametrize("refused", [None, "Address 1/1/1 Light is already in use."])
def test_the_bulk_dialog_stays_open_when_refused(
    closed: list[bool], refused: str | None
) -> None:
    asked: list[Any] = []
    table: Any = _table(refused, asked)
    device, co = _device()
    table._selected = {co.id}
    table._batch_start = " 1/1/1 "
    table._render_batch_popup(device, [co])
    assert [args[1] for args in asked] == ["1/1/1"]
    assert closed == ([] if refused else [True])
    assert table._selected == ({co.id} if refused else set())
