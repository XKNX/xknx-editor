"""MDT GUI service, MCP and batch edits share persisted state."""

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data


async def test_default_library_import_and_read_from_device_share_service(tmp_path):
    from concurrent.futures import Future
    from unittest.mock import Mock

    from xknxeditor.app.plugins.project.tests.mdt_default_library_support import (
        without_attached_app,
    )

    root = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
    source = root / ".references/mdtdca/~mdtdca.knxproj"
    if not source.exists():
        pytest.skip("Optional MDT project is not installed")
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(source, tmp_path / "mdt.xknx")
    node = project.devices[2].node_id
    original = project.mdt_symbols(node)
    raw = without_attached_app(project)
    app_path = tmp_path / "symbols.etsapp"
    app_path.write_bytes(raw)
    try:
        async with Client(build_server(ctx)) as client:
            view = await _data(
                client,
                "project_import_mdt_default_library",
                device_address="1.1.3",
                path=str(app_path),
            )
            assert view == original
            assert project.undo()
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "import_mdt_default_library",
                        "params": {"device_address": "1.1.3", "path": str(app_path)},
                    }
                ],
            )
            assert result["applied"] == 1 and project.mdt_symbols(node) == original
            payload = project.mdt_symbol_payload(node, include_defaults=True)
            future = Future()
            future.set_result(payload)
            ctx.api.connection.read_mdt_symbols = Mock(return_value=future)
            view = await _data(
                client, "project_read_mdt_symbols", device_address="1.1.3"
            )
            assert len(view["symbols"]) == 36 and view["new_library"] is None
            assert project.undo() and project.mdt_symbols(node) == original
    finally:
        project.close()


async def test_recovered_symbols_snapshot_and_project_share_the_gui_service(tmp_path):
    import json

    from xknxeditor.app.plugins.recover.tests.mdt_recover_support import (
        _entry,
        _recovered,
    )
    from xknxeditor.vendor.mdt.symbols import recovered_symbol_entries

    root = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
    source = root / ".references/mdtdca/~mdtdca.knxproj"
    if not source.exists():
        pytest.skip("Optional MDT project is not installed")
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(source, tmp_path / "mdt.xknx")
    assert ctx.recover is not None
    device = project.devices[2]
    profile = project.mdt_dca_profile(device)
    symbols = project.mdt_symbol_payload(device.node_id, include_defaults=True)
    attachments = {profile.app_id: recovered_symbol_entries(symbols, profile)}
    ctx.recover.entries = [
        _entry(project, device, _recovered(device, entries=attachments))
    ]
    ctx.recover.phase = "recovered"
    try:
        async with Client(build_server(ctx)) as client:
            snapshot = await _data(client, "recover_snapshot")
            assert snapshot["devices"][0]["addin_data"][profile.app_id] == {
                k: v.hex() for k, v in attachments[profile.app_id].items()
            }
            assert (
                json.loads(ctx.recover.snapshot_text())["devices"]
                == snapshot["devices"]
            )
            result = await _data(client, "recover_add_to_project")
            assert result["added"] == 1 and result["failed"] == 0
            assert result["entries"][0]["recovered"]["addin_data"] == {
                profile.app_id: 72
            }
            view = await _data(client, "project_mdt_symbols", device_address="1.1.50")
            assert {
                s["slot"]: bytes.fromhex(s["data_hex"]) for s in view["symbols"]
            } == symbols
            assert project.undo()
            assert project.find_device_by_address("1.1.50") is None
    finally:
        project.close()


async def test_symbol_and_layout_edits_share_service_and_undo(tmp_path):
    root = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
    source = root / ".references/mdtdca/~mdtdca.knxproj"
    if not source.exists():
        pytest.skip("Optional MDT project is not installed")
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(source, tmp_path / "mdt.xknx")
    node = project.devices[2].node_id
    try:
        async with Client(build_server(ctx)) as client:
            view = await _data(client, "project_mdt_symbols", device_address="1.1.3")
            assert view == project.mdt_symbols(node)
            assert len(view["slot_info"]) == 36
            assert view["slot_info"][0]["editable"] is False
            assert view["slot_info"][2]["role"] == "automatic"
            assert view["slot_info"][2]["name"].endswith("Mode: Automatic")
            assert view["slot_info"][8]["group"] == "functional"
            assert view["slot_info"][9]["group"] == "normal"
            cursor = project.cursor
            result = await _data(
                client,
                "project_set_mdt_symbol",
                node_id=node,
                slot=2,
                grayscale_hex="00" * 4096,
            )
            assert project.cursor == cursor + 1
            assert result == project.mdt_symbols(node)
            project.undo()
            assert project.mdt_symbols(node) == view
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "set_mdt_symbol",
                        "params": {
                            "device_address": "1.1.3",
                            "slot": 2,
                            "grayscale_hex": "00" * 4096,
                        },
                    }
                ],
            )
            assert result["applied"] == 1
            project.undo()
            assert project.mdt_symbols(node) == view
            layout = await _data(client, "project_mdt_layout", device_address="1.1.4")
            page = layout["pages"][1]
            page["tiles"][0]["color"] = 1
            changed = await _data(
                client,
                "project_set_mdt_layout",
                device_address="1.1.4",
                page_number=page["number"],
                name=page["name"],
                orientation=page["orientation"],
                tiles=page["tiles"],
            )
            assert changed["pages"][1]["tiles"][0]["color"] == 1
            project.undo()
            assert (
                project.mdt_layout(project.devices[3].node_id)["pages"][1]["tiles"][0][
                    "color"
                ]
                == 0
            )
    finally:
        project.close()


async def test_library_tools_batch_and_bus_payloads(tmp_path):
    from concurrent.futures import Future
    from unittest.mock import Mock

    root = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
    source = root / ".references/mdtdca/~mdtdca.knxproj"
    if not source.exists():
        pytest.skip("Optional MDT project is not installed")
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(source, tmp_path / "mdt.xknx")
    node = project.devices[2].node_id
    try:
        async with Client(build_server(ctx)) as client:
            before = project.mdt_symbols(node)
            for newer in (False, True):
                cursor = project.cursor
                result = await _data(
                    client,
                    "project_load_mdt_default_symbols",
                    device_address="1.1.3",
                    new_library=newer,
                )
                assert result == project.mdt_symbols(node)
                assert result["new_library"] == newer and not result["symbols"]
                assert project.cursor == cursor + 1
                project.undo()
                assert project.mdt_symbols(node) == before
            path = tmp_path / "library.zip"
            exported = await _data(
                client,
                "project_export_mdt_symbol_library",
                node_id=node,
                path=str(path),
            )
            assert exported["bytes"] == len(path.read_bytes())
            imported = await _data(
                client,
                "project_import_mdt_symbol_library",
                node_id=node,
                path=str(path),
                invert=True,
            )
            assert len(imported["symbols"]) == 34
            project.undo()
            assert project.mdt_symbols(node) == before
            for op, params in (
                ("load_mdt_default_symbols", {"new_library": False}),
                ("import_mdt_symbol_library", {"path": str(path)}),
            ):
                result = await _data(
                    client,
                    "project_batch",
                    operations=[{"op": op, "params": {"node_id": node, **params}}],
                )
                assert result["applied"] == 1
                project.undo()
                assert project.mdt_symbols(node) == before

            def run(device, symbols, *, writes=False, synchronize=False):
                assert len(symbols) == 36
                future = Future()
                future.set_result(36 if writes else dict.fromkeys(symbols, True))
                return future

            ctx.api.connection.run_mdt_symbols = Mock(side_effect=run)
            for tool, kw in (
                ("project_compare_mdt_symbols", {}),
                ("project_synchronize_mdt_symbols", {}),
                ("project_program_mdt_symbols", {"include_defaults": True}),
            ):
                result = await _data(client, tool, device_address="1.1.3", **kw)
                assert result.get("written") == 36 or len(result["equal"]) == 36
            assert (
                ctx.api.connection.run_mdt_symbols.call_args_list[1].kwargs[
                    "synchronize"
                ]
                is True
            )
    finally:
        project.close()


async def test_gts_4_inch_and_status_page_orientation_guard_via_mcp(tmp_path):
    from fastmcp.exceptions import ToolError

    from xknxeditor.app.plugins.project.tests.mdt_service_support import (
        MadeUpCatalog,
        add_device,
    )
    from xknxeditor.vendor.mdt.layout import parameter_map, status_map

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project._catalog = MadeUpCatalog(tmp_path / "made_up.xknxcatalog")
    project.new(tmp_path / "gts4.xknx")
    page_fields = {
        f"P-{param}_R-{max(1, ref)}": "Home" if field == "PageName" else "0"
        for (param, ref), (field, _, _ori) in parameter_map().items()
    }
    top_params = {
        "P-646_R-1": "2",
        "P-28_R-128": "0",
        "P-569_R-352": "1",
        "P-336_R-353": "0",
        "P-570_R-408": "0",
        **{f"P-{param}_R-{ref}": "0" for param, ref in status_map()},
    }
    node = add_device(
        project,
        "M-0083_A-018C-30-9DCB",
        {1: {"P-7_R-1": "Status 1"}, 2: {"P-1_R-1": "Light"}, 3: page_fields},
        address=4,
        top_params=top_params,
    )
    try:
        async with Client(build_server(ctx)) as client:
            before = await _data(client, "project_mdt_layout", device_address="1.1.4")
            assert before["height"] == 720
            assert [p["number"] for p in before["pages"]] == [0, 1]

            # Wrong orientation on a status page must fail cleanly and leave the layout openable.
            cursor = project.cursor
            with pytest.raises(ToolError, match="orientation must match"):
                await _data(
                    client,
                    "project_set_mdt_layout",
                    device_address="1.1.4",
                    page_number=0,
                    name="",
                    orientation="H",
                    tiles=[{"x": 19, "y": 19, "kind": 2, "function": 1}],
                )
            assert project.cursor == cursor
            assert await _data(client, "project_mdt_layout", node_id=node) == before

            # Disabled night page is rejected via batch too.
            batch = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "set_mdt_layout",
                        "params": {
                            "node_id": node,
                            "page_number": -1,
                            "name": "",
                            "orientation": "V",
                            "tiles": [{"x": 19, "y": 19, "kind": 2, "function": 1}],
                        },
                    }
                ],
            )
            assert (
                batch["applied"] is False
                and batch["failed"] == 1
                and "not enabled" in batch["results"][0]["error"]
            )
            assert project.cursor == cursor

            # Valid status page edit works and undoes cleanly.
            changed = await _data(
                client,
                "project_set_mdt_layout",
                device_address="1.1.4",
                page_number=0,
                name="",
                orientation="V",
                tiles=[{"x": 19, "y": 19, "kind": 6, "function": 1}],
            )
            assert project.cursor == cursor + 1
            assert changed["pages"][0]["tiles"] == [
                {
                    "x": 19,
                    "y": 19,
                    "kind": 6,
                    "function": 1,
                    "transparency": 255,
                    "color": 0,
                }
            ]
            assert project.undo()
            assert await _data(client, "project_mdt_layout", node_id=node) == before

            # Direct MCP rejects booleans for page_number and tile coordinates.
            with pytest.raises(ToolError):
                await _data(
                    client,
                    "project_set_mdt_layout",
                    node_id=node,
                    page_number=False,
                    name="",
                    orientation="V",
                    tiles=[],
                )
            with pytest.raises(ToolError):
                await _data(
                    client,
                    "project_set_mdt_layout",
                    node_id=node,
                    page_number=1,
                    name="Living",
                    orientation="V",
                    tiles=[{"x": True, "y": 19, "kind": 2, "function": 1}],
                )
            assert project.cursor == cursor

            # Malformed batch inputs must not clear existing tiles or write "None".
            await _data(
                client,
                "project_set_mdt_layout",
                node_id=node,
                page_number=1,
                name="Living",
                orientation="V",
                tiles=[{"x": 19, "y": 19, "kind": 2, "function": 1}],
            )
            saved = await _data(client, "project_mdt_layout", node_id=node)
            saved_cursor = project.cursor
            for bad_params in (
                {"page_number": 1, "name": "Living", "orientation": "V", "tiles": {}},
                {"page_number": 1, "name": "Living", "orientation": "V", "tiles": ""},
                {"page_number": 1, "name": None, "orientation": "V", "tiles": []},
            ):
                res = await _data(
                    client,
                    "project_batch",
                    operations=[
                        {
                            "op": "set_mdt_layout",
                            "params": {"node_id": node, **bad_params},
                        }
                    ],
                )
                assert res["applied"] is False and res["failed"] == 1
                assert project.cursor == saved_cursor
                assert await _data(client, "project_mdt_layout", node_id=node) == saved

            # Flipping orientation with two invalid status pages still lets MCP read and repair
            # each page individually without falsely reporting failure after committing.
            dev = project.find_device_by_node_id(node)
            assert dev is not None and dev.dynamic_ui is not None
            refs = dev.dynamic_ui.parameter_ref_ids()
            night_ref = next(r for r in refs if r.endswith("_P-336_R-353"))
            ori_ref = next(r for r in refs if r.endswith("_P-28_R-128"))
            project.edit_params(dev, [(night_ref, "1")])
            for status_page in (0, -1):
                await _data(
                    client,
                    "project_set_mdt_layout",
                    node_id=node,
                    page_number=status_page,
                    name="",
                    orientation="V",
                    tiles=[{"x": 19, "y": 500, "kind": 6, "function": 1}],
                )
            project.edit_params(dev, [(ori_ref, "1")])
            flipped = await _data(client, "project_mdt_layout", node_id=node)
            assert flipped["orientation"] == "H"
            # Clearing day page 0 while night page -1 is still out-of-bounds succeeds cleanly.
            repaired_day = await _data(
                client,
                "project_set_mdt_layout",
                node_id=node,
                page_number=0,
                name="",
                orientation="H",
                tiles=[],
            )
            assert repaired_day["pages"][1]["tiles"] == []
            assert len(repaired_day["pages"][0]["tiles"]) == 1
            # Editing regular page 1 while night page -1 is still out-of-bounds succeeds cleanly.
            edited_regular = await _data(
                client,
                "project_set_mdt_layout",
                node_id=node,
                page_number=1,
                name="Hall",
                orientation="H",
                tiles=[{"x": 19, "y": 19, "kind": 2, "function": 1}],
            )
            assert edited_regular["pages"][2]["name"] == "Hall"
    finally:
        project.close()


async def test_mcp_set_mdt_layout_rolls_back_when_readback_fails(tmp_path):
    from fastmcp.exceptions import ToolError

    from xknxeditor.app.plugins.project.tests.mdt_service_support import (
        MadeUpCatalog,
        add_device,
    )
    from xknxeditor.vendor.mdt.layout import parameter_map, status_map

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project._catalog = MadeUpCatalog(tmp_path / "made_up.xknxcatalog")
    project.new(tmp_path / "incomplete.xknx")
    page_fields = {
        f"P-{param}_R-{max(1, ref)}": "Home" if field == "PageName" else "0"
        for (param, ref), (field, _, _ori) in parameter_map().items()
    }
    # Night status page is enabled but missing its first X parameter, so mdt_layout() fails.
    incomplete_status = {
        f"P-{param}_R-{ref}": "0"
        for (param, ref), (kind, slot, phase) in status_map().items()
        if not (phase == "night" and kind == "X" and slot == 1)
    }
    node = add_device(
        project,
        "M-0083_A-018C-30-9DCB",
        {1: {"P-7_R-1": "Status 1"}, 2: {"P-1_R-1": "Light"}, 3: page_fields},
        address=4,
        top_params={
            "P-646_R-1": "2",
            "P-28_R-128": "0",
            "P-569_R-352": "1",
            "P-336_R-353": "1",
            "P-570_R-408": "0",
            **incomplete_status,
        },
    )
    try:
        async with Client(build_server(ctx)) as client:
            cursor = project.cursor
            dev = project.find_device_by_node_id(node)
            assert dev is not None and dev.dynamic_ui is not None
            name_ref = next(
                r for r in dev.dynamic_ui.parameter_ref_ids() if "_P-152_" in r
            )
            assert dev.get_param_value(name_ref) == "Home"
            with pytest.raises(ToolError, match="Missing page -1 parameter"):
                await _data(
                    client,
                    "project_set_mdt_layout",
                    node_id=node,
                    page_number=1,
                    name="ShouldRollback",
                    orientation="V",
                    tiles=[],
                )
            assert project.cursor == cursor
            after = project.find_device_by_node_id(node)
            assert after is not None and after.get_param_value(name_ref) == "Home"
    finally:
        project.close()


async def test_a_picture_of_any_size_becomes_a_symbol(tmp_path):
    from fastmcp.exceptions import ToolError
    from PIL import Image

    from xknxeditor.app.plugins.project.tests.mdt_service_support import (
        MadeUpCatalog,
        add_device,
    )
    from xknxeditor.vendor.mdt import encode_symbol

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project._catalog = MadeUpCatalog(tmp_path / "made_up.xknxcatalog")
    project.new(tmp_path / "symbols.xknx")
    node = add_device(project, "M-0083_A-0054-14-0D63", {}, address=4)
    path = tmp_path / "picture.png"

    def picture(color):
        image = Image.new("RGBA", (256, 128), (0, 0, 0, 0))
        image.paste(color, (0, 0, 128, 128))
        image.save(path)

    async def imported(client):
        return await _data(
            client,
            "project_import_mdt_symbol",
            device_address="1.1.4",
            slot=3,
            path=str(path),
        )

    try:
        async with Client(build_server(ctx)) as client:
            picture((0, 0, 0, 255))
            cursor = project.cursor
            result = await imported(client)
            assert project.cursor == cursor + 1
            assert result == project.mdt_symbols(node)
            row = b"\x00" * 32 + b"\xff" * 32
            expected = b"\xff" * 64 * 16 + row * 32 + b"\xff" * 64 * 16
            assert result["symbols"][0]["data_hex"] == encode_symbol(expected).hex()
            # A white symbol on a transparent background is stored, with a remark.
            picture((255, 255, 255, 255))
            result = await imported(client)
            assert "dark symbol" in result.pop("note")
            assert result == project.mdt_symbols(node)
            assert result["symbols"][0]["grayscale_hex"] == "ff" * 4096
            Image.new("1", (4097, 4096)).save(path)
            cursor = project.cursor
            with pytest.raises(ToolError, match="4096 x 4096"):
                await imported(client)
            assert project.cursor == cursor
    finally:
        project.close()
