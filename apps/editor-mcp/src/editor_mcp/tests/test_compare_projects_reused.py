"""``project_compare_projects`` keeps a deleted element and a new one apart when the new one got
the number of the deleted one, and still finds what was only changed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from editor_mcp.tests.compare_projects_support import (
    _Editor,  # pyright: ignore[reportPrivateUsage]
    _structured,  # pyright: ignore[reportPrivateUsage]
)
from editor_mcp.tests.server_support import _FIXTURE

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

OPEN, OTHER = "open_project", "other_project"


async def _reopened(editor: _Editor, path: Path) -> None:
    """Close the project and open the one at ``path``: nothing in memory remembers a number."""
    await editor("project_open", path=str(path))


def _entries(result: Any) -> dict[str, set[tuple[str, str | None]]]:
    return {
        section: {(entry["key"], entry["only_in"]) for entry in entries}
        for section, entries in result.items()
        if entries
    }


def _turned(found: dict[str, set[tuple[str, str | None]]]) -> dict[str, Any]:
    sides = {OPEN: OTHER, OTHER: OPEN, None: None}
    return {
        name: {(key, sides[s or None]) for key, s in e} for name, e in found.items()
    }


async def test_a_new_element_with_the_number_of_a_deleted_one(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        _devices, ids = await _structured(editor)
        core, pid = editor.core
        project = editor.project
        # The last one of each kind; its number goes to the next one after it is deleted.
        main = core.create_group_range(pid, 0, None, "Old", 5)
        address = project.create_group_address("1/1/5", "Old lamp")
        assert address is not None
        device = await editor.device("1.1.20")
        await editor("project_rename_device", node_id=device, name="Old switch")
        area = core.create_area(pid, 0, 5, "Yard")
        line = core.create_line(pid, ids["area"], 5, "Pond")
        segment = core.add_segment(pid, ids["line"], name="Old part")
        shed = core.create_space(pid, 0, "Room", "Shed", ids["house"])
        function = core.create_function(pid, ids["hall"], "FT-1", "Pump")
        trade = core.create_trade(pid, 0, "Blinds")
        current = project.working_path
        assert current is not None
        backup = tmp_path / "backup.xknx"
        core.copy_to(pid, backup)

        core.remove_trade(pid, trade)
        core.remove_function(pid, function)
        core.remove_space(pid, shed)
        core.remove_segment(pid, segment)
        core.remove_line(pid, line)
        core.remove_area(pid, area)
        core.remove_device(pid, device)
        core.remove_group_address(pid, address)
        core.remove_group_range(pid, main)
        await _reopened(editor, backup)
        await _reopened(editor, current)
        core, pid = editor.core

        new = {
            "main": core.create_group_range(pid, 0, None, "New", 6),
            "address": project.create_group_address("1/1/9", "Garden pump"),
            "device": await editor.device("1.1.21"),
            "area": core.create_area(pid, 0, 6, "Garage"),
            "segment": core.add_segment(pid, ids["line"], name="New part"),
            "trade": core.create_trade(pid, 0, "Heating"),
        }
        core.create_space(pid, 0, "Room", "Attic", ids["house"])
        core.create_function(pid, ids["hall"], "FT-1", "Fan")
        await editor("project_rename_device", node_id=new["device"], name="New switch")
        # These kinds did get the number again, or the test would show nothing.
        assert (new["address"], new["device"]) == (address, device)
        assert (new["main"], new["area"], new["trade"]) == (main, area, trade)

        expected: dict[str, set[tuple[str, str | None]]] = {
            "group_ranges": {("5", OTHER), ("6", OPEN)},
            "group_addresses": {("1/1/5", OTHER), ("1/1/9", OPEN)},
            "devices": {("1.1.20", OTHER), ("1.1.21", OPEN)},
            "topology": {("5", OTHER), ("6", OPEN), ("3.5", OTHER)},
            "spaces": {("House > Shed", OTHER), ("House > Attic", OPEN)},
            "functions": {
                ("House > Ground > Hall > Pump", OTHER),
                ("House > Ground > Hall > Fan", OPEN),
            },
            "trades": {("Blinds", OTHER), ("Heating", OPEN)},
        }
        found = _entries(await editor.compare(backup))
        segments = {e for e in found["topology"] if "part" in e[0]}
        found["topology"] -= segments
        assert found == expected
        # Both segments have the number 1 of their line: that is one place, as for a group
        # address that was deleted and created again.
        assert segments == {("3.2 (New part)", None)}

        # The older file is open, the newer one is chosen.
        await _reopened(editor, backup)
        turned = _entries(await editor.compare(current))
        turned["topology"] = {e for e in turned["topology"] if "part" not in e[0]}
        assert turned == _turned(expected)


@pytest.mark.parametrize("backup_open", [False, True])
async def test_what_was_only_changed_is_one_entry(
    tmp_path: Path, backup_open: bool
) -> None:
    """With another address and another name at once, beside a new one with a number given
    again."""
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        project = editor.project
        renamed = project.create_group_address("1/1/1", "Lamp")
        moved = project.create_group_address("1/1/2", "Blind")
        both = project.create_group_address("1/1/3", "Fan")
        last = project.create_group_address("1/1/4", "Old lamp")
        assert renamed and moved and both and last
        device = await editor.device("1.1.5")
        backup = tmp_path / "backup.xknx"
        core, pid = editor.core
        core.copy_to(pid, backup)
        core.rename_group_address(pid, renamed, "Hall lamp")
        project.set_group_address_address(moved, "1/1/12")
        project.set_group_address_address(both, "1/1/13")
        core.rename_group_address(pid, both, "Heater")
        await editor("project_set_individual_address", node_id=device, address="1.1.6")
        await editor("project_rename_device", node_id=device, name="Hall switch")
        (ref, *_) = await editor.objects(device)
        await editor.link(device, ref, "1/1/12")
        core.remove_group_address(pid, last)
        current = project.working_path
        assert current is not None
        await _reopened(editor, backup)
        await _reopened(editor, current)
        assert project.create_group_address("1/1/9", "Garden pump") == last
        if backup_open:
            await _reopened(editor, backup)
        result = await editor.compare(current if backup_open else backup)
        new, old = (OTHER, OPEN) if backup_open else (OPEN, OTHER)
        keys = ("1/1/2", "1/1/3") if backup_open else ("1/1/12", "1/1/13")
        assert _entries(result) == {
            "group_addresses": {
                ("1/1/1", None),
                *((key, None) for key in keys),
                ("1/1/9", new),
                ("1/1/4", old),
            },
            "devices": {("1.1.5" if backup_open else "1.1.6", None)},
        }
        (entry,) = result["devices"]
        assert (
            entry["detail"].startswith("address '1.1.") and "name " in entry["detail"]
        )
        (linked,) = entry["group_objects"]
        with_link, without = linked["current"], linked["other"]
        if backup_open:
            with_link, without = without, with_link
        assert "1/1/12" in with_link and "1/1/12" not in without


async def test_a_project_file_does_not_know_the_numbers(tmp_path: Path) -> None:
    """A ``.knxproj`` gives the same result whatever the history says: nothing differs from the
    own export, and later changes are found by the place."""
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        project = editor.project
        old = project.create_group_address("1/1/5", "Old lamp")
        assert old is not None
        exported = editor.export()
        core, pid = editor.core
        assert not _entries(await editor.compare(exported))
        core.remove_group_address(pid, old)
        project.create_group_address("1/1/9", "Garden pump")
        assert _entries(await editor.compare(exported)) == {
            "group_addresses": {("1/1/5", OTHER), ("1/1/9", OPEN)}
        }
