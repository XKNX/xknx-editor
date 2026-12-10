"""The SMARTtouch (RCP) through MCP: read-only view, capabilities and the import of the
stored configuration, on a made-up panel."""

from fastmcp import Client

from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.test_busch_jaeger_rcp import (
    current,
    links,
    rcp_project,
)

from .test_server import _build_ctx, _data


async def test_panel_capabilities_and_import(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    proj, nid = rcp_project(tmp_path, monkeypatch, ctx.api.project)
    ctx.project_plugin = ProjectPlugin(ctx.api)
    async with Client(build_server(ctx)) as client:
        capabilities = await _data(
            client, "project_plugin_capabilities", device_address="1.1.1"
        )
        assert capabilities["provider"] == "busch-jaeger-rcp"
        assert capabilities["readable"] is True
        assert capabilities["importable_blob"] == "SystemBDownload"
        assert capabilities["programming_error"]
        assert capabilities["stored_configuration"]

        panel = await _data(client, "project_rcp_panel", node_id=nid)
        assert panel["start_page"] == "Page 2"
        assert panel["counts"]["pages"] == 2
        assert panel["counts"]["active_controls"] == 1
        pages = next(
            f for f in panel["functions"] if f["key"] == "Prod_HomepageButtons"
        )
        control = pages["channels"][0]["channels"][0]
        assert control["text"] == "Ceiling light"
        assert control["objects"][0]["flags"] == "C-WT--"
        assert "settings" not in control
        assert {row["size"]: row["missing"] for row in panel["device_links"]} == {
            "1 Bit": ["1/0/1", "1/0/2", "1/2/3"],
            "1 Byte": ["1/0/3"],
        }

        before = len(proj.history())
        result = await _data(client, "project_import_stored_plugin_config", node_id=nid)
        assert result == {"lost_links": []}
        assert len(proj.history()) == before + 1
        assert [row.name for row in current(proj, nid).binary_data] == [
            "SystemBDownload"
        ]
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
        assert capabilities["stored_configuration"]
        panel = await _data(
            client, "project_rcp_panel", device_address="1.1.1", settings=True
        )
        assert all(
            not row["missing"] and not row["extra"] for row in panel["device_links"]
        )
        general = panel["functions"][0]["channels"][0]
        assert general["settings"][0]["value"] == "Page 2"
        assert general["settings"][0]["raw"] == 1

        sections = await _data(client, "project_plugin_parameters", node_id=nid)
        assert "Ceiling light" in str(sections)
        exported = await _data(client, "project_export_plugin_config", node_id=nid)
        assert '"start_page": "Page 2"' in exported["config_json"]
        proj.undo()
        assert links(proj, nid) == {}
        assert [row.name for row in current(proj, nid).binary_data] == [
            "SystemBDownload"
        ]
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
        assert capabilities["stored_configuration"]
    proj.close()


async def test_panel_of_another_device_is_refused(tmp_path, monkeypatch):
    from editor_gui.plugins.project.tests.test_powertool import native_project

    ctx = _build_ctx(tmp_path)
    proj, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    async with Client(build_server(ctx)) as client:
        result = await client.call_tool(
            "project_rcp_panel", {"node_id": nid}, raise_on_error=False
        )
        assert result.is_error
        assert "not a SMARTtouch" in str(result.content)
    proj.close()


async def test_capabilities_name_the_product_data_download(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from editor_gui.plugin_providers import busch_jaeger_rcp as rcp
    from editor_gui.plugins.project.tests.test_rcp_create import fresh_project

    ctx = _build_ctx(tmp_path)
    _, nid = fresh_project(tmp_path, monkeypatch, ctx.api.project)
    monkeypatch.setattr(
        rcp.PROVIDER, "_cache", lambda: SimpleNamespace(status=lambda: ())
    )
    ctx.project_plugin = ProjectPlugin(ctx.api)
    async with Client(build_server(ctx)) as client:
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
    assert capabilities["product_data_url"] == rcp.PRODUCT_DATA_URL
    assert "RCP_TOOL_SOW_XX_V1-3-447_2CKA000092E2005.zip" in capabilities["reason"]
    assert capabilities["supported"] is False
