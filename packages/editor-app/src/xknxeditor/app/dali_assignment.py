"""Which lamp found on a DALI line is which ECG of the project.

A lamp is known by its slot, the DALI short address an installation gave it. The project plans ECGs
by number (0-63), with a name, a group and group objects of their own. The gateway keeps the number
and the group of each lamp. The DALI window and the MCP tools change both through this module, so
they give the same result.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknxeditor.dali.model import (
    GROUP_SINGLE,
    GROUP_UNASSIGNED,
    MAX_ECG,
    SHORT_ADDR_UNASSIGNED,
    DaliBusState,
    EcgAssignment,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device


@dataclass(frozen=True, slots=True)
class PlannedEcg:
    """What the project has for an ECG number."""

    name: str = ""
    group: int | None = None  # 0-15, 16 (single), or None without one


def planned_ecgs(device: Device, channel: int) -> dict[int, PlannedEcg]:
    """Every ECG number of ``channel`` with its name and group: those of the saved DALI data, or of
    the parameters where that has none."""
    from xknxeditor.app.plugin_blob_readers.dali_backup.gc16 import bindings
    from xknxeditor.app.programming_dali import saved_dali_backup
    from xknxeditor.dali.configuration import configuration_root
    from xknxeditor.dali.connection import DaliCommissioningError

    names: dict[int, str] = {}
    groups: dict[int, int | None] = {}
    for (container, index, attribute), ref in bindings(device, channel).items():
        value = device.get_param_value(ref) if container == "ecgs" else None
        if value and attribute == "description":
            names[int(index)] = value
        elif value and attribute == "groupindex":
            groups[int(index)] = _group(value)
    data = saved_dali_backup(device, channel)
    if data is not None:
        try:
            rows = configuration_root(bytes(data)).findall("ecgs/ECG")
        except DaliCommissioningError:
            rows = []  # programming it tells what is wrong; the lamps can still be assigned
        for row in rows:
            index = row.get("index", "")
            if not (index.isascii() and index.isdecimal()):
                continue
            if name := row.get("description", ""):
                names[int(index)] = name
            if (group := _group(row.get("groupindex", ""))) is not None:
                groups[int(index)] = group
    return {
        number: PlannedEcg(names.get(number, ""), groups.get(number))
        for number in range(MAX_ECG)
    }


def _group(value: str) -> int | None:
    """The group a saved ``groupindex`` or its parameter plans."""
    if not (value.isascii() and value.isdecimal()):
        return None
    group = int(value) & 0x3F
    return group if group <= GROUP_SINGLE else None


@dataclass(slots=True)
class LampEdits:
    """The changes to the lamps of a scan, by slot, that are not programmed yet. One that is set
    back stays, as the change may be on its way to the gateway; it counts only where it differs
    from the scan."""

    numbers: dict[int, int] = field(default_factory=dict[int, int])
    groups: dict[int, int] = field(default_factory=dict[int, int])

    def slots(self) -> set[int]:
        return self.numbers.keys() | self.groups.keys()

    def places(self, scan: DaliBusState) -> dict[int, tuple[int, int]]:
        """The number and the group of every lamp found, with the changes."""
        return {
            e.slot: (
                self.numbers.get(e.slot, e.ets_ecg_index),
                self.groups.get(e.slot, e.group_index),
            )
            for e in scan.present_ecgs
        }

    def assign(
        self,
        scan: DaliBusState,
        numbers: Mapping[int, int],
        planned: Mapping[int, PlannedEcg],
    ) -> None:
        """Make the lamps in the slots of ``numbers`` these ECGs (255: none), all at once.

        A group belongs to its number: a lamp gets the one of the lamp that has its new number, else
        the one the number had in the scan, else the one planned for it; without any it keeps its
        own. A lamp left
        out of ``numbers`` that has one of them gets the number that became free instead (two lamps
        change places): the gateway would otherwise take its number and group away without a
        word."""
        places = self.places(scan)
        moved = {s: n for s, n in numbers.items() if places[s][0] != n}
        takers = {n: s for s, n in moved.items() if n != SHORT_ADDR_UNASSIGNED}
        # The first lamp with a number has it; more than one is an error of the gateway.
        holders: dict[int, int] = {}
        for slot, (number, _) in places.items():
            holders.setdefault(number, slot)
        scanned: dict[int, int] = {}
        for ecg in scan.present_ecgs:
            if ecg.group_index <= GROUP_SINGLE:
                scanned.setdefault(ecg.ets_ecg_index, ecg.group_index)
        for slot, number in moved.items():
            if number == SHORT_ADDR_UNASSIGNED:
                self._set(slot, number, GROUP_UNASSIGNED)
                continue
            if number in holders:
                group = places[holders[number]][1]
            elif number in scanned:
                group = scanned[number]
            else:
                plan = planned.get(number, PlannedEcg()).group
                group = places[slot][1] if plan is None else plan
            # A number without a group is a lamp of its own.
            self._set(slot, number, min(group, GROUP_SINGLE))
        used = takers.keys() | {n for s, (n, _) in places.items() if s not in moved}
        for slot, (number, _) in places.items():
            if slot in moved or number not in takers:
                continue
            free = SHORT_ADDR_UNASSIGNED, GROUP_UNASSIGNED
            if holders[number] == slot:
                place, seen = places[takers[number]], {number}
                while place[0] in takers and place[0] not in seen:
                    seen.add(place[0])
                    place = places[takers[place[0]]]
                if place[0] not in (*used, SHORT_ADDR_UNASSIGNED):
                    free = place
                    used.add(place[0])
            self._set(slot, *free)

    def _set(self, slot: int, number: int, group: int) -> None:
        self.numbers[slot], self.groups[slot] = number, group

    def assignments(
        self, scan: DaliBusState, *, always: Collection[int] = ()
    ) -> list[EcgAssignment]:
        """What to program: each changed lamp, and those in the slots ``always``, with its number
        and group."""
        places = self.places(scan)
        return [
            EcgAssignment(e.slot, *places[e.slot])
            for e in scan.present_ecgs
            if e.slot in always or places[e.slot] != (e.ets_ecg_index, e.group_index)
        ]

    def drop_lost(
        self, before: DaliBusState | None, after: DaliBusState
    ) -> dict[int, tuple[int | None, int | None]]:
        """Drop the changes that do not fit the scan ``after``, and return them (number, group).

        A change is for one lamp, known by its long address: it is dropped when another lamp or
        none is in its slot now. So is a number that another lamp has now."""

        def lamps(scan: DaliBusState | None) -> dict[int, int]:
            return {e.slot: e.long_address for e in scan.present_ecgs} if scan else {}

        for ecg in before.present_ecgs if before is not None else ():
            # Set back to what the lamp had: nothing is lost with it.
            if self.numbers.get(ecg.slot) == ecg.ets_ecg_index:
                del self.numbers[ecg.slot]
            # The group chosen with a number stays with it, also when the lamp had it before.
            if (
                ecg.slot not in self.numbers
                and self.groups.get(ecg.slot) == ecg.group_index
            ):
                del self.groups[ecg.slot]
        old, new = lamps(before), lamps(after)
        lost = {s for s in self.slots() if not old.get(s) or old[s] != new.get(s)}
        dropped = {s: self._drop(s) for s in sorted(lost)}
        while taken := self._taken(after):
            dropped.update({s: self._drop(s) for s in taken})
        return dropped

    def _drop(self, slot: int) -> tuple[int | None, int | None]:
        return self.numbers.pop(slot, None), self.groups.pop(slot, None)

    def _taken(self, scan: DaliBusState) -> list[int]:
        """The slots whose changed number another lamp has too."""
        held: dict[int, list[int]] = {}
        for slot, (number, _) in self.places(scan).items():
            if number != SHORT_ADDR_UNASSIGNED:
                held.setdefault(number, []).append(slot)
        return sorted(
            slot
            for slots in held.values()
            if len(slots) > 1
            for slot in slots
            if slot in self.numbers
        )


def apply_assignments(scan: DaliBusState, assignments: list[EcgAssignment]) -> None:
    """Note in ``scan`` what was programmed."""
    by_slot = {a.slot: a for a in assignments}
    for ecg in scan.ecgs:
        if (a := by_slot.get(ecg.slot)) is not None:
            ecg.ets_ecg_index, ecg.group_index = a.ets_index, a.group_index


def renumbers(scan: DaliBusState, assignments: list[EcgAssignment]) -> bool:
    """Whether ``assignments`` give a lamp of ``scan`` another number. When programming them fails
    midway, only a new scan tells which lamp is which."""
    numbers = {e.slot: e.ets_ecg_index for e in scan.ecgs}
    return any(numbers.get(a.slot) != a.ets_index for a in assignments)
