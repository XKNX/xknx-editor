"""RCP file operations use the same service transaction as the UI."""

from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.tests.rcp_exchange_support import (
    exchange_project,
    raw_project,
)


async def test_setup_creates_a_project_from_local_product_data(tmp_path, monkeypatch):
    from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project

    ctx = _build_ctx(tmp_path)
    project, node_id = fresh_project(tmp_path, monkeypatch, ctx.api.project)
    before = len(project.history())
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "project_setup_plugin", device_address="1.1.1")
        assert result == {"lost_links": []}
        assert len(project.history()) == before + 1
        result = await _data(client, "project_rcp_panel", node_id=node_id)
        assert result
    project.undo()
    project.close()
    project._catalog._service.close()


async def test_file_import_export_and_product_status(tmp_path, monkeypatch):
    from collections import OrderedDict

    from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
    from xknxeditor.vendor.rcp import project as rcp_project
    from xknxeditor.vendor.rcp import reader
    from xknxeditor.vendor.rcp.cache import ProductCache

    monkeypatch.setattr(
        rcp.PROVIDER, "_cache", lambda: ProductCache(tmp_path / "products")
    )
    ctx = _build_ctx(tmp_path)
    project, nid = exchange_project(tmp_path, monkeypatch, ctx.api.project)
    source = tmp_path / "input.rcp"
    source.write_bytes(raw_project())
    target = tmp_path / "output.rcp"
    async with Client(build_server(ctx)) as client:
        status = await _data(client, "rcp_product_data_status")
        assert status == {"products": []}
        before = len(project.history())
        imported = await _data(
            client, "project_rcp_import", node_id=nid, path=str(source)
        )
        assert imported == {"lost_links": []}
        assert len(project.history()) == before + 1
        reads = []
        read_document = rcp_project.read_document

        def count_read(data, *args):
            reads.append(data)
            return read_document(data, *args)

        monkeypatch.setattr(rcp_project, "read_document", count_read)
        monkeypatch.setattr(reader, "read_document", count_read)
        monkeypatch.setattr(rcp, "_CACHE", OrderedDict())
        monkeypatch.setattr(rcp, "_PROFILES", OrderedDict())
        exported = await _data(
            client, "project_rcp_export", device_address="1.1.1", path=str(target)
        )
        assert exported["bytes"] == len(source.read_bytes())
        assert target.read_bytes() == source.read_bytes()
        assert reads == [source.read_bytes()]
        failure = await client.call_tool(
            "rcp_product_data_import",
            {"paths": [str(tmp_path / "missing.dll")]},
            raise_on_error=False,
        )
        assert failure.is_error
    project.close()
    project._catalog._service.close()


async def test_compile_image_by_address_is_read_only_for_the_project(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from packages.vendor.tests.rcp_compiler_support import compiler_database
    from packages.vendor.tests.rcp_prepare_support import applications
    from xknxeditor.app.plugin_providers.busch_jaeger_rcp import PROVIDER
    from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import current
    from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project
    from xknxeditor.vendor.rcp.image import Image

    ctx = _build_ctx(tmp_path)
    project, node_id = fresh_project(tmp_path, monkeypatch, ctx.api.project)
    cache = SimpleNamespace(
        status=lambda: (SimpleNamespace(code=7, supported=True),),
        database=lambda profile: compiler_database(),
        language_resource=lambda culture: (
            b"<SystemRessource><Header><IsFirmwarePart>true</IsFirmwarePart></Header></SystemRessource>"
        ),
    )
    monkeypatch.setattr(PROVIDER, "_cache", lambda: cache)
    project.setup_plugin(current(project, node_id))
    device = current(project, node_id)
    device.app, secondary = applications()
    device.second_application = lambda: secondary
    before = len(project.history())
    target = tmp_path / "compiled.sysb"
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_rcp_compile", device_address="1.1.1", path=str(target)
        )
        assert result["bytes"] == len(target.read_bytes())
        assert Image.read(target.read_bytes()).individual_address == 0x1101
        preview = await _data(client, "project_preview_plugin", device_address="1.1.1")
        assert preview == project.preview_plugin(device)
        assert {r["object_index"] for r in preview["resources"]} == {1, 2, 3, 4, 5}
        assert preview["programming_allowed"]
        failed = await client.call_tool(
            "project_rcp_compile",
            {"device_address": "1.1.99", "path": str(tmp_path / "absent.sysb")},
            raise_on_error=False,
        )
        assert failed.is_error
        assert not (tmp_path / "absent.sysb").exists()
    assert len(project.history()) == before
    project.close()
    project._catalog._service.close()


async def test_edit_options_and_batch_by_address(tmp_path, monkeypatch):
    from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import current
    from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project

    ctx = _build_ctx(tmp_path)
    project, node_id = fresh_project(tmp_path, monkeypatch, ctx.api.project)
    project.setup_plugin(current(project, node_id))
    before = len(project.history())
    async with Client(build_server(ctx)) as client:
        options = await _data(
            client,
            "project_rcp_edit_options",
            device_address="1.1.1",
            channel="Device+Channel",
        )
        assert options["applications"] == [{"key": "Unused", "label": "Unused"}]
        assert options["fields"][0]["writable"]
        result = await _data(
            client,
            "project_rcp_edit",
            device_address="1.1.1",
            edits=[
                {
                    "action": "parameter",
                    "channel": "Device+Channel",
                    "parameter": "Value",
                    "value": "34",
                }
            ],
        )
        assert result == {"lost_links": []}
        assert len(project.history()) == before + 1
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_rcp",
                    "params": {
                        "node_id": node_id,
                        "edits": [
                            {
                                "action": "name",
                                "channel": "Device+Channel",
                                "name": "Kitchen",
                            }
                        ],
                    },
                }
            ],
        )
        assert result["failed"] == 0, result
        panel = project.rcp_panel(current(project, node_id))
        assert panel.functions[0].channels[0].name == "Kitchen"
        assert panel.functions[0].channels[0].settings[0].raw == 34
    project.close()
    project._catalog._service.close()


async def test_recovery_evidence_by_address_has_explicit_losses(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from packages.vendor.tests.rcp_recovery_support import sample
    from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
    from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import current
    from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project
    from xknxeditor.vendor.rcp.recovery_snapshot import Snapshot

    ctx = _build_ctx(tmp_path)
    project, node_id = fresh_project(tmp_path, monkeypatch, ctx.api.project)
    database, image = sample()
    monkeypatch.setattr(
        rcp.PROVIDER,
        "_cache",
        lambda: SimpleNamespace(database=lambda profile: database),
    )
    device = current(project, node_id)
    snapshot = Snapshot(device.app.id, image)
    project.import_plugin_config(device, snapshot.write())
    before = len(project.history())
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "project_rcp_recovery", device_address="1.1.1")
        assert result["functions"][0]["parameters"][0]["value"]["value"] == 7
        assert result["losses"]
        assert result["functions"][0]["function"]["data"] == "0700"
        assert len(project.history()) == before
    project.close()
    project._catalog._service.close()
