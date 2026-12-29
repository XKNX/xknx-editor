"""The data of configuration plug-ins in a copy of a device, however it is made: what is copied,
what becomes the copy's own (its address, its id, its group addresses) and what is told to be
missing, in one undo step."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.device_config_copy_paste_support import (
    _add,
    _project,
)
from editor_gui.plugins.project.tests.gc16_support import NAME as GC16
from editor_gui.plugins.project.tests.gc16_support import SECOND, gateway
from editor_gui.plugins.project.tests.gira_smartsensor_support import _link, app, config
from editor_gui.plugins.project.tests.rcp_groups_support import configured
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from packages.vendor.tests.rcp_groups_support import actions
from packages.vendor.tests.siemens_generic_download_support import (
    APPLICATION,
    DESCRIPTION_ID,
    description_xml,
    setup_id,
)
from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugin_providers import gira_lkext as lkext
from xknxeditor.app.plugin_providers import provider_for
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyOptions
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.service import DeviceProduct, ProjectService
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import not_copied_text
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import (
    links,
    rcp_project,
)
from xknxeditor.app.plugins.project.tests.carel_support import carel, imported
from xknxeditor.app.plugins.project.tests.gira_smartsensor_support import model, sensor
from xknxeditor.app.plugins.project.tests.powertool_support import native_project
from xknxeditor.app.plugins.project.tests.several_devices_support import (
    count_full_reads,
    devices_state,
    reopened_state,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import synthetic
from xknxeditor.dali.backup_store import dump_backup_store, load_backup_store
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.model import DaliBusState, EcgAssignment, EcgState
from xknxeditor.dali.project_persistence import merge_commissioning_blob
from xknxeditor.prod import parse_application_xml
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions
from xknxeditor.proj.models import Device as DeviceRow
from xknxeditor.vendor.carel.blob import BLOB_NAME as CAREL
from xknxeditor.vendor.lkext.blob import read_blob
from xknxeditor.vendor.powertool.model import BLOB_NAME as POWERTOOL
from xknxeditor.vendor.powertool.project_blob import PLUGIN_BLOB_NAME
from xknxeditor.vendor.rcp.project import Project
from xknxeditor.vendor.siemens_generic import parse_settings
from xknxeditor.vendor.siemens_generic.configuration import downloaded_config
from xknxeditor.vendor.smarttouch.blob import BLOB_NAME as SMARTTOUCH
from xknxeditor.vendor.triton import (
    DeviceType,
    default_device,
    from_json_bytes,
    to_json_bytes,
)

__all__ = ["app", "carel", "config", "gateway", "synthetic"]

Lost = list[tuple[str, str]]


def _entries(proj: ProjectService, node_id: int) -> dict[str, tuple[bytes, str, bool]]:
    """The stored plug-in data by name: data, reference and "do not copy"."""
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, node_id)
    assert row is not None
    return {r.name: (bytes(r.data), r.ref_id, r.do_not_copy) for r in row.binary_data}


def _data(proj: ProjectService, node_id: int, name: str) -> bytes:
    return _entries(proj, node_id)[name][0]


def _store(
    proj: ProjectService,
    node_id: int,
    name: str,
    data: bytes,
    ref_id: str = "",
    do_not_copy: bool = False,
) -> None:
    assert proj._pid is not None
    proj._svc.upsert_device_binary_data(
        proj._pid, node_id, name, data, ref_id=ref_id, do_not_copy=do_not_copy
    )
    proj._bump()


def _told() -> tuple[Lost, Callable[[str, str], None]]:
    lost: Lost = []
    return lost, lambda device, what: lost.append((device, what))


def _duplicate(proj: ProjectService, source: int, lost: Any) -> int:
    (copy,) = proj.clone_device(source, on_lost=lost)
    return copy


def _paste(proj: ProjectService, source: int, lost: Any) -> int:
    segment = proj.device_segments()[source]
    target = PasteTarget("segment", segment)
    (copy,) = proj.paste("device", [source], target, PasteOptions(), on_lost=lost)
    return copy


def _extended(proj: ProjectService, source: int, lost: Any) -> int:
    (copy,) = proj.extended_copy([source], ExtendedCopyOptions(), on_lost=lost)
    return copy


WAYS = pytest.mark.parametrize("copy_device", [_duplicate, _paste, _extended])


@WAYS
def test_a_copy_has_the_plug_in_data_in_one_undo_step(
    tmp_path: Path, copy_device: Callable[..., int]
) -> None:
    proj, cat = _project(tmp_path)
    source = _add(proj, cat, "Source")
    _store(proj, source, "Store", b"\x00\x01")
    # Its content is in the application.
    _store(proj, source, "Default", b"", ref_id="M-0008_A-1_BD-1")
    _store(proj, source, "Secret", b"serial", do_not_copy=True)
    steps = len(proj.history())
    lost, on_lost = _told()

    copy = copy_device(proj, source, on_lost)

    wanted = {
        "Store": (b"\x00\x01", "", False),
        "Default": (b"", "M-0008_A-1_BD-1", False),
    }
    assert _entries(proj, copy) == wanted
    assert lost == [("1.1.1 Source", "Plugin data Secret")]
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert proj.find_device_by_node_id(copy) is None
    assert set(_entries(proj, source)) == {"Store", "Default", "Secret"}
    proj.redo()
    assert _entries(proj, copy) == wanted


def test_a_copy_without_parameters_has_no_plug_in_data(tmp_path: Path) -> None:
    proj, cat = _project(tmp_path)
    source = _add(proj, cat, "Source")
    _store(proj, source, "Store", b"1")
    (copy,) = proj.clone_device(source, include_params=False)
    assert _entries(proj, copy) == {}


def test_a_replacement_has_the_plug_in_data_of_the_template(tmp_path: Path) -> None:
    proj, cat = _project(tmp_path)
    old, template = _add(proj, cat, "Old"), _add(proj, cat, "Template")
    _store(proj, old, "Store", b"old")
    _store(proj, template, "Store", b"template")
    _store(proj, template, "Secret", b"serial", do_not_copy=True)
    steps = len(proj.history())
    _, errors = _plugin(proj).tools_replace_device(old, template)
    assert errors == ["Plugin data Secret"]
    assert len(proj.history()) == steps + 1
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _entries(proj, new) == {"Store": (b"template", "", False)}
    proj.undo()
    assert _entries(proj, old) == {"Store": (b"old", "", False)}


def test_a_pasted_configuration_replaces_the_plug_in_data(tmp_path: Path) -> None:
    proj, cat = _project(tmp_path)
    source, target = _add(proj, cat, "Source"), _add(proj, cat, "Target")
    _store(proj, source, "Store", b"source")
    _store(proj, source, "Secret", b"serial of the source", do_not_copy=True)
    before = {
        "Store": (b"target", "", False),
        "Other": (b"only here", "", False),
        "Secret": (b"serial of the target", "", True),
    }
    for name, entry in before.items():
        _store(proj, target, name, *entry)
    clip = proj.copy_device_config(source)
    assert clip is not None
    steps = len(proj.history())
    lost, on_lost = _told()

    assert proj.paste_device_config(target, clip, include_params=False)[0]
    assert _entries(proj, target) == before
    assert proj.paste_device_config(target, clip, on_lost=on_lost)[0]

    after = {"Store": (b"source", "", False), "Secret": before["Secret"]}
    assert _entries(proj, target) == after
    assert lost == [("1.1.1 Source", "Plugin data Secret")]
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert _entries(proj, target) == before
    proj.redo()
    assert _entries(proj, target) == after
    # Nothing is left to change.
    assert proj.paste_device_config(target, clip)[0]
    assert len(proj.history()) == steps + 1


def test_several_targets_get_the_plug_in_data_in_one_undo_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, cat = _project(tmp_path)
    source, first, second = (_add(proj, cat, name) for name in ("Source", "A", "B"))
    _store(proj, source, "Store", b"source")
    _store(proj, source, "Secret", b"serial", do_not_copy=True)
    _store(proj, first, "Store", b"first")
    told: list[str] = []
    plugin: Any = object.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        project=proj, tell_refused=told.append, run_short=None
    )
    plugin._device_config_clipboard = proj.copy_device_config(source)
    plugin._paste_config_targets = lambda _node: [first, second]
    steps = len(proj.history())
    assert len(proj.devices) == 3
    reads = count_full_reads(proj, monkeypatch)

    plugin._on_paste_config(first, True, True)
    # Only the targets are built again, with the new data.
    assert [
        proj.device_binary_data(device, "Store")
        for device in sorted(proj.devices, key=lambda d: d.node_id)
    ] == [b"source"] * 3
    assert reads == []
    assert _data(proj, first, "Store") == _data(proj, second, "Store") == b"source"
    assert len(proj.history()) == steps + 1
    (message,) = told
    assert message.count("Plugin data Secret") == 1
    assert "A" in message and "B" in message
    proj.undo()
    assert _data(proj, first, "Store") == b"first"
    assert _entries(proj, second) == {}


def test_a_configuration_copied_before_its_device_changed_is_pasted(
    tmp_path: Path,
) -> None:
    proj, cat = _project(tmp_path)
    source, target = _add(proj, cat, "Source"), _add(proj, cat, "Target")
    _store(proj, source, "Store", b"copied")
    clip = proj.copy_device_config(source)
    assert clip is not None
    _store(proj, source, "Store", b"changed since")
    proj.remove_device(source)
    assert proj.paste_device_config(target, clip)[0]
    assert _entries(proj, target) == {"Store": (b"copied", "", False)}


def test_a_source_without_plug_in_data_leaves_that_of_the_target(
    tmp_path: Path,
) -> None:
    proj, cat = _project(tmp_path)
    source, target = _add(proj, cat, "Source"), _add(proj, cat, "Target")
    _store(proj, target, "Store", b"target")
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip)[0]
    assert _entries(proj, target) == {"Store": (b"target", "", False)}


def test_the_plug_in_data_of_many_devices_is_read_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, cat = _project(tmp_path)
    source = _add(proj, cat, "Source")
    _store(proj, source, "Store", b"1")
    segment = proj.device_segments()[source]
    read: list[int] = []
    plugin_data = proj.plugin_data
    monkeypatch.setattr(
        proj, "plugin_data", lambda node: read.append(node) or plugin_data(node)
    )
    built: list[Any] = []
    build = proj._build_device
    monkeypatch.setattr(
        proj, "_build_device", lambda row: built.append(row) or build(row)
    )
    options = PasteOptions(count=4)
    copies = proj.paste("device", [source], PasteTarget("segment", segment), options)
    assert len(copies) == 4
    assert all(_data(proj, copy, "Store") == b"1" for copy in copies)
    assert read == [source]
    assert built == []


# -- DALI ----------------------------------------------------------------------------------------


def _commission(proj: ProjectService, node_id: int) -> None:
    """The gateway found a control gear on its line and gave it to group 1."""
    store = load_backup_store(_data(proj, node_id, GC16))
    store.can_restore = True
    gear, planned = store.devecgs[3], store.ecgs[5]
    gear.type, gear.long_address, gear.short_address = 6, 0xABCDEF, 5
    planned.type, planned.short_address, planned.flags = 6, 3, 4
    planned.groupindex, planned.description = 1, "Lamp"
    _store(proj, node_id, GC16, dump_backup_store(store))


@WAYS
def test_a_copy_of_a_dali_gateway_has_no_dali_devices(
    gateway: tuple[ProjectService, int], copy_device: Callable[..., int]
) -> None:
    proj, node = gateway
    _commission(proj, node)
    source = _data(proj, node, GC16)
    lost, on_lost = _told()

    copy = copy_device(proj, node, on_lost)

    assert lost == [("1.1.1 Gateway", S.COPY_LOST_DALI_DEVICES)]
    device = proj.find_device_by_node_id(copy)
    assert device is not None and device.individual_address
    store = load_backup_store(_data(proj, copy, GC16))
    assert store.individual_address == device.individual_address
    assert not store.can_restore
    assert all(gear.type == -1 for gear in store.devecgs)
    assert b"ABCDEF".decode().encode("utf-16-le") not in _data(proj, copy, GC16)
    assert all((e.short_address, e.flags) == (255, 0) for e in store.ecgs)
    # What was planned stays.
    lamp = store.ecgs[5]
    assert (lamp.type, lamp.groupindex, lamp.description) == (6, 1, "Lamp")
    assert store.groups[1].description == "Hall"
    assert store.templates[0].mode == "Enabled"
    assert SECOND in _entries(proj, copy)
    assert _data(proj, node, GC16) == source


def test_a_dali_gateway_keeps_its_own_data_when_a_configuration_is_pasted(
    gateway: tuple[ProjectService, int],
) -> None:
    proj, node = gateway
    (target,) = proj.clone_device(node)
    _commission(proj, target)
    own = _entries(proj, target)
    clip = proj.copy_device_config(node)
    assert clip is not None
    lost, on_lost = _told()
    assert proj.paste_device_config(target, clip, on_lost=on_lost)[0]
    assert _entries(proj, target) == own
    assert lost == [
        ("1.1.1 Gateway", f"Plugin data {GC16}"),
        ("1.1.1 Gateway", f"Plugin data {SECOND}"),
    ]


def test_the_first_scan_of_a_copied_gateway_keeps_its_assignments(
    gateway: tuple[ProjectService, int],
) -> None:
    """The gateway behind the copy may have been commissioned with other tools."""
    proj, node = gateway
    _commission(proj, node)
    (copy,) = proj.clone_device(node)
    state = DaliBusState(
        channel=0,
        ecgs=[
            EcgState(
                slot=slot,
                present=True,
                ecg_type=6,
                group_index=1,
                ets_ecg_index=index,
                long_address=0x1000 + slot,
            )
            for slot, index in ((3, 5), (4, 6))
        ],
        groups=[],
    )
    saved = merge_commissioning_blob(
        existing=_data(proj, copy, GC16),
        state=state,
        assignments=[EcgAssignment(3, 5, 0)],
        scenes=[],
        individual_address="1.1.2",
    )
    store = load_backup_store(saved)
    assert [(e.short_address, e.groupindex) for e in store.ecgs[5:7]] == [
        (3, 0),
        (4, 1),
    ]
    # Nothing is taken back by a later download.
    assert compile_configuration(saved).assignments == (
        EcgAssignment(3, 5, 0),
        EcgAssignment(4, 6, 1),
    )


@pytest.mark.parametrize("name", ["BLOB_PARA", "Dali2DcaBinaryData"])
def test_found_devices_of_a_siemens_gateway_are_not_copied(
    tmp_path: Path, name: str
) -> None:
    proj, cat = _project(tmp_path)
    source, target = _add(proj, cat, "Source"), _add(proj, cat, "Target")
    _store(proj, source, name, b"found")
    lost, on_lost = _told()
    (copy,) = proj.clone_device(source, on_lost=on_lost)
    assert _entries(proj, copy) == {}
    assert lost == [("1.1.1 Source", f"Plugin data {name}")]
    clip = proj.copy_device_config(target)
    assert clip is not None
    # Those of the device pasted onto stay too.
    assert proj.paste_device_config(source, clip)[0]
    assert _data(proj, source, name) == b"found"


def test_dali_data_that_cannot_be_read_is_not_copied(tmp_path: Path) -> None:
    proj, cat = _project(tmp_path)
    source = _add(proj, cat, "Source")
    _store(proj, source, GC16, b"no XML")
    lost, on_lost = _told()
    (copy,) = proj.clone_device(source, on_lost=on_lost)
    assert _entries(proj, copy) == {}
    assert lost == [("1.1.1 Source", f"Plugin data {GC16}")]


# -- displays ------------------------------------------------------------------------------------


def test_the_display_of_a_copy_has_its_address(tmp_path: Path) -> None:
    proj, cat = _project(tmp_path)
    source = _add(proj, cat, "Source")
    display = default_device(next(iter(DeviceType)), "Hall", "1.1.77")
    _store(proj, source, "TritonLcd-Config", to_json_bytes(display))
    (copy,) = proj.clone_device(source)
    device = proj.find_device_by_node_id(copy)
    assert device is not None and device.individual_address
    copied = from_json_bytes(_data(proj, copy, "TritonLcd-Config"))
    assert copied.physical_address == device.individual_address != "1.1.77"
    assert copied.name == "Hall"


@pytest.mark.usefixtures("config")
def test_the_configuration_of_a_smartsensor_gets_the_id_of_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any
) -> None:
    proj, node = sensor(tmp_path, monkeypatch, app)
    device = proj.find_device_by_node_id(node)
    assert device is not None
    proj.setup_plugin(device)
    number = model(proj, node).objects()[0].number
    _link(proj, node, number, "1/2/3")
    steps = len(proj.history())

    (linked,) = proj.clone_device(node, include_links=True)
    (plain,) = proj.clone_device(node)

    assert len(proj.history()) == steps + 2
    for copy, wanted in ((linked, ((0x0A03, True),)), (plain, ())):
        blob = read_blob(_data(proj, copy, lkext.BLOB_NAME))
        assert blob.device_id == 0x60000 + copy
        assert dict(blob.info or ())["BlobFile"] == f"SmartSensor{blob.device_id}.blob"
        current = proj.find_device_by_node_id(copy)
        assert current is not None
        values = {p.ref_id: p.value for p in current.parameter_instance_refs}
        assert str(blob.device_id) in values.values()
        assert proj._pid is not None
        row = proj._svc.row(proj._pid, DeviceRow, copy)
        assert row is not None
        exported = binary_data_for_export(row).get(lkext.BLOB_NAME)
        stream = read_blob(exported or _data(proj, copy, lkext.BLOB_NAME)).stream
        assert stream is not None
        obj = next(o for o in lkext.Model.read(stream).objects() if o.number == number)
        assert obj.links == wanted
        assert len(model(proj, copy).objects()) == len(model(proj, node).objects())

    # The id of the device pasted onto stays.
    clip = proj.copy_device_config(node)
    assert clip is not None
    assert proj.paste_device_config(plain, clip)[0]
    assert read_blob(_data(proj, plain, lkext.BLOB_NAME)).device_id == 0x60000 + plain


@pytest.mark.usefixtures("config")
def test_the_objects_of_a_smartsensor_have_the_flags_in_its_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any
) -> None:
    proj, node = sensor(tmp_path, monkeypatch, app)
    device = proj.find_device_by_node_id(node)
    assert device is not None
    proj.setup_plugin(device)
    (copy,) = proj.clone_device(node, include_objects=False)
    shown = [
        {co.id: (co.flags, co.name) for co in found.com_objects}
        for n in (node, copy)
        if (found := proj.find_device_by_node_id(n)) is not None
    ]
    assert shown[0] == shown[1]


# -- Siemens Generic Plug-in ---------------------------------------------------------------------


@pytest.fixture
def siemens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A project with two devices of a made-up application of the Generic Plug-in, whose group
    object the plug-in chooses, and the way to add more of them."""
    app_id = "M-0001_A-9821-01-0000"
    parameter = f"{app_id}_P-1"
    static = (
        f'<ParameterTypes><ParameterType Id="{app_id}_PT-1" Name="n"><TypeNumber '
        'SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255"/>'
        f'</ParameterType></ParameterTypes><Parameters><Parameter Id="{parameter}" '
        f'Name="p" ParameterType="{app_id}_PT-1" Text="p" Value="0" Access="None"/>'
        f'</Parameters><ParameterRefs><ParameterRef Id="{parameter}_R-1" '
        f'RefId="{parameter}"/></ParameterRefs><ComObjectTable>'
    )
    extension = (
        '<Extension EtsUiPlugin="{F31F098B-BCB7-469A-AF01-3B44AB8242CD}">'
        f'<Baggage RefId="{DESCRIPTION_ID}"/><Baggage RefId="{setup_id(None)}"/>'
        "</Extension></Static><Dynamic><ChannelIndependentBlock>"
        f'<ParameterBlock Id="{app_id}_PB-1" Text="G">'
        f'<ParameterRefRef RefId="{parameter}_R-1"/>'
        f'<choose ParamRefId="{parameter}_R-1"><when test="1">'
        f'<ComObjectRefRef RefId="{app_id}_O-0_R-1"/></when></choose>'
        "</ParameterBlock></ChannelIndependentBlock></Dynamic>"
    )
    xml = (
        APPLICATION.decode()
        .replace("<ComObjectTable>", static)
        .replace("</Static>", extension)
    )
    application = parse_application_xml(xml.encode(), "M-0001")[0]
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    monkeypatch.setattr(proj, "_resolve_app", lambda *_args: application)
    monkeypatch.setattr(proj, "_application_source", lambda *_args: None)
    monkeypatch.setattr(
        proj,
        "plugin_baggage_source",
        lambda _ref: lambda ref: description_xml() if ref == DESCRIPTION_ID else None,
    )

    def add(name: str, order_number: str = "X1") -> int:
        product = DeviceProduct(order_number=order_number)
        node = proj.add_device("P-1", "HP-1", name, application, product=product)
        assert node is not None
        proj.setup_plugin(proj.find_device_by_node_id(node))  # pyright: ignore[reportArgumentType]
        return node

    yield proj, add
    proj.close()


def _downloaded(proj: ProjectService, node_id: int, segment: bytes) -> None:
    data = _data(proj, node_id, "BLOB_STRING")
    memory = bytes(65535)
    _store(
        proj, node_id, "BLOB_STRING", downloaded_config(data, memory, memory, segment)
    )


def test_a_siemens_device_is_copied_without_its_last_download(siemens: Any) -> None:
    proj, add = siemens
    source = add("Source")
    level = "siemens-generic:r_level"
    proj.edit_plugin_parameter(proj.find_device_by_node_id(source), level, "9")
    _downloaded(proj, source, bytes(range(8)))

    (copy,) = proj.clone_device(source)

    device = proj.find_device_by_node_id(copy)
    settings = parse_settings(_data(proj, copy, "BLOB_STRING"))
    assert settings is not None
    assert settings.values["r_level"] == "9"
    assert (settings.memory_image, settings.last_download) == (None, "")
    assert device.native_error is None
    assert [co.db_id is not None for co in device.com_objects] == [True]
    assert proj.prepared_download(device) is not None

    # A device pasted onto keeps what it was downloaded with.
    target = add("Target")
    _downloaded(proj, target, bytes(8))
    own = parse_settings(_data(proj, target, "BLOB_STRING"))
    clip = proj.copy_device_config(source)
    assert proj.paste_device_config(target, clip)[0]
    pasted = parse_settings(_data(proj, target, "BLOB_STRING"))
    assert own is not None and pasted is not None
    assert pasted.values == settings.values
    assert pasted.last_download == own.last_download


def test_a_replaced_siemens_device_keeps_only_a_changed_flag(siemens: Any) -> None:
    proj, add = siemens
    template, plain, changed = add("Template"), add("Plain"), add("Changed")
    device = proj.find_device_by_node_id(changed)
    proj.set_flag(device, device.com_objects[0].id, "read", True)
    for old, read in ((plain, False), (changed, True)):
        known = {d.node_id for d in proj.devices}
        assert _plugin(proj).tools_replace_device(old, template) == (0, [])
        (new,) = {d.node_id for d in proj.devices} - known or {old}
        assert [flags.read for flags in _flags(proj, new)] == [read]


def test_a_siemens_configuration_stays_with_its_order_number(siemens: Any) -> None:
    proj, add = siemens
    source, other = add("Source"), add("Other", "X2")
    before = _entries(proj, other)
    clip = proj.copy_device_config(source)
    lost, on_lost = _told()
    assert proj.paste_device_config(other, clip, on_lost=on_lost)[0]
    assert _entries(proj, other) == before
    assert lost == [("1.1.1 Source", "Plugin data BLOB_STRING")]


# -- SmartTouch ----------------------------------------------------------------------------------


def test_the_navigation_of_a_panel_follows_its_parameters(
    synthetic: tuple[ProjectService, int],
) -> None:
    proj, source = synthetic
    proj.smarttouch_add_main_homepage(source)
    proj.smarttouch_add_floor(source)
    (target,) = proj.clone_device(source)
    assert _entries(proj, target) == _entries(proj, source)
    # A paste leaves the second floor, which the source does not have.
    proj.smarttouch_add_floor(target)
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip)[0]
    device = proj.find_device_by_node_id(target)
    assert device is not None
    data = _data(proj, target, SMARTTOUCH)
    assert data == proj._smarttouch_blob(device, data)


# -- Carel ---------------------------------------------------------------------------------------


def _carel_objects(proj: ProjectService, node_id: int) -> list[tuple[Any, ...]]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return [
        (co.number, co.flags, co.priority, co.datapoint_type_override)
        for co in device.get_visible_com_objects()
    ]


def _carel_configured(proj: ProjectService, node_id: int) -> None:
    imported(proj, node_id)
    for variable in (0, 1, 2):
        proj.carel_add(node_id, variable)
    proj.carel_set_knx_type(node_id, 3, "DPST-7-7")
    proj.carel_set_table(node_id, 0, name="Modes", count=2)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    first = device.get_visible_com_objects()[0]
    proj.set_flag(device, first.id, "read_on_init", True)


@WAYS
def test_a_copy_of_a_carel_gateway_has_its_variables_and_datapoints(
    carel: tuple[ProjectService, int], copy_device: Callable[..., int]
) -> None:
    proj, source = carel
    _carel_configured(proj, source)
    lost, on_lost = _told()
    copy = copy_device(proj, source, on_lost)
    assert lost == []
    assert _data(proj, copy, CAREL) == _data(proj, source, CAREL)
    assert proj.carel(copy) == proj.carel(source)
    assert _carel_objects(proj, copy) == _carel_objects(proj, source)


def test_a_replacement_for_a_carel_gateway_has_the_variables_of_the_template(
    carel: tuple[ProjectService, int],
) -> None:
    proj, old = carel
    (template,) = proj.clone_device(old)
    _carel_configured(proj, template)
    imported(proj, old)
    _, errors = _plugin(proj).tools_replace_device(old, template)
    assert errors == []
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _data(proj, new, CAREL) == _data(proj, template, CAREL)
    assert proj.carel(new).points == proj.carel(template).points


def _carel_object(proj: ProjectService, node_id: int, number: int) -> Any:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return next(co for co in device.com_objects if co.number == number)


def test_a_pasted_configuration_has_the_datapoints_of_the_carel_gateway(
    carel: tuple[ProjectService, int],
) -> None:
    proj, source = carel
    (target,) = proj.clone_device(source)
    _carel_configured(proj, source)
    proj.carel_set(source, 2, "name", "Fault")
    # Datapoints of its own: another one on object 1, and one more than the source has.
    imported(proj, target)
    for variable in (2, 0, 0, 0):
        proj.carel_add(target, variable)
    proj.carel_set_knx_type(target, 1, "DPST-1-7")
    proj.carel_set_table(target, 1, name="Old", count=3)
    mine = _carel_object(proj, target, 1)
    proj.set_com_object_priority(proj.find_device_by_node_id(target), mine.id, "High")
    before = proj.carel(target), _carel_objects(proj, target)
    clip = proj.copy_device_config(source)
    assert clip is not None
    steps = len(proj.history())
    lost, on_lost = _told()

    assert proj.paste_device_config(target, clip, on_lost=on_lost)[0]

    after = proj.carel(target), _carel_objects(proj, target)
    assert after[0] == proj.carel(source)
    assert [p.varname for p in after[0].datapoints] == ["Temp", "Alarm", "Hours"]
    # The priority stays that of the target.
    wanted = _carel_objects(proj, source)
    assert after[1] == [(1, wanted[0][1], "High", None), *wanted[1:]]
    assert lost == []
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert (proj.carel(target), _carel_objects(proj, target)) == before
    proj.redo()
    assert (proj.carel(target), _carel_objects(proj, target)) == after
    # Built alone, the device is as one of the project opened again.
    state = devices_state(proj)
    assert reopened_state(proj) == state
    # Nothing is left to change; the ids of the links are those of a new session.
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip) == (True, 0, 0)
    assert len(proj.history()) == steps + 1


def test_a_paste_without_the_flags_gives_a_carel_gateway_the_types(
    carel: tuple[ProjectService, int],
) -> None:
    proj, source = carel
    (target,) = proj.clone_device(source)
    _carel_configured(proj, source)
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip, include_objects=False)[0]
    assert proj.carel(target) == proj.carel(source)
    assert not _carel_object(proj, target, 1).flags.read_on_init


@pytest.mark.parametrize("include_objects", [True, False])
def test_a_pasted_type_of_another_size_keeps_what_is_the_targets(
    carel: tuple[ProjectService, int], include_objects: bool
) -> None:
    proj, source = carel
    imported(proj, source)
    proj.carel_add(source, 0)
    (target,) = proj.clone_device(source)
    proj.carel_set_knx_type(source, 1, "DPT-9")
    device = proj.find_device_by_node_id(target)
    assert device is not None
    mine = _carel_object(proj, target, 1)
    proj.set_com_object_priority(device, mine.id, "High")
    proj.set_com_object_description(device, mine.id, "Mine")
    proj.set_flag(device, mine.id, "read_on_init", True)
    clip = proj.copy_device_config(source)
    assert clip is not None
    steps = len(proj.history())

    assert proj.paste_device_config(target, clip, include_objects=include_objects)[0]

    new = _carel_object(proj, target, 1)
    assert new.id != mine.id
    assert (new.priority, new.description) == ("High", "Mine")
    assert new.datapoint_type_override == "DPT-9"
    assert new.flags.read
    assert new.flags.read_on_init is not include_objects
    assert len(proj.history()) == steps + 1
    proj.undo()
    old = _carel_object(proj, target, 1)
    assert (old.id, old.priority, old.description) == (mine.id, "High", "Mine")


def test_a_paste_without_the_parameters_leaves_the_carel_datapoints(
    carel: tuple[ProjectService, int],
) -> None:
    proj, source = carel
    (target,) = proj.clone_device(source)
    _carel_configured(proj, source)
    imported(proj, target)
    proj.carel_add(target, 0)
    before = proj.carel(target)
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip, include_params=False)[0]
    assert proj.carel(target) == before
    assert _carel_object(proj, target, 1).flags.read_on_init


def test_a_carel_replacement_has_the_objects_of_the_template_and_the_users_settings(
    carel: tuple[ProjectService, int],
) -> None:
    proj, old = carel
    (template,) = proj.clone_device(old)
    _carel_configured(proj, template)
    proj.carel_set_knx_type(template, 1, "DPST-1-2")
    imported(proj, old)
    # Object 1 is the same datapoint in both, objects 2 and 3 are others.
    for variable in (0, 0, 1):
        proj.carel_add(old, variable)
    device = proj.find_device_by_node_id(old)
    assert device is not None
    first, second = (_carel_object(proj, old, n).id for n in (1, 2))
    proj.set_flag(device, first, "transmit", False)
    proj.set_com_object_priority(device, first, "High")
    proj.set_flag(device, second, "transmit", False)
    proj.set_com_object_description(device, second, "Mine")
    label = f"#2 {com_object_display_name(_carel_object(proj, old, 2))}"
    steps = len(proj.history())

    _, errors = _plugin(proj).tools_replace_device(old, template)

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert proj.carel(new) == proj.carel(template)
    wanted = _carel_objects(proj, template)
    kept = replace(wanted[0][1], transmit=False)
    # The type of KNX type 1 was not chosen on the old one: that of the template stays.
    assert _carel_objects(proj, new) == [(1, kept, "High", "DPST-1-2"), *wanted[1:]]
    assert _carel_object(proj, new, 2).description == "Mine"
    assert errors == [S.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)]
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert proj.find_device_by_node_id(new) is None
    assert not _carel_object(proj, old, 1).flags.transmit
    proj.redo()
    assert _carel_objects(proj, new)[0] == (1, kept, "High", "DPST-1-2")


def test_a_carel_replacement_keeps_the_type_chosen_for_the_same_datapoint(
    carel: tuple[ProjectService, int],
) -> None:
    proj, old = carel
    imported(proj, old)
    proj.carel_add(old, 2)
    (template,) = proj.clone_device(old)
    proj.carel_set_knx_type(old, 1, "DPST-1-7")
    _, errors = _plugin(proj).tools_replace_device(old, template)
    assert errors == []
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _carel_object(proj, new, 1).datapoint_type_override == "DPST-1-7"


def test_another_bit_of_a_register_is_another_carel_datapoint(
    carel: tuple[ProjectService, int],
) -> None:
    proj, old = carel
    imported(proj, old)
    proj.carel_add(old, 2)
    proj.carel_set(old, 1, "num_bits", "1")
    (template,) = proj.clone_device(old)
    proj.carel_set(template, 1, "bit_position", "7")
    device = proj.find_device_by_node_id(old)
    assert device is not None
    co = _carel_object(proj, old, 1)
    proj.set_flag(device, co.id, "transmit", False)
    _, errors = _plugin(proj).tools_replace_device(old, template)
    label = f"#1 {com_object_display_name(co)}"
    assert errors == [S.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)]
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _carel_object(proj, new, 1).flags.transmit


def test_a_carel_datapoint_is_the_same_one_in_another_version_of_the_application(
    carel: tuple[ProjectService, int],
) -> None:
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    ((_, role),) = proj.carel_object_roles(device).values()
    assert not any(device.app.id in part for part in role)


def test_the_settings_of_many_carel_objects_read_the_plug_in_data_once(
    carel: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node_id = carel
    _carel_configured(proj, node_id)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    read: list[int] = []
    plugin_data = proj.plugin_data
    monkeypatch.setattr(
        proj, "plugin_data", lambda node: read.append(node) or plugin_data(node)
    )
    assert proj.own_object_settings(device) is not None
    assert read == [node_id]


def test_a_duplicate_without_settings_keeps_the_objects_of_the_carel_datapoints(
    carel: tuple[ProjectService, int],
) -> None:
    proj, source = carel
    _carel_configured(proj, source)
    (copy,) = proj.clone_device(source, include_objects=False)
    assert proj.carel(copy) == proj.carel(source)
    assert _carel_objects(proj, copy) == _carel_objects(proj, source)


# -- PowerTool -----------------------------------------------------------------------------------


@WAYS
def test_a_copy_of_a_push_button_can_be_programmed_and_exported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy_device: Callable[..., int]
) -> None:
    proj, node = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(node))
    proj.edit_plugin_parameter(
        proj.find_device_by_node_id(node), "powertool:0:function", "dim_rocker"
    )
    source = proj.find_device_by_node_id(node)
    source_objects = [(co.id, co.number) for co in source.com_objects]

    copy = copy_device(proj, node, None)

    device = proj.find_device_by_node_id(copy)
    for name in (POWERTOOL, PLUGIN_BLOB_NAME):
        assert _data(proj, copy, name) == _data(proj, node, name)
    assert [(co.id, co.number) for co in device.com_objects] == source_objects
    assert all(co.db_id is not None for co in device.com_objects)
    assert proj.prepared_download(device) is not None
    proj.edit_plugin_parameter(device, "powertool:2:function", "inactive")
    proj.close()
    export_knxproj(
        tmp_path / "project.xknx",
        tmp_path / "copy.knxproj",
        schema="23",
        binary_data_transform=binary_data_for_export,
    )


def test_a_push_button_configuration_is_pasted_onto_another_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, target = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(target))
    (source,) = proj.clone_device(target)
    proj.edit_plugin_parameter(
        proj.find_device_by_node_id(source), "powertool:0:function", "dim_rocker"
    )
    before = _entries(proj, target)
    clip = proj.copy_device_config(source)
    assert clip is not None
    steps = len(proj.history())
    assert proj.paste_device_config(target, clip)[0]
    assert len(proj.history()) == steps + 1
    pasted, wanted = (proj.find_device_by_node_id(n) for n in (target, source))
    assert pasted is not None and wanted is not None
    assert [co.id for co in pasted.com_objects] == [co.id for co in wanted.com_objects]
    assert all(co.db_id is not None for co in pasted.com_objects)
    assert proj.prepared_download(pasted) is not None
    assert _entries(proj, target) != before
    proj.undo()
    assert _entries(proj, target) == before
    assert proj.prepared_download(proj.find_device_by_node_id(target)) is not None


def _loaded(proj: ProjectService, node_id: int) -> tuple[bool | None, ...]:
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, node_id)
    assert row is not None
    return (
        row.application_program_loaded,
        row.parameters_loaded,
        row.communication_part_loaded,
    )


def test_a_pasted_push_button_has_to_be_programmed_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, source = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(source))
    (target,) = proj.clone_device(source)
    # The group objects stay the same.
    proj.edit_plugin_parameter(
        proj.find_device_by_node_id(source), "powertool:0:function", "switch_button"
    )
    group = proj.create_group_address("1/2/3", "Light")
    co = proj.find_device_by_node_id(target).com_objects[0]
    proj.link_com_object_to_ga(co.db_id, group)
    proj._svc.set_device_commissioning(
        proj._pid,
        target,
        application_program_loaded=True,
        parameters_loaded=True,
        communication_part_loaded=True,
    )
    assert _loaded(proj, target) == (True, True, True)
    clip = proj.copy_device_config(source)
    assert proj.paste_device_config(target, clip, include_links=False)[0]
    assert _loaded(proj, target) == (False, False, False)
    # Its own link stays.
    (link,) = proj.get_links_for_com_object(co.db_id)
    assert link.group_address_id == group
    proj.undo()
    assert _loaded(proj, target) == (True, True, True)


@pytest.mark.parametrize("plain_source", [False, True])
def test_a_pasted_push_button_with_own_flags_can_be_exported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plain_source: bool
) -> None:
    """The flags are in the data too, and the export compares them."""
    proj, source = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(source))
    (target,) = proj.clone_device(source)
    if plain_source:
        (source,) = proj.clone_device(source, include_objects=False)
    device = proj.find_device_by_node_id(target)
    proj.set_flag(device, device.com_objects[0].id, "read", True)
    clip = proj.copy_device_config(source)
    assert proj.paste_device_config(target, clip, include_objects=plain_source)[0]
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, target)
    assert row is not None
    binary_data_for_export(row)
    assert not proj.find_device_by_node_id(target).com_objects[0].flags.read


FUNCTION = "powertool:0:function"


@pytest.fixture
def buttons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ProjectService, int, int]:
    """A push button to replace, and the template: the same product, set up alike."""
    proj, template = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(template))
    proj.edit_plugin_parameter(
        proj.find_device_by_node_id(template), FUNCTION, "switch_rocker"
    )
    (old,) = proj.clone_device(template)
    return proj, old, template


def _flags(proj: ProjectService, node_id: int) -> list[Any]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return [co.flags for co in device.com_objects]


def _shown(proj: ProjectService, node_id: int, number: int) -> tuple[Any, ...]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    co = next(c for c in device.com_objects if c.number == number)
    return co.flags, co.priority, co.dpt.code, co.description


def _exportable(proj: ProjectService, node_id: int) -> None:
    """The export compares the flags in the project with those in the plug-in data."""
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, node_id)
    assert row is not None
    binary_data_for_export(row)


def test_a_replacement_leaves_the_flags_the_plug_in_set(
    buttons: tuple[ProjectService, int, int],
) -> None:
    """The objects of the same number can have another function in its configuration."""
    proj, old, template = buttons
    device = proj.find_device_by_node_id(old)
    assert device is not None
    proj.edit_plugin_parameter(device, FUNCTION, "blind_rocker")
    device = proj.find_device_by_node_id(old)
    assert device is not None
    proj.set_com_object_description(device, device.com_objects[0].id, "Kitchen")
    assert _flags(proj, old)[:2] != _flags(proj, template)[:2]

    assert _plugin(proj).tools_replace_device(old, template) == (0, [])

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _flags(proj, new) == _flags(proj, template)
    assert _shown(proj, new, 0)[3] == "Kitchen"
    _exportable(proj, new)


def test_a_replacement_takes_over_what_the_user_changed(
    buttons: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = buttons
    device = proj.find_device_by_node_id(old)
    assert device is not None
    reference = device.com_objects[0].id
    proj.set_flag(device, reference, "read", True)
    proj.set_com_object_priority(
        proj.find_device_by_node_id(old),  # pyright: ignore[reportArgumentType]
        reference,
        "High",
    )
    # The template has changes of its own, which stay.
    device = proj.find_device_by_node_id(template)
    assert device is not None
    proj.set_flag(device, device.com_objects[1].id, "read", True)
    wanted = _shown(proj, old, 0)
    before = _entries(proj, old)
    steps = len(proj.history())

    assert _plugin(proj).tools_replace_device(old, template) == (0, [])

    assert len(proj.history()) == steps + 1
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _shown(proj, new, 0) == wanted
    assert (wanted[0].read, wanted[1]) == (True, "High")
    assert _flags(proj, new)[1] == _flags(proj, template)[1]
    _exportable(proj, new)
    after = _entries(proj, new)
    proj.undo()
    assert _entries(proj, old) == before
    assert _shown(proj, old, 0) == wanted
    proj.redo()
    assert _shown(proj, new, 0) == wanted
    assert _entries(proj, new) == after
    _exportable(proj, new)


def _own(proj: ProjectService, node_id: int, number: int) -> tuple[Any, ...]:
    """What Paste Configuration leaves as it is on the target."""
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, node_id)
    device = proj.find_device_by_node_id(node_id)
    assert row is not None and device is not None
    co = next(c for c in device.com_objects if c.number == number)
    stored = next(o for o in row.com_objects if o.id == co.db_id)
    return co.priority, co.dpt.code, stored.text_override, co.description


def _set_own(
    proj: ProjectService, node_id: int, number: int, priority: str, name: str
) -> None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and proj._pid is not None
    co = next(c for c in device.com_objects if c.number == number)
    proj.set_com_object_priority(device, co.id, priority)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_com_object_datapoint_type(device, co.id, "1.010")
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_com_object_description(device, co.id, name)
    fields = {"text_override": name}
    proj._svc.set_fields(proj._pid, [["com_object", co.db_id, fields]])
    proj._bump()


@pytest.mark.parametrize("include_objects", [False, True])
def test_a_pasted_push_button_keeps_the_settings_of_its_objects(
    buttons: tuple[ProjectService, int, int], include_objects: bool
) -> None:
    """Of the group objects it takes the flags only, as other devices do."""
    proj, target, source = buttons
    plain = _own(proj, target, 0)
    _set_own(proj, source, 0, "Alert", "Kitchen ceiling")
    _set_own(proj, target, 1, "High", "Bath mirror")
    own = _own(proj, target, 1)
    assert own[0] == "High" and own[2:] == ("Bath mirror", "Bath mirror")
    before = _entries(proj, target)
    clip = proj.copy_device_config(source)
    assert clip is not None
    steps = len(proj.history())
    assert proj.paste_device_config(target, clip, include_objects=include_objects)[0]
    assert len(proj.history()) == steps + 1
    assert _own(proj, target, 0) == plain
    assert _own(proj, target, 1) == own
    assert _flags(proj, target) == _flags(proj, source)
    _exportable(proj, target)
    proj.undo()
    assert _entries(proj, target) == before
    assert (_own(proj, target, 0), _own(proj, target, 1)) == (plain, own)


def test_an_object_pasted_with_another_function_has_the_settings_of_the_plug_in(
    buttons: tuple[ProjectService, int, int],
) -> None:
    proj, target, source = buttons
    device = proj.find_device_by_node_id(source)
    assert device is not None
    proj.edit_plugin_parameter(device, FUNCTION, "blind_rocker")
    wanted = _own(proj, source, 0)
    _set_own(proj, source, 0, "Alert", "Kitchen ceiling")
    _set_own(proj, target, 0, "High", "Bath mirror")
    clip = proj.copy_device_config(source)
    assert clip is not None
    assert proj.paste_device_config(target, clip)[0]
    # What was set on it has another meaning now.
    assert _own(proj, target, 0)[:3] == wanted[:3]
    _exportable(proj, target)


def test_the_settings_of_several_objects_do_not_undo_each_other(
    buttons: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = buttons

    def current() -> Any:
        return proj.find_device_by_node_id(old)

    first, second = (co.id for co in current().com_objects)
    proj.set_flag(current(), second, "read", True)
    proj.set_com_object_datapoint_type(current(), first, "1.002")
    proj.set_com_object_description(current(), first, "Kitchen")
    wanted = [_shown(proj, old, co.number) for co in current().com_objects]
    assert wanted[0][2:] == ("1.002", "Kitchen")

    assert _plugin(proj).tools_replace_device(old, template) == (0, [])

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    numbers = [co.number for co in proj.find_device_by_node_id(new).com_objects]  # pyright: ignore[reportOptionalMemberAccess]
    assert [_shown(proj, new, number) for number in numbers] == wanted
    _exportable(proj, new)


def test_a_flag_only_the_application_has_counts_as_changed(
    buttons: tuple[ProjectService, int, int],
) -> None:
    """ETS stores no flag that is the application's own, also when the plug-in has another."""
    proj, old, template = buttons
    assert proj._pid is not None
    proj._svc.copy_device_binary_data(proj._pid, old, (), remove=[POWERTOOL])
    row = proj._svc.row(proj._pid, DeviceRow, old)
    assert row is not None
    led = max(row.com_objects, key=lambda co: co.id)
    unset = dict.fromkeys(("read_flag", "read_flag_override"))
    proj._svc.set_fields(proj._pid, [["com_object", led.id, unset]])
    proj._bump()
    wanted = _flags(proj, old)
    assert wanted[1].read and not _flags(proj, template)[1].read
    assert _plugin(proj).tools_replace_device(old, template) == (0, [])
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _flags(proj, new) == wanted
    _exportable(proj, new)


@pytest.mark.parametrize("same", [False, True])
def test_a_change_of_an_object_with_another_function_is_told(
    buttons: tuple[ProjectService, int, int], same: bool
) -> None:
    proj, old, template = buttons
    for node, function in ((old, "blind_rocker"), (template, "switch_rocker")):
        device = proj.find_device_by_node_id(node)
        assert device is not None
        proj.edit_plugin_parameter(device, FUNCTION, function)
        if node == old or same:
            device = proj.find_device_by_node_id(node)
            assert device is not None
            proj.set_flag(device, device.com_objects[0].id, "read", True)
    label = proj.object_settings(proj.find_device_by_node_id(old))[0].label  # pyright: ignore[reportArgumentType]

    _, errors = _plugin(proj).tools_replace_device(old, template)

    # Not when the new device has the same value anyway.
    told = S.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)
    assert errors == ([] if same else [told])
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _flags(proj, new) == _flags(proj, template)
    _exportable(proj, new)


def test_a_change_is_told_when_the_replacement_has_another_application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, old = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(old))
    (plain,) = proj.clone_device(old)
    device = proj.find_device_by_node_id(old)
    proj.set_flag(device, device.com_objects[0].id, "read", True)
    label = proj.object_settings(proj.find_device_by_node_id(old))[0].label
    # The larger push button of the family, whose objects have the same numbers and sizes.
    fixtures = "packages/download/tests/fixtures/powertool"
    root = next(p for p in Path(__file__).parents if (p / fixtures).is_dir())
    apps = {
        name: parse_application_xml((root / fixtures / name).read_bytes(), "M-0007")[0]
        for name in ("21.xml", "22.xml", "31.xml", "32.xml")
    }
    large = "HP-2"
    monkeypatch.setattr(
        proj,
        "_resolve_app",
        lambda program, *_args: apps["22.xml" if program == large else "21.xml"],
    )
    monkeypatch.setattr(
        proj,
        "_second_application_source",
        lambda program: lambda: apps["32.xml" if program == large else "31.xml"],
    )
    template = proj.add_device("P-2", large, "Large", apps["22.xml"])
    proj.setup_plugin(proj.find_device_by_node_id(template))

    told = S.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)
    assert _plugin(proj).tools_replace_device(plain, template) == (0, [])
    assert _plugin(proj).tools_replace_device(old, template) == (0, [told])
    for device in proj.devices:
        assert _flags(proj, device.node_id) == _flags(proj, template)
        _exportable(proj, device.node_id)


def test_settings_are_told_when_the_configuration_cannot_be_read(
    buttons: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = buttons
    device = proj.find_device_by_node_id(old)
    assert device is not None
    proj.set_flag(device, device.com_objects[0].id, "read", True)
    device = proj.find_device_by_node_id(old)
    assert device is not None
    provider = provider_for(device)
    assert provider is not None
    defaults = provider.object_defaults  # pyright: ignore[reportAttributeAccessIssue]

    def unreadable(asked: Any) -> Any:
        if asked.node_id == old:
            raise ValueError("no product data")
        return defaults(asked)

    label = proj.object_settings(device)[0].label
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(provider, "object_defaults", unreadable)
        _, errors = _plugin(proj).tools_replace_device(old, template)
    # Only the object that differs from the new one.
    assert errors == [S.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)]


@pytest.mark.usefixtures("config")
def test_a_replaced_smartsensor_keeps_the_changed_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any
) -> None:
    proj, template = sensor(tmp_path, monkeypatch, app)
    device = proj.find_device_by_node_id(template)
    assert device is not None
    proj.setup_plugin(device)
    (old,) = proj.clone_device(template)
    device = proj.find_device_by_node_id(old)
    assert device is not None
    co = next(c for c in device.com_objects if c.db_id is not None)
    assert proj.own_object_settings(device) is not None
    assert not any(s.any_set for s in proj.own_object_settings(device).settings)  # pyright: ignore[reportOptionalMemberAccess]
    proj.set_flag(device, co.id, "read", not co.flags.read)
    # As imported: a text of its own, and a priority the plug-in never uses.
    texts = {"text_override": "Own text", "priority": "High"}
    assert proj._pid is not None
    other = next(c for c in device.com_objects if c.db_id not in (None, co.db_id))
    proj._svc.set_fields(proj._pid, [["com_object", other.db_id, texts]])
    proj._bump()
    wanted = _flags(proj, old)
    assert wanted != _flags(proj, template)

    assert _plugin(proj).tools_replace_device(old, template) == (0, [])

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _flags(proj, new) == wanted
    stored = {o.number: o.flags.read for o in model(proj, new).objects()}
    assert stored[co.number] == (not co.flags.read)
    device = proj.find_device_by_node_id(new)
    assert device is not None
    replaced = device.find_com_object(other.id)
    assert replaced is not None and replaced.name == "Own text"


def test_an_imported_push_button_is_copied_with_its_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ETS stores only the data of the plug-in, not that of the editor."""
    proj, node = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(proj.find_device_by_node_id(node))
    assert proj._pid is not None
    proj._svc.copy_device_binary_data(proj._pid, node, (), remove=[POWERTOOL])
    proj._bump()
    (copy,) = proj.clone_device(node, include_objects=False)
    assert set(_entries(proj, copy)) == {PLUGIN_BLOB_NAME}
    flags = [
        [co.flags for co in proj.find_device_by_node_id(n).com_objects]
        for n in (node, copy)
    ]
    assert flags[0] == flags[1]


# -- RCP -----------------------------------------------------------------------------------------


def _panel_groups(proj: ProjectService, node_id: int) -> dict[int, tuple[str, Any]]:
    """The group addresses in the panel's own data, with their name and the id they have in the
    project the data is from."""
    view, found = actions(Project(_data(proj, node_id, rcp.STORED_BLOB_NAME)))
    return {
        view.number(action, "groupAddress"): (
            view.text(action, "name"),
            view.member(action, "externalGroupAddressID"),
        )
        for action in found
        if not view.member(action, "internalAddress")
    }


LIGHT = 2305  # 1/1/1


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A panel with a control on 1/1/1."""
    with configured(tmp_path, monkeypatch) as (proj, node, group):
        yield proj, node, group


def _raw(proj: ProjectService, node_id: int) -> dict[str, set[int]]:
    return {
        size: {address for address, _sending in found}
        for size, found in links(proj, node_id).items()
    }


def _programmable(proj: ProjectService, node_id: int) -> bool:
    """Whether the links in the project are those in the data, as a download wants them."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    try:
        rcp.PROVIDER.export_image(device, proj.group_communication_for(device))
    except ValueError as error:
        return str(error) != S.RCP_NATIVE_LINKS_DIFFER
    except AttributeError:
        pass  # The made-up product data ends here, after the links were compared.
    return True


def test_the_data_of_a_copied_panel_links_what_the_copy_links(panel: Any) -> None:
    proj, node, _group = panel
    original = _data(proj, node, rcp.STORED_BLOB_NAME)
    assert _raw(proj, node) == {"1 Bit": {LIGHT}}
    (linked,) = proj.clone_device(node, include_links=True)
    assert _raw(proj, linked) == {"1 Bit": {LIGHT}}
    assert _data(proj, linked, rcp.STORED_BLOB_NAME) == original
    assert _programmable(proj, linked)

    steps = len(proj.history())
    lost, on_lost = _told()
    (plain,) = proj.clone_device(node, on_lost=on_lost)
    assert (len(proj.history()), lost) == (steps + 1, [])
    assert _raw(proj, plain) == {}
    assert _panel_groups(proj, plain) == {}
    assert _programmable(proj, plain)
    assert _data(proj, node, rcp.STORED_BLOB_NAME) == original
    proj.undo()
    proj.redo()
    assert _panel_groups(proj, plain) == {}


def test_a_panel_pasted_with_new_group_addresses_has_them_in_its_data(
    panel: Any,
) -> None:
    proj, node, _group = panel
    segment = proj.device_segments()[node]
    options = PasteOptions(
        group_addresses=GroupAddressCopy.CREATE_NEW, target_range="5/0"
    )
    (copy,) = proj.paste("device", [node], PasteTarget("segment", segment), options)
    ((address, named),) = _panel_groups(proj, copy).items()
    assert address >> 11 == 5
    # The id of the group address of the source would lead back to it.
    assert named == ("Light", None)
    assert _raw(proj, copy) == {"1 Bit": {address}}
    assert _programmable(proj, copy)
    assert _panel_groups(proj, node) == {LIGHT: ("Light", "source-id")}


def test_a_panel_keeps_its_data_when_links_are_not_pasted(panel: Any) -> None:
    proj, node, _group = panel
    (target,) = proj.clone_device(node, include_links=True)
    clip = proj.copy_device_config(node)
    assert clip is not None
    own = _entries(proj, target)
    lost, on_lost = _told()
    assert proj.paste_device_config(target, clip, include_links=False, on_lost=on_lost)[
        0
    ]
    assert _entries(proj, target) == own
    assert _raw(proj, target) == {"1 Bit": {LIGHT}}
    assert lost == [("1.1.1 Panel", f"Plugin data {rcp.STORED_BLOB_NAME}")]


def test_a_panel_gets_the_data_and_the_links_of_another_one(panel: Any) -> None:
    proj, node, _group = panel
    (target,) = proj.clone_device(node)
    other = proj.create_group_address("6/0/1", "Other")
    co = next(
        c
        for c in proj.find_device_by_node_id(target).com_objects
        if c.object_size == "1 Byte"
    )
    proj.link_com_object_to_ga(co.db_id, other)
    device = proj.find_device_by_node_id(target)
    proj.set_com_object_description(device, co.id, "Own text")
    before = (_entries(proj, target), links(proj, target))
    clip = proj.copy_device_config(node)
    assert proj.paste_device_config(target, clip)[0]
    pasted = proj.find_device_by_node_id(target).find_com_object(co.id)
    assert pasted.description == "Own text"
    assert _raw(proj, target) == {"1 Bit": {LIGHT}}
    assert _entries(proj, target) == _entries(proj, node)
    assert _programmable(proj, target)
    proj.undo()
    assert (_entries(proj, target), links(proj, target)) == before


def test_a_replacement_panel_has_the_links_in_its_data(panel: Any) -> None:
    proj, template, _group = panel
    (old,) = proj.clone_device(template, include_links=True)
    assert _plugin(proj).tools_replace_device(old, template) == (1, [])
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert _raw(proj, new) == {"1 Bit": {LIGHT}}
    assert _panel_groups(proj, new) == {LIGHT: ("Light", "source-id")}
    assert _programmable(proj, new)

    # The flags of an object no control uses any more are not those of the user.
    (unlinked,) = proj.clone_device(new)
    assert _plugin(proj).tools_replace_device(unlinked, template) == (0, [])

    # A group address no control of the template has.
    other = proj.create_group_address("6/0/1", "Other")
    co = next(
        c
        for c in proj.find_device_by_node_id(new).com_objects
        if c.object_size == "1 Bit"
    )
    proj.link_com_object_to_ga(co.db_id, other)
    _, errors = _plugin(proj).tools_replace_device(new, template)
    assert S.RCP_NATIVE_LINKS_DIFFER in errors


def test_a_panel_of_another_model_keeps_its_configuration(panel: Any) -> None:
    proj, node, _group = panel
    app = proj.find_device_by_node_id(node).app
    product = DeviceProduct(order_number="6136/100M-101")
    other = proj.add_device("P-1", "HP-1", "Large", app, product=product)
    clip = proj.copy_device_config(node)
    lost, on_lost = _told()
    assert proj.paste_device_config(other, clip, on_lost=on_lost)[0]
    assert _entries(proj, other) == {}
    assert lost == [("1.1.1 Panel", f"Plugin data {rcp.STORED_BLOB_NAME}")]


def test_a_refused_link_leaves_the_panel_as_it_was(panel: Any) -> None:
    proj, node, _group = panel
    (target,) = proj.clone_device(node)
    (peer,) = proj.clone_device(node, include_links=True)
    other = proj.create_group_address("6/0/1", "Other")
    co = next(
        c
        for c in proj.find_device_by_node_id(target).com_objects
        if c.object_size == "1 Byte"
    )
    proj.link_com_object_to_ga(co.db_id, other)
    proj.set_project_password("test")
    for secure in (peer, node):
        proj.set_secure_commissioning(proj.find_device_by_node_id(secure), True)
    clip = proj.copy_device_config(node)
    before = (_entries(proj, target), links(proj, target), len(proj.history()))
    refused: list[str] = []
    proj.set_programming_guard(
        lambda n: "busy" if n in (None, peer) else None, refused.append
    )
    try:
        assert proj.paste_device_config(target, clip) == (False, 0, 0)
    except ValueError as error:
        refused.append(str(error))
    assert refused == ["busy"]
    after = (_entries(proj, target), links(proj, target), len(proj.history()))
    assert after == before


def test_a_panel_copied_again_by_redo_has_its_own_data(panel: Any) -> None:
    proj, node, _group = panel
    (copy,) = proj.clone_device(node)
    assert _programmable(proj, copy)
    # Without a look at the devices in between.
    proj.undo()
    proj.redo()
    assert _programmable(proj, copy)


def test_a_panel_whose_group_addresses_cannot_be_changed_is_not_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A version of the data the editor only reads.
    proj, node = rcp_project(tmp_path, monkeypatch)
    proj.import_stored_plugin_config(proj.find_device_by_node_id(node))  # pyright: ignore[reportArgumentType]
    (linked,) = proj.clone_device(node, include_links=True)
    assert _entries(proj, linked) == _entries(proj, node)
    lost, on_lost = _told()
    (plain,) = proj.clone_device(node, on_lost=on_lost)
    assert _entries(proj, plain) == {}
    assert lost == [("1.1.1 SMARTtouch", f"Plugin data {rcp.STORED_BLOB_NAME}")]


def test_what_was_read_off_a_panel_is_not_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, node = rcp_project(tmp_path, monkeypatch)
    _store(proj, node, rcp.STORED_BLOB_NAME, rcp.RECOVERY_MAGIC + b"snapshot")
    lost, on_lost = _told()
    (copy,) = proj.clone_device(node, on_lost=on_lost)
    assert _entries(proj, copy) == {}
    assert lost == [("1.1.1 SMARTtouch", f"Plugin data {rcp.STORED_BLOB_NAME}")]


# -- messages ------------------------------------------------------------------------------------


def test_the_user_is_told_what_a_copy_does_not_have(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, cat = _project(tmp_path)
    source, target = _add(proj, cat, "Source"), _add(proj, cat, "Target")
    _store(proj, source, "Secret", b"serial", do_not_copy=True)
    told: list[str | None] = []
    plugin: Any = object.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        project=proj, tell_refused=told.append, run_short=None
    )
    plugin._device_config_clipboard = proj.copy_device_config(source)
    plugin._topology_panel = SimpleNamespace(marked_with=lambda node: (node,))
    segment = proj.device_segments()[source]
    message = "Not copied: Plugin data Secret (1.1.1 Source)"

    plugin._on_duplicate_config(source, True, False)
    plugin._on_paste_config(target, True, True)
    place = PasteTarget("segment", segment)
    assert plugin._paste("device", [source], place, PasteOptions()) is None
    count, errors = plugin.tools_extended_copy([source], ExtendedCopyOptions())
    # A pasted configuration names the device that did not get it.
    pasted = "Not copied: Plugin data Secret (1.1.2  Target)"
    assert told == [message, pasted, message]
    assert (count, errors) == (1, [message])
    plugin._on_duplicate_config(target, True, False)
    assert len(told) == 3

    # Nothing was copied, so nothing is missing either.
    def refused(*_args: Any, on_lost: Any, **_options: Any) -> list[int]:
        on_lost("1.1.1 Source", "Plugin data Secret")
        return []

    def paste_refused(*args: Any, **options: Any) -> tuple[bool, int, int]:
        refused(*args, **options)
        return (False, 0, 0)

    monkeypatch.setattr(proj, "paste_device_config", paste_refused)
    plugin._on_paste_config(target, True, True)

    for method in ("clone_device", "paste", "extended_copy"):
        monkeypatch.setattr(proj, method, refused)
    plugin._on_duplicate_config(source, True, False)
    assert plugin._paste("device", [source], place, PasteOptions()) is None
    assert plugin.tools_extended_copy([source], ExtendedCopyOptions()) == (0, [])
    assert len(told) == 3


def test_devices_with_the_same_loss_are_told_together() -> None:
    lost = [("A", "x"), ("B", "x"), ("A", "x"), ("A", "y")]
    assert not_copied_text(lost) == "Not copied: x (A, B), y (A)"
    assert not_copied_text([]) == ""
