"""An editor of its own with the MCP tools, and a project with something in every section, for
the tests that compare projects."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.proj import export_knxproj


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
