"""The filter of Project Diff: which entries it leaves, and that it only searches when it changes."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from editor_gui.plugins.project.ui import diff_filter
from editor_gui.plugins.project.ui.diff_filter import DiffFilter, Sides, entry_name
from xknxeditor.app.i18n import set_locale
from xknxeditor.app.plugins.project.project_diff import (
    DetailRow,
    DiffEntry,
    DiffResult,
    FieldChange,
)

_SWITCH = DiffEntry(
    "1.1.23",
    "changed",
    "",
    rows=(DetailRow("parameter", "Channel A > Delay", "changed", "5 s", "10 s"),),
    changes=(FieldChange("description", "By the door", "By the window"),),
    name="Hall Switch",
    element=("device", 1),
)
_DIMMER = DiffEntry("1.1.24", "removed", "Dimmer", name="Dimmer")
_LAMP = DiffEntry("1/1/1", "added", "Hall lamp (DPST-1-1)", name="Hall lamp")
_BLIND = DiffEntry(
    "1/1/2",
    "changed",
    "",
    changes=(FieldChange("name", "Blind", "Shutter"),),
    name="Blind",
)
_LINE = DiffEntry(
    "1.2",
    "changed",
    "",
    changes=(FieldChange("status", "Undefined", "Tested"),),
    type="line",
    name="Garage",
)


@pytest.fixture(autouse=True)
def _english() -> Iterator[None]:
    set_locale("en")
    yield
    set_locale("en")


def _filter() -> DiffFilter:
    return DiffFilter(
        DiffResult(
            devices=[_SWITCH, _DIMMER],
            group_addresses=[_LAMP, _BLIND],
            topology=[_LINE],
        )
    )


@pytest.mark.parametrize(
    ("text", "keys"),
    [
        ("", ["1.1.23", "1.1.24", "1/1/1", "1/1/2", "1.2"]),
        ("hall", ["1.1.23", "1/1/1"]),
        # Every word, in any order: the name and the address.
        ("switch 1.1.23", ["1.1.23"]),
        # A value in the open project, one in the other, the name of a field.
        ("door", ["1.1.23"]),
        ("shutter", ["1/1/2"]),
        ("description", ["1.1.23"]),
        # What the topology says of a line, and a value as it is shown.
        ("line garage", ["1.2"]),
        ("tested", ["1.2"]),
        # The rows that are folded in.
        ("delay", ["1.1.23"]),
        ("hall 10 s", ["1.1.23"]),
        # The words around the values are in every entry: they find nothing.
        ("open project", []),
    ],
)
def test_the_words_are_found_in_name_address_and_details(
    text: str, keys: list[str]
) -> None:
    shown = _filter()
    shown.text = text
    assert [e.key for section in shown.shown() for e in section] == keys


@pytest.mark.parametrize(
    ("sides", "keys"),
    [
        ("changed", ["1.1.23", "1/1/2", "1.2"]),
        ("open_project", ["1.1.24"]),
        ("other_project", ["1/1/1"]),
    ],
)
def test_a_side_is_chosen_with_and_without_words(sides: Sides, keys: list[str]) -> None:
    shown = _filter()
    shown.sides = sides
    assert [e.key for section in shown.shown() for e in section] == keys
    shown.text = "1/1"
    assert [e.key for section in shown.shown() for e in section] == [
        key for key in keys if "/" in key
    ]


def test_an_entry_found_in_its_rows_says_so() -> None:
    shown = _filter()
    shown.text = "delay"
    shown.shown()
    assert shown.found_in_rows(_SWITCH)
    shown.text = "hall"
    shown.shown()
    assert not shown.found_in_rows(_SWITCH)


def test_thousands_of_entries_are_searched_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = [
        DiffEntry(f"1/1/{n}", "removed", f"Lamp {n}", name=f"Lamp {n}")
        for n in range(3000)
    ]
    searched: list[str] = []
    real = diff_filter.has_words
    monkeypatch.setattr(
        diff_filter,
        "has_words",
        lambda words, text: searched.append(text) or real(words, text),
    )
    shown = DiffFilter(DiffResult(devices=[], group_addresses=entries))
    first = shown.shown()
    # Without a word nothing is searched.
    assert not searched
    assert shown.shown() is first
    shown.text = "lamp 2999"
    found = shown.shown()
    assert found[2] == [entries[2999]]
    count = len(searched)
    for _ in range(10):
        assert shown.shown() is found
    assert len(searched) == count


def test_the_texts_are_those_of_the_language_shown() -> None:
    shown = _filter()
    shown.text = "beschreibung"
    assert not any(shown.shown())
    set_locale("de")
    assert shown.shown()[1] == [_SWITCH]


def test_a_changed_entry_is_named_unless_its_name_is_there_already() -> None:
    assert entry_name(_SWITCH) == "1.1.23  Hall Switch"
    assert entry_name(_LINE) == "Line 1.2  Garage"
    # The change has it, or the text of one that is only in one project.
    assert entry_name(_BLIND) == "1/1/2"
    assert entry_name(_LAMP) == "1/1/1"
    segment = DiffEntry("1.2 (Annex)", "changed", "", type="segment", name="Annex")
    assert entry_name(segment) == "Segment 1.2 (Annex)"
