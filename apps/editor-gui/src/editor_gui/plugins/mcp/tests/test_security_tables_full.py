"""The tools name the device whose KNX Secure tables have no room for a step or a copy, which
changes nothing then."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests.test_security_tables_full import (
    _couplers,
    _main_segment,
    _replaceable,
    _separated,
)
from editor_gui.plugins.project.tests.test_sending_address import (
    _full_receiver,
    _output,
    _TableLimits,
)
from xknxeditor.prod.application import pin_program

from .test_server import _build_ctx, _build_project_plugin, _data

_FULL = r"The security tables of 1\.1\.\d+ .* (cannot hold this link|have no room)"


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _server(tmp_path: Path, proj: ProjectService) -> Any:
    folder = tmp_path / "server"
    folder.mkdir()
    ctx = _build_ctx(folder)
    ctx.api.project = proj
    ctx.api.catalog = proj._catalog  # pyright: ignore[reportPrivateUsage]
    ctx.project_plugin = _build_project_plugin(ctx.api)
    return build_server(ctx)


async def _refused(client: Client, tool: str, **args: Any) -> None:
    with pytest.raises(Exception, match=_FULL):
        await client.call_tool(tool, args)


async def test_the_full_device_is_named(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    device = proj._objects_by_id()[co_id][0]  # pyright: ignore[reportPrivateUsage]
    node, ref = device.node_id, _output(proj, device.node_id).id
    link = {"com_object_ref_id": ref, "node_id": node, "group_address_id": shared}
    async with Client(_server(tmp_path, proj)) as client:
        history = proj.history()
        await _refused(client, "project_link_com_object", **link)
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "link_com_object", "params": link}],
        )
        assert "The security tables of " in str(batch)
        assert proj.history() == history

        # In the clear the link fits; securing it does not.
        await _data(
            client,
            "project_set_group_address_security",
            group_address_id=shared,
            mode="Off",
        )
        await _data(client, "project_link_com_object", **link)
        history = proj.history()
        await _refused(
            client,
            "project_set_group_address_security",
            group_address_id=shared,
            mode="On",
        )
        assert proj.history() == history

        await _data(
            client, "project_set_secure_commissioning", node_id=node, activated=False
        )
        await _data(
            client,
            "project_set_group_address_security",
            group_address_id=shared,
            mode="Auto",
        )
        history = proj.history()
        await _refused(
            client, "project_set_secure_commissioning", node_id=node, activated=True
        )
        assert proj.history() == history


async def test_a_flag_that_lets_an_object_send(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    device = proj._objects_by_id()[co_id][0]  # pyright: ignore[reportPrivateUsage]
    ref = _output(proj, device.node_id).id
    (copy,) = proj.clone_device(device.node_id)
    proj.set_flag(device, ref, "communication", False)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    flag = {
        "com_object_ref_id": ref,
        "node_id": device.node_id,
        "flag": "communication",
        "value": True,
    }
    async with Client(_server(tmp_path, proj)) as client:
        await _refused(client, "project_set_com_object_flag", **flag)
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "set_com_object_flag", "params": flag}],
        )
        assert "The security tables of " in str(batch)

        # The copy has the flag: its configuration brings it along.
        history = proj.history()
        config = {"source_node_id": copy, "target_node_ids": [device.node_id]}
        await _refused(client, "project_copy_device_configuration", **config)
        assert proj.history() == history
        without = await _data(
            client,
            "project_copy_device_configuration",
            include_object_flags=False,
            **config,
        )
        assert without["items"][0]["ok"]


async def test_copies_that_do_not_fit_are_refused_as_a_whole(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    app = next(d for d in proj.devices if d.node_id == receiver).app
    assert app is not None
    monkeypatch.setattr(_TableLimits(app), "max_security_individual_address_entries", 2)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    node = proj._objects_by_id()[co_id][0].node_id  # pyright: ignore[reportPrivateUsage]
    paste: dict[str, Any] = {
        "kind": "device",
        "ids": [node],
        "target_kind": "segment",
        "target_id": proj.device_segments()[node],
        "links": "keep",
    }
    history = proj.history()
    async with Client(_server(tmp_path, proj)) as client:
        await _refused(client, "project_paste_special", **paste)
        await _refused(client, "project_copy_device", node_id=node, include_links=True)
        copied = await _data(client, "project_extended_copy", node_ids=[node])
        assert copied["copied"] == 0 and not copied["ids"]
        (text,) = copied["errors"]
        assert text.startswith("The security tables of 1.1.")
        assert proj.history() == history and len(proj.devices) == 3

        monkeypatch.setattr(
            _TableLimits(app), "max_security_individual_address_entries", 3
        )
        pasted = await _data(client, "project_paste_special", **paste)
        assert len(pasted["created"]) == 1


async def test_a_place_that_makes_a_device_a_sender(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    node = proj._objects_by_id()[co_id][0].node_id  # pyright: ignore[reportPrivateUsage]
    segment = proj.device_segments()[receiver]
    proj.unlink_device(node)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    address = {"node_id": node, "address": "1.1.77"}
    place = {"node_id": node, "segment_id": segment}
    history = proj.history()
    async with Client(_server(tmp_path, proj)) as client:
        await _refused(client, "project_set_individual_address", **address)
        await _refused(client, "project_move_device_to_segment", **place)
        for op, params in (
            ("set_individual_address", address),
            ("move_device_to_segment", place),
        ):
            batch = await _data(
                client, "project_batch", operations=[{"op": op, "params": params}]
            )
            assert "The security tables of 1.1." in str(batch)
        assert proj.history() == history and node not in proj.device_segments()


async def test_moved_and_renumbered_lines(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is secured on one side of a line in the clear does not get past it."""
    apart = _separated(proj, _full_receiver(proj, monkeypatch))
    home = next(ln.id for ln in proj.get_lines(apart["home"]) if ln.line_number == 1)
    history = proj.history()
    async with Client(_server(tmp_path, proj)) as client:
        await _refused(
            client, "project_move_line", line_id=apart["line"], area_id=apart["home"]
        )
        await _refused(
            client,
            "project_set_number",
            kind="line",
            element_id=apart["main"],
            number="5",
        )
        assert proj.history() == history
        proj.move_device_to_segment(apart["sender"], apart["segment"])
        history = proj.history()
        await _refused(
            client, "project_move_segment", segment_id=apart["segment"], line_id=home
        )
        assert proj.history() == history


async def test_a_replacement_that_secures_an_address(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, plain, template = _replaceable(proj, monkeypatch)
    replacement = {"node_id": plain, "template_node_id": template}
    full = proj.find_device_by_node_id(receiver)
    assert full is not None and full.app is not None
    history = proj.history()
    async with Client(_server(tmp_path, proj)) as client:
        refused = await _data(client, "project_replace_device", **replacement)
        assert (refused["replaced"], refused["mapped"]) == (False, 0)
        (text,) = refused["errors"]
        assert text.startswith(
            f"The security tables of {full.individual_address} {full.display_name} "
        )
        assert proj.history() == history

        monkeypatch.setattr(
            _TableLimits(full.app), "max_security_group_key_table_entries", 2
        )
        made = await _data(client, "project_replace_device", **replacement)
        assert (made["replaced"], made["errors"]) == (True, [])


async def test_a_new_coupler_that_sends_as_security_proxy(
    tmp_path: Path, proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    full = proj.find_device_by_node_id(receiver)
    assert full is not None and full.app is not None
    # The tool loads the application once more, which could drop this one with its changed limit
    # from memory.
    pin = pin_program(full.app.program)
    apart = _separated(proj, (receiver, shared, co_id))
    _couplers(proj, monkeypatch)
    row = proj._svc.devices(proj._pid or "")[0]  # pyright: ignore[reportPrivateUsage]
    coupler = {
        "product_ref_id": row.product_ref_id,
        "segment_id": _main_segment(proj, apart["main"]),
    }
    history = proj.history()
    async with Client(_server(tmp_path, proj)) as client:
        await _refused(client, "project_add_device", **coupler)
        assert proj.history() == history

        monkeypatch.setattr(
            _TableLimits(full.app), "max_security_individual_address_entries", 2
        )
        added = await _data(client, "project_add_device", **coupler)
        assert added["individual_address"] == "2.0.0"
    del pin
