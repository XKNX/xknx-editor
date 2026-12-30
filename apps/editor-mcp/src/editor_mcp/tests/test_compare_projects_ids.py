"""``project_compare_projects`` names the element of each entry by its id in the open project."""

from __future__ import annotations

from pathlib import Path

import pytest

from editor_mcp.tests.compare_projects_support import (
    _Editor,  # pyright: ignore[reportPrivateUsage]
    _structured,  # pyright: ignore[reportPrivateUsage]
)
from editor_mcp.tests.server_support import _FIXTURE

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def test_every_entry_has_the_id_of_its_element(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        devices, ids = await _structured(editor)
        core, pid = editor.core
        project = editor.project
        backup = tmp_path / "backup.xknx"
        core.copy_to(pid, backup)

        # One of each changed, one device and group address new, one of them deleted.
        await editor("project_rename_device", node_id=devices[0], name="Hall switch")
        core.rename_group_address(pid, ids["1/1/1"], "Hall light")
        core.set_fields(pid, [["group_range", ids["middle"], {"description": "x"}]])
        project.rename_space(ids["hall"], "Entrance")
        for kind, name in (
            ("function", "light"),
            ("area", "area"),
            ("line", "line"),
            ("trade", "trade"),
        ):
            assert project.rename_element(kind, ids[name], "Other") is None
        project.set_ip_routing(multicast_address="239.0.0.9")
        project.set_project_name("Renamed")
        added = await editor.device("1.1.30")
        new = project.create_group_address("1/1/20", "New")
        core.remove_device(pid, devices[2])
        core.remove_group_address(pid, ids["1/1/10"])
        backbone = next(a.id for a in project.get_areas() if a.area_number == 0)

        result = await editor.compare(backup)
        found = {
            section: {(e["key"], e["only_in"], e["id"]) for e in result[section]}
            for section in result
        }
        assert found["devices"] == {
            ("1.1.5", None, devices[0]),
            ("1.1.30", "open_project", added),
            ("1.1.7", "other_project", None),
        }
        assert found["group_addresses"] == {
            ("1/1/1", None, ids["1/1/1"]),
            ("1/1/20", "open_project", new),
            ("1/1/10", "other_project", None),
        }
        assert found["group_ranges"] == {("1/1", None, ids["middle"])}
        assert ("House > Ground > Entrance", None, ids["hall"]) in found["spaces"]
        assert {i for _key, _side, i in found["functions"]} == {ids["light"]}
        assert found["topology"] == {
            ("0", None, backbone),
            ("3", None, ids["area"]),
            ("3.2", None, ids["line"]),
        }
        assert ("Other", None, ids["trade"]) in found["trades"]
        # The project itself has none.
        assert [i for _key, _side, i in found["project"]] == [None]
        # A changed one is named too, which its key does not do.
        names = {e["key"]: e["name"] for e in result["devices"]}
        assert names["1.1.5"] == "Hall switch"

        # The other way round the same ids stand for what is in the backup.
        await editor("project_open", path=str(backup))
        turned = await editor.compare(tmp_path / "p.xknx")
        assert {(e["key"], e["id"]) for e in turned["devices"]} == {
            ("1.1.5", devices[0]),
            ("1.1.7", devices[2]),
            ("1.1.30", None),
        }
