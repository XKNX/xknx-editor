"""A project with a real backup and changes of every kind after it, for the tests of the sides
Project Diff and ``project_compare_projects`` name."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from editor_mcp.tests.compare_projects_support import (
    _Editor,  # pyright: ignore[reportPrivateUsage]
    _structured,  # pyright: ignore[reportPrivateUsage]
)

# What the changes left in one project only: the section with the key of the entry.
CREATED = {
    ("devices", "1.1.8"),
    ("group_addresses", "1/1/9"),
    ("group_addresses", "2/1/1"),
    ("group_ranges", "2"),
    ("group_ranges", "2/1"),
    ("spaces", "House > Attic"),
    ("functions", "House > Attic > Fan"),
    ("topology", "4"),
    ("trades", "Heating"),
}
DELETED = {
    ("devices", "1.1.7"),
    ("group_addresses", "1/1/5"),
    ("group_addresses", "3/1/1"),
    ("group_ranges", "3"),
    ("group_ranges", "3/1"),
    ("spaces", "House > Shed"),
    ("functions", "House > Shed > Pump"),
    ("topology", "5"),
    ("trades", "Blinds"),
}


@dataclass
class ChangedProject:
    # The project as it was before the changes.
    backup: Path
    # The parameter of the changed device, with its values before and after.
    before: str
    after: str


async def changed_since_backup(editor: _Editor) -> ChangedProject:
    """An open project that was backed up, then changed in every section: one thing created,
    one deleted, one renamed; on the device 1.1.5 also a link and a parameter."""
    devices, ids = await _structured(editor)
    core, pid = editor.core
    project = editor.project
    old = project.create_group_address("1/1/5", "Old lamp")
    project.create_group_address("3/1/1", "Old blind")
    shed = core.create_space(pid, 0, "Room", "Shed", ids["house"])
    core.create_function(pid, shed, "FT-1", "Pump")
    area = core.create_area(pid, 0, 5, "Yard")
    blinds = core.create_trade(pid, 0, "Blinds")
    (ref, *_) = await editor.objects(devices[0])
    await editor.link(devices[0], ref, "1/1/1")
    listed = (await editor("project_list_parameters", node_id=devices[0]))["items"]
    parameter = next(
        p
        for p in listed
        if p["access"] == "READ_WRITE"
        and int(p["value"] or 0) < int(p["widget"].get("max", 0))
    )
    value = str(int(parameter["value"]) + 1)

    backups = editor.ctx.backups
    assert backups is not None
    await editor("backup_set_settings", folder=str(editor.tmp_path / "backups"))
    backup = Path((await editor("backup_create"))["path"])

    new = project.create_group_address("1/1/9", "Garden pump")
    assert old is not None and new is not None
    project.create_group_address("2/1/1", "New blind")
    core.remove_group_address(pid, old)
    (gone,) = [r for r in core.group_ranges(pid, 0) if r.address == "3"]
    core.remove_group_range(pid, gone.id)
    core.rename_group_address(pid, ids["1/1/1"], "Hall light")
    core.rename_group_range(pid, ids["main"], "Lights")
    attic = core.create_space(pid, 0, "Room", "Attic", ids["house"])
    core.create_function(pid, attic, "FT-1", "Fan")
    core.remove_space(pid, shed)
    core.rename_space(pid, ids["hall"], "Entrance")
    core.rename_function(pid, ids["light"], "Lamp")
    core.add_function_group_address(pid, ids["light"], new)
    core.create_area(pid, 0, 4, "Garage")
    core.remove_area(pid, area)
    core.rename_line(pid, ids["line"], "Hut")
    core.create_trade(pid, 0, "Heating")
    core.remove_trade(pid, blinds)
    core.set_trade_field(pid, ids["trade"], "name", "Power")
    core.remove_trade_device(pid, ids["sub-trade"], devices[1])
    await editor("project_rename_device", node_id=devices[0], name="Hall switch")
    core.set_project_name(pid, "Villa")
    created = await editor.device("1.1.8")
    core.remove_device(pid, devices[2])
    assert created != devices[2]
    await editor.link(devices[0], ref, "1/1/9")
    await editor(
        "project_set_parameter",
        node_id=devices[0],
        parameter_ref_id=parameter["ref_id"],
        value=value,
    )
    return ChangedProject(backup, str(parameter["value"]), value)
