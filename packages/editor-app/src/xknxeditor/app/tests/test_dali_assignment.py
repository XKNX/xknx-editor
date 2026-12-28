"""Which lamp found on a DALI line becomes which ECG of the project."""

from __future__ import annotations

from itertools import product
from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.dali_assignment import (
    LampEdits,
    PlannedEcg,
    apply_assignments,
    planned_ecgs,
)
from xknxeditor.dali.backup_store import BackupStore, dump_backup_store
from xknxeditor.dali.model import DaliBusState, EcgAssignment, EcgState

NONE = (255, 32)  # no number and no group


def _scan(*lamps: tuple[int, int, int]) -> DaliBusState:
    """A scan of lamps (slot, ECG number, group); slot 60 has none."""
    return DaliBusState(
        0,
        ecgs=[
            EcgState(s, True, group_index=g, ets_ecg_index=n, long_address=0xA0 + s)
            for s, n, g in lamps
        ]
        + [EcgState(60, False)],
    )


def _places(
    scan: DaliBusState,
    numbers: dict[int, int],
    planned: dict[int, PlannedEcg] | None = None,
) -> dict[int, tuple[int, int]]:
    edits = LampEdits()
    edits.assign(scan, numbers, planned or {})
    return edits.places(scan)


@pytest.mark.parametrize(
    ("planned", "group"),
    [
        ({}, 3),  # nothing planned: the lamp keeps its group
        ({9: PlannedEcg("Hall", 5)}, 5),
        ({9: PlannedEcg("Hall", 16)}, 16),
        ({9: PlannedEcg("Hall")}, 3),
    ],
)
def test_a_lamp_gets_the_group_planned_for_its_number(planned, group) -> None:
    assert _places(_scan((0, 1, 3)), {0: 9}, planned) == {0: (9, group)}


def test_a_new_lamp_without_a_planned_group_is_a_single_one() -> None:
    assert _places(_scan((4, *NONE)), {4: 9}) == {4: (9, 16)}


def test_two_lamps_change_places_with_their_groups() -> None:
    scan = _scan((0, 1, 3), (1, 2, 5), (2, 7, 5))
    # The gateway's group counts, also when the project plans another one.
    places = _places(scan, {0: 2}, {2: PlannedEcg("", 9)})
    assert places == {0: (2, 5), 1: (1, 3), 2: (7, 5)}


def test_a_lamp_whose_number_goes_to_a_new_one_is_left_without() -> None:
    assert _places(_scan((0, *NONE), (1, 2, 5)), {0: 2}) == {0: (2, 5), 1: NONE}


def test_a_number_can_be_taken_away() -> None:
    assert _places(_scan((0, 1, 3), (1, 2, 5)), {0: 255}) == {0: NONE, 1: (2, 5)}


@pytest.mark.parametrize(
    ("numbers", "expected"),
    [
        # All listed: every number keeps its group.
        ({0: 2, 1: 3, 2: 1}, {0: (2, 5), 1: (3, 6), 2: (1, 4)}),
        # 2 is not listed: it gets the only number that became free, that of 0.
        ({0: 2, 1: 3}, {0: (2, 5), 1: (3, 6), 2: (1, 4)}),
        # 0 leaves its number, which nobody took.
        ({0: 9, 1: 3}, {0: (9, 4), 1: (3, 6), 2: (2, 5)}),
    ],
)
def test_several_numbers_are_assigned_at_once(numbers, expected) -> None:
    assert _places(_scan((0, 1, 4), (1, 2, 5), (2, 3, 6)), numbers) == expected


def test_a_number_two_lamps_have_in_the_gateway_ends_with_one() -> None:
    scan = _scan((0, 5, 1), (1, 5, 2), (2, 6, 3))
    places = _places(scan, {2: 5, 1: 6})
    assert places[2][0] == 5 and places[1][0] == 6
    numbers = [n for n, _ in places.values() if n != 255]
    assert len(numbers) == len(set(numbers))


def test_only_what_differs_from_the_scan_is_programmed() -> None:
    scan = _scan((0, 1, 3), (1, 2, 5))
    edits = LampEdits()
    edits.assign(scan, {0: 2}, {})
    planned = edits.assignments(scan)
    assert planned == [EcgAssignment(0, 2, 5), EcgAssignment(1, 1, 3)]
    edits.assign(scan, {0: 1}, {})  # and back
    assert edits.assignments(scan) == []
    assert edits.assignments(scan, always={1}) == [EcgAssignment(1, 2, 5)]
    # The first change was on its way meanwhile: setting it back is a change then.
    apply_assignments(scan, planned)
    assert edits.assignments(scan) == [EcgAssignment(0, 1, 3), EcgAssignment(1, 2, 5)]


@pytest.mark.parametrize("detour", [255, 9])
def test_a_lamp_set_back_in_steps_has_its_group_again(detour: int) -> None:
    scan = _scan((0, 1, 3))
    edits = LampEdits()
    for number in (detour, 1):
        edits.assign(scan, {0: number}, {9: PlannedEcg("", 7), 1: PlannedEcg("", 8)})
    assert edits.assignments(scan) == []


def test_one_by_one_gives_the_same_as_at_once() -> None:
    scan = _scan((1, 2, 5), (2, *NONE))
    edits = LampEdits()
    edits.assign(scan, {1: 255}, {})
    edits.assign(scan, {2: 2}, {})
    assert edits.places(scan) == _places(scan, {1: 255, 2: 2}) == {1: NONE, 2: (2, 5)}


@pytest.mark.parametrize("steps", [1, 2])
def test_no_number_is_given_twice_whatever_the_gateway_has(steps: int) -> None:
    """Every small scan, also those of a gateway that has a number twice, with every choice."""
    choices = (1, 2, 3, 255)
    for held in product(choices, repeat=3):
        scan = _scan(*((s, n, s + 1) for s, n in enumerate(held)))
        for wanted in product((None, *choices), repeat=3):
            numbers = {s: n for s, n in enumerate(wanted) if n is not None}
            given = [n for n in numbers.values() if n != 255]
            if len(given) != len(set(given)):
                continue
            edits = LampEdits()
            if steps == 1:
                edits.assign(scan, numbers, {})
                places = edits.places(scan)
                assert {s: places[s][0] for s in numbers} == numbers
            else:
                for slot, number in numbers.items():
                    edits.assign(scan, {slot: number}, {})
            programmed = [
                a.ets_index for a in edits.assignments(scan) if a.ets_index != 255
            ]
            assert len(programmed) == len(set(programmed)), (held, wanted)


def test_the_group_chosen_with_a_number_survives_a_scan() -> None:
    before, after = _scan((2, 3, 16)), _scan((2, *NONE))
    edits = LampEdits()
    edits.assign(before, {2: 6}, {})
    assert edits.drop_lost(before, after) == {}
    assert edits.places(after) == {2: (6, 16)}


def test_a_scan_drops_the_changes_of_other_lamps_and_the_numbers_taken() -> None:
    before = _scan((0, 1, 3), (1, 2, 5), (2, 7, 6), (3, 8, 6))
    edits = LampEdits(groups={2: 9, 3: 6})  # 3 has this group already
    edits.assign(before, {0: 2}, {})
    after = _scan((0, 1, 3), (1, 2, 5), (2, 7, 6), (3, 8, 6))
    after.ecgs[1].long_address = 0xFF  # another lamp, which has the number 2 as well
    after.ecgs[3].long_address = 0xFE
    assert edits.drop_lost(before, after) == {0: (2, 5), 1: (1, 3)}
    assert edits == LampEdits(groups={2: 9})


def test_a_scan_keeps_the_changes_of_the_same_lamps() -> None:
    scan = _scan((0, 1, 3), (1, 2, 5))
    edits = LampEdits()
    edits.assign(scan, {0: 2}, {})
    places = edits.places(scan)
    assert edits.drop_lost(scan, _scan((0, 1, 3), (1, 2, 5))) == {}
    assert edits.places(scan) == places


def _device(data: bytes | None) -> Any:
    name = "DaliGC16-Backup-Store.1"
    return SimpleNamespace(
        app=SimpleNamespace(id="M-0083_A-0154-40-0F69-O00EF"),
        dynamic_ui=None,
        binary_data=[] if data is None else [SimpleNamespace(name=name, data=data)],
    )


def test_the_planned_ecgs_are_those_of_the_channel() -> None:
    store = BackupStore.defaults(individual_address="1.1.5")
    store.ecgs[4].description = "Hall"
    for index, group in ((4, 7), (5, 16), (6, 32), (7, 255)):
        store.ecgs[index].groupindex = group
    device = _device(dump_backup_store(store))
    planned = planned_ecgs(device, 1)
    assert len(planned) == 64
    assert [planned[i] for i in (4, 5, 6, 7)] == [
        PlannedEcg("Hall", 7),
        PlannedEcg("", 16),
        PlannedEcg(),
        PlannedEcg(),
    ]
    assert set(planned_ecgs(device, 0).values()) == {PlannedEcg()}


@pytest.mark.parametrize("data", [None, "<device".encode("utf-16-le")])
def test_without_readable_data_nothing_is_planned(data: bytes | None) -> None:
    assert set(planned_ecgs(_device(data), 1).values()) == {PlannedEcg()}
