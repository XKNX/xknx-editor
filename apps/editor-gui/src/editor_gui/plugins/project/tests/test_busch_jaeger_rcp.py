"""The Busch-Jaeger/ABB SMARTtouch (RCP): read-only view and import of its stored
configuration, on a made-up panel and application."""

from __future__ import annotations

import json
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.busch_jaeger_rcp_support import EXPECTED
from packages.vendor.tests.rcp_fixtures import (
    SWITCH,
    SWITCH_STATUS,
    panel_blob,
    system_b_download,
)
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugin_providers import provider_for
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import (
    application_xml,
    current,
    links,
    rcp_project,
)
from xknxeditor.prod import parse_application_xml
from xknxeditor.proj import export_knxproj, import_knxproj


def test_capabilities_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch)
    device = current(proj, node_id)
    assert provider_for(device) is rcp.PROVIDER
    mapping = proj.plugin_mapping(device)
    assert mapping is not None and mapping.provider == "busch-jaeger-rcp"
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None
    assert capabilities.readable and capabilities.configured and capabilities.supported
    assert not capabilities.preflight
    assert capabilities.programming_error
    assert capabilities.importable_blob == rcp.STORED_BLOB_NAME
    assert capabilities.stored_configuration
    with pytest.raises(ValueError, match="Missing panel parameter key"):
        rcp.PROVIDER.edit(device, "busch-jaeger-rcp:x", "1")
    with pytest.raises(ValueError) as error:
        rcp.PROVIDER.prepare(device, None)
    assert str(error.value) == capabilities.programming_error
    proj.close()


def test_hidden_channels_are_left_out_of_the_tree_and_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.vendor.rcp import PAGES, Channel, Function, Panel

    hidden = Channel("P+C2", "", "", "App_MemoSave", "", True, visible=False)
    control = Channel("P+C1", "Button 1", "", "App_Switch", "Switch", True)
    page = Channel("P", "Page 1", "", "App_Page", "", True, channels=(control, hidden))
    value = Panel((Function(PAGES, "Pages", (page, hidden)),), {}, "")
    monkeypatch.setattr(
        rcp.PROVIDER, "_panel_view", lambda _device, **_kw: (value, None)
    )
    sections = rcp.PROVIDER.sections(None)  # type: ignore[arg-type]
    assert [s.key for s in sections] == ["function:" + PAGES, "P", "P+C1"]
    assert rcp.counts(value)["controls"] == 1
    assert rcp.counts(value)["active_controls"] == 1
    assert rcp.channel_dict(hidden)["visible"] is False


def test_sections_show_pages_controls_and_objects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch)
    device = current(proj, node_id)
    sections = rcp.PROVIDER.sections(device)
    assert [s.section for s in sections if not s.parent_key] == [
        "Basic Settings",
        "Pages",
        "Prod_Time Programs",
    ]
    assert len({s.key for s in sections}) == len(sections)
    page = next(s for s in sections if s.key == "Prod_HomepageButtons+Ch_Page1")
    control = next(
        s for s in sections if s.key == "Prod_HomepageButtons+Ch_Page1+Ch_Control1"
    )
    assert control.parent_key == page.key
    assert page.section == "Page 1: Kitchen"
    assert {p.label: p.value for p in page.parameters}["Text"] == "Kitchen"
    rows = {
        p.label: p for s in sections if s.parent_key == page.key for p in s.parameters
    }
    assert rows["Mode"].value == "Toggle"
    switch = rows["2  Switch"]
    assert switch.value == "1/0/1, 1/0/2  C-WT--  1 Bit"
    assert not switch.writable
    assert switch.group == ""
    assert switch.ref_id == (
        "busch-jaeger-rcp:Prod_HomepageButtons+Ch_Page1+Ch_Control1/object/2"
    )
    assert (
        rows["3  Value"].value == "1/0/3  CRW--I  1 Byte"
    )  # internal address left out
    general = {
        p.label: p.value
        for s in sections
        if s.section == "General"
        for p in s.parameters
    }
    assert general["Start Page"] == "Page 2"
    assert general["Contrast"] == "7"
    assert (
        "Hidden" not in general
        and "Holidays" not in general
        and "Display" not in general
    )
    assert proj.plugin_sections(device, proj.plugin_mapping(device))  # type: ignore[arg-type]
    proj.close()


def test_import_links_the_generic_objects_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch)
    original = proj.device_binary_data(current(proj, node_id), rcp.STORED_BLOB_NAME)
    before = len(proj.history())
    assert proj.import_stored_plugin_config(current(proj, node_id)) == []
    assert len(proj.history()) == before + 1
    device = current(proj, node_id)
    assert links(proj, node_id) == EXPECTED
    assert proj.device_binary_data(device, rcp.STORED_BLOB_NAME) == original
    assert [(row.name, bytes(row.data)) for row in device.binary_data] == [
        (rcp.STORED_BLOB_NAME, original)
    ]
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None and capabilities.stored_configuration
    flags = {co.object_size: co.flags for co in device.com_objects}
    assert flags["1 Bit"].transmit and flags["1 Bit"].update
    assert flags["1 Byte"].read_on_init
    # importing again changes nothing
    assert proj.import_stored_plugin_config(current(proj, node_id)) == []
    assert len(proj.history()) == before + 1
    proj.undo()
    assert links(proj, node_id) == {}
    undone = current(proj, node_id)
    assert [(row.name, bytes(row.data)) for row in undone.binary_data] == [
        (rcp.STORED_BLOB_NAME, original)
    ]
    capabilities = proj.plugin_capabilities(undone)
    assert capabilities is not None and capabilities.stored_configuration
    proj.redo()
    assert links(proj, node_id) == EXPECTED
    proj.close()
    proj.open(tmp_path / "project.xknx")
    assert links(proj, node_id) == EXPECTED
    capabilities = proj.plugin_capabilities(current(proj, node_id))
    assert capabilities is not None and capabilities.stored_configuration
    proj.close()


def test_import_keeps_existing_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch)
    one_bit = next(
        co for co in current(proj, node_id).com_objects if co.object_size == "1 Bit"
    )
    assert one_bit.db_id is not None
    extra = proj.create_group_address("2/0/0", "Extra")
    assert extra is not None
    proj.link_com_object_to_ga(one_bit.db_id, extra)
    before = links(proj, node_id)
    proj.import_stored_plugin_config(current(proj, node_id))
    assert before["1 Bit"] <= links(proj, node_id)["1 Bit"]
    after = links(proj, node_id)
    proj.undo()
    assert links(proj, node_id) == before
    proj.redo()
    assert links(proj, node_id) == after
    proj.close()


def test_missing_group_addresses_are_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch, addresses=False)
    before = len(proj.history())
    with pytest.raises(ValueError, match="missing from the project: 1/0/1, 1/0/2"):
        proj.import_stored_plugin_config(current(proj, node_id))
    assert len(proj.history()) == before
    proj.close()


def test_application_without_a_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch, sizes={1: "1 Bit"})
    device = current(proj, node_id)
    with pytest.raises(ValueError, match="no group object of size 1 Byte"):
        proj.import_stored_plugin_config(device)
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None
    assert not capabilities.readable
    assert "1 Byte" in (capabilities.programming_error or "")
    proj.close()


def test_damaged_and_duplicate_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = rcp_project(tmp_path, monkeypatch)
    proj.persist_device_blob(
        current(proj, node_id), rcp.STORED_BLOB_NAME, b"RCPX\x02\x00\x00\x00PK"
    )
    device = current(proj, node_id)
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None
    assert not capabilities.readable and capabilities.importable_blob is None
    assert rcp.PROVIDER.sections(device) == []
    with pytest.raises(ValueError, match="damaged"):
        rcp.panel(device)
    with pytest.raises(ValueError):
        rcp.PROVIDER.decode(device, b"{not json")
    proj.close()


def test_device_without_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = parse_application_xml(application_xml(), "M-0007")[0]
    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "SMARTtouch", app)
    assert node_id is not None
    device = current(proj, node_id)
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None
    assert not capabilities.configured and not capabilities.readable
    with pytest.raises(ValueError, match="no recognized order number"):
        rcp.PROVIDER.setup(device)
    with pytest.raises(ValueError, match="no RCP configuration"):
        rcp.panel(device)
    proj.close()


def test_stored_panel_is_read_once() -> None:
    data = panel_blob()
    assert rcp.stored_panel(data) is rcp.stored_panel(data)
    with pytest.raises(rcp.RcpError):
        rcp.stored_panel(b"nothing")
    with pytest.raises(rcp.RcpError):
        rcp.stored_panel(b"nothing")  # the failure is cached too
    for n in range(6):
        with pytest.raises(rcp.RcpError):
            rcp.stored_panel(bytes([n]))


def test_mcp_helpers() -> None:
    panel = rcp.stored_panel(panel_blob())
    assert rcp.counts(panel) == {
        "pages": 2,
        "active_pages": 1,
        "controls": 3,
        "active_controls": 1,
        "objects": 5,
        "links": 5,
        "group_addresses": 4,
    }
    page: dict[str, Any] = rcp.channel_dict(panel.pages[0], settings=True)
    assert page["settings"][0] == {
        "key": "Par_ButtonText",
        "label": "Text",
        "value": "Kitchen",
        "raw": "",
        "kind": "text",
        "visible": True,
    }
    control = page["channels"][0]
    assert control["symbols"] == [{"label": "Symbol", "number": 17}]
    assert control["objects"][0]["links"][0] == {
        "group_address": "1/0/1",
        "name": "Light",
        "sending": True,
        "internal": False,
    }
    assert "settings" not in rcp.channel_dict(panel.pages[0])
    general = rcp.channel_dict(panel.functions[0].channels[0], settings=True)
    assert len(general["settings"][2]["settings"]) == 2
    assert rcp.compare_links(
        panel, {"1 Bit": {SWITCH, SWITCH_STATUS, 99}, "4 Bit": set()}
    ) == [
        {
            "size": "1 Bit",
            "panel": 3,
            "device": 3,
            "missing": ["1/2/3"],
            "extra": ["0/0/99"],
        },
        {"size": "1 Byte", "panel": 1, "device": 0, "missing": ["1/0/3"], "extra": []},
    ]


def test_import_export_contains_only_original_binary_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, nid = rcp_project(tmp_path, monkeypatch)
    original = proj.device_binary_data(current(proj, nid), rcp.STORED_BLOB_NAME)
    proj.import_stored_plugin_config(current(proj, nid))
    proj.close()
    output = tmp_path / "panel.knxproj"
    export_knxproj(
        tmp_path / "project.xknx",
        output,
        schema="23",
        binary_data_transform=binary_data_for_export,
    )
    with zipfile.ZipFile(output) as archive:
        assert not any(b"RcpPanel" in archive.read(name) for name in archive.namelist())
        assert original in [archive.read(name) for name in archive.namelist()]
    import_knxproj(output, tmp_path / "imported.xknx")
    proj.open(tmp_path / "imported.xknx")
    device = proj.devices[0]
    assert [(row.name, bytes(row.data)) for row in device.binary_data] == [
        (rcp.STORED_BLOB_NAME, original)
    ]
    assert {
        size: {address for address, _sending in linked}
        for size, linked in links(proj, device.node_id).items()
    } == {
        size: {address for address, _sending in linked}
        for size, linked in EXPECTED.items()
    }
    proj.close()


def test_unknown_linked_object_size_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, nid = rcp_project(tmp_path, monkeypatch)
    original = rcp.panel(current(proj, nid))
    function = original.functions[0]
    channel = function.channels[0]
    unknown = replace(channel.objects[0], object_type=0)
    value = replace(
        original,
        functions=(
            replace(function, channels=(replace(channel, objects=(unknown,)),)),
            *original.functions[1:],
        ),
    )
    monkeypatch.setattr(rcp, "panel", lambda device: value)
    check = proj.rcp_link_check(current(proj, nid))
    assert check[-1] == {
        "size": None,
        "panel": 1,
        "device": 0,
        "missing": ["1/2/3"],
        "extra": [],
        "objects": [1],
    }
    before = len(proj.history())
    with pytest.raises(ValueError, match="no known size: 1"):
        proj.import_stored_plugin_config(current(proj, nid))
    assert len(proj.history()) == before
    proj.close()


def test_import_does_not_replace_the_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.vendor.rcp import project_stream

    proj, nid = rcp_project(tmp_path, monkeypatch)
    device = current(proj, nid)
    original = proj.device_binary_data(device, rcp.STORED_BLOB_NAME)
    assert original is not None
    changed = system_b_download(project_stream(original), sysb=b"changed")
    before = len(proj.history())
    with pytest.raises(ValueError, match="project file"):
        proj.import_plugin_config(device, changed)
    exported = proj.export_plugin_config(device)
    assert json.loads(exported)["start_page"] == "Page 2"
    with pytest.raises(ValueError, match="project file"):
        proj.import_plugin_config(device, exported)
    assert len(proj.history()) == before
    assert [(row.name, bytes(row.data)) for row in current(proj, nid).binary_data] == [
        (rcp.STORED_BLOB_NAME, original)
    ]
    proj.close()


def test_system_b_blob_does_not_claim_other_devices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.tests.powertool_support import native_project

    proj, nid = native_project(tmp_path, monkeypatch)
    device = current(proj, nid)
    device.app = None
    proj.persist_device_blob(device, rcp.STORED_BLOB_NAME, panel_blob())
    device = current(proj, nid)
    device.app = None
    device.binary_data = [
        row for row in device.binary_data if row.name == rcp.STORED_BLOB_NAME
    ]
    assert provider_for(device) is None
    proj.close()
