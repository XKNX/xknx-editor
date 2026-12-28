"""The Mass Linker's object-to-address links over MCP."""

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.project_tools_support import _device, _error, _server
from editor_mcp.tests.security_tables_full_support import _server as secure_server
from editor_mcp.tests.security_tables_full_support import proj as proj
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _addresses,
    _full_receiver,
)

_TOOL = "project_link_group_addresses"


async def test_one_step_with_the_same_senders_as_the_window(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client, "1.1.30")
        first, second = _addresses(project, "First", "Second")
        device = project.find_device_by_node_id(node)
        assert device is not None
        one, two = [co for co in device.get_visible_com_objects() if co.db_id][:2]
        address = project.get_group_address(second)
        assert address is not None
        pairs = [
            dict(node_id=node, com_object_ref_id=one.id, group_address_id=first),
            dict(
                device_address="1.1.30",
                com_object_ref_id=one.id,
                group_address=address.address,
            ),
            dict(node_id=node, com_object_ref_id=two.id, group_address_id=second),
        ]

        def links() -> set[tuple[int, int, bool]]:
            return {
                (a.com_object_id, ga, a.is_sending)
                for ga in (first, second)
                for a in project.get_assignments_for_ga(ga)
            }

        cursor = project.cursor
        expected = BulkEdits(ctx.api).mass_link_group_addresses(
            [(one, first), (one, second), (two, second)]
        )
        window = links()
        assert expected == (3, [])
        assert project.undo() and not links()
        result = await _data(client, _TOOL, pairs=pairs)
        assert result == {"linked": 3, "errors": [], "already_linked": []}
        assert links() == window and project.cursor == cursor + 1
        await _data(client, "project_undo")
        assert not links()
        await _data(client, "project_redo")
        assert links() == window
        again = await _data(client, _TOOL, pairs=pairs[:1])
        assert again["linked"] == 0
        assert again["already_linked"] == [{"index": 0, "group_address_id": first}]
        assert links() == window and project.cursor == cursor + 1


async def test_hidden_object_and_different_type_still_link(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        (ga,) = _addresses(project, "Light")
        project.set_group_address_dpt(ga, "DPST-5-1")
        device = project.find_device_by_node_id(node)
        co = device.get_visible_com_objects()[0]
        device._cached_visible_cos = []
        pair = dict(node_id=node, com_object_ref_id=co.id, group_address_id=ga)
        result = await _data(client, _TOOL, pairs=[pair])
        assert result["linked"] == 1
        assert result["warnings"] == [
            {
                "index": 0,
                "hidden": True,
                "dpt_mismatch": {"com_object": "1.001", "group_address": "5.001"},
            }
        ]


async def test_programming_refuses_the_whole_call(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first, locked = await _device(client), await _device(client)
        (ga,) = _addresses(project, "Light")
        ref = project.find_device_by_node_id(first).get_visible_com_objects()[0].id
        pairs = [
            dict(node_id=n, com_object_ref_id=ref, group_address_id=ga)
            for n in (first, locked)
        ]
        project.set_programming_guard(lambda n: "busy" if n in (None, locked) else None)
        history = project.history()
        await _error(client, _TOOL, "busy", pairs=pairs)
        assert not project.get_assignments_for_ga(ga)
        assert project.history() == history


async def test_refused_link_leaves_the_other_link(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, sender = _full_receiver(proj, monkeypatch)
    (other,) = _addresses(proj, "Other")
    device = proj.find_device_by_node_id(receiver)
    assert device is not None
    owner = f"{device.individual_address} {device.display_name}"
    node, co = next(
        (d.node_id, c) for d in proj.devices for c in d.com_objects if c.db_id == sender
    )
    async with Client(secure_server(tmp_path, proj)) as client:
        result = await _data(
            client,
            _TOOL,
            pairs=[
                dict(node_id=node, com_object_ref_id=co.id, group_address_id=ga)
                for ga in (shared, other)
            ],
        )
        assert result["linked"] == 1
        assert result["errors"] == [
            f"{co.name}: {S.GA_SECURE_TABLES_FULL.format(device=owner)}"
        ]
        assert [a.group_address_id for a in proj.get_links_for_com_object(sender)] == [
            other
        ]
