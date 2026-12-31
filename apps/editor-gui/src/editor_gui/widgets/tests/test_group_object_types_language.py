"""The datapoint types of the Group Objects tab in the language of the user interface."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from editor_gui.widgets import group_objects_widgets as widgets
from xknxeditor.app.device import ComObject, ComObjectFlags, Device
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.dpt_formats import TypeNames
from xknxeditor.app.word_search import search_words

# pyright: reportPrivateUsage=false

_ENGLISH = {"DPST-1-1": "switch", "DPST-1-2": "boolean"}
_GERMAN = TypeNames(_ENGLISH, {"DPST-1-1": "Schalten"})


def _object(token: str) -> ComObject:
    return ComObject(
        id="o",
        name="Output",
        dpt=dpt_from_token(token),
        flags=ComObjectFlags(),
        supported_dpts=[dpt_from_token("DPST-1-1"), dpt_from_token("DPST-1-2")],
        number=7,
    )


def test_the_dropdown_and_the_row_follow_the_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names: Mapping[str, str] = _ENGLISH
    table: Any = widgets.GroupObjectsTable(
        lambda *_: None,
        lambda *_: None,
        lambda *_: None,
        on_set_dpt=lambda *_: None,
        dpt_names=lambda: names,
    )
    shown: list[str] = []

    def begin(_label: str, preview: str) -> bool:
        shown.append(preview)
        return True

    def choose(label: str, selected: bool) -> tuple[bool, bool]:
        shown.append(label)
        return False, selected

    monkeypatch.setattr(widgets.imgui, "set_next_item_width", lambda *_: None)
    monkeypatch.setattr(widgets.imgui, "selectable", choose)
    monkeypatch.setattr(widgets, "begin_combo", begin)
    monkeypatch.setattr(widgets, "end_combo", lambda: None)
    device = Device(node_id=1, name="Actuator", app=None, individual_address="1.1.1")
    com_object = _object("DPST-1-1")

    def texts() -> list[str]:
        shown.clear()
        table._render_dpt_combo(device, com_object)
        # Without the entry for the default.
        return [shown[0], *shown[2:]]

    assert texts() == ["1.001 Switch", "1.001  Switch", "1.002  Bool"]
    before = table._shown_in_row(com_object, lambda _id: [])
    names = _GERMAN
    assert texts() == ["1.001 Schalten", "1.001  Schalten", "1.002  Bool"]
    # The height of the row is measured again, as another name may wrap.
    assert table._shown_in_row(com_object, lambda _id: []) != before


@pytest.mark.parametrize(
    ("names", "search", "found"),
    [
        (_GERMAN, "schalten", True),
        (_GERMAN, "SWITCH", True),
        (_GERMAN, "output 1.001", True),
        (_GERMAN, "bool", False),
        (_ENGLISH, "switch", True),
        (_ENGLISH, "schalten", False),
        ({}, "switch", True),
    ],
)
def test_the_filter_finds_the_type_by_both_names(
    names: Mapping[str, str], search: str, found: bool
) -> None:
    words = search_words(search)
    com_object = _object("DPST-1-1")
    assert widgets._object_matches(com_object, lambda _id: [], words, names) is found


@pytest.mark.parametrize(
    ("names", "search", "found"),
    [
        ({"DPST-20-111": "fan mode"}, "fan mode", True),
        (TypeNames({"DPST-20-111": "fan mode"}, {}), "fan mode", True),
        (
            TypeNames({"DPST-20-111": "fan mode"}, {"DPST-20-111": "Lüfter"}),
            "fan",
            True,
        ),
        (
            TypeNames({"DPST-20-111": "fan mode"}, {"DPST-20-111": "Lüfter"}),
            "lüf",
            True,
        ),
        ({}, "fan", False),
        ({}, "20.111", True),
    ],
)
def test_a_type_xknx_does_not_know_is_found_by_the_names_of_the_master_data(
    names: Mapping[str, str], search: str, found: bool
) -> None:
    words = search_words(search)
    com_object = _object("DPST-20-111")
    assert widgets._object_matches(com_object, lambda _id: [], words, names) is found
