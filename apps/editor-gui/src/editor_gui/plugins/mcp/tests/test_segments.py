"""Segments and the media of lines and segments as the MCP tools read and change them."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastmcp import Client
from xknx.io.gateway_scanner import GatewayDescriptor
from xknx.telegram import IndividualAddress

from editor_gui.plugins.connection import controller
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.messages import S as PROJECT_S

from .test_server import _FIXTURE, _build, _build_ctx, _data


async def _line(client: Client, address: str) -> dict[str, Any]:
    """The line "1.1" as project_topology lists it."""
    area_number, line_number = (int(part) for part in address.split("."))
    areas = (await _data(client, "project_topology"))["items"]
    return next(
        line
        for area in areas
        if area["area_number"] == area_number
        for line in area["lines"]
        if line["line_number"] == line_number
    )


async def test_segments_are_added_renamed_and_removed(tmp_path: Path) -> None:
    mcp, _project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        line = await _line(client, "1.1")
        assert (line["medium"], line["segments"]) == ("TP", [])
        assert (await _line(client, "1.0"))["medium"] == "IP"

        tp = await _data(client, "project_add_segment", line_id=line["id"])
        assert (tp["number"], tp["name"], tp["medium"]) == (1, "", "TP")
        rf = await _data(
            client,
            "project_add_segment",
            line_id=line["id"],
            name="Garden",
            medium="RF",
        )
        assert rf["medium"] == "RF" and rf["domain_address"]
        renamed = await _data(
            client, "project_rename_segment", segment_id=tp["id"], name="Cellar"
        )
        assert renamed["name"] == "Cellar"
        line = await _line(client, "1.1")
        assert [s["name"] for s in line["segments"]] == ["Cellar", "Garden"]

        element = await _data(
            client, "project_get_element", kind="segment", element_id=rf["id"]
        )
        assert element["type"] == "segment"
        assert element["medium"] == "RF" and element["status"] == "Undefined"
        assert "address" not in element
        # On a TP line a segment cannot be IoT: told with the reason.
        assert list(element["refused_media"]) == ["IoT"]
        assert "IoT" in element["refused_media"]["IoT"]

        with pytest.raises(Exception, match="main segment cannot be deleted"):
            await client.call_tool(
                "project_remove_segment", {"segment_id": line["main_segment_id"]}
            )
        removed = await _data(client, "project_remove_segment", segment_id=tp["id"])
        assert removed == {
            "status": "removed",
            "segment_id": tp["id"],
            "devices_with_loaded_key": [],
        }
        with pytest.raises(Exception, match="no segment with id"):
            await client.call_tool("project_remove_segment", {"segment_id": tp["id"]})
        with pytest.raises(Exception, match="no line with id 999"):
            await client.call_tool("project_add_segment", {"line_id": 999})
        # A new sub-segment of a TP line is TP or RF.
        with pytest.raises(Exception, match="below a TP main segment"):
            await client.call_tool(
                "project_add_segment", {"line_id": line["id"], "medium": "IoT"}
            )


async def test_the_medium_follows_the_rules(tmp_path: Path) -> None:
    mcp, _project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        main = await _line(client, "1.0")
        with pytest.raises(Exception, match="'IP main line' can no longer be changed"):
            await client.call_tool(
                "project_set_medium", {"line_id": main["id"], "medium": "PL"}
            )
        line = await _line(client, "1.1")
        changed = await _data(
            client, "project_set_medium", line_id=line["id"], medium="PL"
        )
        assert changed == {
            "kind": "line",
            "element_id": line["id"],
            "medium": "PL",
            "domain_address": "1",
        }
        with pytest.raises(Exception, match="medium type PL"):
            await client.call_tool("project_add_segment", {"line_id": line["id"]})
        await _data(client, "project_set_medium", line_id=line["id"], medium="TP")
        segment = await _data(client, "project_add_segment", line_id=line["id"])
        with pytest.raises(Exception, match="not allowed below a main segment"):
            await client.call_tool(
                "project_set_medium", {"line_id": line["id"], "medium": "RF"}
            )
        rf = await _data(
            client, "project_set_medium", segment_id=segment["id"], medium="RF"
        )
        assert rf["medium"] == "RF" and ":" in rf["domain_address"]
        for args in ({"medium": "TP"}, {"medium": "TP", "line_id": 1, "segment_id": 1}):
            with pytest.raises(
                Exception, match="exactly one of line_id and segment_id"
            ):
                await client.call_tool("project_set_medium", args)
        with pytest.raises(Exception, match="no segment with id 999"):
            await client.call_tool(
                "project_set_medium", {"segment_id": 999, "medium": "TP"}
            )

        entered = await _data(
            client,
            "project_set_domain_address",
            segment_id=segment["id"],
            domain_address="0003:00000004",
        )
        assert entered == {
            "kind": "segment",
            "element_id": segment["id"],
            "medium": "RF",
            "domain_address": "0003:00000004",
        }
        generated = await _data(
            client, "project_set_domain_address", segment_id=segment["id"]
        )
        assert generated["domain_address"] != "0003:00000004"
        with pytest.raises(Exception, match="lower than the minimum"):
            await client.call_tool(
                "project_set_domain_address",
                {"segment_id": segment["id"], "domain_address": "0000:00000001"},
            )
        with pytest.raises(Exception, match="no domain address"):
            await client.call_tool(
                "project_set_domain_address", {"line_id": line["id"]}
            )
        with pytest.raises(Exception, match="exactly one of line_id and segment_id"):
            await client.call_tool("project_set_domain_address", {})
        with pytest.raises(Exception, match="no line with id 999"):
            await client.call_tool("project_set_domain_address", {"line_id": 999})


async def test_the_backbone(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    gateways = [
        GatewayDescriptor(
            name="IP-Interface",
            ip_addr="192.168.16.88",
            port=3671,
            individual_address=IndividualAddress("1.0.58"),
            supports_tunnelling=True,
        ),
        GatewayDescriptor(
            name="Router only",
            ip_addr="192.168.16.89",
            port=3671,
            individual_address=IndividualAddress("1.0.59"),
            supports_tunnelling=False,
        ),
    ]
    with (
        patch.object(controller, "search_usb_interfaces", return_value=[]),
        patch.object(controller, "scan_addresses", return_value=[]),
        patch.object(controller, "search_gateways", return_value=gateways),
    ):
        await ctx.connection.scan_async()
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        backbone = await _data(client, "project_get_backbone")
        interface = {
            "parameter": "Type=IpTunneling;HostAddress=192.168.16.88;ProtocolType=Udp;"
            "Name=IP-Interface",
            "text": "IP-Interface (192.168.16.88:3671 Udp - 1.0.58)",
        }
        assert {k: v for k, v in backbone.items() if k != "area_id"} == {
            "name": "",
            "description": "",
            "status": "Undefined",
            "medium": "IP",
            "latency_ms": 2000,
            "multicast_address": "224.0.23.12",
            "security": "Auto",
            "bus_connection": None,
            "configured_connections": [],
            "found_interfaces": [interface],
        }
        changed = await _data(
            client,
            "project_set_backbone",
            latency_ms=1000,
            multicast_address="239.0.0.1",
            security="Off",
            bus_connection=interface["parameter"],
        )
        assert (changed["latency_ms"], changed["multicast_address"]) == (
            1000,
            "239.0.0.1",
        )
        assert changed["security"] == "Off"
        assert changed["bus_connection"] == {
            "parameter": interface["parameter"],
            "text": "IP-Interface (192.168.16.88:3671 Udp)",
        }
        with pytest.raises(Exception, match="bus_connection must be"):
            await client.call_tool("project_set_backbone", {"bus_connection": "x"})
        with pytest.raises(Exception, match="multicast address"):
            await client.call_tool(
                "project_set_backbone", {"multicast_address": "10.0.0.1"}
            )
        with pytest.raises(Exception, match=r"KNXnet/IP|IoT or IP lines"):
            await client.call_tool("project_set_backbone", {"medium": "TP"})
        cleared = await _data(client, "project_set_backbone", bus_connection="")
        assert cleared["bus_connection"] is None


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_devices_move_onto_segments_of_their_medium(tmp_path: Path) -> None:
    mcp, _project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        device = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        address = device["individual_address"]
        assert address.startswith("1.1.")
        line = await _line(client, "1.1")
        tp = await _data(client, "project_add_segment", line_id=line["id"])
        rf = await _data(client, "project_add_segment", line_id=line["id"], medium="RF")

        with pytest.raises(Exception, match="incompatible with segment's medium type"):
            await client.call_tool(
                "project_move_device_to_segment",
                {"segment_id": rf["id"], "device_address": address},
            )
        moved = await _data(
            client,
            "project_move_device_to_segment",
            segment_id=tp["id"],
            node_id=device["node_id"],
        )
        # Within its line, a device keeps its address.
        assert moved["individual_address"] == address
        with pytest.raises(Exception, match="only change while it holds no device"):
            await client.call_tool(
                "project_set_medium", {"segment_id": tp["id"], "medium": "RF"}
            )
        # Into the IP line 1.0 the TP device does not fit.
        with pytest.raises(Exception, match="incompatible with line's medium type"):
            await client.call_tool(
                "project_set_individual_address",
                {"node_id": device["node_id"], "address": "1.0.7"},
            )
        with pytest.raises(Exception, match="no segment with id 999"):
            await client.call_tool(
                "project_move_device_to_segment",
                {"segment_id": 999, "node_id": device["node_id"]},
            )
        back = await _data(
            client,
            "project_move_device_to_segment",
            segment_id=line["main_segment_id"],
            node_id=device["node_id"],
        )
        assert back["individual_address"] == address


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_device_is_unlinked_from_its_line_and_put_back(tmp_path: Path) -> None:
    mcp, _project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        device = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        address = device["individual_address"]
        line = await _line(client, "1.1")
        read = await _data(client, "project_get_device", device_address=address)
        assert read["segment_id"] == line["main_segment_id"]

        unlinked = await _data(client, "project_unlink_device", device_address=address)
        assert (unlinked["individual_address"], unlinked["segment_id"]) == (None, None)
        read = await _data(client, "project_get_device", node_id=device["node_id"])
        assert (read["individual_address"], read["segment_id"]) == (None, None)
        # Unlinking again changes nothing.
        again = await _data(client, "project_unlink_device", node_id=device["node_id"])
        assert again == unlinked

        await _data(client, "project_undo")
        read = await _data(client, "project_get_device", node_id=device["node_id"])
        assert read["individual_address"] == address
        await _data(client, "project_redo")
        back = await _data(
            client,
            "project_move_device_to_segment",
            segment_id=line["main_segment_id"],
            node_id=device["node_id"],
        )
        assert back["individual_address"].startswith("1.1.")


async def test_areas_lines_and_segments_are_added_as_the_add_dialog_does(
    tmp_path: Path,
) -> None:
    mcp, project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # A new area's main line can be TP, PL, IP or IoT (below the IP backbone), not RF.
        media = await _data(client, "project_line_media", area_number=2, line_number=0)
        assert media["media"] == ["TP", "PL", "IP", "IoT"]
        areas = await _data(
            client,
            "project_create_area",
            count=2,
            allocation="start_with",
            start_with=5,
            medium="PL",
        )
        assert areas["area_numbers"] == [5, 6]
        # Each with its PL main line; both in one undo step.
        main = await _line(client, "5.0")
        assert main["medium"] == "PL" and main["domain_address"]
        history = project_service.history()
        assert history[0].display_text == PROJECT_S.HISTORY_EV_ADDED_AREAS(2).format(
            count=2, target=PROJECT_S.PANEL_TOPOLOGY
        )
        # Lines of a PL area are PL; they fill up from 1.
        lines = await _data(
            client, "project_create_line", area_id=areas["area_id"], count=3
        )
        assert lines["line_numbers"] == [1, 2, 3]
        assert (await _line(client, "5.2"))["medium"] == "PL"
        appended = await _data(
            client,
            "project_create_line",
            area_id=areas["area_id"],
            allocation="append",
        )
        assert appended["line_numbers"] == [4]
        with pytest.raises(Exception, match="count 1"):
            await client.call_tool(
                "project_create_line",
                {"area_id": areas["area_id"], "line_number": 9, "count": 2},
            )
        with pytest.raises(Exception, match="limit to add"):
            await client.call_tool(
                "project_create_line", {"area_id": areas["area_id"], "count": 12}
            )
        # Segments: as many as asked, one undo step.
        line = await _line(client, "1.1")
        added = await _data(
            client, "project_add_segment", line_id=line["id"], count=3, medium="RF"
        )
        assert len(added["segment_ids"]) == 3 and added["medium"] == "RF"
        assert [s["medium"] for s in (await _line(client, "1.1"))["segments"]] == [
            "RF"
        ] * 3
        await _data(client, "project_undo")
        assert (await _line(client, "1.1"))["segments"] == []


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_parked_device_keeps_its_line(tmp_path: Path) -> None:
    mcp, _project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        device = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        line = await _line(client, "1.1")
        parked = await _data(
            client, "project_park_device", device_address=device["individual_address"]
        )
        assert (parked["individual_address"], parked["segment_id"], parked["line"]) == (
            None,
            line["main_segment_id"],
            "1.1",
        )
        read = await _data(client, "project_get_device", node_id=device["node_id"])
        assert (read["individual_address"], read["line"]) == (None, "1.1")
        await _data(client, "project_undo")
        read = await _data(client, "project_get_device", node_id=device["node_id"])
        assert read["individual_address"] == device["individual_address"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_several_devices_are_moved_and_removed_in_one_batch(
    tmp_path: Path,
) -> None:
    mcp, _project_service = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        first, second = [
            await _data(
                client, "project_add_device", product_ref_id=product["product_ref_id"]
            )
            for _ in range(2)
        ]
        line = await _line(client, "1.1")
        segment = await _data(client, "project_add_segment", line_id=line["id"])
        # "Move to" of several selected devices.
        moved = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "move_device_to_segment",
                    "params": {"node_id": d["node_id"], "segment_id": segment["id"]},
                }
                for d in (first, second)
            ],
        )
        assert [r["result"]["node_id"] for r in moved["results"]] == [
            first["node_id"],
            second["node_id"],
        ]
        for device in (first, second):
            read = await _data(client, "project_get_device", node_id=device["node_id"])
            assert read["segment_id"] == segment["id"]
        # "Delete" of several selected devices, one addressed by its individual address.
        await _data(
            client,
            "project_batch",
            operations=[
                {"op": "remove_device", "params": {"node_id": first["node_id"]}},
                {
                    "op": "remove_device",
                    "params": {"device_address": second["individual_address"]},
                },
            ],
        )
        devices = (await _data(client, "project_list_devices"))["items"]
        assert all(
            d["node_id"] not in (first["node_id"], second["node_id"]) for d in devices
        )
