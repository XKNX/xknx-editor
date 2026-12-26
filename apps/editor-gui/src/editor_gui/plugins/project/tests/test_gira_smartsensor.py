"""The Gira SmartSensor (ELKA plug-in): setup, editing, compiling, file exchange and export of its
configuration, on a made-up application of the product's shape (102 group objects, the type of
each chosen by its parameter "Objekt N")."""

from __future__ import annotations

import dataclasses
import importlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import editor_gui.settings as app_settings
from editor_gui.device import Device
from editor_gui.plugin_providers import PluginConfirmation, preview, provider_for
from editor_gui.plugin_providers import gira_lkext as lkext
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.plugin_export import binary_data_for_export
from editor_gui.plugins.project.service import ProjectService
from editor_gui.strings import get_locale, set_locale
from xknxeditor.prod import parse_application_xml
from xknxeditor.proj import export_knxproj
from xknxeditor.vendor.lkext.blob import (
    Section,
    read_blob,
    read_stream,
    write_blob,
    write_stream,
)
from xknxeditor.vendor.lkext.smartsensor import recover
from xknxeditor.vendor.lkext.smartsensor.model import Device as Model
from xknxeditor.vendor.lkext.smartsensor.model import Kind
from xknxeditor.vendor.lkext.x19 import parse_hex, read_x19

APP = "M-0008_A-5012-01-0000"
TYPES = {
    1: "1 Bit",
    2: "2 Bit",
    4: "4 Bit",
    8: "1 Byte",
    9: "2 Bytes",
    10: "3 Bytes",
    11: "4 Bytes",
    14: "10 Bytes",
    15: "14 Bytes",
}
OBJECTS = 102
# The character set as the plug-in keeps it, without glyphs (every byte reads 0xFF).
CHARSET = (
    b"SX Version: 1. 0 Typ:ECON/Characterset_SmartSensor\r\n"
    b"S107000001020304EE\r\nS9030000FC\r\n"
)


def _ref(n: int, object_type: int) -> str:
    return f"{APP}_O-{n}_R-{n * 16 + object_type}"


def application_xml() -> bytes:
    objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}" '
        f'FunctionText="" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        f'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" '
        f'ReadOnInitFlag="Disabled" />'
        for n in range(OBJECTS)
    )
    refs = "".join(
        f'<ComObjectRef Id="{_ref(n, t)}" RefId="{APP}_O-{n}" ObjectSize="{size}" />'
        for n in range(OBJECTS)
        for t, size in TYPES.items()
    )
    enumeration = "".join(
        f'<Enumeration Text="Type {t}" Value="{t}" Id="{APP}_PT-Objekttyp_EN-{t}" />'
        for t in (0, *TYPES)
    )
    parameters = "".join(
        f'<Parameter Id="{APP}_P-{52 + n}" Name="Objekt {n}" Text="Objekt {n}" '
        f'ParameterType="{APP}_PT-Objekttyp" Value="0" Access="None" />'
        for n in range(OBJECTS)
    ) + (
        f'<Parameter Id="{APP}_P-200" Name="DeviceId" Text="DeviceId" '
        f'ParameterType="{APP}_PT-Id" Value="0" Access="None" />'
    )
    parameter_refs = (
        "".join(
            f'<ParameterRef Id="{APP}_P-{52 + n}_R-{52 + n}" RefId="{APP}_P-{52 + n}" />'
            for n in range(OBJECTS)
        )
        + f'<ParameterRef Id="{APP}_P-200_R-200" RefId="{APP}_P-200" />'
    )
    chosen = "".join(
        f'<ParameterRefRef RefId="{APP}_P-{52 + n}_R-{52 + n}" />'
        f'<choose ParamRefId="{APP}_P-{52 + n}_R-{52 + n}">'
        + "".join(
            f'<when test="{t}"><ComObjectRefRef RefId="{_ref(n, t)}" /></when>'
            for t in TYPES
        )
        + "</choose>"
        for n in range(OBJECTS)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-0008"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="20498" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-0012" Name="SmartSensor"
    LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="de-DE"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes>
<ParameterType Id="{APP}_PT-Objekttyp" Name="Objekttyp">
<TypeRestriction Base="Value" SizeInBit="8">{enumeration}</TypeRestriction></ParameterType>
<ParameterType Id="{APP}_PT-Id" Name="Id">
<TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" />
</ParameterType>
</ParameterTypes>
<Parameters>{parameters}</Parameters>
<ParameterRefs>{parameter_refs}</ParameterRefs>
<ComObjectTable>{objects}</ComObjectTable>
<ComObjectRefs>{refs}</ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="General">
<ParameterRefRef RefId="{APP}_P-200_R-200" />
{chosen}
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>
""".encode()


@pytest.fixture(scope="module")
def app() -> Any:
    return parse_application_xml(application_xml(), "M-0008")[0]


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    return folder


def sensor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app: Any,
    service: ProjectService | None = None,
) -> tuple[ProjectService, int]:
    """A project with a SmartSensor of ``app``, not set up yet."""
    proj = service or ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "SmartSensor", app)
    assert node_id is not None
    return proj, node_id


def current(proj: ProjectService, node_id: int) -> Device:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def model(proj: ProjectService, node_id: int) -> Model:
    data = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    assert data is not None
    stream = read_blob(data).stream
    assert stream is not None
    return Model.read(stream)


def rows(proj: ProjectService, node_id: int) -> dict[str, Any]:
    """The device's stored group objects by ComObjectRef."""
    project_id = proj._pid
    assert project_id is not None
    row = next(r for r in proj._svc.devices(project_id) if r.id == node_id)
    return {
        f"{APP}_{co.ref_id}".replace(f"{APP}_{APP}_", f"{APP}_"): co
        for co in row.com_objects
    }


def test_setup_creates_the_plugin_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    device = current(proj, node_id)
    assert provider_for(device) is lkext.PROVIDER
    capabilities = proj.plugin_capabilities(device)
    assert capabilities is not None
    assert not capabilities.configured and capabilities.supported
    assert capabilities.programming_error == S.PLUGIN_NATIVE_SETUP
    assert capabilities.project_file_extension == ".rbg"
    assert capabilities.compiled_file_extension == ".x19"

    proj.setup_plugin(device)
    stored = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    assert stored is not None
    blob = read_blob(stored)
    assert blob.device_id == 0x60000 + node_id
    assert dict(blob.info or ()) == {
        "fBlobDataExtern": "0",
        "BlobFile": f"SmartSensor{blob.device_id}.blob",
    }
    sensor_model = model(proj, node_id)
    objects = sensor_model.objects()
    assert objects
    stored_rows = rows(proj, node_id)
    for obj in objects:
        co = stored_rows[_ref(obj.number, obj.object_type)]
        text = f"{obj.name} [{obj.function}]"
        assert co.text_override == (text if len(text) <= 49 else text[:46] + "...")
    values = {p.ref_id: p.value for p in current(proj, node_id).parameter_instance_refs}
    types = sensor_model.object_parameters()
    for n in range(OBJECTS):
        assert values[f"{APP}_P-{52 + n}_R-{52 + n}"] == str(types.get(n, 0))
    assert values[f"{APP}_P-200_R-200"] == str(blob.device_id)

    # Without a character set the display cannot be compiled.
    capabilities = proj.plugin_capabilities(current(proj, node_id))
    assert capabilities is not None and capabilities.configured
    assert capabilities.programming_error == S.GIRA_LKEXT_CHARSET_MISSING
    assert not capabilities.preflight


def test_the_character_set_is_imported_from_its_file_or_a_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    assert lkext.PROVIDER.product_data_status() == []
    folder = tmp_path / "plugin" / "CharacterSet"
    folder.mkdir(parents=True)
    (folder / "CharsetSmartSensor.ezs").write_bytes(CHARSET)
    status = lkext.PROVIDER.import_product_data((str(tmp_path / "plugin"),))
    assert status == [{"order_number": "Characterset_SmartSensor", "version": "1.0"}]
    assert (config / lkext.CHARSET_FILE).read_bytes() == CHARSET

    # A new configuration carries the character set; an export of it brings it along.
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    (config / lkext.CHARSET_FILE).unlink()
    capabilities = proj.plugin_capabilities(current(proj, node_id))
    assert capabilities is not None and capabilities.preflight
    exported = tmp_path / "sensor.rbg"
    exported.write_bytes(proj.export_plugin_project(current(proj, node_id)))
    lkext.PROVIDER.import_product_data((str(exported),))
    assert (config / lkext.CHARSET_FILE).read_bytes() == CHARSET

    with pytest.raises(ValueError, match="no SmartSensor character set"):
        lkext.PROVIDER.import_product_data((str(tmp_path / "catalog.xknxcatalog"),))
    # A character set the compiler cannot read does not replace the imported one.
    broken = tmp_path / "broken.ezs"
    broken.write_bytes(CHARSET + b"S1zz\r\n")
    with pytest.raises(ValueError, match="no SmartSensor character set"):
        lkext.PROVIDER.import_product_data((str(broken),))
    named = tmp_path / "named.ezs"
    named.write_bytes(b"not a font: Characterset_SmartSensor")
    with pytest.raises(ValueError, match="no SmartSensor character set"):
        lkext.PROVIDER.import_product_data((str(named),))
    assert (config / lkext.CHARSET_FILE).read_bytes() == CHARSET

    # A project whose first device holds an unreadable one gives the next device's.
    blob = read_blob(
        proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME) or b""
    )
    assert blob.stream is not None

    def with_charset(charset: bytes) -> bytes:
        assert blob.stream is not None
        sections = tuple(
            Section.raw("CharSet", charset) if s.tag == "CharSet" else s
            for s in blob.stream.sections
        )
        return write_blob(
            dataclasses.replace(
                blob, stream=dataclasses.replace(blob.stream, sections=sections)
            )
        )

    other = CHARSET.replace(b"S107000001020304EE", b"S107000005060708DE")
    project_file = tmp_path / "two.knxproj"
    with zipfile.ZipFile(project_file, "w") as archive:
        archive.writestr("P-0001/BinaryData/a.dat", with_charset(CHARSET + b"S1zz\r\n"))
        archive.writestr("P-0001/BinaryData/b.dat", with_charset(other))
    lkext.PROVIDER.import_product_data((str(project_file),))
    assert (config / lkext.CHARSET_FILE).read_bytes() == other


def test_edits_go_through_the_plugin_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    device = current(proj, node_id)
    sections = lkext.PROVIDER.sections(device)
    assert sections and sections[0].parent_key == ""
    keys = {s.key for s in sections}
    assert all(s.parent_key in keys for s in sections if s.parent_key)
    sensor_model = model(proj, node_id)
    handle, field, value, length = next(
        (h, row.key, row.value, row.max_length)
        for h in (int(s.key.removeprefix("element:")) for s in sections)
        for row in sensor_model.fields(h)
        if row.editable and row.kind == Kind.TEXT and row.max_length > 4
    )
    with pytest.raises(ValueError):
        proj.edit_plugin_actions(
            device,
            [
                {
                    "action": "set",
                    "element": handle,
                    "field": field,
                    "value": "x" * (length + 1),
                }
            ],
        )
    proj.edit_plugin_actions(
        device, [{"action": "set", "element": handle, "field": field, "value": "Neu"}]
    )
    assert model(proj, node_id).value(handle, field) == "Neu"
    proj.undo()
    assert model(proj, node_id).value(handle, field) == value

    with pytest.raises(ValueError, match="Unknown SmartSensor action"):
        proj.edit_plugin_actions(device, [{"action": "rotate", "element": handle}])


def _first_object(proj: ProjectService, node_id: int) -> tuple[int, str]:
    """The number and the ComObjectRef of the sensor's first group object."""
    obj = model(proj, node_id).objects()[0]
    return obj.number, _ref(obj.number, obj.object_type)


def _shown_priorities(proj: ProjectService, node_id: int) -> set[str]:
    device = current(proj, node_id)
    shown = device.get_visible_com_objects()
    assert shown
    return {co.priority for co in (*shown, *device.com_objects)}


def test_another_priority_is_refused_and_flags_stay_editable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    number, reference = _first_object(proj, node_id)
    stored = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    steps = len(proj.history())

    for priority in ("High", "Alert"):
        with pytest.raises(ValueError) as error:
            proj.set_com_object_priority(current(proj, node_id), reference, priority)
        assert str(error.value) == S.GIRA_LKEXT_FIXED_PRIORITY.format(priority="Low")
    assert len(proj.history()) == steps
    assert rows(proj, node_id)[reference].priority == "Low"
    assert proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME) == stored

    def read_flag() -> bool:
        return next(
            o for o in model(proj, node_id).objects() if o.number == number
        ).flags.read

    before = read_flag()
    proj.set_flag(current(proj, node_id), reference, "read", not before)
    assert read_flag() is not before
    assert len(proj.history()) == steps + 1
    proj.close()


def test_a_priority_the_project_brings_is_kept_but_shown_as_downloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    number, reference = _first_object(proj, node_id)

    def bring(priority: str) -> None:
        """Store ``priority`` as an imported project or an earlier version did."""
        assert proj._pid is not None
        db_id = rows(proj, node_id)[reference].id
        assert proj._svc.set_com_object_priority(proj._pid, db_id, priority)
        proj.close()
        proj.open(tmp_path / "project.xknx")

    bring("Alert")
    assert _shown_priorities(proj, node_id) == {"Low"}
    assert rows(proj, node_id)[reference].priority == "Alert"

    # A flag edit neither needs nor changes it.
    read = next(o for o in model(proj, node_id).objects() if o.number == number)
    proj.set_flag(current(proj, node_id), reference, "read", not read.flags.read)
    assert _shown_priorities(proj, node_id) == {"Low"}
    assert rows(proj, node_id)[reference].priority == "Alert"

    # Choosing it again is refused as well, and an export writes it as it came.
    with pytest.raises(ValueError, match="always have the priority Low"):
        proj.set_com_object_priority(current(proj, node_id), reference, "Alert")
    target = tmp_path / "out.knxproj"
    export_knxproj(
        proj.working_path, target, binary_data_transform=binary_data_for_export
    )
    with zipfile.ZipFile(target) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        assert archive.read(name).count(b'Priority="Alert"') == 1

    # It can be cleared, or set to what the device gets.
    proj.set_com_object_priority(current(proj, node_id), reference, None)
    assert rows(proj, node_id)[reference].priority is None
    bring("High")
    proj.set_com_object_priority(current(proj, node_id), reference, "Low")
    assert rows(proj, node_id)[reference].priority == "Low"
    assert _shown_priorities(proj, node_id) == {"Low"}
    proj.close()


def test_the_group_object_list_tells_why_a_priority_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    _number, reference = _first_object(proj, node_id)
    told: list[str] = []
    plugin: Any = SimpleNamespace(
        _api=SimpleNamespace(project=proj, tell_refused=told.append)
    )
    ProjectPlugin._handle_com_object_priority(
        plugin, current(proj, node_id), reference, "Alert"
    )
    assert told == [S.GIRA_LKEXT_FIXED_PRIORITY.format(priority="Low")]
    proj.close()


def test_an_added_element_and_its_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    sections = lkext.PROVIDER.sections(current(proj, node_id))
    add = next(
        (a for s in sections for a in s.actions if a.edit["action"] == "add"), None
    )
    if add is None:
        pytest.skip("The plug-in rules offer no element to add yet")
    before = set(model(proj, node_id).records())
    proj.edit_plugin_actions(current(proj, node_id), [add.edit])
    added = sorted(set(model(proj, node_id).records()) - before)
    assert added
    sections = lkext.PROVIDER.sections(current(proj, node_id))
    delete = next(
        a
        for s in sections
        for a in s.actions
        if a.edit == {"action": "delete", "element": added[0]}
    )
    try:
        proj.edit_plugin_actions(current(proj, node_id), [delete.edit])
    except PluginConfirmation as question:
        assert question.edit == {**delete.edit, "confirm": True}
        proj.edit_plugin_actions(current(proj, node_id), [question.edit])
    assert added[0] not in model(proj, node_id).records()


def _png(width: int, height: int, colour: str = "black") -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new(
        "1" if colour in ("black", "white") else "RGB", (width, height), colour
    ).save(buffer, "PNG")
    return buffer.getvalue()


def _section(proj: ProjectService, node_id: int, key: str) -> Any:
    return next(
        s for s in lkext.PROVIDER.sections(current(proj, node_id)) if s.key == key
    )


def test_background_pictures_are_added_shown_renamed_and_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    import base64

    from xknxeditor.vendor.lkext.smartsensor import images

    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    level_0 = next(
        r.handle
        for r in model(proj, node_id).records().values()
        if r.record_type == lkext.RecordType.DISPLAY_LEVEL_0
    )
    library = _section(proj, node_id, "pictures")
    assert library.parent_key == f"element:{level_0}"
    (add,) = library.actions
    assert add.open_filters and add.edit == {"action": "picture_add"}

    proj.edit_plugin_actions(
        current(proj, node_id),
        [{**add.edit, "file": "C:\\Logo.PNG", "data": _png(20, 10)}],
    )
    with pytest.raises(PluginConfirmation) as question:
        proj.edit_plugin_actions(
            current(proj, node_id),
            [
                {
                    **add.edit,
                    "name": "grey",
                    "data": base64.b64encode(_png(5, 5, "red")).decode(),
                }
            ],
        )
    proj.edit_plugin_actions(current(proj, node_id), [question.value.edit])
    stream = model(proj, node_id).stream()
    assert [p.name for p in images.pictures(stream)] == ["grey", "logo"]

    picture = _section(proj, node_id, "picture:logo")
    export, delete = picture.actions
    assert export.save is not None and export.save[0] == "logo.bmp"
    assert delete.edit == {"action": "picture_delete", "name": "logo"}
    assert images.pixels(export.save[1])[0][:21] == [True] * 20 + [False]
    row = next(
        r
        for r in _section(proj, node_id, f"element:{level_0}").parameters
        if r.name == "picture"
    )
    assert row.writable and row.choices == (
        ("", images.NO_PICTURE.english),
        ("grey", "grey"),
        ("logo", "logo"),
    )

    proj.edit_plugin_parameter(current(proj, node_id), row.ref_id, "logo")
    assert model(proj, node_id).value(level_0, "picture") == "logo"
    proj.edit_plugin_parameter(
        current(proj, node_id), picture.parameters[0].ref_id, "sign"
    )
    assert model(proj, node_id).value(level_0, "picture") == "sign"
    with pytest.raises(PluginConfirmation) as question:
        proj.edit_plugin_actions(
            current(proj, node_id), [{"action": "picture_delete", "name": "sign"}]
        )
    proj.edit_plugin_actions(current(proj, node_id), [question.value.edit])
    assert model(proj, node_id).value(level_0, "picture") == ""
    assert [p.name for p in images.pictures(model(proj, node_id).stream())] == ["grey"]
    # The configuration still compiles with the remaining picture shown.
    proj.edit_plugin_parameter(current(proj, node_id), row.ref_id, "grey")
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    communication = proj.group_communication_for(current(proj, node_id))
    output = lkext.PROVIDER.compile(current(proj, node_id), communication)
    flash = parse_hex(output.section("UserSoftwareRBG"))
    image = bytes(flash[0x108EF + i] for i in range(0x32F))
    assert image.startswith(b"\0LCD-Image 1.0\x85\x30\x06") and any(image[17:])


def test_internal_groups_are_created_linked_and_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    folder = next(
        s
        for s in lkext.PROVIDER.sections(current(proj, node_id))
        if any(a.edit.get("action") == "internal_create" for a in s.actions)
    )
    before = model(proj, node_id).internal_groups()
    create = next(
        a for a in folder.actions if a.edit.get("action") == "internal_create"
    )
    proj.edit_plugin_actions(current(proj, node_id), [create.edit])
    group = model(proj, node_id).internal_groups()[-1]
    assert len(before) + 1 == len(model(proj, node_id).internal_groups())
    assert group.number == max(g.number for g in before) + 1 and group.objects == ()

    section = _section(proj, node_id, f"internal:{group.handle}")
    assert section.parent_key == folder.key
    name, link = section.parameters
    proj.edit_plugin_parameter(current(proj, node_id), name.ref_id, "Kitchen")
    number = int(link.choices[0][0])
    proj.edit_plugin_parameter(current(proj, node_id), link.ref_id, str(number))
    (group,) = [
        g for g in model(proj, node_id).internal_groups() if g.handle == group.handle
    ]
    assert group.name == "Kitchen" and group.objects == (number,)

    section = _section(proj, node_id, f"internal:{group.handle}")
    assert section.section == f"[{group.number}] Kitchen"
    assert section.parameters[2].label == S.GIRA_LKEXT_OBJECT.format(number=number)
    unlink, delete = section.actions
    proj.edit_plugin_actions(current(proj, node_id), [unlink.edit])
    with pytest.raises(PluginConfirmation) as question:
        proj.edit_plugin_actions(current(proj, node_id), [delete.edit])
    proj.edit_plugin_actions(current(proj, node_id), [question.value.edit])
    assert model(proj, node_id).internal_groups() == before


def test_lines_move_up_and_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    add = next(
        a
        for s in lkext.PROVIDER.sections(current(proj, node_id))
        for a in s.actions
        if a.edit.get("action") == "add" and a.edit.get("type") == lkext.RecordType.LINE
    )
    proj.edit_plugin_actions(current(proj, node_id), [add.edit])
    first, second = model(proj, node_id).children(int(add.edit["element"]))
    down = next(
        a
        for a in _section(proj, node_id, f"element:{first}").actions
        if a.edit.get("action") == "move"
    )
    assert down.edit == {"action": "move", "element": first, "up": False}
    position = model(proj, node_id).record(first).params[0]
    proj.edit_plugin_actions(current(proj, node_id), [down.edit])
    assert model(proj, node_id).record(second).params[0] == position
    actions = _section(proj, node_id, f"element:{first}").actions
    assert [a.label for a in actions if a.edit.get("action") == "move"] == [
        S.GIRA_LKEXT_MOVE_UP
    ]
    # The tree shows the lines in their new order.
    keys = [s.key for s in lkext.PROVIDER.sections(current(proj, node_id))]
    assert keys.index(f"element:{second}") < keys.index(f"element:{first}")


def _link(proj: ProjectService, node_id: int, number: int, address: str) -> int:
    """Links the group object of object ``number`` to ``address`` in the project."""
    obj = next(o for o in model(proj, node_id).objects() if o.number == number)
    ga = proj.create_group_address(address, address)
    assert ga is not None
    reference = _ref(obj.number, obj.object_type)
    co = next(c for c in current(proj, node_id).com_objects if c.id == reference)
    assert co.db_id is not None
    proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    return ga


def test_an_object_the_plugin_creates_again_loses_its_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    sensor_model = model(proj, node_id)
    button = next(
        h
        for h in sensor_model.records()
        if sensor_model.record(h).record_type == lkext.RecordType.BUTTON
    )
    before = {o.number: o for o in sensor_model.objects()}
    # Another function of the button deletes its object and creates a new one.
    sensor_model.set(button, "function", "0", confirm=True)
    (recreated,) = [
        o.number
        for o in sensor_model.objects()
        if o.number in before
        and o.handle != before[o.number].handle
        and o.object_type == before[o.number].object_type
    ]
    kept = next(n for n in before if n != recreated)
    _link(proj, node_id, recreated, "1/2/3")
    _link(proj, node_id, kept, "1/2/4")

    edit = {"action": "set", "element": button, "field": "function", "value": "0"}
    proj.edit_plugin_actions(current(proj, node_id), [edit])
    stored = rows(proj, node_id)
    assert not stored[_ref(recreated, before[recreated].object_type)].links
    assert len(stored[_ref(kept, before[kept].object_type)].links) == 1


def test_an_edit_list_with_a_picture_gives_no_deleted_handle_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    adds = [
        a.edit
        for s in lkext.PROVIDER.sections(current(proj, node_id))
        for a in s.actions
        if a.edit.get("action") == "add"
    ]
    for add in adds:
        records = set(model(proj, node_id).records())
        objects = {o.handle for o in model(proj, node_id).objects()}
        proj.edit_plugin_actions(current(proj, node_id), [add])
        created = [o for o in model(proj, node_id).objects() if o.handle not in objects]
        if created:
            break
    else:
        pytest.fail("No element creates a group object")
    sensor_model = model(proj, node_id)
    (element,) = [
        h
        for h in sensor_model.children(int(add["element"]))
        if h not in records and sensor_model.record(h).record_type == add["type"]
    ]
    obj = created[0]
    _link(proj, node_id, obj.number, "1/2/3")

    proj.edit_plugin_actions(
        current(proj, node_id),
        [
            {"action": "delete", "element": element, "confirm": True},
            {"action": "picture_add", "file": "C:\\Logo.PNG", "data": _png(20, 10)},
            add,
        ],
    )
    again = next(o for o in model(proj, node_id).objects() if o.number == obj.number)
    assert again.handle != obj.handle
    assert not rows(proj, node_id)[_ref(obj.number, obj.object_type)].links


def test_internal_links_see_the_project_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    number = model(proj, node_id).objects()[0].number
    _link(proj, node_id, number, "1/2/3")
    proj.edit_plugin_actions(
        current(proj, node_id), [{"action": "internal_create", "name": "Kitchen"}]
    )
    group = model(proj, node_id).internal_groups()[-1]
    proj.edit_plugin_actions(
        current(proj, node_id),
        [{"action": "internal_link", "group": group.handle, "object": number}],
    )
    obj = model(proj, node_id).objects()[0]
    # The group address the project links stays the sending one.
    assert obj.internal_links == (group.handle,) and not obj.internal_first
    assert obj.links == ((0x0A03, True),)


def test_questions_see_the_project_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    line = next(
        h
        for h in model(proj, node_id).records()
        if model(proj, node_id).record(h).record_type == lkext.RecordType.LINE
    )
    edit = {"action": "set", "element": line, "field": "function"}
    proj.edit_plugin_actions(current(proj, node_id), [{**edit, "value": "4"}])
    (number,) = [o.number for o in model(proj, node_id).objects() if o.owner == line]
    _link(proj, node_id, number, "1/2/3")
    # The plug-in asks before a function change drops the links of the line's object.
    with pytest.raises(PluginConfirmation):
        proj.edit_plugin_actions(current(proj, node_id), [{**edit, "value": "5"}])


def test_an_edit_without_a_change_adds_no_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    handle = model(proj, node_id).objects()[0].owner
    steps = len(proj.history())
    with pytest.raises(ValueError, match="'move' \\(edit 0\\): up must be"):
        proj.edit_plugin_actions(
            current(proj, node_id),
            [{"action": "move", "element": handle, "up": "false"}],
        )
    # The message names the edit, it does not repeat it (an edit can carry a picture).
    with pytest.raises(
        ValueError, match="'picture_add' \\(edit 1\\): the field 'data'"
    ) as error:
        proj.edit_plugin_actions(
            current(proj, node_id),
            [
                {"action": "internal_create", "name": "B"},
                {"action": "picture_add", "file": "x.png"},
            ],
        )
    assert "x.png" not in str(error.value)
    for edit, message in (
        ({}, "action None \\(edit 0\\)"),
        (
            {"action": "delete", "element": "x"},
            "'delete' \\(edit 0\\): element must be a whole number",
        ),
        (
            {"action": "picture_add", "file": "x.png", "data": "%%"},
            "'picture_add' \\(edit 0\\): data must be base64",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            proj.edit_plugin_actions(current(proj, node_id), [edit])
    proj.edit_plugin_actions(
        current(proj, node_id),
        [{"action": "internal_create", "name": "A", "confirm": "true"}],
    )
    group = model(proj, node_id).internal_groups()[-1]
    assert len(proj.history()) == steps + 1
    proj.edit_plugin_parameter(
        current(proj, node_id), f"gira-lkext:internal/{group.handle}/name", "A"
    )
    assert len(proj.history()) == steps + 1
    # A question is answered only by true, not by a text saying so.
    with pytest.raises(PluginConfirmation):
        proj.edit_plugin_actions(
            current(proj, node_id),
            [{"action": "internal_delete", "group": group.handle, "confirm": "true"}],
        )


def test_reset_gives_the_plugin_defaults_and_drops_the_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    fresh = set(model(proj, node_id).records())
    sections = lkext.PROVIDER.sections(current(proj, node_id))
    add = next(
        (a for s in sections for a in s.actions if a.edit["action"] == "add"), None
    )
    if add is not None:
        proj.edit_plugin_actions(current(proj, node_id), [add.edit])
    obj = model(proj, node_id).objects()[0]
    reference = _ref(obj.number, obj.object_type)
    ga = proj.create_group_address("1/2/3", "Time")
    assert ga is not None
    co = next(c for c in current(proj, node_id).com_objects if c.id == reference)
    assert co.db_id is not None
    proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    device_id = read_blob(
        proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME) or b""
    ).device_id
    # The configuration keeps its character set when none is imported any more.
    (config / lkext.CHARSET_FILE).unlink()

    reset = next(
        a
        for a in lkext.PROVIDER.sections(current(proj, node_id))[0].actions
        if a.edit == {"action": "reset"}
    )
    assert reset.label == S.GIRA_LKEXT_RESET
    with pytest.raises(PluginConfirmation) as question:
        proj.edit_plugin_actions(current(proj, node_id), [reset.edit])
    assert str(question.value) == S.GIRA_LKEXT_RESET_QUESTION
    proj.edit_plugin_actions(current(proj, node_id), [question.value.edit])

    stored = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    assert stored is not None
    blob = read_blob(stored)
    assert blob.device_id == device_id
    assert set(model(proj, node_id).records()) == fresh
    assert lkext._stream_charset(blob.stream) == CHARSET
    assert all(not c.links for c in rows(proj, node_id).values())
    assert proj.undo()
    assert [link.group_address_id for link in rows(proj, node_id)[reference].links] == [
        ga
    ]


def test_reset_of_an_unchanged_configuration_drops_the_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    from datetime import datetime

    class Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Frozen:
            return cls(2026, 12, 21, 8, 0, 0)

    # Setup and reset in the same second give the same data.
    monkeypatch.setattr(lkext, "datetime", Frozen)
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    obj = model(proj, node_id).objects()[0]
    _link(proj, node_id, obj.number, "1/2/3")
    data = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    before = len(proj.history())

    proj.edit_plugin_actions(
        current(proj, node_id), [{"action": "reset", "confirm": True}]
    )

    assert proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME) == data
    assert len(proj.history()) == before + 1
    assert all(not c.links for c in rows(proj, node_id).values())


def test_import_creates_or_leaves_out_the_group_addresses_the_project_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    from editor_gui.plugins.project.service import MissingGroupAddresses

    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    obj = model(proj, node_id).objects()[0]
    reference = _ref(obj.number, obj.object_type)
    ga = proj.create_group_address("1/2/3", "Time")
    assert ga is not None
    co = next(c for c in current(proj, node_id).com_objects if c.id == reference)
    assert co.db_id is not None
    proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    exported = proj.export_plugin_project(current(proj, node_id))
    proj.remove_group_address(ga)
    assert not rows(proj, node_id)[reference].links

    with pytest.raises(MissingGroupAddresses) as missing:
        proj.import_plugin_project(current(proj, node_id), exported)
    assert missing.value.addresses == (0x0A03,)
    assert "1/2/3" in str(missing.value)

    proj.import_plugin_project(current(proj, node_id), exported, group_addresses="none")
    assert not rows(proj, node_id)[reference].links
    # The plug-in data holds no link either, so reading it again links nothing.
    assert model(proj, node_id).objects()[0].links == ()
    assert all(ga.address != 0x0A03 for ga in proj._svc.group_addresses(proj._pid or 0))

    steps = len(proj.history())
    proj.import_plugin_project(
        current(proj, node_id), exported, group_addresses="create"
    )
    created = next(
        g for g in proj._svc.group_addresses(proj._pid or 0) if g.address == 0x0A03
    )
    assert [link.group_address_id for link in rows(proj, node_id)[reference].links] == [
        created.id
    ]
    assert model(proj, node_id).objects()[0].links == ((0x0A03, True),)
    # Creating the group addresses and importing is one undo step.
    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert all(ga.address != 0x0A03 for ga in proj._svc.group_addresses(proj._pid or 0))
    with pytest.raises(ValueError, match="group address handling"):
        proj.import_plugin_project(
            current(proj, node_id), exported, group_addresses="x"
        )


def test_import_takes_only_smartsensor_configurations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    _link(proj, node_id, model(proj, node_id).objects()[0].number, "1/2/3")
    exported = proj.export_plugin_project(current(proj, node_id))
    before = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)

    other = exported.replace(b"Application=0x5012", b"Application=0x1234")
    with pytest.raises(ValueError, match="another application"):
        proj.import_plugin_project(current(proj, node_id), other)
    assert proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME) == before

    stream = read_stream(exported)
    with pytest.raises(ValueError, match="no configuration"):
        proj.import_plugin_project(
            current(proj, node_id),
            write_stream(dataclasses.replace(stream, records=())),
        )
    broken = Model.read(stream)
    part = next(r for r in broken.records().values() if r.params[14] == 0x0A03)
    # A negative address is no link of the object and would still be compiled.
    for address in (0x10000, -1):
        records = tuple(
            dataclasses.replace(r, params=(*r.params[:14], address, *r.params[15:]))
            if r.handle == part.handle
            else r
            for r in stream.records
        )
        with pytest.raises(ValueError, match="invalid group addresses"):
            proj.import_plugin_project(
                current(proj, node_id),
                write_stream(dataclasses.replace(stream, records=records)),
            )
    assert proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME) == before

    # A file without the leading comment lines is a configuration as well.
    plain = exported[exported.index(b"<Version>") :]
    proj.import_plugin_project(current(proj, node_id), plain)
    assert model(proj, node_id).objects()[0].links == ((0x0A03, True),)


def test_a_file_of_another_device_takes_the_id_of_this_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    stored = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    assert stored is not None
    device_id = read_blob(stored).device_id
    exported = read_stream(proj.export_plugin_project(current(proj, node_id)))
    other = dataclasses.replace(
        exported,
        header=(
            ("fCompilerDataExtern", "0"),
            ("CompilerFile", "SmartSensor393227.cmp"),
        ),
        records=tuple(
            dataclasses.replace(r, params=(*r.params[:3], 393227, *r.params[4:]))
            if r.record_type == lkext.RecordType.SYSTEM
            else r
            for r in exported.records
        ),
    )

    proj.import_plugin_project(current(proj, node_id), write_stream(other))

    stream = model(proj, node_id).stream()
    (system,) = [r for r in stream.records if r.record_type == lkext.RecordType.SYSTEM]
    assert system.params[3] == device_id
    assert dict(stream.header)["CompilerFile"] == f"SmartSensor{device_id}.cmp"


def test_compile_and_download_take_the_project_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    device = current(proj, node_id)
    obj = model(proj, node_id).objects()[0]
    reference = _ref(obj.number, obj.object_type)
    ga = proj.create_group_address("1/2/3", "Time")
    assert ga is not None
    co = next(c for c in device.com_objects if c.id == reference)
    assert co.db_id is not None
    proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)

    with pytest.raises(ValueError, match="individual address"):
        lkext.PROVIDER.compile(device, None)
    communication = proj.group_communication_for(current(proj, node_id))
    assert communication is not None
    output = lkext.PROVIDER.compile(current(proj, node_id), communication)
    assert output.block("UserSoftwareUPCEEPROM") is not None
    image = read_x19(proj.export_plugin_image(current(proj, node_id)))
    assert [b.tag for b in image.blocks] == [b.tag for b in output.blocks]

    # The compiler output links the object; the stored configuration is left as it was.
    linked = Model.read(read_stream(proj.export_plugin_project(current(proj, node_id))))
    assert linked.objects()[0].links == ((0x0A03, True),)
    assert model(proj, node_id).objects()[0].links == ()

    prepared = proj.prepared_download(current(proj, node_id))
    assert prepared is not None and prepared.programming_allowed
    procedure = prepared.procedure_builder([]) if prepared.procedure_builder else []
    assert [type(c).__name__ for c in procedure] == [
        "LdCtrlConnect",
        "DeviceRoutine",
        "LdCtrlDisconnect",
    ]
    # The made-up application has no load procedures: the preview shows the routine's.
    download_module = importlib.import_module("xknxeditor.download.download")
    monkeypatch.setattr(download_module, "prepared_controls", lambda *args: procedure)
    shown = json.loads(json.dumps(preview(current(proj, node_id), prepared)))
    assert {"type": "DeviceRoutine", "name": "SmartSensor"} in shown["controls"]


def test_compile_takes_the_sending_address_chosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    obj = model(proj, node_id).objects()[0]
    _link(proj, node_id, obj.number, "1/2/4")
    first = _link(proj, node_id, obj.number, "1/2/3")
    reference = _ref(obj.number, obj.object_type)
    co = next(c for c in current(proj, node_id).com_objects if c.id == reference)
    assert co.db_id is not None

    def compiled() -> tuple[Any, list[tuple[str, ...]]]:
        device = current(proj, node_id)
        data = proj.export_plugin_project(device)
        image = read_x19(proj.export_plugin_image(device))
        links = Model.read(read_stream(data)).objects()[0].links
        return links, [block.lines for block in image.blocks]

    links, before = compiled()
    assert links == ((0x0A03, True), (0x0A04, False))
    other = next(ga.id for ga in proj.group_addresses if ga.id != first)
    assert proj.set_com_object_sending(co.db_id, other)
    links, after = compiled()
    assert links == ((0x0A04, True), (0x0A03, False))
    assert after != before
    assert proj.undo()
    assert compiled() == (((0x0A03, True), (0x0A04, False)), before)


def test_an_internal_group_that_sends_keeps_the_choice_from_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    number = model(proj, node_id).objects()[0].number
    proj.edit_plugin_actions(current(proj, node_id), [{"action": "internal_create"}])
    group = model(proj, node_id).internal_groups()[-1]
    # Linked before any group address, the internal group is the sending one.
    link = {"action": "internal_link", "group": group.handle, "object": number}
    proj.edit_plugin_actions(current(proj, node_id), [link])
    first = _link(proj, node_id, number, "1/2/4")
    _link(proj, node_id, number, "1/2/3")
    obj = model(proj, node_id).objects()[0]
    reference = _ref(obj.number, obj.object_type)
    co = next(c for c in current(proj, node_id).com_objects if c.id == reference)
    assert co.db_id is not None
    history = proj.history()
    with pytest.raises(ValueError) as error:
        proj.set_com_object_sending(co.db_id, first)
    assert str(error.value) == S.PLUGIN_DECIDES_SENDING
    assert proj.history() == history
    unlink = {**link, "action": "internal_unlink"}
    proj.edit_plugin_actions(current(proj, node_id), [unlink])
    assert proj.set_com_object_sending(co.db_id, first)


def _resources(proj: ProjectService, node_id: int) -> dict[str, str]:
    device = current(proj, node_id)
    mapping = proj.plugin_mapping(device)
    assert mapping is not None
    section = proj.plugin_sections(device, mapping)[-1]
    assert section.section == S.GIRA_LKEXT_RESOURCES
    assert not any(p.writable for p in section.parameters)
    return {p.name: p.value for p in section.parameters}


def test_resources_count_the_project_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))

    def used() -> dict[str, str]:
        return _resources(proj, node_id)

    before = used()
    assert list(before) == [
        "Memory status RAM",
        "Memory status EEPROM",
        "Parametered group addresses",
        "Parametered connections",
        "Objects",
        "Timer",
    ]
    assert before["Parametered group addresses"] == "0 / 112"
    ga = proj.create_group_address("1/2/3", "Time")
    assert ga is not None
    device = current(proj, node_id)
    for obj in model(proj, node_id).objects()[:2]:
        reference = _ref(obj.number, obj.object_type)
        co = next(c for c in device.com_objects if c.id == reference)
        assert co.db_id is not None
        proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)

    after = used()
    assert after["Parametered group addresses"] == "1 / 112"
    connections = int(before["Parametered connections"].split(" / ")[0])
    assert after["Parametered connections"] == f"{connections + 2} / 200"


def test_a_device_without_an_address_and_an_imported_image_have_their_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    first, second = (o.number for o in model(proj, node_id).objects()[:2])
    _link(proj, node_id, first, "1/2/3")
    _link(proj, node_id, second, "1/2/4")
    proj.edit_plugin_actions(current(proj, node_id), [{"action": "internal_create"}])
    group = model(proj, node_id).internal_groups()[-1]
    proj.edit_plugin_actions(
        current(proj, node_id),
        [{"action": "internal_link", "group": group.handle, "object": first}],
    )
    expected = _resources(proj, node_id)
    assert expected["Parametered group addresses"] == "2 / 112"
    image = proj.export_plugin_image(current(proj, node_id))

    other = proj.add_device("P-1", "HP-1", "SmartSensor 2", app, no_address=True)
    assert other is not None and not current(proj, other).individual_address
    proj.setup_plugin(current(proj, other))
    proj.import_plugin_project(current(proj, other), image)
    assert _resources(proj, other) == expected
    linked = Model.read(read_stream(proj.export_plugin_project(current(proj, other))))
    assert [obj.links for obj in linked.objects()[:2]] == [
        ((0x0A03, True),),
        ((0x0A04, True),),
    ]


def test_export_writes_the_project_links_with_the_exported_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    obj = model(proj, node_id).objects()[0]
    device = current(proj, node_id)
    co = next(
        c for c in device.com_objects if c.id == _ref(obj.number, obj.object_type)
    )
    assert co.db_id is not None
    for address in ("1/2/3", "1/2/4"):
        ga = proj.create_group_address(address, address)
        assert ga is not None
        proj.link_com_object_to_ga(co.db_id, ga, is_sending=address == "1/2/3")
    target = tmp_path / "out.knxproj"
    export_knxproj(
        proj.working_path, target, binary_data_transform=binary_data_for_export
    )
    with zipfile.ZipFile(target) as archive:
        name = next(n for n in archive.namelist() if n.endswith("244.5FInfo.dat"))
        exported = Model.read(read_blob(archive.read(name)).stream or read_stream(b""))
    first = exported.objects()[0]
    assert [address for address, _ in first.links] == [0x0A03, 0x0A04]
    assert set(exported.group_ids) >= {0x0A03, 0x0A04}
    assert all(exported.group_ids[a] > 0x10000 for a in (0x0A03, 0x0A04))


async def test_recovery_defaults_are_shown_in_the_ui_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any, config: Path
) -> None:
    (config / lkext.CHARSET_FILE).write_bytes(CHARSET)
    proj, node_id = sensor(tmp_path, monkeypatch, app)
    proj.setup_plugin(current(proj, node_id))
    device = current(proj, node_id)
    communication = proj.group_communication_for(device)
    image = recover.DeviceImage.from_output(
        lkext.PROVIDER.compile(device, communication)
    )
    # A knob sensitivity without a meaning: the reconstruction takes the default.
    flash = bytearray(image.flash)
    flash[0x4F] = 0
    image = dataclasses.replace(image, flash=bytes(flash))

    async def read_device(programmer: object) -> recover.DeviceImage:
        return image

    monkeypatch.setattr(recover, "read_device", read_device)
    programmer = SimpleNamespace(skip_property_verify_probe=lambda: None)
    read = await lkext.PROVIDER.read_device(programmer, device)
    assert read.losses == (
        S.GIRA_LKEXT_RECOVERY_DEFAULTS,
        "Display: Sensitivity of rotary button = High",
    )

    before = get_locale()
    set_locale("de")
    try:
        read = await lkext.PROVIDER.read_device(programmer, device)
    finally:
        set_locale(before)
    assert read.losses[1:] == ("Display: Empfindlichkeit des Drehknopfes = Hoch",)
