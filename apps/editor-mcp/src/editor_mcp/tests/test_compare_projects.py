"""``project_compare_projects``: a project equals its own export, and what really differs is found."""

from __future__ import annotations

import base64
import json
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.proj import export_knxproj

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_IMPORTED = (
    Path(__file__).parents[5]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)
_SAME: dict[str, Any] = {
    "devices": [],
    "group_addresses": [],
    "project": [],
    "group_ranges": [],
    "spaces": [],
    "functions": [],
    "topology": [],
    "trades": [],
}


class _Editor:
    """The MCP tools on a project service of their own."""

    def __init__(self, tmp_path: Path) -> None:
        self.ctx = _build_ctx(tmp_path)
        self.project = self.ctx.api.project
        self.client = Client(build_server(self.ctx))
        self.tmp_path = tmp_path

    async def __call__(self, tool: str, /, **args: Any) -> Any:
        return await _data(self.client, tool, **args)

    async def new(self) -> None:
        await self("project_new", path=str(self.tmp_path / "p.xknx"))
        await self("catalog_import_product", path=str(_FIXTURE))

    async def device(self, address: str | None = None) -> int:
        products = (await self("catalog_list_products"))["items"]
        added = await self(
            "project_add_device", product_ref_id=products[0]["product_ref_id"]
        )
        if address is not None:
            await self(
                "project_set_individual_address",
                node_id=added["node_id"],
                address=address,
            )
        return added["node_id"]

    async def objects(self, node_id: int) -> list[str]:
        """The refs of the device's group objects that can be linked."""
        listed = await self("project_list_com_objects", node_id=node_id)
        return [co["ref_id"] for co in listed["items"] if co["linkable"]]

    async def link(self, node_id: int, ref: str, address: str) -> None:
        await self(
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=ref,
            group_address=address,
        )

    @property
    def core(self) -> tuple[Any, str]:
        """The open project's core service and id, for what no tool sets."""
        pid = self.project._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        return self.project._svc, pid  # pyright: ignore[reportPrivateUsage]

    def export(self, schema: str = "23") -> Path:
        """Export the project as the editor does, without fetching master data."""
        source = self.project.working_path
        assert source is not None
        dest = self.tmp_path / f"export-{schema}.knxproj"
        inputs = self.project.export_inputs()
        export_knxproj(
            source,
            dest,
            schema=schema,
            password=self.project.project_password,
            catalog_sources=partial(
                catalog_export_sources, catalog=self.ctx.api.catalog
            ),
            module_arguments=inputs.module_arguments,
            group_object_trees=inputs.group_object_trees,
            outdated_couplers=inputs.outdated_couplers,
        )
        return dest

    def copy(self, name: str) -> Path:
        """Go on in a copy of the project; returns the file that stays as it was."""
        before = self.project.working_path
        assert before is not None
        assert self.project.save_as(self.tmp_path / name)
        return before

    async def compare(self, other: Path, password: str | None = None) -> Any:
        return await self(
            "project_compare_projects", path=str(other), password=password
        )


@pytest.mark.parametrize("schema", ["23", "20"])
async def test_a_project_made_in_the_editor_equals_its_export(
    tmp_path: Path, schema: str
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        node_id = await editor.device("1.1.40")
        await editor("project_rename_device", node_id=node_id, name="Hall")
        first, second, *_ = await editor.objects(node_id)
        for address, name in (("1/1/1", "Light"), ("1/1/2", "All off")):
            await editor("project_create_group_address", address=address, name=name)
            await editor.link(node_id, first, address)
        await editor.link(node_id, second, "1/1/2")
        await editor(
            "project_set_com_object_flag",
            node_id=node_id,
            com_object_ref_id=first,
            flag="read",
            value=False,
        )
        await editor(
            "project_set_com_object_properties",
            node_id=node_id,
            com_object_ref_id=second,
            description="Hall door",
            priority="High",
        )
        # Only offered for Powerline devices, so set in the project itself.
        core, pid = editor.core
        link = core.device_links(pid)[0]
        core.set_com_object_acknowledgement(
            pid, link.com_object_id, link.group_address_id, True
        )
        ga = editor.project.group_addresses[0]
        await editor(
            "project_set_description",
            kind="group_address",
            element_id=ga.id,
            description="Ceiling",
        )
        await editor(
            "project_set_comment",
            kind="group_address",
            element_id=ga.id,
            text="Two lines\nof text",
        )
        await editor(
            "project_set_group_address_security", group_address="1/1/1", mode="Off"
        )
        await editor(
            "project_set_group_address_central", group_address="1/1/2", central=True
        )
        # Copies, one with the links, and devices without an address that are all alike.
        await editor("project_copy_device", node_id=node_id, include_links=True)
        await editor("project_copy_device", node_id=node_id, include_links=False)
        for _ in range(2):
            await editor("project_unlink_device", node_id=await editor.device())
        assert await editor.compare(editor.export(schema)) == _SAME


async def test_values_left_from_an_ended_module_are_no_difference(
    tmp_path: Path,
) -> None:
    """Combining two channels ends the module instance of each. The editor keeps their values,
    a project file does not have them."""
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        node_id = await editor.device("1.1.40")

        async def choose(ref: str, value: str) -> None:
            listed = await editor("project_list_parameters", node_id=node_id)
            await editor(
                "project_set_parameter",
                node_id=node_id,
                parameter_ref_id=next(
                    p["ref_id"] for p in listed["items"] if p["ref_id"].endswith(ref)
                ),
                value=value,
            )

        await choose("_M-200_MI-1_P-149_R-142", "5")
        assert await editor.compare(editor.export()) == _SAME
        await choose("_P-106_R-153", "1")
        core, pid = editor.core
        (row,) = core.devices(pid)
        assert not any("_M-200_" in mi.instance_id for mi in row.module_instances)
        assert any("_M-200_" in p.ref_id for p in row.parameters)
        assert await editor.compare(editor.export()) == _SAME


@pytest.mark.skipif(not _IMPORTED.exists(), reason="project fixture missing")
async def test_an_object_linked_after_the_import_is_no_difference(
    tmp_path: Path,
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor(
            "project_import_knxproj",
            source=str(_IMPORTED),
            dest=str(tmp_path / "imported.xknx"),
        )
        assert await editor.compare(_IMPORTED) == _SAME
        core, pid = editor.core
        linked = {link.com_object_id for link in core.device_links(pid)}
        (row,) = core.devices(pid)
        unlinked = next(
            co for co in row.com_objects if co.id not in linked and co.read_flag is None
        )
        address = core.group_addresses(pid)[0]
        core.link_com_object(pid, unlinked.id, address.id)
        assert await editor.compare(editor.export()) == _SAME
        # Against the project as it was imported, the link is a difference.
        changed = await editor.compare(_IMPORTED)
        assert [d["kind"] for d in changed["devices"]] == ["changed"]
        assert changed["group_addresses"] == []


async def test_real_differences_of_a_device_are_found(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        node_id = await editor.device("1.1.40")
        await editor("project_create_group_address", address="1/1/1", name="Light")
        objects = await editor.objects(node_id)
        one = next(ref for ref in objects if "_M-100_" in ref)
        # The same object of another instance of the same module.
        other = one.replace("_M-100_", "_M-200_")
        assert other in objects
        await editor.link(node_id, one, "1/1/1")
        exported = editor.export()

        await editor(
            "project_unlink_com_object",
            node_id=node_id,
            com_object_ref_id=one,
            group_address="1/1/1",
        )
        await editor.link(node_id, other, "1/1/1")
        (device,) = (await editor.compare(exported))["devices"]
        assert len(device["group_objects"]) == 2
        linked_in = {
            ("current" if "1/1/1" in row["current"] else "other")
            for row in device["group_objects"]
        }
        assert linked_in == {"current", "other"}

        # A flag set to what the application has anyway: nothing shows it, but it is stored.
        await editor("project_undo")
        await editor("project_undo")
        assert await editor.compare(exported) == _SAME
        await editor(
            "project_set_com_object_flag",
            node_id=node_id,
            com_object_ref_id=one,
            flag="communication",
            value=True,
        )
        (device,) = (await editor.compare(exported))["devices"]
        assert device["detail"].startswith("stored settings differ")


async def test_every_compared_field_of_a_group_address_is_found(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        for number in range(1, 7):
            await editor("project_create_group_address", address=f"1/1/{number}")
        before = editor.copy("new.xknx")
        ids = {ga.address: ga.id for ga in editor.project.group_addresses}
        await editor(
            "project_set_description",
            kind="group_address",
            element_id=ids["1/1/1"],
            description="Ceiling",
        )
        await editor(
            "project_set_comment",
            kind="group_address",
            element_id=ids["1/1/2"],
            text="Checked",
        )
        await editor(
            "project_set_group_address_security", group_address="1/1/3", mode="Off"
        )
        await editor(
            "project_set_group_address_central", group_address="1/1/4", central=True
        )
        core, pid = editor.core
        core.set_fields(pid, [["group_address", ids["1/1/5"], {"unfiltered": True}]])
        for other in (before, editor.export()):
            result = await editor.compare(other)
            found = {e["key"]: e["detail"] for e in result["group_addresses"]}
            if other == before:
                assert found == {
                    "1/1/1": "description 'Ceiling' -> ''",
                    "1/1/2": "comment 'Checked' -> ''",
                    "1/1/3": "security 'Off' -> 'Auto'",
                    "1/1/4": "central yes -> no",
                    "1/1/5": "unfiltered yes -> no",
                }
            else:
                assert result == _SAME


async def test_a_differing_key_is_reported_but_never_shown(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    password = "correct horse"
    keys: list[str] = []
    files: list[Path] = []
    for name in ("a", "b"):
        folder = tmp_path / name
        folder.mkdir()
        editor = _Editor(folder)
        async with editor.client:
            await editor.new()
            editor.project.set_project_password(password)
            await editor("project_create_group_address", address="1/1/1", name="Lock")
            await editor(
                "project_set_group_address_security", group_address="1/1/1", mode="On"
            )
            core, pid = editor.core
            (key,) = core.group_keys(pid).values()
            keys += [key.hex(), base64.b64encode(key).decode()]
            files.append(editor.export())
            capfd.readouterr()
            assert await editor.compare(files[-1], password) == _SAME
            if name == "b":
                result = await editor.compare(files[0], password)
    assert result["group_addresses"] == [
        {
            "key": "1/1/1",
            "kind": "changed",
            "only_in": None,
            "detail": "security key differs",
        }
    ]
    captured = capfd.readouterr()
    shown = json.dumps(result) + captured.out + captured.err
    assert not any(key in shown for key in keys)


async def test_what_older_projects_store_is_no_difference_to_their_export(
    tmp_path: Path,
) -> None:
    """Early versions kept no application id and stored datapoint types as they were typed."""
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        node_id = await editor.device("1.1.40")
        await editor("project_create_group_address", address="1/1/1", name="Light")
        core, pid = editor.core
        (ga,) = core.group_addresses(pid)
        (row,) = core.devices(pid)
        assert row.id == node_id and row.application_program_ref_id
        exported = editor.export()
        core.set_fields(
            pid,
            [
                ["group_address", ga.id, {"datapoint_type": "1.001"}],
                ["device", node_id, {"application_program_ref_id": None}],
            ],
        )
        changed = await editor.compare(exported)
        assert changed["devices"] == []
        assert [e["detail"] for e in changed["group_addresses"]] == [
            "DPT 'DPST-1-1' -> ''"
        ]
        assert await editor.compare(editor.export()) == _SAME


async def test_a_key_no_longer_in_use_is_no_difference(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        editor.project.set_project_password("correct horse")
        node_id = await editor.device("1.1.40")
        core, pid = editor.core
        core.set_secure_commissioning(pid, node_id, False)
        await editor("project_create_group_address", address="1/1/1", name="Light")
        for mode in ("On", "Auto"):
            await editor(
                "project_set_group_address_security", group_address="1/1/1", mode=mode
            )
        before = editor.copy("new.xknx")
        await editor.link(node_id, (await editor.objects(node_id))[0], "1/1/1")
        result = await editor.compare(before, "correct horse")
        assert len(result["devices"]) == 1
        # The link gave the address its type. Its key is the same, though not in use now.
        assert [e["detail"] for e in result["group_addresses"]] == [
            "DPT 'DPST-1-1' -> ''"
        ]


def _structure(editor: _Editor, devices: list[int]) -> dict[str, int]:
    """Fill the open project with groups, topology, rooms, functions and trades, some of them
    alike, as the editor makes them; returns the ids of those the tests change."""
    core, pid = editor.core
    ids: dict[str, int] = {}
    for address, name in (("1/1/1", "Light"), ("1/1/2", "State"), ("1/1/10", "Dim")):
        ids[address] = editor.project.create_group_address(address, name) or 0
    core.set_fields(
        pid,
        [
            ["group_address", ids[address], {"datapoint_type": dpt}]
            for address, dpt in (
                ("1/1/1", "DPST-1-1"),
                ("1/1/2", "DPST-1-11"),
                ("1/1/10", None),
            )
        ],
    )
    (main,) = [r for r in core.group_ranges(pid, 0) if r.address == "1"]
    ids["main"], ids["middle"] = main.id, main.children[0].id
    core.set_comment(pid, "group_range", ids["main"], "Two lines\nof text")
    ids["area"] = core.create_area(pid, 0, 3, "Garden")
    ids["line"] = core.create_line(pid, ids["area"], 2, "Shed")
    core.set_topology_description(pid, "line", ids["line"], "Behind the house")
    core.set_completion_status(pid, "line", ids["line"], "Tested")
    ids["house"] = core.create_space(pid, 0, "Building", "House")
    ids["floor"] = core.create_space(pid, 0, "Floor", "Ground", ids["house"])
    ids["hall"] = core.create_space(
        pid, 0, "Room", "Hall", ids["floor"], usage="SU-4", usage_text="Hall"
    )
    core.set_space_number(pid, ids["hall"], "0.1")
    core.set_space_default_line(pid, ids["hall"], ids["line"])
    # Two rooms of one name, told apart only by what is in them.
    ids["twin 1"] = core.create_space(pid, 0, "Room", "Room", ids["floor"])
    ids["twin 2"] = core.create_space(pid, 0, "Room", "Room", ids["floor"])
    for number, room in enumerate(("hall", "twin 1", "twin 2")):
        core.set_device_space(pid, devices[number], ids[room])
    # Links without a role, one with it, a function without a name, one of no type.
    ids["light"] = core.create_function(pid, ids["hall"], "FT-6", "Ceiling")
    core.add_function_group_address(pid, ids["light"], ids["1/1/2"], "InfoOnOff")
    for address in ("1/1/1", "1/1/10"):
        core.add_function_group_address(pid, ids["light"], ids[address])
    for room in ("twin 1", "twin 2"):
        function = core.create_function(pid, ids[room], "FT-1", "Lamp")
        address = "1/1/1" if room == "twin 1" else "1/1/2"
        core.add_function_group_address(pid, function, ids[address])
    core.create_function(pid, ids["hall"], "FT-0", "")
    ids["trade"] = core.create_trade(pid, 0, "Electrics")
    ids["sub-trade"] = core.create_trade(pid, 0, "Lighting", ids["trade"])
    core.set_trade_field(pid, ids["trade"], "number", "T1")
    for device in devices:
        core.add_trade_device(pid, ids["sub-trade"], device)
    core.set_comment(pid, "device", devices[0], "Checked")
    core.set_completion_status(pid, "device", devices[0], "Locked")
    core.set_fields(
        pid,
        [
            [
                "device",
                devices[0],
                {"serial_number": "APoSNFZ4", "description": "By the door"},
            ]
        ],
    )
    return ids


async def _structured(editor: _Editor) -> tuple[list[int], dict[str, int]]:
    await editor.new()
    devices = [await editor.device(f"1.1.{number}") for number in (5, 6, 7)]
    return devices, _structure(editor, devices)


def _found(result: Any) -> dict[str, list[tuple[str, str, str]]]:
    """The sections with differences, as (key, kind, detail)."""
    return {
        section: [(e["key"], e["kind"], e["detail"]) for e in entries]
        for section, entries in result.items()
        if entries
    }


@pytest.mark.parametrize("schema", ["23", "20"])
async def test_the_structure_of_a_project_equals_its_export_and_copy(
    tmp_path: Path, schema: str
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await _structured(editor)
        core, pid = editor.core
        if schema == "23":
            # Earlier files have no segments.
            core.add_segment(pid, core.topology(pid, 0).areas[0].lines[0].id)
        exported = editor.export(schema)
        assert _found(await editor.compare(exported)) == {}
        assert _found(await editor.compare(editor.copy("copy.xknx"))) == {}
        # The export of a project imported from the export, with something added since.
        await editor(
            "project_import_knxproj",
            source=str(exported),
            dest=str(tmp_path / "imported.xknx"),
        )
        assert _found(await editor.compare(exported)) == {}
        core, pid = editor.core
        house = next(s for s in core.space_tree(pid, 0) if s.name == "House")
        core.create_function(pid, house.id, "FT-1", "Door")
        core.create_space(pid, 0, "Room", "Attic", house.id)
        assert _found(await editor.compare(editor.export(schema))) == {}


@pytest.mark.parametrize("imported", [False, True])
async def test_what_was_renamed_or_moved_is_one_entry(
    tmp_path: Path, imported: bool
) -> None:
    """Both by the id in the project and by the one from the file it was imported from."""
    editor = _Editor(tmp_path)
    async with editor.client:
        devices, ids = await _structured(editor)
        if imported:
            before = editor.export()
            await editor(
                "project_import_knxproj",
                source=str(before),
                dest=str(tmp_path / "imported.xknx"),
            )
            core, pid = editor.core
            devices, ids = _ids_by_name(core, pid)
        else:
            before = editor.copy("new.xknx")
        core, pid = editor.core
        await editor("project_rename_device", node_id=devices[1], name="Switch")
        core.set_project_name(pid, "Villa")
        core.rename_group_range(pid, ids["main"], "Lights")
        core.rename_space(pid, ids["hall"], "Entrance")
        core.create_space(pid, 0, "Floor", "Cellar", ids["house"])
        core.rename_function(pid, ids["light"], "Lamp")
        core.rename_area(pid, ids["area"], "Park")
        core.set_topology_address(pid, "line", ids["line"], 4)
        core.set_trade_field(pid, ids["trade"], "name", "Power")
        result = await editor.compare(before)
        found = _found(result)
        (project,) = found.pop("project")
        assert project[0] == "Villa" and project[2].startswith("name 'Villa' -> ")
        (device,) = found.pop("devices")
        assert device[0] == "1.1.6" and device[2].startswith("name 'Switch' -> ")
        (group,) = found.pop("group_ranges")
        assert group[:2] == ("1", "changed") and group[2].startswith("name 'Lights'")
        assert found == {
            "spaces": [
                ("House > Cellar", "removed", ""),
                (
                    "House > Ground > Entrance",
                    "changed",
                    "name 'Entrance' -> 'Hall'",
                ),
            ],
            "functions": [
                (
                    "House > Ground > Entrance > Lamp",
                    "changed",
                    "name 'Lamp' -> 'Ceiling'",
                )
            ],
            "topology": [
                ("3", "changed", "name 'Park' -> 'Garden'"),
                ("3.4", "changed", "address '3.4' -> '3.2'"),
            ],
            "trades": [("Power", "changed", "name 'Power' -> 'Electrics'")],
        }
        assert [e["type"] for e in result["topology"]] == ["area", "line"]
        assert [e["type"] for e in result["spaces"]] == ["Floor", "Room"]

        # Moved, with everything in it.
        core.rename_space(pid, ids["hall"], "Hall")
        core.move_space(pid, ids["hall"], ids["house"])
        found = _found(await editor.compare(before))
        assert found["spaces"][1:] == [
            (
                "House > Hall",
                "changed",
                "location 'House' -> 'House > Ground'",
            )
        ]
        assert len(found["functions"]) == 1 and len(found["devices"]) == 1


def _ids_by_name(core: Any, pid: str) -> tuple[list[int], dict[str, int]]:
    """The ids of what :func:`_structure` made, in a project imported from its export."""
    house = next(s for s in core.space_tree(pid, 0) if s.name == "House")
    floor = house.children[0]
    hall = next(s for s in floor.children if s.name == "Hall")
    area = next(a for a in core.topology(pid, 0).areas if a.name == "Garden")
    (main,) = [r for r in core.group_ranges(pid, 0) if r.address == "1"]
    (trade,) = core.trade_tree(pid, 0)
    devices = sorted(core.devices(pid), key=lambda d: d.address)
    return [d.id for d in devices], {
        "main": main.id,
        "house": house.id,
        "hall": hall.id,
        "light": next(f.id for f in hall.functions if f.name == "Ceiling"),
        "area": area.id,
        "line": area.lines[-1].id,
        "trade": trade.id,
    }


async def test_a_group_address_with_another_number_is_one_entry(
    tmp_path: Path,
) -> None:
    """Its links and functions are the same, also when another one got its old number."""
    editor = _Editor(tmp_path)
    async with editor.client:
        devices, ids = await _structured(editor)
        first, second, *_ = await editor.objects(devices[0])
        await editor.link(devices[0], first, "1/1/1")
        before = editor.copy("new.xknx")
        core, pid = editor.core
        core.set_fields(pid, [["group_address", ids["1/1/1"], {"address": 0x0963}]])
        assert _found(await editor.compare(before)) == {
            "group_addresses": [("1/1/99", "changed", "address '1/1/99' -> '1/1/1'")]
        }
        await editor("project_create_group_address", address="1/1/1", name="New")
        await editor.link(devices[0], second, "1/1/1")
        result = await editor.compare(before)
        assert [(e["key"], e["kind"]) for e in result["group_addresses"]] == [
            ("1/1/1", "removed"),
            ("1/1/99", "changed"),
        ]
        # Only the object that was linked since is listed, not the one of the moved address.
        (device,) = result["devices"]
        (row,) = device["group_objects"]
        assert "1/1/1" in row["current"] and "1/1/1" not in row["other"]


async def test_every_compared_field_of_the_structure_is_found(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        devices, ids = await _structured(editor)
        before = editor.copy("new.xknx")
        core, pid = editor.core
        core.set_fields(
            pid,
            [
                [
                    "device",
                    devices[0],
                    {"serial_number": "APoSNFZ5", "description": "Up"},
                ]
            ],
        )
        core.set_comment(pid, "device", devices[0], "")
        core.set_completion_status(pid, "device", devices[0], "Editing")
        core.set_group_range_security(pid, ids["middle"], "Off")
        core.set_space_usage(pid, ids["hall"], "SU-5", "Kitchen")
        core.set_space_default_line(pid, ids["hall"], None)
        core.set_space_description(pid, ids["hall"], "Big")
        core.set_function_type(pid, ids["light"], "FT-1")
        core.set_function_description(pid, ids["light"], "Lamp")
        (segment,) = core.topology(pid, 0).areas[-1].lines[-1].segments
        core.rename_segment(pid, segment.id, "Cable")
        core.set_trade_field(pid, ids["trade"], "number", "T2")
        core.remove_trade_device(pid, ids["sub-trade"], devices[0])
        result = await editor.compare(before)
        assert _found(result) == {
            "devices": [
                (
                    "1.1.5",
                    "changed",
                    "description 'Up' -> 'By the door', comment '' -> 'Checked', "
                    "status 'Editing' -> 'Locked', "
                    "serial number '00FA:12345679' -> '00FA:12345678'",
                )
            ],
            "group_ranges": [("1/1", "changed", "security 'Off' -> 'Auto'")],
            "group_addresses": [
                (address, "changed", "security 'Off' -> 'Auto'")
                for address in ("1/1/1", "1/1/2", "1/1/10")
            ],
            "spaces": [
                (
                    "House > Ground > Hall",
                    "changed",
                    "use 'SU-5' -> 'SU-4', description 'Big' -> '', "
                    "current line '' -> '3.2 Shed'",
                )
            ],
            "functions": [
                (
                    "House > Ground > Hall > Ceiling",
                    "changed",
                    "type 'FT-1' -> 'FT-6', description 'Lamp' -> ''",
                )
            ],
            "topology": [("3.2 (Cable)", "changed", "name 'Cable' -> ''")],
            "trades": [
                ("Electrics", "changed", "number 'T2' -> 'T1'"),
                ("Electrics > Lighting", "changed", ""),
            ],
        }
        (function,) = result["functions"]
        assert [(r["label"], r["kind"]) for r in function["group_addresses"]] == [
            ("Dim", "changed")
        ]
        (member,) = result["trades"][1]["devices"]
        assert (member["kind"], member["current"], member["other"]) == (
            "added",
            "",
            "1.1.5",
        )


async def test_secure_commissioning_is_compared_without_its_keys(
    tmp_path: Path,
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor.new()
        editor.project.set_project_password("correct horse")
        node_id = await editor.device("1.1.40")
        core, pid = editor.core
        core.set_secure_commissioning(pid, node_id, False)
        before = editor.copy("new.xknx")
        core, pid = editor.core
        core.set_secure_commissioning(pid, node_id, True)
        (key,) = [
            json.dumps(d.extra_subtrees) for d in core.devices(pid) if d.id == node_id
        ]
        result = await editor.compare(before, "correct horse")
        (device,) = result["devices"]
        assert device["detail"] == "secure commissioning yes -> no"
        assert "ToolKey" in key and "ToolKey" not in json.dumps(result)
        exported = editor.export()
        assert await editor.compare(exported, "correct horse") == _SAME


async def test_a_damaged_archive_is_told_as_damaged_not_as_protected(
    tmp_path: Path,
) -> None:
    whole = _IMPORTED.read_bytes()
    damaged = tmp_path / "damaged.knxproj"
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor("project_new", path=str(tmp_path / "p.xknx"))
        for content in (whole[: len(whole) // 2], b"", b"<html></html>"):
            damaged.write_bytes(content)
            for password in (None, "geheim"):
                told = await editor.compare(damaged, password)
                assert told["needs_password"] is False
                assert "may be damaged" in told["error"]


@pytest.mark.parametrize("schema", ["20", "23"])
async def test_a_protected_archive_asks_for_its_password(
    tmp_path: Path, schema: str
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await editor("project_new", path=str(tmp_path / "p.xknx"))
        editor.project.set_project_password("geheim")
        exported = editor.export(schema)
        missing = await editor.compare(exported)
        assert missing == {"error": "", "needs_password": True}
        wrong = await editor.compare(exported, "falsch")
        assert wrong["needs_password"] is True
        assert "Wrong password" in wrong["error"]
        assert await editor.compare(exported, "geheim") == _SAME
