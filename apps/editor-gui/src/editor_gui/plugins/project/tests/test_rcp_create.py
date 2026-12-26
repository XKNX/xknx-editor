"""Product-backed setup uses the same atomic configuration transaction as imports."""

from types import SimpleNamespace

import pytest

from editor_gui.plugin_providers import busch_jaeger_rcp as rcp
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import DeviceProduct, ProjectService
from editor_gui.plugins.project.tests.test_busch_jaeger_rcp import (
    application_xml,
    current,
)
from packages.vendor.tests.test_rcp_defaults import product_database
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.rcp.project import Project


def fresh_project(
    tmp_path,
    monkeypatch,
    service=None,
    order_number="6136/30M-101",
    program="22",
    database=None,
):
    xml = application_xml().replace(b"6136-22-", f"6136-{program}-".encode())
    app = parse_application_xml(xml, "M-0007")[0]
    project = service or ProjectService(
        CatalogService(tmp_path / "catalog.xknxcatalog")
    )
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "new.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    database = database or product_database()
    cache = SimpleNamespace(
        status=lambda: (SimpleNamespace(code=7, supported=True),),
        database=lambda profile: database,
    )
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    node_id = project.add_device(
        "P-1", "HP-1", "Panel", app, product=DeviceProduct(order_number=order_number)
    )
    assert node_id is not None
    return project, node_id


def test_setup_without_blob_is_one_undo_step(tmp_path, monkeypatch):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    device = current(project, node_id)
    capability = project.plugin_capabilities(device)
    assert capability is not None and capability.supported and not capability.configured
    before = len(project.history())
    assert project.setup_plugin(device) == []
    assert len(project.history()) == before + 1
    stored = project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
    assert stored is not None
    assert Project(stored).root.members["code"] == 7
    assert (
        project.rcp_panel(current(project, node_id))
        .functions[0]
        .channels[0]
        .settings[0]
        .raw
        == 7
    )
    project.undo()
    assert not project.device_binary_data(
        current(project, node_id), rcp.STORED_BLOB_NAME
    )
    project.redo()
    assert (
        project.device_binary_data(current(project, node_id), rcp.STORED_BLOB_NAME)
        == stored
    )
    project.close()
    project._catalog._service.close()


def test_failed_default_construction_leaves_project_unchanged(tmp_path, monkeypatch):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    cache = SimpleNamespace(status=lambda: ())
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    assert not rcp.PROVIDER.capabilities(current(project, node_id)).supported
    before = len(project.history())

    def fail(*args, **kwargs):
        raise ValueError("Missing product definition")

    monkeypatch.setattr(cache, "database", fail, raising=False)
    with pytest.raises(ValueError, match="Missing product"):
        project.setup_plugin(current(project, node_id))
    assert len(project.history()) == before
    assert not project.device_binary_data(
        current(project, node_id), rcp.STORED_BLOB_NAME
    )
    project.close()
    project._catalog._service.close()


def test_missing_product_data_explains_the_download_and_blocks_compiling(
    tmp_path, monkeypatch
):
    from editor_gui.plugins.project.messages import S as M

    project, node_id = fresh_project(tmp_path, monkeypatch)
    entries: list[SimpleNamespace] = []
    cache = SimpleNamespace(status=lambda: tuple(entries), database=None)
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    hint = M.RCP_PRODUCT_DATA_MISSING.format(order_number="6136/30M-101")
    capabilities = project.plugin_capabilities(current(project, node_id))
    assert capabilities is not None and not capabilities.supported
    assert capabilities.reason == hint
    assert capabilities.product_data_url == rcp.PRODUCT_DATA_URL
    entries.append(SimpleNamespace(code=7, supported=True))
    cache.database = lambda profile: product_database()
    project.refresh_plugin_product_data()
    capabilities = project.plugin_capabilities(current(project, node_id))
    assert capabilities is not None and capabilities.supported
    assert not capabilities.reason
    project.setup_plugin(current(project, node_id))
    entries.clear()
    project.refresh_plugin_product_data()
    device = current(project, node_id)
    capabilities = project.plugin_capabilities(device)
    assert capabilities is not None and capabilities.supported
    assert capabilities.reason == hint and not capabilities.preflight
    assert capabilities.product_data_url == rcp.PRODUCT_DATA_URL
    with pytest.raises(ValueError) as error:
        project.export_plugin_image(device)
    assert str(error.value) == hint
    project.close()
    project._catalog._service.close()


def test_download_button_opens_the_product_data_url(tmp_path, monkeypatch):
    from dataclasses import replace

    from editor_gui.plugins.project.messages import S as M
    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui import plugin_files

    project, node_id = fresh_project(tmp_path, monkeypatch)
    opened: list[str] = []
    monkeypatch.setattr(plugin_files.os_open, "open_url", opened.append)
    monkeypatch.setattr(
        plugin_files,
        "imgui",
        SimpleNamespace(push_id=lambda name: None, pop_id=lambda: None),
    )
    explained: list[str] = []
    rows = SimpleNamespace(
        button=lambda label: label == S.PLUGIN_PRODUCT_DOWNLOAD,
        explain=explained.append,
    )
    device = current(project, node_id)
    capabilities = replace(
        rcp.PROVIDER.capabilities(device),
        product_data_url="https://example.invalid/tool",
    )
    plugin_files.PluginFilesPanel().render_products(rcp.PROVIDER, capabilities, rows)
    assert opened == ["https://example.invalid/tool"]
    assert explained == [S.PLUGIN_FILES_PRODUCT_HINT, M.RCP_PRODUCT_FOLDER_HINT]
    project.close()
    project._catalog._service.close()


def test_compile_export_preserves_project_and_new_product_import_refreshes_status(
    tmp_path, monkeypatch
):
    from packages.vendor.tests.test_rcp_compiler import compiler_database
    from xknxeditor.vendor.rcp.image import Image

    project, node_id = fresh_project(tmp_path, monkeypatch)
    cache = SimpleNamespace(
        status=lambda: (),
        database=lambda profile: compiler_database(),
        language_resource=lambda culture: (
            b"<SystemRessource><Header><IsFirmwarePart>true</IsFirmwarePart></Header></SystemRessource>"
        ),
    )
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    device = current(project, node_id)
    assert not project.plugin_capabilities(device).supported
    cache.status = lambda: (SimpleNamespace(code=7, supported=True),)
    project.refresh_plugin_product_data()
    assert project.plugin_capabilities(device).supported
    project.setup_plugin(device)
    device = current(project, node_id)
    before = len(project.history())
    original = project.export_plugin_project(device)
    image = Image.read(project.export_plugin_image(device))
    assert image.individual_address == 0x1101
    assert image.resources[0].data[28] == 7
    assert len(project.history()) == before
    assert project.export_plugin_project(device) == original
    from dataclasses import replace

    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui import plugin_files

    target = tmp_path / "panel.sysb"
    panel = plugin_files.PluginFilesPanel()
    monkeypatch.setattr(
        plugin_files,
        "imgui",
        SimpleNamespace(push_id=lambda name: None, pop_id=lambda: None),
    )
    explained: list[str] = []
    rows = SimpleNamespace(
        button=lambda label: label == S.PLUGIN_EXPORT_IMAGE, explain=explained.append
    )
    monkeypatch.setattr(
        plugin_files.file_dialogs,
        "save_file",
        lambda **kwargs: SimpleNamespace(
            ready=lambda: True, result=lambda: str(target)
        ),
    )
    panel.render_files(
        device,
        project,
        replace(rcp.PROVIDER.capabilities(device), project_file_extension=""),
        rows,
    )
    panel.poll(project)
    assert explained == [S.PLUGIN_FILES_IMAGE_HINT.format(extension=".sysb")]
    assert Image.read(target.read_bytes()) == image
    assert len(project.history()) == before
    project.close()
    project._catalog._service.close()


def test_first_generation_export_needs_no_system_texts(tmp_path, monkeypatch):
    from dataclasses import replace

    from packages.vendor.tests.test_rcp_compiler import compiler_database
    from xknxeditor.vendor.rcp.image import Image

    project, node_id = fresh_project(
        tmp_path, monkeypatch, order_number="6136/30M", program="10"
    )
    database = replace(compiler_database(), assembly_name="PDB_6136_30M")

    def language_resource(culture: str) -> bytes:
        raise AssertionError("The first generation has no system texts")

    cache = SimpleNamespace(
        status=lambda: (SimpleNamespace(code=1, supported=True),),
        database=lambda profile: database,
        language_resource=language_resource,
    )
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    project.setup_plugin(current(project, node_id))
    image = Image.read(project.export_plugin_image(current(project, node_id)))
    assert image.resources[0].data[28] == 7
    project.close()
    project._catalog._service.close()


def test_native_fields_and_action_list_share_atomic_undo(tmp_path, monkeypatch):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    project.setup_plugin(current(project, node_id))
    device = current(project, node_id)
    original = project.export_plugin_project(device)
    rows = [
        row for section in rcp.PROVIDER.sections(device) for row in section.parameters
    ]
    value = next(row for row in rows if row.name == "Value")
    assert value.writable
    assert next(row for row in rows if row.name == "@application").choices == (
        ("Unused", "Unused"),
    )
    before = len(project.history())
    project.edit_plugin_parameter(device, value.ref_id, "19")
    assert len(project.history()) == before + 1
    assert (
        project.rcp_panel(current(project, node_id))
        .functions[0]
        .channels[0]
        .settings[0]
        .raw
        == 19
    )
    project.undo()
    assert project.export_plugin_project(current(project, node_id)) == original
    before = len(project.history())
    with pytest.raises(ValueError, match="mask"):
        project.edit_rcp(
            current(project, node_id),
            [
                {"action": "name", "channel": "Device+Channel", "name": "Kitchen"},
                {
                    "action": "parameter",
                    "channel": "Device+Channel",
                    "parameter": "Value",
                    "value": "256",
                },
            ],
        )
    assert len(project.history()) == before
    assert project.export_plugin_project(current(project, node_id)) == original
    project.edit_rcp(
        current(project, node_id),
        [
            {"action": "name", "channel": "Device+Channel", "name": "Kitchen"},
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Value",
                "value": "20",
            },
        ],
    )
    updated = project.export_plugin_project(current(project, node_id))
    project.undo()
    assert project.export_plugin_project(current(project, node_id)) == original
    project.redo()
    assert project.export_plugin_project(current(project, node_id)) == updated
    project.close()
    project._catalog._service.close()


def test_an_action_list_without_a_change_adds_no_step(tmp_path, monkeypatch):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    project.setup_plugin(current(project, node_id))
    raw = (
        project.rcp_panel(current(project, node_id))
        .functions[0]
        .channels[0]
        .settings[0]
        .raw
    )
    before = len(project.history())
    assert (
        project.edit_rcp(
            current(project, node_id),
            [
                {
                    "action": "parameter",
                    "channel": "Device+Channel",
                    "parameter": "Value",
                    "value": str(raw),
                }
            ],
        )
        == []
    )
    assert len(project.history()) == before
    project.close()
    project._catalog._service.close()


def test_a_project_file_is_imported_only_with_its_links(tmp_path, monkeypatch):
    project, node_id = fresh_project(tmp_path, monkeypatch)
    project.setup_plugin(current(project, node_id))
    exported = project.export_plugin_project(current(project, node_id))
    before = len(project.history())
    with pytest.raises(ValueError, match="only with its links"):
        project.import_plugin_project(
            current(project, node_id), exported, group_addresses="none"
        )
    assert len(project.history()) == before
    project.close()
    project._catalog._service.close()


def test_panel_rows_offer_the_tool_files_but_no_json_configuration(
    tmp_path, monkeypatch
):
    from imgui_bundle import imgui

    from editor_gui.plugins.project.messages import S as M
    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui.native_plugin import NativePluginPanel
    from editor_gui.strings import S as AppS
    from xknxeditor.vendor.rcp.cache import ProductStatus

    project, node_id = fresh_project(tmp_path, monkeypatch)
    entries: list[ProductStatus] = []
    database = product_database()
    cache = SimpleNamespace(
        status=lambda: tuple(entries), database=lambda profile: database
    )
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    project.refresh_plugin_product_data()
    buttons: list[str] = []
    texts: list[str] = []
    monkeypatch.setattr(imgui, "button", lambda label: buttons.append(label) or False)
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)

    def render() -> None:
        buttons.clear()
        texts.clear()
        imgui.new_frame()
        imgui.begin("Plugin Config")
        try:
            NativePluginPanel().render(current(project, node_id), project)
        finally:
            imgui.end()
            imgui.end_frame()

    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1200, 800)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        render()
        files = [
            S.PLUGIN_PRODUCT_DOWNLOAD,
            S.PLUGIN_PRODUCT_IMPORT,
            AppS.URL_PROMPT_BROWSE_FOLDER,
        ]
        assert buttons == [*files, S.SMARTTOUCH_BTN_IMPORT_PROJECT]
        assert texts[0] == M.RCP_PRODUCT_DATA_MISSING.format(
            order_number="6136/30M-101"
        )
        assert M.RCP_PRODUCT_FOLDER_HINT in texts
        entries.append(
            ProductStatus(
                7, "6136/30M-101", "PDB_6136_30M_101", "1.0.1.0", "", (), (), 0, 1
            )
        )
        project.refresh_plugin_product_data()
        render()
        assert buttons == [
            *files,
            M.PLUGIN_NATIVE_SETUP,
            S.SMARTTOUCH_BTN_IMPORT_PROJECT,
        ]
        assert S.PLUGIN_PRODUCT_LIST.format(products="6136/30M-101 (1.0.1.0)") in texts
    finally:
        imgui.destroy_context(context)
        project.close()
        project._catalog._service.close()
