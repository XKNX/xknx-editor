"""Raw panel file exchange, profile validation and full link replacement."""

from collections import OrderedDict
from types import SimpleNamespace

import pytest

from editor_gui.plugin_providers import busch_jaeger_rcp as rcp
from editor_gui.plugins.project.tests.test_busch_jaeger_rcp import (
    EXPECTED,
    current,
    links,
    rcp_project,
)
from editor_gui.plugins.project.ui.plugin_files import PluginFilesPanel
from packages.vendor.tests.rcp_fixtures import (
    NIGHT,
    SWITCH,
    SWITCH_STATUS,
    document,
    panel_root,
    system_b_download,
)
from xknxeditor.vendor.powertool.nrbf import Record, write_document
from xknxeditor.vendor.rcp import project as rcp_project_module
from xknxeditor.vendor.rcp import reader as rcp_reader
from xknxeditor.vendor.rcp.project import Project, packaged


def raw_project(code: int = 9) -> bytes:
    root = panel_root()
    root.members.update(version=3, code=code)
    root.library = f"PDB_{'6136' if code == 9 else '6936'}_100C_101, Version=1.0.2.0, Culture=neutral, PublicKeyToken=null"
    graph = document(root)
    graph.libraries[2] = root.library
    return write_document(graph)


def exchange_project(tmp_path, monkeypatch, service=None):
    proj, nid = rcp_project(tmp_path, monkeypatch, service)
    proj.persist_device_blob(
        current(proj, nid), rcp.STORED_BLOB_NAME, system_b_download(raw_project())
    )
    return proj, nid


def test_importing_a_project_file_and_showing_it_reads_it_once(tmp_path, monkeypatch):
    project, nid = exchange_project(tmp_path, monkeypatch)
    opened: list[bytes] = []

    class Counted(Project):
        def __init__(self, data: bytes) -> None:
            opened.append(data)
            super().__init__(data)

    monkeypatch.setattr(rcp, "Project", Counted)
    monkeypatch.setattr(rcp, "_CACHE", OrderedDict())
    monkeypatch.setattr(rcp, "_PROFILES", OrderedDict())
    incoming = raw_project()
    project.import_plugin_project(current(project, nid), incoming)
    device = current(project, nid)
    assert project.plugin_capabilities(device) is not None
    assert project.rcp_panel(device).functions
    assert sum(data in (incoming, packaged(incoming)) for data in opened) == 1
    project.close()
    project._catalog._service.close()


@pytest.mark.parametrize("operation", ["export", "mcp_export", "sections"])
def test_reading_a_stored_project_parses_it_once(tmp_path, monkeypatch, operation):
    project, nid = exchange_project(tmp_path, monkeypatch)
    raw = raw_project() + b"\0" * 32
    project.persist_device_blob(
        current(project, nid), rcp.STORED_BLOB_NAME, system_b_download(raw)
    )
    device = current(project, nid)
    reads = []

    def count_read(data, *args):
        reads.append(data.rstrip(b"\0"))
        return real_read(data, *args)

    real_read = rcp_project_module.read_document
    monkeypatch.setattr(rcp_project_module, "read_document", count_read)
    monkeypatch.setattr(rcp_reader, "read_document", count_read)
    monkeypatch.setattr(rcp, "_CACHE", OrderedDict())
    monkeypatch.setattr(rcp, "_PROFILES", OrderedDict())
    from xknxeditor.vendor.rcp.cache import ProductCache

    monkeypatch.setattr(
        rcp.PROVIDER, "_cache", lambda: ProductCache(tmp_path / "products")
    )
    if operation in ("export", "mcp_export"):
        require_readable = operation == "mcp_export"
        assert (
            project.export_plugin_project(device, require_readable=require_readable)
            == raw
        )
        assert reads == [raw.rstrip(b"\0")]
        reads.clear()
        assert (
            project.export_plugin_project(device, require_readable=require_readable)
            == raw
        )
        assert reads == []
    else:
        mapping = project.plugin_mapping(device)
        assert mapping is not None
        assert project.plugin_sections(device, mapping)
        assert reads == [raw.rstrip(b"\0")]
    project.close()
    project._catalog._service.close()


def test_raw_project_export_preserves_a_panel_that_cannot_be_displayed(
    tmp_path, monkeypatch
):
    project, nid = exchange_project(tmp_path, monkeypatch)
    graph = Project(raw_project()).document
    root = graph.resolve(graph.root)
    assert isinstance(root, Record)
    names = graph.resolve(root.members["channelNameList"])
    assert isinstance(names, Record)
    entries = graph.resolve(names.members["ar"])
    assert isinstance(entries, Record)
    entries.members["_size"] = -1
    raw = write_document(graph)
    project.persist_device_blob(
        current(project, nid), rcp.STORED_BLOB_NAME, system_b_download(raw)
    )
    device = current(project, nid)

    assert project.export_plugin_project(device) == raw
    with pytest.raises(ValueError):
        project.export_plugin_project(device, require_readable=True)
    project.close()
    project._catalog._service.close()


def test_project_file_replaces_links_and_sending_role_atomically(tmp_path, monkeypatch):
    project, nid = exchange_project(tmp_path, monkeypatch)
    project.import_stored_plugin_config(current(project, nid))
    before = project.device_binary_data(current(project, nid), rcp.STORED_BLOB_NAME)
    assert links(project, nid) == EXPECTED
    incoming = Project(raw_project())
    for value in incoming.document.objects.values():
        if not isinstance(value, Record):
            continue
        if (
            value.type_name.endswith(".Action")
            and value.members.get("groupAddress") == SWITCH_STATUS
        ):
            value.members["groupAddress"] = NIGHT
        if value.type_name.endswith(".Association"):
            action = incoming.document.resolve(value.members["action"])
            assert isinstance(action, Record)
            if action.members["groupAddress"] in (SWITCH, SWITCH_STATUS):
                value.members["send"] = action.members["groupAddress"] == SWITCH_STATUS
    size = len(project.history())
    lost = project.import_plugin_project(current(project, nid), incoming.stream())
    assert len(project.history()) == size + 1
    assert any(link["address"] == "1/0/2" for link in lost)
    assert all(address != SWITCH_STATUS for address, _ in links(project, nid)["1 Bit"])
    assert (SWITCH, False) in links(project, nid)["1 Bit"]
    assert project.export_plugin_project(current(project, nid)) == incoming.stream()
    project.undo()
    assert (
        project.device_binary_data(current(project, nid), rcp.STORED_BLOB_NAME)
        == before
    )
    assert links(project, nid) == EXPECTED
    project.redo()
    assert project.export_plugin_project(current(project, nid)) == incoming.stream()
    project.close()
    project._catalog._service.close()


def test_empty_links_replace_existing_links(tmp_path, monkeypatch):
    project, nid = exchange_project(tmp_path, monkeypatch)
    project.import_stored_plugin_config(current(project, nid))
    incoming = Project(raw_project())
    for value in incoming.document.objects.values():
        if isinstance(value, Record) and value.type_name.endswith(
            ".CommunicationObject"
        ):
            value.members["associations"] = None
    project.import_plugin_project(current(project, nid), incoming.stream())
    assert links(project, nid) == {}
    project.undo()
    assert links(project, nid) == EXPECTED
    project.close()
    project._catalog._service.close()


def test_wrong_profile_or_damaged_file_changes_nothing(tmp_path, monkeypatch):
    project, nid = exchange_project(tmp_path, monkeypatch)
    before = len(project.history())
    for data in (raw_project(12), b"broken"):
        with pytest.raises(ValueError):
            project.import_plugin_project(current(project, nid), data)
    assert len(project.history()) == before
    assert project.export_plugin_project(current(project, nid)) == raw_project()
    project.close()
    project._catalog._service.close()


def test_file_dialogs_use_the_service_and_preserve_bytes(tmp_path, monkeypatch):
    project, nid = exchange_project(tmp_path, monkeypatch)
    panel = PluginFilesPanel()
    source = tmp_path / "source.rcp"
    source.write_bytes(raw_project())
    panel._target = project.generation, nid
    panel._operation = "project"
    panel._open = SimpleNamespace(ready=lambda: True, result=lambda: [str(source)])
    panel.poll(project)
    assert not panel._errors
    target = tmp_path / "target.rcp"
    panel._save_target = project.generation, nid
    panel._data = project.export_plugin_project(current(project, nid))
    panel._save = SimpleNamespace(ready=lambda: True, result=lambda: str(target))
    panel.poll(project)
    assert target.read_bytes() == source.read_bytes()
    project.close()
    project._catalog._service.close()


def test_file_dialog_ignores_another_project_generation(tmp_path, monkeypatch):
    project, nid = exchange_project(tmp_path, monkeypatch)
    panel = PluginFilesPanel()
    panel._target = project.generation - 1, nid
    panel._operation = "project"
    panel._open = SimpleNamespace(
        ready=lambda: True, result=lambda: [str(tmp_path / "absent.rcp")]
    )
    before = len(project.history())
    panel.poll(project)
    assert not panel._errors
    assert len(project.history()) == before
    project.close()
    project._catalog._service.close()


@pytest.mark.parametrize("manufacturer", ["0002", "0007"])
@pytest.mark.parametrize(
    "application", ["6136-10", "6136-22", "6136-30", "6936-10", "6936-22", "6936-30"]
)
def test_main_applications_select_the_rcp_provider(manufacturer, application):
    from editor_gui.plugin_params import mapping_for

    mapping = mapping_for(f"M-{manufacturer}_A-{application}-0000")
    assert mapping is not None and mapping.provider == rcp.PROVIDER.id


def test_pei_and_newer_touch_applications_are_not_rcp():
    from editor_gui.plugin_params import mapping_for

    for revision in ("13", "31", "32", "33", "76"):
        mapping = mapping_for(f"M-0007_A-6136-{revision}-0000")
        assert mapping is None or mapping.provider != rcp.PROVIDER.id
