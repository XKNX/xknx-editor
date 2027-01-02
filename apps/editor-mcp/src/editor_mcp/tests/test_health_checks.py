"""The Health tools: findings with their check and the groups Health shows, hidden checks per
project, the CSV export, and the mark "written by another program" on group addresses and
groups (also as a project_batch op); a group address the Group Monitor saw written from outside
the project has a value source."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest
from fastmcp import Client
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_mcp.server import build_server
from editor_mcp.tests.security_tables_full_support import _server
from editor_mcp.tests.server_support import (
    _FIXTURE,
    SendingIntegration,
    _build,
    _build_ctx,
    _data,
)
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import CHECKS
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    segment_of,
    write_products,
)
from xknxeditor.app.plugins.project.tests.outgrown_tables_support import make_site

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


@pytest.fixture(autouse=True)
def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The hidden checks go to a settings folder of the test."""
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )


async def _no_source_project(client: Client, tmp_path: Path) -> list[str]:
    """A device whose receiving group object is linked to 1/1/1 and 1/1/2: neither has a
    value source. Returns the addresses."""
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
    objects = (await _data(client, "project_list_com_objects", node_id=node_id))[
        "items"
    ]
    receiver = next(
        co
        for co in objects
        if co["linkable"] and not co["flags"]["transmit"] and not co["flags"]["read"]
    )
    addresses = ["1/1/1", "1/1/2"]
    for address in addresses:
        await _data(
            client,
            "project_create_group_address",
            address=address,
            name=f"Light {address}",
            dpt="1.001",
        )
        await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=receiver["ref_id"],
            group_address=address,
        )
    return addresses


async def _missing(client: Client) -> list[str]:
    items = (await _data(client, "project_health", checks=["no_value_source"]))["items"]
    return sorted(item["message"].split()[0] for item in items)


async def test_findings_carry_their_check_and_checks_can_be_hidden(
    tmp_path: Path,
) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        await _no_source_project(client, tmp_path)
        health = await _data(client, "project_health")
        assert health["hidden_checks"] == []
        assert all(item["check"] for item in health["items"])
        groups = {g["check"]: g for g in health["groups"]}
        assert groups["no_value_source"] == {
            "check": "no_value_source",
            "name": S.CHECK_NO_VALUE_SOURCE,
            "description": S.CHECK_NO_VALUE_SOURCE_HINT,
            "severity": "warning",
            "count": 2,
            "hidden": False,
        }
        assert sum(g["count"] for g in health["groups"]) == health["count"]
        # The groups by name, as Health lists them.
        names = [g["name"] for g in health["groups"]]
        assert names == sorted(names, key=str.casefold)
        hidden = await _data(
            client, "project_health_set_checks_hidden", checks=["no_value_source"]
        )
        assert hidden["hidden_checks"] == ["no_value_source"]
        assert tuple(hidden["names"]) == CHECKS
        assert hidden["names"]["no_value_source"] == S.CHECK_NO_VALUE_SOURCE
        everything = await _data(client, "project_health")
        assert everything["hidden_checks"] == ["no_value_source"]
        assert {g["check"]: g["hidden"] for g in everything["groups"]}[
            "no_value_source"
        ]
        shown = await _data(client, "project_health", include_hidden=False)
        assert all(i["check"] != "no_value_source" for i in shown["items"])
        assert shown["count"] == everything["count"] - 2
        await _data(client, "project_health_show_all_checks")
        assert (await _data(client, "project_health"))["hidden_checks"] == []
        for tool, args in (
            ("project_health", {"checks": ["nonsense"]}),
            ("project_health_set_checks_hidden", {"checks": ["nonsense"]}),
        ):
            result = await client.call_tool(tool, args, raise_on_error=False)
            assert result.is_error
            assert "unknown check" in str(result.content[0])


async def test_the_export_is_the_csv_health_writes(tmp_path: Path) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        await _no_source_project(client, tmp_path)
        exported = await _data(
            client, "project_health_export", checks=["no_value_source"]
        )
        rows = list(csv.reader(io.StringIO(exported["csv"])))
        assert exported["count"] == 2 == len(rows) - 1
        assert rows[0] == [
            S.EXPORT_SEVERITY,
            S.EXPORT_CHECK,
            S.EXPORT_CATEGORY,
            S.EXPORT_MESSAGE,
            S.EXPORT_DEVICE,
            S.EXPORT_GROUP_ADDRESS,
        ]
        assert [row[5] for row in rows[1:]] == [
            "1/1/1 Light 1/1/1",
            "1/1/2 Light 1/1/2",
        ]
        assert {row[1] for row in rows[1:]} == {S.CHECK_NO_VALUE_SOURCE}
        # Hidden checks are left out, as in Health.
        await _data(
            client, "project_health_set_checks_hidden", checks=["no_value_source"]
        )
        assert (
            await _data(client, "project_health_export", checks=["no_value_source"])
        )["count"] == 0
        assert (
            await _data(
                client,
                "project_health_export",
                checks=["no_value_source"],
                include_hidden=True,
            )
        )["count"] == 2


async def test_marked_group_addresses_and_groups_have_a_value_source(
    tmp_path: Path,
) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        await _no_source_project(client, tmp_path)
        assert await _missing(client) == ["1/1/1", "1/1/2"]
        marked = await _data(
            client,
            "project_set_group_address_written_by_another_program",
            written=True,
            group_address="1/1/1",
        )
        assert marked["count"] == 1
        assert marked["items"][0]["written_by_another_program"] is True
        assert await _missing(client) == ["1/1/2"]
        await _data(client, "project_undo")
        assert await _missing(client) == ["1/1/1", "1/1/2"]
        # Several in one undo step, by ids and addresses.
        listed = (await _data(client, "project_list_group_addresses"))["items"]
        ids = {g["address"]: g["id"] for g in listed}
        await _data(
            client,
            "project_set_group_address_written_by_another_program",
            written=True,
            group_address_ids=[ids["1/1/1"]],
            group_addresses=["1/1/2"],
        )
        assert await _missing(client) == []
        await _data(client, "project_undo")
        assert await _missing(client) == ["1/1/1", "1/1/2"]
        result = await client.call_tool(
            "project_set_group_address_written_by_another_program",
            {"written": True, "group_address": "1/1/1", "group_addresses": ["1/1/2"]},
            raise_on_error=False,
        )
        assert result.is_error
        # The middle group 1/1 marks both, also as the group addresses list it.
        group = await _data(
            client,
            "project_set_group_range_written_by_another_program",
            written=True,
            group_range="1/1",
        )
        assert group["written_by_another_program"] is True
        assert await _missing(client) == []
        listed = (await _data(client, "project_list_group_addresses"))["items"]
        assert all(
            g["written_by_another_program_from"]
            == {"group_range_id": group["id"], "name": group["name"]}
            for g in listed
        )
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        assert {r["id"]: r["written_by_another_program"] for r in ranges}[group["id"]]
        await _data(
            client,
            "project_set_group_range_written_by_another_program",
            written=False,
            group_range_id=group["id"],
        )
        assert await _missing(client) == ["1/1/1", "1/1/2"]
        result = await client.call_tool(
            "project_set_group_range_written_by_another_program",
            {"written": True, "group_range": "9/9"},
            raise_on_error=False,
        )
        assert result.is_error
        # The batch op.
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_group_address_written_by_another_program",
                    "params": {"group_address": "1/1/2", "written": True},
                }
            ],
        )
        assert batch["ok"] == 1
        assert await _missing(client) == ["1/1/1"]


@pytest.mark.parametrize("empty", ["", " ", "/*"])
@pytest.mark.parametrize("style", ["Free", "ThreeLevel"])
async def test_an_empty_group_range_marks_nothing(
    tmp_path: Path, style: str, empty: str
) -> None:
    """A group of a project in free style has no printed address: an empty one is not its."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style=style,
        )
        if style == "Free":
            project.create_free_group_range(None, "First", 1, 100)
        else:
            project.create_group_range(None, "First")
        before = project.cursor
        result = await client.call_tool(
            "project_set_group_range_written_by_another_program",
            {"written": True, "group_range": empty},
            raise_on_error=False,
        )
        assert result.is_error
        assert "group_range must not be empty" in str(result.content)
        assert "group_range_id" in str(result.content)
        assert project.cursor == before
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        assert ranges
        assert not any(r["written_by_another_program"] for r in ranges)


def _write_from(source: str, destination: str) -> bytes:
    telegram = Telegram(
        destination_address=GroupAddress(destination),
        payload=GroupValueWrite(DPTBinary(1)),
    )
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress(source))
    return CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()


async def test_a_write_from_outside_the_project_in_the_group_monitor_is_a_source(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        await _no_source_project(client, tmp_path)
        # The project's own device writing proves nothing.
        ctx.monitor.on_raw_cemi(_write_from("1.1.5", "1/1/1"))
        assert await _missing(client) == ["1/1/1", "1/1/2"]
        # A visualisation's tunnel does.
        ctx.monitor.on_raw_cemi(_write_from("1.1.250", "1/1/1"))
        assert await _missing(client) == ["1/1/2"]
        ctx.monitor.clear_log(MonitorKind.GROUP)
        assert await _missing(client) == ["1/1/1", "1/1/2"]


async def test_health_counts_both_integration_and_group_monitor_writers(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.integrations = (SendingIntegration(GroupAddress("1/1/2").raw),)
    async with Client(build_server(ctx)) as client:
        await _no_source_project(client, tmp_path)
        ctx.monitor.on_raw_cemi(_write_from("1.1.250", "1/1/1"))
        assert await _missing(client) == []
        ctx.monitor.clear_log(MonitorKind.GROUP)
        assert await _missing(client) == ["1/1/1"]


async def test_a_router_cut_off_from_the_secured_routing(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    write_products(tmp_path / "couplers.knxprod")
    project._catalog.import_knxprod(tmp_path / "couplers.knxprod")
    check = "router_without_secured_routing"
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        project.set_project_password("secret")
        area = next(a for a in project.get_areas() if a.area_number == 1)
        assert project.create_line(area.id, 2, "", "MT-0") is not None
        add(project, "secure ip router", segment_of(project, 1, 1), address=0)
        router = add(project, "ip router", segment_of(project, 1, 2), address=0)
        health = await _data(client, "project_health", checks=[check])
        assert [
            (i["check"], i["severity"], i["category"], i["device_node_id"])
            for i in health["items"]
        ] == [(check, "warning", "ip-settings", router)]
        assert health["items"][0]["message"] == (
            S.HEALTH_ROUTER_CANNOT_BE_SECURED.format(device="1.2.0  ip router")
        )
        await _data(client, "project_health_set_checks_hidden", checks=[check])
        shown = await _data(client, "project_health", include_hidden=False)
        assert check not in {i["check"] for i in shown["items"]}


async def test_a_device_whose_secure_tables_are_too_small(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, project, _ = _project_with_device(tmp_path)
    site = make_site(project, monkeypatch)
    check = "secure_tables_too_small"
    async with Client(_server(tmp_path, project)) as client:
        assert (await _data(client, "project_health", checks=[check]))["count"] == 0
        await _data(client, "project_remove_device", node_id=site.plain)
        health = await _data(client, "project_health", category="security")
        assert health["items"] == [
            {
                "severity": "error",
                "category": "security",
                "message": site.line(needed=2, places=1),
                "device_node_id": site.receiver,
                "ga_id": None,
                "check": check,
                "line_id": None,
                "segment_id": None,
                "bus_currents": None,
            }
        ]
        (group,) = health["groups"]
        assert (group["check"], group["name"]) == (
            check,
            S.CHECK_SECURE_TABLES_TOO_SMALL,
        )
        assert group["description"] == S.CHECK_SECURE_TABLES_TOO_SMALL_HINT
        await _data(client, "project_undo")
        assert (await _data(client, "project_health", checks=[check]))["count"] == 0
    project.close()
