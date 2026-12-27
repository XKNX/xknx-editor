"""Siemens native configuration is shared by GUI, MCP and batch edits."""

import json

from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tests.siemens_generic_support import ARCHIVE, needs_archive
from xknxeditor.app.plugin_providers.siemens_generic import PROVIDER, blob


@needs_archive
async def test_formatted_values_share_gui_mcp_and_raw_import_contracts(tmp_path):
    from xknxeditor.vendor.siemens_generic import parse_settings

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(ARCHIVE, tmp_path / "units.xknx")
    device = project.devices[0]
    node = device.node_id
    ref = PROVIDER.parameter_prefix + "idRef_01_parTimeDirectControl"
    original = blob(device)
    cursor = project.cursor
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(client, "project_plugin_parameters", node_id=node)
            row = next(
                p
                for s in result["sections"]
                for p in s["parameters"]
                if p["ref_id"] == ref
            )
            assert (row["value"], row["default_value"], row["raw_value"]) == (
                "15:00",
                "15:00",
                "900",
            )
            result = await _data(
                client,
                "project_set_plugin_parameter",
                node_id=node,
                ref_id=ref,
                value="15:00",
            )
            assert not result["changed"] and project.cursor == cursor
            result = await _data(
                client,
                "project_set_plugin_parameter",
                node_id=node,
                ref_id=ref,
                value="02:00",
            )
            assert result["changed"] and result["value"] == "02:00"
            changed = project.find_device_by_node_id(node)
            assert (
                parse_settings(blob(changed)).values[
                    ref.removeprefix(PROVIDER.parameter_prefix)
                ]
                == "120"
            )
            exported = project.export_plugin_config(changed)
            assert (
                json.loads(exported)["values"][
                    ref.removeprefix(PROVIDER.parameter_prefix)
                ]
                == "120"
            )
            project.undo()
            assert blob(project.find_device_by_node_id(node)) == original
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "set_plugin_parameter",
                        "params": {"node_id": node, "ref_id": ref, "value": "02:00"},
                    }
                ],
            )
            assert result["applied"] == 1
            assert (
                project.export_plugin_config(project.find_device_by_node_id(node))
                == exported
            )
            from xknxeditor.app.plugin_providers.siemens_generic import sources
            from xknxeditor.vendor.siemens_generic.presentation import value_format

            percentage = next(
                (d, p)
                for d in project.devices
                for s in PROVIDER.sections(d)
                for p in s.parameters
                if p.writable
                and value_format(
                    sources(d).description,
                    p.ref_id.removeprefix(PROVIDER.parameter_prefix),
                ).percent
                and p.raw_value == "38"
            )
            target, parameter = percentage
            changed = await _data(
                client,
                "project_set_plugin_parameter",
                node_id=target.node_id,
                ref_id=parameter.ref_id,
                value="15.2958",
            )
            assert changed["changed"] and changed["value"] == parameter.value == "15"
            updated = parse_settings(
                blob(project.find_device_by_node_id(target.node_id))
            )
            assert (
                updated.values[parameter.ref_id.removeprefix(PROVIDER.parameter_prefix)]
                == "39"
            )
            project.undo()
            project.undo()
            await _data(
                client,
                "project_import_plugin_config",
                node_id=node,
                config_json=exported.decode(),
            )
            assert (
                project.export_plugin_config(project.find_device_by_node_id(node))
                == exported
            )
    finally:
        project.close()


@needs_archive
def test_comparison_cache_tracks_revision_language_and_device_identity(
    tmp_path, monkeypatch
):
    from xknxeditor.app.plugins.project import generic_plugin_views as module

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    views = ctx.api.generic_views
    project.import_knxproj(ARCHIVE, tmp_path / "cached.xknx")
    device = project.devices[0]
    built = []
    build = views._build_view

    def counted(*args):
        built.append(args[0].node_id)
        return build(*args)

    monkeypatch.setattr(views, "_build_view", counted)
    try:
        initial = views.view(device)
        assert initial is not None
        candidates = views.candidates(device)
        before = len(built)
        for _ in range(4):
            assert views.view(device) is initial
            assert views.candidates(device) is candidates
        assert len(built) == before
        addresses = [d.individual_address for d in candidates]
        assert addresses[:2] == ["1.1.2", "1.1.3"]
        assert not any(addresses[2:])
        assert views.view(device, show_unfitted=True) is not initial

        parameter = next(
            p
            for s in PROVIDER.sections(device)
            for p in s.parameters
            if p.writable and len(p.choices) > 1
        )
        alternative = next(v for v, _ in parameter.choices if v != parameter.value)
        project.edit_plugin_parameter(device, parameter.ref_id, alternative)
        current = project.find_device_by_node_id(device.node_id)
        changed = views.view(current)
        assert changed is not initial
        assert views.candidates(current) is not candidates
        project.undo()
        reverted = views.view(project.find_device_by_node_id(device.node_id))
        assert reverted is not changed
        project.redo()
        reapplied = views.view(project.find_device_by_node_id(device.node_id))
        assert reapplied is not reverted

        language = module.product_language()
        monkeypatch.setattr(
            module,
            "product_language",
            lambda: "de-DE" if language != "de-DE" else "en-US",
        )
        translated = views.view(project.find_device_by_node_id(device.node_id))
        assert translated is not reapplied
        ctx.api.catalog.generation += 1
        assert (
            views.view(project.find_device_by_node_id(device.node_id)) is not translated
        )

        project.close()
        project.open(tmp_path / "cached.xknx")
        fresh = project.devices[0]
        assert views.view(fresh) is not initial
        assert all(d is not old for d in views.candidates(fresh) for old in candidates)
    finally:
        project.close()


def test_unrecognised_comparison_is_cached(tmp_path, monkeypatch):
    from xknxeditor.app.device import Device

    ctx = _build_ctx(tmp_path)
    views = ctx.api.generic_views
    device = Device(node_id=1, name="No application", app=None, individual_address="")
    calls = []
    build = views._build_view
    monkeypatch.setattr(
        views,
        "_build_view",
        lambda *args: calls.append(True) or build(*args),
    )
    assert views.view(device) is None
    assert views.view(device) is None
    assert calls == [True]
