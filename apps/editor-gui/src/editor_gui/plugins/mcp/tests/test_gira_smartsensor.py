"""The Gira SmartSensor through MCP: character set, setup, element tree, edits, compiler output
and the plug-in's configuration export, on a made-up application of the product's shape."""

from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

import editor_gui.settings as app_settings
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.test_gira_smartsensor import (
    CHARSET,
    _ref,
    application_xml,
    model,
    sensor,
)
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.lkext.smartsensor.model import Kind
from xknxeditor.vendor.lkext.x19 import read_x19

from .test_server import _build_ctx, _data


async def test_smartsensor_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: config)
    ctx = _build_ctx(tmp_path)
    app = parse_application_xml(application_xml(), "M-0008")[0]
    proj, nid = sensor(tmp_path, monkeypatch, app, ctx.api.project)
    ctx.project_plugin = ProjectPlugin(ctx.api)
    charset = tmp_path / "CharsetSmartSensor.ezs"
    charset.write_bytes(CHARSET)
    async with Client(build_server(ctx)) as client:
        assert await _data(client, "gira_smartsensor_charset_status") == {
            "products": []
        }
        status = await _data(
            client, "gira_smartsensor_charset_import", paths=[str(charset)]
        )
        assert status["products"][0]["order_number"] == "Characterset_SmartSensor"

        await _data(client, "project_setup_plugin", node_id=nid)
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
        assert capabilities["provider"] == "gira-lkext"
        assert capabilities["action_editor"] and capabilities["preflight"]

        parameters = await _data(client, "project_plugin_parameters", node_id=nid)
        sections = parameters["sections"]
        assert all("key" in s and "parent_key" in s for s in sections)
        keys = {s["key"] for s in sections}
        assert all(not s["parent_key"] or s["parent_key"] in keys for s in sections)

        # The device gets no other priority than Low.
        obj = model(proj, nid).objects()[0]
        reference = _ref(obj.number, obj.object_type)
        steps = len(proj.history())
        with pytest.raises(ToolError, match="always have the priority Low"):
            await _data(
                client,
                "project_set_com_object_properties",
                node_id=nid,
                com_object_ref_id=reference,
                description="Not stored either",
                priority="Alert",
            )
        assert len(proj.history()) == steps
        cleared = await _data(
            client,
            "project_set_com_object_properties",
            node_id=nid,
            com_object_ref_id=reference,
            priority="",
        )
        assert cleared["priority"] == "Low"

        sensor_model = model(proj, nid)
        handle, field, length = next(
            (h, row.key, row.max_length)
            for h in (
                int(s["key"].removeprefix("element:"))
                for s in sections
                if s["key"].startswith("element:")
            )
            for row in sensor_model.fields(h)
            if row.editable and row.kind == Kind.TEXT and row.max_length > 4
        )
        edit = {"action": "set", "element": handle, "field": field, "value": "Neu"}
        result = await _data(
            client, "project_gira_smartsensor_edit", node_id=nid, edits=[edit]
        )
        assert result == {"lost_links": []}
        assert model(proj, nid).value(handle, field) == "Neu"
        with pytest.raises(ToolError):
            await _data(
                client,
                "project_gira_smartsensor_edit",
                device_address="1.1.1",
                edits=[{**edit, "value": "x" * (length + 1)}],
            )
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_gira_smartsensor",
                    "params": {"node_id": nid, "edits": [{**edit, "value": "Batch"}]},
                }
            ],
        )
        assert batch["applied"]
        assert model(proj, nid).value(handle, field) == "Batch"

        x19 = tmp_path / "sensor.x19"
        compiled = await _data(
            client, "project_gira_smartsensor_compile", node_id=nid, path=str(x19)
        )
        assert compiled["bytes"] == x19.stat().st_size
        assert read_x19(x19.read_bytes()).blocks

        rbg = tmp_path / "sensor.rbg"
        await _data(
            client, "project_gira_smartsensor_export", node_id=nid, path=str(rbg)
        )
        await _data(client, "project_gira_smartsensor_edit", node_id=nid, edits=[edit])
        result = await _data(
            client, "project_gira_smartsensor_import", node_id=nid, path=str(rbg)
        )
        assert result == {"lost_links": []}
        assert model(proj, nid).value(handle, field) == "Batch"

        # A reset asks first and then gives the plug-in's defaults back.
        with pytest.raises(ToolError, match="confirm"):
            await _data(
                client,
                "project_gira_smartsensor_edit",
                node_id=nid,
                edits=[{"action": "reset"}],
            )
        await _data(
            client,
            "project_gira_smartsensor_edit",
            node_id=nid,
            edits=[{"action": "reset", "confirm": True}],
        )
        assert model(proj, nid).value(handle, field) != "Batch"


async def test_smartsensor_pictures_and_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import base64

    from editor_gui.plugins.project.tests.test_gira_smartsensor import _png
    from xknxeditor.vendor.lkext.smartsensor import images

    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: config)
    ctx = _build_ctx(tmp_path)
    app = parse_application_xml(application_xml(), "M-0008")[0]
    _proj, nid = sensor(tmp_path, monkeypatch, app, ctx.api.project)
    ctx.project_plugin = ProjectPlugin(ctx.api)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_setup_plugin", node_id=nid)

        async def sections() -> dict[str, dict]:
            data = await _data(client, "project_plugin_parameters", node_id=nid)
            return {s["key"]: s for s in data["sections"]}

        shown = await sections()
        resources = shown["resources"]["parameters"]
        assert [p["writable"] for p in resources] == [False] * 6
        assert resources[2]["value"] == "0 / 112"
        (add,) = shown["pictures"]["actions"]
        assert add["needs_file"] and add["edit"] == {"action": "picture_add"}
        data = base64.b64encode(_png(10, 10)).decode()
        await _data(
            client,
            "project_gira_smartsensor_edit",
            node_id=nid,
            edits=[{**add["edit"], "file": "Arrow.png", "data": data}],
        )
        export = (await sections())["picture:arrow"]["actions"][0]
        assert export["saves"] == "arrow.bmp" and export["edit"] == {}

        target = tmp_path / "arrow.bmp"
        result = await _data(
            client,
            "project_gira_smartsensor_picture_export",
            device_address="1.1.1",
            name="arrow",
            path=str(target),
        )
        assert result["bytes"] == target.stat().st_size == 1022
        assert images.pixels(target.read_bytes())[9][:11] == [True] * 10 + [False]
        with pytest.raises(ToolError, match="no picture"):
            await _data(
                client,
                "project_gira_smartsensor_picture_export",
                node_id=nid,
                name="other",
                path=str(target),
            )

        # A rename replaces the row; the result reports the change.
        renamed = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=nid,
            ref_id="gira-lkext:picture/arrow",
            value="pfeil",
        )
        assert renamed["changed"] and renamed["value"] == "pfeil"
        assert "picture:pfeil" in await sections()

        # A question in a list of edits names the edit to confirm; nothing is made.
        edits = [
            {"action": "picture_add", "file": "Other.png", "data": data},
            {"action": "picture_delete", "name": "other"},
        ]
        with pytest.raises(ToolError) as question:
            await _data(
                client, "project_gira_smartsensor_edit", node_id=nid, edits=edits
            )
        assert "edit 1" in str(question.value) and data not in str(question.value)
        assert "picture:other" not in await sections()
        edits[1]["confirm"] = True
        await _data(client, "project_gira_smartsensor_edit", node_id=nid, edits=edits)
        assert "picture:other" not in await sections()

        await _data(
            client,
            "project_gira_smartsensor_edit",
            node_id=nid,
            edits=[{"action": "internal_create", "name": "Kitchen"}],
        )
        internal = next(
            section
            for key, section in (await sections()).items()
            if key.startswith("internal:") and section["section"].endswith("Kitchen")
        )
        link = internal["parameters"][1]
        linked = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=nid,
            ref_id=link["ref_id"],
            value=link["choices"][0]["value"],
        )
        assert linked["changed"]
