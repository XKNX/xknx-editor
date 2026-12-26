"""A paste tells in one message which devices were not copied, and which copies have no line or no
individual address, with the reason (#1555)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.paste import PasteKind, PasteTarget
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.service_mixins.carry_over import shortfall_text
from editor_gui.plugins.project.service_mixins.plugin_copy import not_copied_text
from editor_gui.plugins.project.tests.test_extended_copy import _plugin
from editor_gui.strings import get_locale, set_locale
from xknxeditor.proj.core.medium import MEDIUM_RF, MEDIUM_TP
from xknxeditor.proj.core.paste import PasteOptions

from ._couplers import add, address_of, open_project, segment_of

_NO_CURRENT_LINE = (
    'Line and individual address: the building part has no "Current Line",'
    ' set it in the "Device" tab'
)
_NO_FREE_ADDRESS = "Individual address: the line has no free one"
_NO_PRODUCT_DATA = "Device without product data"


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    project = open_project(tmp_path)
    yield project
    project.close()


def _space(
    proj: ProjectService, kind: str, name: str, parent: int | None = None
) -> int:
    space = proj.create_space(parent, kind, name)
    assert space is not None
    return space


def _building(proj: ProjectService) -> int:
    return _space(proj, "Building", "House")


def _room(proj: ProjectService, building: int | None = None) -> int:
    return _space(proj, "Room", "Room", building or _building(proj))


def _line(proj: ProjectService) -> int:
    return next(
        line.id
        for area in proj.get_areas()
        for line in proj.get_lines(area.id)
        if (area.area_number, line.line_number) == (1, 1)
    )


def _sensors(proj: ProjectService, numbers: range, space: int | None = None) -> None:
    for number in numbers:
        node = add(proj, "sensor", segment_of(proj, 1, 1), number)
        if space is not None:
            assert proj.set_device_space(node, space) is None


def _node(proj: ProjectService, address: str) -> int:
    return next(d.node_id for d in proj.devices if d.individual_address == address)


def _without_product_data(proj: ProjectService, *nodes: int) -> None:
    fields = {
        "hardware2program_ref_id": "M-0001_H-1_HP-1",
        "application_program_ref_id": None,
    }
    assert proj._pid is not None
    proj._svc.set_fields(proj._pid, [["device", node, fields] for node in nodes])
    proj.refresh_catalog_resolution(rebuild=True)


def _fill_line(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, *, free: int
) -> None:
    """Take the numbers of the line 1.1 from ``free`` of the highest ones down."""
    core, full = proj._svc, _line(proj)
    real = core.line_numbers_in_use

    def in_use(pid: str, line: int) -> set[int]:
        taken = set(range(1, 256 - free)) if line == full else set[int]()
        return real(pid, line) | taken

    monkeypatch.setattr(core, "line_numbers_in_use", in_use)


def _paste(
    proj: ProjectService,
    kind: PasteKind,
    ids: list[int],
    target: PasteTarget,
    count: int = 1,
) -> list[str]:
    """Paste as the dialog and a drop with Ctrl held do: the messages shown."""
    plugin: Any = _plugin(proj)
    told: list[str] = []
    plugin._report = lambda text: told.append(text) if text else None
    plugin._start_paste(kind, ids, target, PasteOptions(count=count))
    return told


def _copies(proj: ProjectService, before: set[int]) -> set[int]:
    return {d.node_id for d in proj.devices} - before


def test_a_device_in_a_room_without_current_line(proj: ProjectService) -> None:
    _sensors(proj, range(1, 2))
    room = _room(proj)
    before = {d.node_id for d in proj.devices}
    steps = len(proj.history())

    told = _paste(proj, "device", list(before), PasteTarget("space", room), 2)

    copies = _copies(proj, before)
    assert [address_of(proj, node) for node in copies] == ["", ""]
    assert told == [f"Not copied: {_NO_CURRENT_LINE} (1.1.1 sensor \u00d72)"]
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert {d.node_id for d in proj.devices} == before


@pytest.mark.parametrize("kind", ["Room", "Floor"])
def test_a_building_part_without_current_line(proj: ProjectService, kind: str) -> None:
    building = _building(proj)
    source = _space(proj, kind, "Source", building)
    room = _space(proj, "Room", "Kitchen", source) if kind == "Floor" else source
    _sensors(proj, range(1, 3), room)
    steps = len(proj.history())

    told = _paste(proj, "space", [source], PasteTarget("space", building))

    assert told == [f"Not copied: {_NO_CURRENT_LINE} (1.1.1 sensor, 1.1.2 sensor)"]
    assert len(proj.history()) == steps + 1


def test_copies_with_addresses_tell_nothing(proj: ProjectService) -> None:
    building = _building(proj)
    room = _room(proj, building)
    _sensors(proj, range(1, 3), room)
    proj.set_space_default_line(building, _line(proj))
    before = {d.node_id for d in proj.devices}

    target = PasteTarget("space", building)
    assert _paste(proj, "space", [room], target, 2) == []
    assert _paste(proj, "device", list(before), PasteTarget("space", room)) == []

    assert {address_of(proj, n) for n in _copies(proj, before)} == {
        f"1.1.{number}" for number in range(3, 9)
    }


def test_a_full_line(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> None:
    _sensors(proj, range(1, 2))
    source = _node(proj, "1.1.1")
    _fill_line(proj, monkeypatch, free=1)
    before = {d.node_id for d in proj.devices}
    segment = segment_of(proj, 1, 1)

    told = _paste(proj, "device", [source], PasteTarget("segment", segment), 3)

    copies = _copies(proj, before)
    # All stay on the line.
    assert {proj.device_segments()[node] for node in copies} == {segment}
    assert sorted(address_of(proj, node) for node in copies)[-1] == "1.1.255"
    assert told == [f"Not copied: {_NO_FREE_ADDRESS} (1.1.1 sensor \u00d72)"]


def test_a_segment_on_a_full_line(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sensors(proj, range(1, 2))
    _fill_line(proj, monkeypatch, free=0)
    line = _line(proj)
    assert proj._pid is not None
    # A segment of another line with one device.
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    other = proj.create_line(area, 2, "Other", MEDIUM_TP)
    assert other is not None
    source = segment_of(proj, 1, 2)
    add(proj, "sensor", source, 7)

    told = _paste(proj, "segment", [source], PasteTarget("line", line))

    assert told == [f"Not copied: {_NO_FREE_ADDRESS} (1.2.7 sensor)"]


def test_a_room_with_a_device_without_product_data(proj: ProjectService) -> None:
    building = _building(proj)
    room = _room(proj, building)
    _sensors(proj, range(1, 7), room)
    _without_product_data(proj, _node(proj, "1.1.3"))
    proj.set_space_default_line(room, _line(proj))
    before = {d.node_id for d in proj.devices}

    told = _paste(proj, "space", [room], PasteTarget("space", building))

    assert len(_copies(proj, before)) == 5
    assert told == [f"Not copied: {_NO_PRODUCT_DATA} (1.1.3 sensor)"]


def test_only_a_device_without_product_data(proj: ProjectService) -> None:
    _sensors(proj, range(1, 2))
    node = _node(proj, "1.1.1")
    _without_product_data(proj, node)
    history = [entry.id for entry in proj.history()]

    for target in (
        PasteTarget("space", _room(proj)),
        PasteTarget("segment", segment_of(proj, 1, 1)),
    ):
        history = [entry.id for entry in proj.history()]
        told = _paste(proj, "device", [node], target)
        assert told == [f"Not copied: {_NO_PRODUCT_DATA} (1.1.1 sensor)"]
        assert [entry.id for entry in proj.history()] == history


@pytest.mark.parametrize("onto", ["room", "line"])
def test_the_history_names_the_copies_made(proj: ProjectService, onto: str) -> None:
    _sensors(proj, range(1, 4))
    nodes = [_node(proj, f"1.1.{number}") for number in (1, 2, 3)]
    _without_product_data(proj, nodes[1])
    room = _room(proj)
    proj.set_space_default_line(room, _line(proj))
    segment = segment_of(proj, 1, 1)
    target = {
        "room": PasteTarget("space", room),
        "line": PasteTarget("segment", segment),
    }[onto]
    where = proj.paste_target_name(target)
    told = [f"Not copied: {_NO_PRODUCT_DATA} (1.1.2 sensor)"]
    before = {d.node_id for d in proj.devices}

    assert _paste(proj, "device", nodes, target) == told
    copies = _copies(proj, before)
    assert len(copies) == 2
    assert {proj.device_segments()[node] for node in copies} == {segment}
    assert proj.history()[0].display_text == f"Copied 2 devices to '{where}'."

    # One of two is made: it is named, not counted.
    assert _paste(proj, "device", nodes[:2], target) == told
    assert proj.history()[0].display_text == f"Copied 'sensor' to '{where}'."

    # Every copy counts; copies of one device alone have its name.
    assert _paste(proj, "device", [nodes[0], nodes[2]], target, 2) == []
    assert proj.history()[0].display_text == f"Copied 4 devices to '{where}'."
    assert _paste(proj, "device", nodes[:1], target, 3) == []
    assert proj.history()[0].display_text == f"Copied 'sensor' to '{where}'."


def test_reasons_are_told_together(proj: ProjectService) -> None:
    building = _building(proj)
    room = _room(proj, building)
    _sensors(proj, range(1, 4), room)
    _without_product_data(proj, _node(proj, "1.1.2"))

    told = _paste(proj, "space", [room], PasteTarget("space", building), 2)

    assert told == [
        f"Not copied: {_NO_CURRENT_LINE} (1.1.1 sensor \u00d72, 1.1.3 sensor \u00d72),"
        f" {_NO_PRODUCT_DATA} (1.1.2 sensor \u00d72)"
    ]


def test_a_trade_needs_no_line(proj: ProjectService) -> None:
    _sensors(proj, range(1, 3))
    whole, gone = _node(proj, "1.1.1"), _node(proj, "1.1.2")
    _without_product_data(proj, gone)
    trade = proj.create_trade(None, "Lights")
    assert trade is not None

    told = _paste(proj, "device", [whole], PasteTarget("trade", trade))
    assert told == []
    assert _paste(proj, "trade", [trade], PasteTarget("trade", None)) == []

    told = _paste(proj, "device", [whole, gone], PasteTarget("trade", trade))
    assert told == [f"Not copied: {_NO_PRODUCT_DATA} (1.1.2 sensor)"]


def test_a_medium_that_does_not_suit_is_told_once(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sensors(proj, range(1, 2))
    source = _node(proj, "1.1.1")
    _fill_line(proj, monkeypatch, free=0)
    monkeypatch.setattr(
        proj._catalog, "program_media", lambda _program: ({MEDIUM_RF}, False)
    )

    target = PasteTarget("segment", segment_of(proj, 1, 1))
    told = _paste(proj, "device", [source], target, 2)

    assert told == ["Not copied: Line and individual address (1.1.1 sensor \u00d72)"]


@pytest.mark.parametrize(
    ("count", "language", "end"),
    [
        (5, "en", "D4)"),
        (6, "en", "D4 and 1 more device)"),
        (8, "en", "D4 and 3 more devices)"),
        (6, "de", "D4 und 1 weiteres Gerät)"),
        (8, "de", "D4 und 3 weitere Geräte)"),
        (10, "pl", "D4 i jeszcze 5 urządzeń)"),
    ],
)
def test_many_devices_are_counted(count: int, language: str, end: str) -> None:
    before = get_locale()
    set_locale(language)
    try:
        what = shortfall_text("free_address")
        text = not_copied_text([(f"D{n}", what) for n in range(count)])
        assert text.endswith(f"(D0, D1, D2, D3, {end}")
    finally:
        set_locale(before)


def test_the_copies_among_the_others_are_counted() -> None:
    names = ["A", "B", "C", "D", "E", "F", "F", "G"]
    text = not_copied_text([(name, S.COPY_LOST_DEVICE) for name in names])
    assert text == f"Not copied: {_NO_PRODUCT_DATA} (A, B, C, D, E and 3 more devices)"
