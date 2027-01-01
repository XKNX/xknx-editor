"""The tools that move or renumber group addresses refuse what linking the device there does."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _server
from editor_mcp.tests.server_support import _data
from xknxeditor.app.plugins.project.messages import S


async def test_a_plain_device_keeps_its_address_out_of_a_secured_group(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # With a password a device that supports it is commissioned securely when added.
        node_id = await _device(client, "1.1.10")
        project.set_project_password("test")
        for address in ("1/1/1", "2/0/1"):
            await _data(client, "project_create_group_address", address=address)
        objects = await _data(client, "project_list_com_objects", node_id=node_id)
        link = {
            "node_id": node_id,
            "com_object_ref_id": next(
                co["ref_id"] for co in objects["items"] if co["linkable"]
            ),
        }
        await _data(client, "project_link_com_object", group_address="1/1/1", **link)
        ranges = {
            r["address"]: r["id"]
            for r in (await _data(client, "project_list_group_ranges"))["items"]
        }
        await _data(
            client,
            "project_set_group_range_security",
            group_range_id=ranges["2"],
            mode="On",
        )
        light = project.group_addresses[0].id
        before = project.history()

        steps: dict[str, dict[str, Any]] = {
            "project_move_group_address": {
                "group_address": "1/1/1",
                "group_range_id": ranges["2/0"],
            },
            "project_move_group_range": {
                "group_range_id": ranges["1/1"],
                "parent_id": ranges["2"],
            },
            "project_set_number": {
                "kind": "group_address",
                "element_id": light,
                "number": "2/0/9",
            },
        }
        device = project.find_device_by_node_id(node_id)
        reason = f"1.1.10 {device.display_name}, 1/1/1: {S.GA_SECURE_LINK_REFUSED}"
        for tool, arguments in steps.items():
            with pytest.raises(Exception) as error:
                await client.call_tool(tool, arguments)
            assert reason in str(error.value), tool
        shifted = await _data(
            client,
            "project_shift_group_addresses",
            group_addresses=["1/1/1"],
            offset=2048,
        )
        assert shifted == {"changed": 0, "errors": [reason]}
        # As the batch refuses the link itself.
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "link_com_object", "params": {**link, "group_address": "2/0/1"}}
            ],
        )
        assert (batch["applied"], batch["failed"]) == (False, 1)
        assert project.history() == before


async def test_off_is_kept_for_later_below_a_group_that_secures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        project.set_project_password("test")
        project.set_secure_commissioning(project.devices[0], True)
        await _data(client, "project_create_group_address", address="1/1/1")
        objects = await _data(client, "project_list_com_objects", node_id=node_id)
        ref_id = next(co["ref_id"] for co in objects["items"] if co["linkable"])
        await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=ref_id,
            group_address="1/1/1",
        )
        monkeypatch.setattr(project, "com_object_requires_security", lambda _id: True)
        ranges = {
            r["address"]: r["id"]
            for r in (await _data(client, "project_list_group_ranges"))["items"]
        }
        tool = "project_set_group_range_security"
        await _data(client, tool, group_range_id=ranges["1/1"], mode="On")
        kept = await _data(
            client,
            "project_set_group_address_security",
            group_address="1/1/1",
            mode="Off",
        )
        assert kept["secured"] is True
        main = await _data(client, tool, group_range_id=ranges["1"], mode="Off")
        assert (main["security"], main["secured"]) == ("Off", ["1/1/1"])
        before = project.history()
        for mode in ("Auto", "Off"):
            with pytest.raises(Exception, match="requires secure communication"):
                await client.call_tool(
                    tool, {"group_range_id": ranges["1/1"], "mode": mode}
                )
        assert project.history() == before
