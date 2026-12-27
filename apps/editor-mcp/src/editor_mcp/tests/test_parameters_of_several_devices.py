"""``project_list_parameters`` reads several devices in one call: the same filters for each, and a
device that cannot be read does not keep the others from being read."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.parser_v2.ui import UiNode

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_PROGRAM = "M-0008_A-7072-21-5CC3-O000A_MD-1"
# "Debounce time" of the two channels.
_DEBOUNCE = [f"{_PROGRAM}_M-{channel}_MI-1_UP-35_R-137" for channel in (100, 200)]
# The function of channel 2; "7" is "Forced position".
_FUNCTION = f"{_PROGRAM}_M-200_MI-1_P-2_R-2"


@dataclass
class _Site:
    client: Client
    project: ProjectService
    nodes: list[int]
    ctx: Any

    async def read(self, **args: Any) -> dict[str, Any]:
        return await _data(self.client, "project_list_parameters", **args)

    async def set(self, node_id: int, ref_id: str, value: str) -> None:
        await _data(
            self.client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=ref_id,
            value=value,
        )


@asynccontextmanager
async def _site(tmp_path: Path) -> AsyncGenerator[_Site]:
    """Three devices with the same application, 1.1.1 to 1.1.3."""
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        nodes = [
            (
                await _data(
                    client,
                    "project_add_device",
                    product_ref_id=product["product_ref_id"],
                    name=name,
                )
            )["node_id"]
            for name in ("Hall", "Kitchen", "Bath")
        ]
        yield _Site(client, project, nodes, ctx)


def _without_product_data(project: ProjectService, node_id: int) -> None:
    fields = {
        "hardware2program_ref_id": "M-0001_H-1_HP-1",
        "application_program_ref_id": None,
    }
    project._svc.set_fields(project._pid, [["device", node_id, fields]])
    project.refresh_catalog_resolution(rebuild=True)


@pytest.mark.parametrize(
    "filters",
    [
        {},
        {"search": "debounce", "compact": True},
        {"modified_only": True},
        {"include_hidden": True, "search": "function"},
        {"parameter_ref_ids": _DEBOUNCE},
    ],
)
async def test_each_device_is_read_as_on_its_own(
    tmp_path: Path, filters: dict[str, Any]
) -> None:
    async with _site(tmp_path) as site:
        await site.set(site.nodes[1], _DEBOUNCE[0], "40")
        await site.set(site.nodes[2], _FUNCTION, "7")
        single = [await site.read(node_id=n, **filters) for n in site.nodes]

        found = await site.read(
            node_ids=site.nodes[:1], device_addresses=["1.1.2", "1.1.3"], **filters
        )
        assert found["items"] == [
            {"node_id": node_id, **row}
            for node_id, one in zip(site.nodes, single, strict=True)
            for row in one["items"]
        ]
        assert found["count"] == found["total"] == len(found["items"]) > 0
        assert found["devices"] == [
            {
                "node_id": node_id,
                "individual_address": f"1.1.{number}",
                "name": name,
                "count": one["total"],
            }
            for number, (node_id, name, one) in enumerate(
                zip(site.nodes, ("Hall", "Kitchen", "Bath"), single, strict=True), 1
            )
        ]


async def test_one_setting_is_compared_across_devices(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        await site.set(site.nodes[1], _DEBOUNCE[0], "40")
        # A channel with another function does not show the parameter.
        await site.set(site.nodes[2], _FUNCTION, "7")
        shown = {
            row["ref_id"] for row in (await site.read(node_id=site.nodes[2]))["items"]
        }
        found = await site.read(
            node_ids=site.nodes, parameter_ref_ids=_DEBOUNCE, compact=True
        )
        values = {
            (row["node_id"], row["ref_id"]): row["value"] for row in found["items"]
        }
        assert values[site.nodes[1], _DEBOUNCE[0]] == "40"
        assert values[site.nodes[0], _DEBOUNCE[0]] != "40"
        assert {ref for node, ref in values if node == site.nodes[2]} == (
            shown & set(_DEBOUNCE)
        )
        assert (await site.read(node_ids=site.nodes, parameter_ref_ids=[]))[
            "total"
        ] == 0


async def test_a_device_that_cannot_be_read_is_told(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        _without_product_data(site.project, site.nodes[1])
        found = await site.read(
            node_ids=[site.nodes[0], site.nodes[1], 9999],
            # The first one again, which is read once.
            device_addresses=["1.1.1", "9.9.9", "1.1.3"],
            parameter_ref_ids=_DEBOUNCE[:1],
        )
        assert [row["node_id"] for row in found["items"]] == [
            site.nodes[0],
            site.nodes[2],
        ]
        first, missing, unknown, unknown_address, last = found["devices"]
        assert (first["node_id"], first["count"]) == (site.nodes[0], 1)
        assert missing == {
            "node_id": site.nodes[1],
            "individual_address": "1.1.2",
            "name": "Kitchen",
            "error": "the product data of the device is missing or damaged",
        }
        assert unknown.keys() == {"node_id", "error"}
        assert unknown["node_id"] == 9999
        assert "no device with node_id 9999" in unknown["error"]
        assert unknown_address.keys() == {"device_address", "error"}
        assert unknown_address["device_address"] == "9.9.9"
        assert (last["node_id"], last["count"]) == (site.nodes[2], 1)

        # A parameter no device has is no error.
        nothing = await site.read(node_ids=site.nodes[:1], search="zzz")
        assert (nothing["items"], nothing["total"]) == ([], 0)
        assert [device["count"] for device in nothing["devices"]] == [0]


async def test_a_device_whose_application_fails_to_load_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An application is only loaded when its parameters are read."""
    async with _site(tmp_path) as site:
        get_ui = Device.get_ui

        def broken(self: Device) -> list[UiNode]:
            if self.node_id == site.nodes[1]:
                raise LookupError("product data missing")
            return get_ui(self)

        monkeypatch.setattr(Device, "get_ui", broken)
        found = await site.read(node_ids=site.nodes, parameter_ref_ids=_DEBOUNCE[:1])
        assert [row["node_id"] for row in found["items"]] == [
            site.nodes[0],
            site.nodes[2],
        ]
        assert found["devices"][1] == {
            "node_id": site.nodes[1],
            "individual_address": "1.1.2",
            "name": "Kitchen",
            "error": "its parameters cannot be read: product data missing",
        }


async def test_a_device_without_an_address_has_none(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        await _data(site.client, "project_unlink_device", node_id=site.nodes[0])
        found = await site.read(node_ids=site.nodes[:1], search="debounce")
        assert found["devices"][0]["individual_address"] is None
        assert found["devices"][0]["count"] == found["total"] > 0


async def test_several_devices_are_read_in_parts(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        args = {"node_ids": site.nodes, "search": "debounce"}
        whole = await site.read(**args)
        read: list[Any] = []
        while len(read) < whole["total"]:
            part = await site.read(**args, offset=len(read), limit=4)
            assert part["total"] == whole["total"]
            assert part["devices"] == whole["devices"]
            assert 0 < part["count"] <= 4
            read += part["items"]
        assert read == whole["items"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"node_id": 1, "node_ids": [1]}, "not both"),
        ({"device_address": "1.1.1", "device_addresses": ["1.1.2"]}, "not both"),
        ({"node_ids": [1], "subtree_id": "0", "tree_token": "x"}, "one device"),
        ({}, "pass exactly one of node_id"),
    ],
)
async def test_mixed_up_devices_are_refused(
    tmp_path: Path, args: dict[str, Any], message: str
) -> None:
    async with _site(tmp_path) as site:
        with pytest.raises(Exception, match=message):
            await site.client.call_tool("project_list_parameters", args)


async def test_another_project_opened_meanwhile_is_not_read(tmp_path: Path) -> None:
    """The window goes on between two devices; the ids mean others in another project."""
    async with _site(tmp_path) as site:
        run: Callable[..., Any] = site.ctx.run_on_ui
        calls = 0

        def run_on_ui(fn: Callable[[], Any], *, timeout: float = 30.0) -> Any:
            nonlocal calls
            result = run(fn, timeout=timeout)
            calls += 1
            if calls == 2:  # the first device is read
                site.project.new(tmp_path / "other.xknx")
            return result

        site.ctx.run_on_ui = run_on_ui
        with pytest.raises(Exception, match="another one opened meanwhile"):
            await site.client.call_tool(
                "project_list_parameters", {"node_ids": site.nodes}
            )
        assert calls == 2
