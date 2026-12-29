"""The tools that take something away name the devices whose security tables are too small then."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.security_tables_full_support import _server
from editor_mcp.tests.server_support import _data
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _interface
from xknxeditor.app.plugins.project.tests.outgrown_tables_support import (
    Site,
    kept_in_the_clear,
    make_site,
    on_another_line,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _output,
    _TableLimits,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    with_tunnels,
)

_KEY = "security_tables_too_small"


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@pytest.fixture
def site(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> Site:
    return make_site(proj, monkeypatch)


def _expected(site: Site) -> list[dict[str, Any]]:
    device = site.device(site.receiver)
    return [
        {
            "node_id": site.receiver,
            "name": device.name,
            "individual_address": device.individual_address,
            "group_keys_needed": 2,
            "group_key_places": site.limits.max_security_group_key_table_entries,
            "senders_needed": 2,
            "sender_places": 1,
        }
    ]


async def test_each_tool_names_the_devices(tmp_path: Path, site: Site) -> None:
    proj, plain = site.proj, {"node_id": site.plain}
    link = {"assignment_id": site.link(site.plain)}
    calls: list[tuple[str, dict[str, Any]]] = [
        ("project_remove_device", plain),
        ("project_unlink_device", plain),
        ("project_park_device", plain),
        ("project_unlink_com_object", link),
        ("project_unlink_com_objects", {"assignment_ids": [*link.values()]}),
    ]
    async with Client(_server(tmp_path, proj)) as client:
        for tool, args in calls:
            result: Any = await _data(client, tool, **args)
            assert result[_KEY] == _expected(site), tool
            await _data(client, "project_undo")
        for op, params in (("remove_device", plain), ("unlink_com_object", link)):
            result = await _data(
                client,
                "project_batch",
                operations=[{"op": op, "params": params}],
            )
            (row,) = result["results"]
            assert row["result"][_KEY] == _expected(site), op
            await _data(client, "project_undo")

        # With room for it there is nothing to tell.
        site.limits.max_security_individual_address_entries = 2
        for tool, args in calls:
            assert _KEY not in await _data(client, tool, **args), tool
            await _data(client, "project_undo")


@pytest.mark.parametrize("place", ["line", "area"])
async def test_deleting_the_place_of_a_device(
    tmp_path: Path, site: Site, place: str
) -> None:
    ident = on_another_line(site, area_number=1 if place == "line" else 5)
    if place == "area":
        areas = site.proj.get_areas()
        ident = next(area.id for area in areas if area.area_number == 5)
    async with Client(_server(tmp_path, site.proj)) as client:
        result: Any = await _data(
            client, f"project_remove_{place}", **{f"{place}_id": ident}
        )
    assert result["status"] == "removed" and result[f"{place}_id"] == str(ident)
    assert result["devices_with_loaded_key"] == []
    assert result[_KEY] == _expected(site)


async def test_a_group_address_that_kept_another_in_the_clear(
    tmp_path: Path, site: Site
) -> None:
    main, alone = kept_in_the_clear(site)
    async with Client(_server(tmp_path, site.proj)) as client:
        for tool, args in (
            ("project_remove_group_address", {"group_address_id": alone}),
            ("project_remove_group_range", {"group_range_id": main}),
        ):
            result: Any = await _data(client, tool, **args)
            assert result["status"] == "removed"
            assert result[_KEY] == _expected(site), tool
            await _data(client, "project_undo")


async def test_what_removes_nothing_from_the_clear_names_none(
    tmp_path: Path, site: Site
) -> None:
    async with Client(_server(tmp_path, site.proj)) as client:
        result: Any = await _data(
            client, "project_remove_group_address", group_address_id=site.shared
        )
        # Its links are named, but no table.
        assert result.keys() == {"status", "group_address_id", "lost_links"}


async def test_a_tunnel_that_loses_a_group_address(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    interface, peer = _interface(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    proj._svc.set_ip_secrets(pid, interface, secure_tunnelling=False)  # pyright: ignore[reportPrivateUsage]
    (shared,) = [ga.id for ga in proj.group_addresses if ga.name == "Shared"]
    for _ in range(2):
        (sender,) = proj.clone_device(peer)
        device = proj.find_device_by_node_id(sender)
        assert device is not None
        proj.set_secure_commissioning(device, True)
        assert proj.link_com_object_to_ga(_output(proj, sender).db_id, shared)
    device = proj.find_device_by_node_id(peer)
    assert device is not None
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_individual_address_entries", 1
    )
    async with Client(_server(tmp_path, proj)) as client:
        result: Any = await _data(
            client,
            "project_change_bus_interface_group_addresses",
            node_id=interface,
            interface="BI-1",
            action="remove",
            group_address_ids=[shared],
        )
    assert result["changed"]
    (told,) = [row for row in result[_KEY] if row["node_id"] == peer]
    assert (told["senders_needed"], told["sender_places"]) == (2, 1)


async def test_each_edit_of_one_undo_step_names_the_devices(
    tmp_path: Path, site: Site
) -> None:
    link = {"assignment_id": site.link(site.plain)}
    async with Client(_server(tmp_path, site.proj)) as client:
        steps = len((await _data(client, "project_history"))["items"])
        result: Any = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "rename_device", "params": {"node_id": site.plain, "name": "A"}},
                {"op": "unlink_com_object", "params": link},
            ],
            one_undo_step=True,
        )
        renamed, unlinked = result["results"]
        assert _KEY not in renamed["result"]
        assert unlinked["result"][_KEY] == _expected(site)
        assert len((await _data(client, "project_history"))["items"]) == steps + 1
