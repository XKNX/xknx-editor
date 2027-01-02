"""What project_batch answers to an operation it refuses, beside what the tool of the same name
answers: the batch leaves out the advice which tool to call next."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests import _versions_product as versions
from editor_mcp.tests.segments_support import _line
from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.duplicate_group_addresses_support import (
    make_duplicate,
)

_EXACTLY_ONE_DEVICE = (
    "pass exactly one of node_id (int) or device_address (str, e.g. '1.0.30')"
)
_EXACTLY_ONE_ADDRESS = (
    "pass exactly one of group_address_id (int) or group_address (str, e.g. '10/1/2')"
)


@dataclass
class _Editor:
    client: Client[Any]
    project: ProjectService

    async def tool(self, name: str, /, **params: Any) -> str:
        """The error of the tool ``name``."""
        with pytest.raises(ToolError) as told:
            await self.client.call_tool(f"project_{name}", params)
        return str(told.value)

    async def batch(self, name: str, /, **params: Any) -> str:
        """The error of the operation ``name``, which its dry run tells too."""
        operations = [{"op": name, "params": params}]
        tried = await _data(
            self.client, "project_batch", operations=operations, dry_run=True
        )
        made = await _data(self.client, "project_batch", operations=operations)
        assert made["rolled_back"], made
        assert made["results"][0]["error"] == tried["results"][0]["issue"]
        return made["results"][0]["error"]

    async def add(self, **params: Any) -> int:
        added = await _data(
            self.client, "project_add_device", product_ref_id=versions.PRODUCT, **params
        )
        return added["node_id"]


@pytest.fixture
async def editor(tmp_path: Path) -> AsyncIterator[_Editor]:
    """A new project, and a catalog with a product that has several programs."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        product = versions.write_product(tmp_path / "versions.knxprod")
        await _data(client, "catalog_import_product", path=str(product))
        yield _Editor(client, project)


@pytest.mark.parametrize(
    ("params", "error", "advice"),
    [
        ({}, _EXACTLY_ONE_DEVICE, ""),
        ({"node_id": 1, "device_address": "1.1.1"}, _EXACTLY_ONE_DEVICE, ""),
        (
            {"node_id": 9999},
            "no device with node_id 9999",
            "; call project_list_devices for valid ids",
        ),
        (
            {"device_address": "9.9.9"},
            "no device with individual_address '9.9.9'",
            "; call project_list_devices for the configured addresses",
        ),
        (
            {"device_address": ""},
            "no device with individual_address ''",
            "; call project_list_devices for the configured addresses",
        ),
    ],
)
async def test_a_device_that_is_not_found(
    editor: _Editor, params: dict[str, Any], error: str, advice: str
) -> None:
    await editor.add()
    assert await editor.batch("rename_device", **params, name="New") == error
    assert await editor.tool("rename_device", **params, name="New") == error + advice


async def test_two_devices_with_one_address(editor: _Editor) -> None:
    nodes = [await editor.add(), await editor.add()]
    project = editor.project
    (first, second) = map(project.find_device_by_node_id, nodes)
    assert first is not None and second is not None
    project.set_device_individual_address(
        second.node_id, second.individual_address, "1.1.9"
    )
    core: Any = project._svc  # pyright: ignore[reportPrivateUsage]
    core.set_fields(
        project._pid,  # pyright: ignore[reportPrivateUsage]
        [["device", first.node_id, {"address": 9}]],
    )
    project._bump()  # pyright: ignore[reportPrivateUsage]
    params = {"device_address": "1.1.9", "name": "New"}
    error = f"individual_address '1.1.9' is ambiguous (node_ids: {nodes})"
    assert await editor.batch("rename_device", **params) == error
    assert (
        await editor.tool("rename_device", **params)
        == f"{error}; pass node_id explicitly"
    )


@pytest.mark.parametrize("by", ["id", "address"])
async def test_a_device_without_product_data(editor: _Editor, by: str) -> None:
    node = await editor.add()
    await _data(
        editor.client, "catalog_delete_product", product_ref_id=versions.PRODUCT
    )
    (device,) = editor.project.unloaded_devices
    params = (
        {"node_id": node}
        if by == "id"
        else {"device_address": device.individual_address}
    )
    error = f"device {node}: {S.DEVICE_PRODUCT_DATA_MISSING}"
    assert await editor.batch("rename_device", **params, name="New") == error
    assert await editor.tool("rename_device", **params, name="New") == error
    made = await _data(
        editor.client,
        "project_batch",
        operations=[{"op": "remove_device", "params": params}],
    )
    assert made["applied"] and editor.project.unloaded_devices == []


@pytest.mark.parametrize(
    ("params", "error", "advice"),
    [
        ({}, _EXACTLY_ONE_ADDRESS, ""),
        (
            {"group_address_id": 1, "group_address": "0/0/1"},
            _EXACTLY_ONE_ADDRESS,
            "",
        ),
        (
            {"group_address_id": 9999},
            "no group address with id 9999",
            "; call project_list_group_addresses for valid ids",
        ),
        (
            {"group_address": "9/7/1"},
            "no group address '9/7/1'",
            "; call project_list_group_addresses or create it with "
            "project_create_group_address first",
        ),
        (
            {"group_address": "0/0/1"},
            "group_address '0/0/1' is ambiguous (ids: [1, 2])",
            "; pass group_address_id explicitly",
        ),
    ],
)
async def test_a_group_address_that_is_not_found(
    editor: _Editor, params: dict[str, Any], error: str, advice: str
) -> None:
    project = editor.project
    first, second = (project.create_group_address(f"0/0/{n}", "A") for n in (1, 2))
    assert (first, second) == (1, 2)
    make_duplicate(project, second, first)
    assert await editor.batch("rename_group_address", **params, name="B") == error
    told = await editor.tool("rename_group_address", **params, name="B")
    assert told == error + advice


async def test_what_no_tool_takes(editor: _Editor) -> None:
    """The schema of a tool refuses these before it runs, or reads the number in the text."""
    ga = editor.project.create_group_address("0/0/1", "A")
    hint = "; {!r} in the op list stands for that pair, it is not a param of its own"
    for op, name, address in (
        ("rename_device", "device", "1.1.1"),
        ("rename_group_address", "ga", "0/0/1"),
    ):
        error = await editor.batch(op, **{name: address}, name="B")
        assert error.startswith(f"unknown params: {name}; allowed: ")
        assert error.endswith(hint.format(name))
    assert (
        await editor.batch("rename_group_address", group_address=1, name="B")
        == "no group address 1"
    )
    made = await _data(
        editor.client,
        "project_batch",
        operations=[
            {
                "op": "rename_group_address",
                "params": {"group_address_id": str(ga), "name": "B"},
            }
        ],
    )
    assert made["results"][0]["result"] == {"group_address_id": ga}


async def test_a_product_that_cannot_be_added(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = editor.project
    unknown = {"product_ref_id": "M-0_P-1"}
    assert await editor.batch("add_device", **unknown) == "unknown product 'M-0_P-1'"
    assert (
        await editor.tool("add_device", **unknown)
        == "no catalog product 'M-0_P-1'; call catalog_list_products"
    )

    product: dict[str, Any] = {"product_ref_id": versions.PRODUCT}
    for add in (editor.batch, editor.tool):
        error = await add("add_device", **product, space_id=9999)
        assert error == "no space with id 9999"

    # A device for twisted pair does not go on a radio line.
    building = project.get_space_tree()[0].id
    line = (await _line(editor.client, "1.1"))["id"]
    await _data(editor.client, "project_set_medium", line_id=line, medium="RF")
    await _data(
        editor.client, "project_set_current_line", space_id=building, line_id=line
    )
    for count in (1, 2):
        on_radio = {**product, "space_id": building, "count": count}
        told = await editor.tool("add_device", **on_radio)
        assert "medium" in told and "ValueError" not in told
        assert await editor.batch("add_device", **on_radio) == told

    monkeypatch.setattr(type(project.catalog), "get_application", lambda *_args: None)
    for add in (editor.batch, editor.tool):
        error = await add("add_device", **product)
        assert error.startswith(f"application '{versions.PRODUCT[:6]}_A-")
        assert error.endswith(f"for product {versions.PRODUCT!r} is not in the catalog")
    assert project.devices == []


async def test_which_program_a_new_device_gets(editor: _Editor) -> None:
    """The tool takes the newest version, the batch the first product in the catalog."""
    made = await _data(
        editor.client,
        "project_batch",
        operations=[
            {
                "op": "add_device",
                "params": {"product_ref_id": versions.PRODUCT, "name": name},
            }
            for name in ("One", "Two")
        ],
    )
    assert made["applied"], made
    await editor.add(name="Newest")
    programs = {
        device.name: device.hardware2program_ref for device in editor.project.devices
    }
    listed = editor.project.catalog.get_products()
    assert programs == {
        "One": listed[0].hardware2program_ref_id,
        "Two": listed[0].hardware2program_ref_id,
        "Newest": versions.PROGRAMS[2],
    }


async def test_a_medium_or_number_that_does_not_fit(editor: _Editor) -> None:
    """Only the reason is told, also by the operation."""
    node = await editor.add()
    made = await _data(editor.client, "project_create_area", area_number=9, medium="TP")
    area = made["area_id"]
    await _data(
        editor.client, "project_create_line", area_id=area, line_number=7, medium="RF"
    )
    radio = await _line(editor.client, "9.7")
    for name, params in (
        (
            "move_device_to_segment",
            {"node_id": node, "segment_id": radio["main_segment_id"]},
        ),
        ("move_device_to_segment", {"node_id": node, "segment_id": 9999}),
        ("create_line", {"area_id": area, "line_number": 8, "medium": "IoT"}),
        ("create_line", {"area_id": area, "line_number": 16, "medium": "TP"}),
        ("create_line", {"area_id": area, "line_number": 7, "medium": "TP"}),
        ("create_area", {"area_number": 16, "medium": "TP"}),
    ):
        told = await editor.tool(name, **params)
        assert told and "Error" not in told
        assert await editor.batch(name, **params) == told
