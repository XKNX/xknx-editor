"""MCP tools for the group addresses assigned to the tunnels of an IP interface."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _as_coupler,
    _two_lines,
    _with_filter_table,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    with_tunnels,
)

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_CHANGE = "project_change_bus_interface_group_addresses"
_PREVIEW = "project_preview_bus_interface_group_addresses"


async def _error(client: Client, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(_CHANGE, args)


async def _interface(client: Client, tmp_path: Path) -> int:
    """The interface 1.1.5 with the tunnel 1.1.251, and the addresses 1/0/1, 1/0/2 and 1/1/1."""
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    node_id = (
        await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
    )["node_id"]
    await _data(
        client, "project_set_individual_address", node_id=node_id, address="1.1.5"
    )
    await _data(
        client,
        "project_set_additional_address",
        node_id=node_id,
        index=1,
        address="1.1.251",
        name="Home Assistant",
    )
    for address in ("1/0/1", "1/0/2", "1/1/1"):
        await _data(client, "project_create_group_address", address=address)
    return node_id


async def _assigned(client: Client) -> dict[str, list[str]]:
    read = await _data(client, "project_get_bus_interfaces", device_address="1.1.5")
    return {
        i["ref_id"]: [g["address"] for g in i["group_addresses"]]
        for i in read["bus_interfaces"]
    }


async def test_assign_read_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _interface(client, tmp_path)
        cursor = project.cursor
        changed = await _data(
            client,
            _CHANGE,
            device_address="1.1.5",
            interface="1.1.251",
            action="add",
            group_ranges=["1/0"],
            group_addresses=["1/1/1"],
        )
        assert (changed["node_id"], changed["changed"]) == (node_id, True)
        assert changed["needs_download"] == []  # no coupler here
        shown = changed["bus_interface"]
        assert {k: shown[k] for k in ("ref_id", "access", "index", "address")} == {
            "ref_id": "BI-1",
            "access": "Tunneling",
            "index": 1,
            "address": "1.1.251",
        }
        assert shown["name"] == "Home Assistant"
        everything = ["1/1/1", "1/0/1", "1/0/2"]
        assert await _assigned(client) == {"BI-0": [], "BI-1": everything, "BI-2": []}

        # A second time nothing is left to do.
        again = await _data(
            client,
            _CHANGE,
            node_id=node_id,
            interface="BI-1",
            action="add",
            group_ranges=["1"],
        )
        assert again["changed"] is False

        await _data(client, "project_undo")
        assert project.cursor == cursor
        assert await _assigned(client) == {"BI-0": [], "BI-1": [], "BI-2": []}
        await _data(client, "project_redo")

        middle = next(
            r["id"]
            for r in (await _data(client, "project_list_group_ranges"))["items"]
            if r["address"] == "1/0"
        )
        await _data(
            client,
            _CHANGE,
            node_id=node_id,
            interface="BI-1",
            action="remove",
            group_range_ids=[middle],
        )
        assert (await _assigned(client))["BI-1"] == ["1/1/1"]

        # A copy is another interface with tunnels of its own.
        (copy,) = (await _data(client, "project_copy_device", node_id=node_id))[
            "node_ids"
        ]
        read = await _data(client, "project_get_bus_interfaces", node_id=copy)
        assert [i["group_addresses"] for i in read["bus_interfaces"]] == [[], [], []]


async def test_the_coupler_on_the_way_needs_a_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    _with_filter_table(monkeypatch)
    lines = _two_lines(tmp_path)
    mcp, project = _build(tmp_path)
    _as_coupler(project._catalog)
    project.open(lines.path)
    project.set_additional_address(lines.inside, 1, "1.1.251")
    async with Client(mcp) as client:
        before = await _data(client, "coupler_filter_table", device_address="1.1.0")
        assert before["needs_download"] is False
        changed = await _data(
            client,
            _CHANGE,
            device_address="1.1.5",
            interface="1.1.251",
            action="add",
            group_addresses=["1/0/3"],
        )
        assert changed["needs_download"] == [lines.coupler]
        table = await _data(client, "coupler_filter_table", device_address="1.1.0")
        assert [e["address"] for e in table["entries"]] == ["1/0/1", "1/0/3"]
        assert table["needs_download"] is True
    project.close()


async def test_a_preview_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    _with_filter_table(monkeypatch)
    lines = _two_lines(tmp_path)
    mcp, project = _build(tmp_path)
    _as_coupler(project._catalog)
    project.open(lines.path)
    project.set_additional_address(lines.inside, 1, "1.1.251")
    ids = {g.address: g.id for g in project.group_addresses}
    cursor = project.cursor
    async with Client(mcp) as client:

        async def preview(action: str, **named: Any) -> dict[str, Any]:
            tunnel = {"device_address": "1.1.5", "interface": "1.1.251"}
            return await _data(client, _PREVIEW, **tunnel, action=action, **named)

        def coupler(before: int, after: int) -> list[dict[str, Any]]:
            return [
                {
                    "node_id": lines.coupler,
                    "address": "1.1.0",
                    "name": "Device 0",
                    "before": before,
                    "after": after,
                }
            ]

        assert await preview("add", group_ranges=["1"]) == {
            "node_id": lines.inside,
            "group_address_ids": list(ids.values()),
            "couplers": coupler(1, 2),
        }
        # Nothing is assigned that could be removed.
        nothing = await preview("remove", group_addresses=["1/0/3"])
        assert (nothing["group_address_ids"], nothing["couplers"]) == (
            [],
            coupler(1, 1),
        )
        assert project.cursor == cursor

        project.change_bus_interface_group_addresses(
            lines.inside, "BI-1", add=[ids["1/0/3"]]
        )
        added = await preview("add", group_addresses=["1/0/3", "1/0/2", "1/0/2"])
        assert added["group_address_ids"] == [ids["1/0/2"]]
        removed = await preview("remove", group_address_ids=[ids["1/0/3"]])
        assert removed["group_address_ids"] == [ids["1/0/3"]]
        assert removed["couplers"] == coupler(2, 1)
        with pytest.raises(Exception, match="no bus interface"):
            await client.call_tool(
                _PREVIEW,
                {
                    "node_id": lines.inside,
                    "interface": "BI-9",
                    "action": "add",
                    "group_ranges": ["1"],
                },
            )
    project.close()


async def test_what_cannot_be_assigned_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _interface(client, tmp_path)
        cursor = project.cursor
        tunnel = {"node_id": node_id, "interface": "BI-1", "action": "add"}
        await _error(client, "pass group_address_ids", **tunnel)
        await _error(
            client,
            "no group address '9/0/9'",
            **tunnel,
            group_addresses=["1/0/1", "9/0/9"],
        )
        await _error(
            client, "no main or middle group '7'", **tunnel, group_ranges=["7"]
        )
        for unknown in ("BI-9", "1.1.252", "1.1.5"):
            await _error(
                client,
                "no bus interface",
                **{**tunnel, "interface": unknown},
                group_addresses=["1/0/1"],
            )
        assert project.cursor == cursor


async def test_a_secured_address_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _interface(client, tmp_path)
        project.set_project_password("test-only")
        ga = next(g.id for g in project.group_addresses if g.address == "1/0/2")
        project.set_group_address_security(ga, "On")
        cursor = project.cursor
        await _error(
            client,
            "secured tunnel",
            node_id=node_id,
            interface="BI-1",
            action="add",
            group_ranges=["1"],
        )
        assert project.cursor == cursor
        assert (await _assigned(client))["BI-1"] == []

        # Nor is one secured that is assigned already.
        await _data(
            client,
            _CHANGE,
            node_id=node_id,
            interface="BI-1",
            action="add",
            group_addresses=["1/0/1"],
        )
        cursor = project.cursor
        group = next(
            r["id"]
            for r in (await _data(client, "project_list_group_ranges"))["items"]
            if r["address"] == "1"
        )
        for tool, args in (
            ("project_set_group_address_security", {"group_address": "1/0/1"}),
            ("project_set_group_range_security", {"group_range_id": group}),
        ):
            with pytest.raises(Exception, match=r"1\.1\.5 .*1/0/1: .*secured tunnel"):
                await client.call_tool(tool, {**args, "mode": "On"})
        assert project.cursor == cursor


async def test_switching_security_off_tells_the_assignments_that_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _interface(client, tmp_path)
        _set_password(project, node_id)
        assert project._pid is not None
        project._svc.set_secure_commissioning(project._pid, node_id, True)
        project._bump()
        # The button of the fixture stands in for a KNX IP Secure device.
        monkeypatch.setattr(project, "secure_commissioning", lambda _device: True)
        monkeypatch.setattr(
            project, "ip_secure_settings", lambda _d: SimpleNamespace(interfaces=[])
        )
        ga = next(g.id for g in project.group_addresses if g.address == "1/0/2")
        project.set_group_address_security(ga, "On")
        await _data(
            client,
            _CHANGE,
            node_id=node_id,
            interface="BI-1",
            action="add",
            group_ranges=["1"],
        )
        for tool, switch in (
            ("project_set_ip_secure", {"secure_tunnelling": False}),
            ("project_set_secure_commissioning", {"activated": False}),
        ):
            result = await _data(client, tool, node_id=node_id, **switch)
            assert result["removed_assignments"] == [
                {"interface": "BI-1", "group_address_id": ga}
            ]
            assert (await _assigned(client))["BI-1"] == ["1/0/1", "1/1/1"]
            await _data(client, "project_undo")
            assert (await _assigned(client))["BI-1"] == ["1/0/1", "1/0/2", "1/1/1"]


async def test_in_a_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with_tunnels(monkeypatch)
    mcp, _project = _build(tmp_path)

    def op(name: str, **params: Any) -> dict[str, Any]:
        return {"op": name, "params": params}

    assign = op(
        "change_bus_interface_group_addresses",
        device_address="1.1.5",
        interface="1.1.251",
        action="add",
        group_addresses=["1/2/7"],
    )
    async with Client(mcp) as client:
        await _interface(client, tmp_path)
        done = await _data(
            client,
            "project_batch",
            operations=[op("create_group_address", address="1/2/7"), assign],
        )
        assert done["applied"] is True
        assert done["results"][1]["result"]["changed"] is True
        assert (await _assigned(client))["BI-1"] == ["1/2/7"]
        wrong = op(
            "change_bus_interface_group_addresses",
            device_address="1.1.5",
            interface="1.1.251",
            action="replace",
            group_addresses=["1/0/1"],
        )
        failed = await _data(client, "project_batch", operations=[wrong])
        assert "'add' or 'remove'" in failed["results"][0]["error"]
        assert (await _assigned(client))["BI-1"] == ["1/2/7"]


async def test_no_answer_has_a_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _interface(client, tmp_path)
        _set_password(project, node_id)
        answers = [
            await _data(
                client,
                _CHANGE,
                node_id=node_id,
                interface="BI-1",
                action="add",
                group_ranges=["1"],
            ),
            await _data(client, "project_get_bus_interfaces", node_id=node_id),
            await _data(client, "project_history"),
        ]
        text = json.dumps(answers)
        assert "tunnel-pw" not in text and "assword" not in text and "enc1" not in text


def _set_password(project: ProjectService, node_id: int) -> None:
    assert project._pid is not None
    project._svc.set_project_password(project._pid, "test-only")
    project._svc.set_ip_secrets(
        project._pid, node_id, bus_interface_passwords={"BI-1": "tunnel-pw"}
    )
