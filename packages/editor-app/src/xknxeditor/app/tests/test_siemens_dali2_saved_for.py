"""Which saved Siemens DALI-2 assignment belongs to which device of a scan."""

from __future__ import annotations

import pytest

from xknxeditor.app.siemens_dali2_assignments import (
    EcgAssignment,
    SavedAssignments,
    SavedFor,
    SensorAssignment,
)

LAMP, NEW, THIRD = 0x112233, 0xABCDEF, 0x445566


def _ecg(short_address: int, random_address: int, channel: int = 1) -> EcgAssignment:
    return EcgAssignment(
        short_address, short_address, random_address, channel - 1, channel
    )


A1 = _ecg(2, LAMP)


def test_an_unchanged_scan_has_each_assignment_at_its_device():
    other = _ecg(5, THIRD, 2)
    saved = SavedAssignments([A1, other], {2: LAMP, 5: THIRD, 7: NEW})
    assert saved.at(2) == SavedFor(here=(A1,))
    assert saved.at(5) == SavedFor(here=(other,))
    assert saved.at(7) == SavedFor()
    assert saved.at(2).to_unassign == A1
    assert saved.at(7).to_unassign is None


def test_a_moved_lamp_has_its_assignment_at_the_new_address():
    saved = SavedAssignments([A1], {9: LAMP})
    assert saved.at(9) == SavedFor(moved=(A1,))
    assert saved.at(9).to_unassign == A1
    # No device was found at the old address.
    assert saved.at(2) == SavedFor(here=(A1,))


def test_a_new_lamp_at_the_old_address_does_not_take_the_assignment():
    saved = SavedAssignments([A1], {2: NEW, 9: LAMP})
    assert saved.at(2) == SavedFor(other=(A1,))
    assert saved.at(9) == SavedFor(moved=(A1,))
    assert saved.at(2).to_unassign == saved.at(9).to_unassign == A1


def test_each_of_two_lamps_that_changed_places_can_be_unassigned():
    a2 = _ecg(9, THIRD, 2)
    saved = SavedAssignments([A1, a2], {2: THIRD, 9: LAMP})
    assert saved.at(2) == SavedFor(moved=(a2,), other=(A1,))
    assert saved.at(9) == SavedFor(moved=(A1,), other=(a2,))
    assert [saved.at(address).to_unassign for address in (2, 9)] == [A1, a2]


@pytest.mark.parametrize("missing", [0, 0xFFFFFF])
def test_without_a_random_address_the_short_address_decides(missing: int):
    unknown = _ecg(2, missing)
    assert SavedAssignments([unknown], {2: NEW, 9: missing}).at(2).here == (unknown,)
    assert SavedAssignments([unknown], {9: missing}).at(9) == SavedFor()
    # The scan does not know the random address of the device.
    assert SavedAssignments([A1], {2: missing}).at(2) == SavedFor(here=(A1,))


def test_without_a_scan_the_short_address_decides():
    twice = _ecg(9, LAMP, 3)
    saved = SavedAssignments([A1, twice], {})
    assert saved.at(2) == SavedFor(here=(A1,))
    assert saved.at(9) == SavedFor(here=(twice,))
    assert saved.at(5) == SavedFor()


def test_two_devices_with_one_random_address():
    saved = SavedAssignments([A1], {2: LAMP, 9: LAMP})
    assert saved.at(2) == SavedFor(here=(A1,))
    assert saved.at(9) == SavedFor()


def test_a_moved_sensor_takes_all_its_instances_along():
    first, second = (
        SensorAssignment("brightness", n, 2, n, LAMP, n, n + 1, 12) for n in (0, 1)
    )
    saved = SavedAssignments([first, second], {2: NEW, 9: LAMP})
    assert saved.at(9) == SavedFor(moved=(first, second))
    assert saved.at(2) == SavedFor(other=(first, second))
