"""The tools tell a client which group addresses an edit put in the clear, and refuse a device
certificate or a move that the editor refuses."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.security_tables_full_support import _server
from editor_mcp.tests.server_support import _data
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _interface,
    _join_group,
    _secure_pair,
)
from xknxeditor.app.plugins.project.tests.keeping_secured_support import (
    device_without_product_data,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _addresses,
    _output,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    with_tunnels,
)
from xknxeditor.proj.core.fdsk import Fdsk

_SERIAL = bytes.fromhex("00FA12345678")
_CODE = Fdsk(_SERIAL, bytes(range(16))).label


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@pytest.fixture
def plain(proj: ProjectService) -> tuple[int, int, list[int]]:
    """A device commissioned in the clear, a secure one and the two group addresses it has."""
    first, second = _secure_pair(proj)
    ids = _addresses(proj, "Shared", "Other")
    for ga in ids:
        _join_group(proj, second, ga)
    device = proj.find_device_by_node_id(first)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    return first, second, ids


async def test_links_tell_what_they_put_in_the_clear(
    tmp_path: Path, proj: ProjectService, plain: tuple[int, int, list[int]]
) -> None:
    node, secure, ids = plain
    ref = _output(proj, node).id
    link = {"com_object_ref_id": ref, "node_id": node, "group_address_id": ids[0]}
    other = _output(proj, secure).id
    pair = {
        "source_node_id": node,
        "source_com_object_ref_id": ref,
        "target_node_id": secure,
        "target_com_object_ref_id": other,
    }
    async with Client(_server(tmp_path, proj)) as client:
        for tool, args in (
            ("project_link_com_object", link),
            (
                "project_batch",
                {"operations": [{"op": "link_com_object", "params": link}]},
            ),
            (
                "project_copy_device_configuration",
                {"source_node_id": secure, "target_node_ids": [node]},
            ),
        ):
            result: Any = await _data(client, tool, **args)
            if tool == "project_batch":
                (result,) = (row["result"] for row in result["results"])
            assert result["unsecured_group_address_ids"] == ids, tool
            await _data(client, "project_undo")
            assert all(ga.data_secure for ga in proj.group_addresses)

        # The object of the secure device gets a plain partner on a new group address.
        assert proj.link_com_object_to_ga(_output(proj, secure).db_id, ids[1])
        result = await _data(client, "project_link_com_objects", pairs=[pair])
        assert result["linked"] == 1
        assert ids[1] in result["unsecured_group_address_ids"]

        # Nothing to tell: they are in the clear already.
        result = await _data(client, "project_link_com_object", **link)
        assert "unsecured_group_address_ids" not in result


async def test_an_assignment_tells_what_it_puts_in_the_clear(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    interface, _peer = _interface(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    proj._svc.set_ip_secrets(pid, interface, secure_tunnelling=False)  # pyright: ignore[reportPrivateUsage]
    (shared,) = [ga.id for ga in proj.group_addresses if ga.name == "Shared"]
    async with Client(_server(tmp_path, proj)) as client:
        for action in ("remove", "add"):
            result = await _data(
                client,
                "project_change_bus_interface_group_addresses",
                node_id=interface,
                interface="BI-1",
                action=action,
                group_address_ids=[shared],
            )
            assert result["changed"]
            told = result.get("unsecured_group_address_ids")
            assert told == ([shared] if action == "add" else None)


async def test_a_certificate_belongs_to_one_device(
    tmp_path: Path, proj: ProjectService
) -> None:
    proj.set_project_password("test")
    first = proj.devices[0].node_id
    second = proj.clone_device(first)[0]
    history = len(proj.history())
    assert proj.device_certificate_list() == []
    tool = "project_add_device_certificate"
    async with Client(_server(tmp_path, proj)) as client:
        await _data(client, tool, code=_CODE, node_id=first)
        # The certificate and the serial number are one step.
        assert len(proj.history()) == history + 1
        with pytest.raises(Exception, match=f"already that of device {first}"):
            await client.call_tool(tool, {"code": _CODE, "node_id": second})
        info = proj.get_device_info(second)
        assert info is not None and not info.serial_number
        # Adding it again to its own device is fine.
        await _data(client, tool, code=_CODE, node_id=first)
        assert len(proj.device_certificate_list()) == 1
        damaged = ("B" if _CODE[0] == "A" else "A") + _CODE[1:]
        with pytest.raises(Exception, match="not a valid FDSK"):
            await client.call_tool(tool, {"code": damaged, "node_id": first})
        info = proj.get_device_info(first)
        assert info is not None and info.serial_number == serial_to_project(_SERIAL)


async def test_a_certificate_of_a_device_without_product_data_is_refused(
    tmp_path: Path, proj: ProjectService
) -> None:
    proj.set_project_password("test")
    node = proj.devices[0].node_id
    owner = device_without_product_data(proj, _SERIAL)
    history = proj.history()
    async with Client(_server(tmp_path, proj)) as client:
        with pytest.raises(Exception, match=f"already that of device {owner}"):
            await client.call_tool(
                "project_add_device_certificate", {"code": _CODE, "node_id": node}
            )
    info = proj.get_device_info(node)
    assert info is not None and not info.serial_number
    assert proj.device_certificate_list() == [] and proj.history() == history
