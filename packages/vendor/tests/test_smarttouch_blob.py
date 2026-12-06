"""SmartTouch `CommissioningTool` blob: structure, and byte equality with the original serializer."""

import base64
import dataclasses
import hashlib
import json
import os
import zipfile
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.vendor.powertool.nrbf import (
    ArrayInfo,
    ClassInfo,
    Document,
    Record,
    Reference,
    TypeInfo,
    read_document,
    write_document,
)
from xknxeditor.vendor.smarttouch.blob import (
    ABB_SMARTTOUCH_10,
    ABB_TOUCH,
    BLOB_NAME,
    SMARTTOUCH_10,
    TOOL_VERSION,
    TOOLS,
    TOUCH,
    BoxedValue,
    Connector,
    Control,
    ControlType,
    Favourite,
    GroupObjectRefValue,
    GroupObjectSnapshot,
    ModuleInstance,
    NavigationItem,
    Number,
    NumberType,
    PagePicture,
    ParameterRefValue,
    ParameterSnapshot,
    ProjectData,
    SpecialApplication,
    Tool,
    read_project_data,
    tool_for,
    write_project_data,
)

ARCHIVE = "ct_oracle.zip"
ASSEMBLY = (
    "BJE.CommissioningTool.CTUI, Version=1.3.11.0, Culture=neutral, "
    "PublicKeyToken=4479562c9fa1ccaf"
)
APP = "v0007_6136_0032"


def oracle_path() -> Path:
    override = os.environ.get("XKNX_SMARTTOUCH_FIXTURES")
    root = (
        Path(override)
        if override is not None
        else Path(__file__).resolve().parent / "fixtures" / "smarttouch"
    )
    return root / ARCHIVE


def open_oracle() -> zipfile.ZipFile:
    if not oracle_path().is_file():
        pytest.skip(f"Local SmartTouch serializer archive unavailable: {ARCHIVE}")
    return zipfile.ZipFile(oracle_path())


def oracle_cases() -> list[dict[str, Any]]:
    if not oracle_path().is_file():
        return []
    with open_oracle() as archive:
        specs = {
            c["name"]: c["data"]
            for c in json.loads(archive.read("cases.json"))["cases"]
        }
        cases = json.loads(archive.read("manifest.json"))["cases"]
    return [{**case, "spec": specs[case["name"]]} for case in cases]


CASES = oracle_cases()


# Case specs use the original member names; these convert them independently of the reader.


NUMBER_TYPES = {
    "Int32": NumberType.INT32,
    "UInt32": NumberType.UINT32,
    "Int64": NumberType.INT64,
    "UInt64": NumberType.UINT64,
    "Single": NumberType.SINGLE,
    "Double": NumberType.DOUBLE,
}


def spec_value(value: Any) -> BoxedValue:
    if value is None or isinstance(value, str):
        return value
    ((kind, number),) = value.items()
    if kind == "String":
        return number
    if kind == "ControlType":
        return ControlType(number)
    return Number(number, NUMBER_TYPES[kind])


def spec_bytes(value: str | None) -> bytes | None:
    return None if value is None else base64.b64decode(value)


def spec_items(value: list[Any] | None, convert: Any) -> tuple[Any, ...] | None:
    return None if value is None else tuple(convert(item) for item in value)


def spec_parameter(d: dict[str, Any]) -> ParameterSnapshot:
    return ParameterSnapshot(
        d.get("Name"), spec_value(d.get("Value")), d.get("ParameterRefId"), d.get("Tag")
    )


def spec_navigation(d: dict[str, Any]) -> NavigationItem:
    return NavigationItem(
        parent_id=d.get("parentId", 0),
        id=d.get("Id", 0),
        index=d.get("Index", 0),
        control_type=ControlType(d.get("type", 0)),
        is_expanded=d.get("IsExpanded", False),
        parameters=spec_items(d.get("ParameterInstanceRefs"), spec_parameter),
        group_objects=spec_items(
            d.get("ComObjectInstanceRefs"),
            lambda g: GroupObjectSnapshot(g.get("GroupObjectRefId"), g.get("Tag")),
        ),
        controls=spec_items(
            d.get("ControlInstanceCollection"),
            lambda c: Control(
                c["DisplayName"],
                c["ColorScheme"],
                c["ParentId"],
                c["FunctionCode"],
                c["Index"],
                c["Position"],
                c["ControlSizeColumn"],
                c["ControlSizeRow"],
                c["Bubble"],
            ),
        ),
        type_picture=d.get("TypePicture"),
        page_picture=d.get("PagePicture"),
        page_picture_bytes=spec_bytes(d.get("PagePictureBytes")),
    )


def spec_special(d: dict[str, Any]) -> SpecialApplication:
    return SpecialApplication(d["Id"], d["name"], d["functioncode"])


def spec_parameter_ref(d: dict[str, Any]) -> ParameterRefValue:
    return ParameterRefValue(d["Name"], d["RefId"], spec_value(d["Value"]), d["Tag"])


def spec_group_object_ref(d: dict[str, Any]) -> GroupObjectRefValue:
    return GroupObjectRefValue(
        d["RefId"],
        tuple(Connector(c["address"], c["send"], c["name"]) for c in d["Connectors"]),
        d["Tag"],
        d["Flags"],
        d["SubTypeNumber"],
    )


def spec_project(d: dict[str, Any]) -> ProjectData:
    def items(name: str, convert: Any) -> Any:
        return spec_items(d.get(name, []), convert)

    return ProjectData(
        application_program_version=d.get("ApplicationProgramVersion"),
        tool_version=d.get("ToolVersion"),
        panel_root_expanded=d.get("PanelRootExpanded", True),
        home_room=spec_navigation(d.get("HomeRoom", {})),
        start_pages=items("StartPages", spec_navigation),
        floors=items("Floors", spec_navigation),
        rooms=items("Rooms", spec_navigation),
        pages=items("Pages", spec_navigation),
        favourites=items(
            "Favourites",
            lambda f: Favourite(
                f.get("Buble"),
                f.get("name"),
                f.get("index", 0),
                f.get("functioncode", 0),
                f.get("ControlSizeColumn", 0),
                f.get("ControlSizeRow", 0),
                spec_items(f.get("ParameterInstanceRefs"), spec_parameter),
            ),
        ),
        alarm_messages=items("Alarmmessages", spec_special),
        scenes_actuators=items("Scenesactuators", spec_special),
        logic_functions=items("Logicfunctions", spec_special),
        rtc_internals=items("RTCInternals", spec_special),
        time_programs=items("Timeprograms", spec_special),
        parameter_refs=items("ParameterInstanceRefs", spec_parameter_ref),
        group_object_refs=items("ComObjectInstanceRefs", spec_group_object_ref),
        module_instances=items(
            "ModuleInstances",
            lambda m: ModuleInstance(
                m["ModuleId"],
                tuple(spec_parameter_ref(p) for p in m["ParameterRefInstances"]),
                tuple(spec_group_object_ref(g) for g in m["GroupObjectRefInstances"]),
            ),
        ),
        page_pictures=items(
            "PagePictures",
            lambda p: PagePicture(p["CustomFile"], spec_bytes(p["Data"])),
        ),
    )


def oracle_blob(name: str) -> bytes:
    with open_oracle() as archive:
        return archive.read(f"blobs/{name}.bin")


def test_oracle_archive_is_complete():
    with open_oracle() as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["assembly"] == ASSEMBLY
        for case in manifest["cases"]:
            blob = archive.read(f"blobs/{case['name']}.bin")
            assert len(blob) == case["size"]
            assert hashlib.sha256(blob).hexdigest() == case["sha256"]
    assert len(CASES) >= 20


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_write_matches_original_serializer(case: dict[str, Any]):
    assert write_project_data(spec_project(case["spec"])) == oracle_blob(case["name"])


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_read_original_serializer_output(case: dict[str, Any]):
    blob = oracle_blob(case["name"])
    data = read_project_data(blob)
    assert data == spec_project(case["spec"])
    assert write_project_data(data) == blob


OTHER_TOOLS = (ABB_TOUCH, SMARTTOUCH_10, ABB_SMARTTOUCH_10)


def for_tool(data: ProjectData, tool: Tool) -> ProjectData:
    """``data`` as ``tool`` writes it: an older tool has no group object flags."""

    def group_object(ref: GroupObjectRefValue) -> GroupObjectRefValue:
        if tool.group_object_flags:
            return ref
        return dataclasses.replace(ref, flags=None, sub_type_number=None)

    return dataclasses.replace(
        data,
        tool=tool,
        group_object_refs=tuple(map(group_object, data.group_object_refs)),
        module_instances=tuple(
            dataclasses.replace(
                m, group_objects=tuple(map(group_object, m.group_objects))
            )
            for m in data.module_instances
        ),
    )


@pytest.mark.parametrize("tool", OTHER_TOOLS, ids=lambda t: t.assembly)
@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_each_tool_matches_its_serializer(case: dict[str, Any], tool: Tool):
    with open_oracle() as archive:
        manifest = json.loads(archive.read(f"tools/{tool.assembly}/manifest.json"))
        blob = archive.read(f"tools/{tool.assembly}/{case['name']}.bin")
    assert manifest["assembly"] == tool.library
    expected = for_tool(spec_project(case["spec"]), tool)
    assert write_project_data(expected) == blob
    assert read_project_data(blob) == expected


@pytest.mark.parametrize(
    ("application_id", "tool"),
    [
        ("M-0007_A-6136-32-8B05", TOUCH),
        ("M-0002_A-6136-32-DB80-O0007", ABB_TOUCH),
        ("M-0007_A-8236-20-B61E-O0225", TOUCH),
        ("M-0002_A-4352-10-86B0-O0007", ABB_TOUCH),
        ("M-0007_A-6136-50-1234", SMARTTOUCH_10),
        ("M-0007_A-6136-76-9470", SMARTTOUCH_10),
        ("M-0002_A-6136-72-5366-O0007", ABB_SMARTTOUCH_10),
    ],
)
def test_tool_of_an_application(application_id: str, tool: Tool):
    assert tool_for(application_id) == tool


def test_unknown_assembly_is_refused():
    other = Tool("Other.CTUI", "1.0.0.0", TOUCH.namespace)
    assert other not in TOOLS
    with pytest.raises(ValueError, match="Unexpected SmartTouch type"):
        read_project_data(write_project_data(ProjectData(APP, tool=other)))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_nrbf_document_round_trips_original_output(case: dict[str, Any]):
    blob = oracle_blob(case["name"])
    assert write_document(read_document(blob)) == blob


# Structure, without the archive.


def page(ident: int, controls: int) -> NavigationItem:
    return NavigationItem(
        parent_id=1000,
        id=ident,
        control_type=ControlType.PAGE,
        parameters=(
            ParameterSnapshot(
                "P-2774-ControlName",
                "Küche",
                "M-0007_A-6136-32-0000_P-1_R-1",
                "03FA2688",
            ),
            ParameterSnapshot("P-2774-ControlId", Number(ident, NumberType.INT64)),
            ParameterSnapshot("P-2774-Position", Number(0, NumberType.UINT32)),
        ),
        group_objects=(),
        controls=tuple(
            Control(f"Taster {i}", 1, ident, 1100, i + 1, i, 1, 1)
            for i in range(controls)
        ),
        type_picture=False,
    )


RICH = ProjectData(
    APP,
    home_room=NavigationItem(
        1000,
        1000,
        0,
        ControlType.ROOM,
        True,
        (
            ParameterSnapshot("ControlType", ControlType.ROOM),
            ParameterSnapshot("ParentId", Number(1000)),
            ParameterSnapshot("ControlName", "Startseiten"),
        ),
    ),
    start_pages=(page(1000, 3),),
    floors=(NavigationItem(1000, 3001, 0, ControlType.FLOOR, parameters=()),),
    rooms=(NavigationItem(3001, 10000, 0, ControlType.ROOM),),
    pages=(page(10200, 5), page(10300, 0)),
    favourites=(Favourite(True, "Favorit", 1, 1100, 2, 1, ()),),
    alarm_messages=(SpecialApplication(5201, "Alarm", 0),),
    rtc_internals=None,
    time_programs=(SpecialApplication(4301, "Zeit", 0),),
    parameter_refs=(ParameterRefValue("n", "r", Number(1.5, NumberType.DOUBLE), "t"),),
    group_object_refs=(
        GroupObjectRefValue("o", (Connector(0x0801, True, "Licht"),), None, 0x14, None),
    ),
    module_instances=(ModuleInstance("m", (), ()),),
    page_pictures=(PagePicture("a.jpg", b"\xff\xd8"),),
)


def records(document: Document, name: str) -> list[Record]:
    return [
        o
        for o in document.objects.values()
        if isinstance(o, Record) and o.type_name == name
    ]


def test_round_trip_keeps_every_field():
    assert BLOB_NAME == "CommissioningTool"
    assert read_project_data(write_project_data(RICH)) == RICH
    default = ProjectData(APP)
    assert default.tool_version == TOOL_VERSION
    assert read_project_data(write_project_data(default)) == default


def test_header_names_the_original_assembly():
    data = write_project_data(ProjectData(APP))
    document = read_document(data)
    assert document.root == Reference(1)
    assert document.libraries == {2: ASSEMBLY}
    root = document.objects[1]
    assert isinstance(root, Record)
    assert root.type_name == "BJE.CommissioningTool.Model.CTProjectData"
    assert document.resolve(root.members["<ToolVersion>k__BackingField"]) == "1.3.11.0"
    assert (
        document.resolve(root.members["<ApplicationProgramVersion>k__BackingField"])
        == APP
    )


def test_lists_have_the_capacity_and_version_of_added_items():
    document = read_document(write_project_data(RICH))
    collections = records(
        document, "BJE.CommissioningTool.CTUI.Model.ControlInstanceCollection"
    )
    shapes = []
    for collection in collections:
        items = document.resolve(collection.members["List`1+_items"])
        assert isinstance(items, list)
        size = collection.members["List`1+_size"]
        assert collection.members["List`1+_version"] == size
        shapes.append((size, len(items), items.count(None)))
    assert shapes == [(3, 4, 1), (5, 8, 3), (0, 0, 0)]


def test_empty_lists_share_one_array_per_element_type():
    document = read_document(write_project_data(ProjectData(APP)))
    root = document.objects[1]
    assert isinstance(root, Record)
    arrays = {}
    for name in (
        "StartPages",
        "Floors",
        "Rooms",
        "Pages",
        "Alarmmessages",
        "Timeprograms",
    ):
        lst = document.resolve(root.members[name])
        assert isinstance(lst, Record)
        arrays[name] = lst.members["_items"]
    assert (
        arrays["StartPages"] == arrays["Floors"] == arrays["Rooms"] == arrays["Pages"]
    )
    assert arrays["Alarmmessages"] == arrays["Timeprograms"] != arrays["Pages"]
    assert len(document.arrays) == 7


def test_empty_strings_are_one_shared_string():
    data = ProjectData(
        "",
        tool_version="",
        alarm_messages=(SpecialApplication(1, ""), SpecialApplication(2, "x")),
    )
    document = read_document(write_project_data(data))
    assert [v for v in document.objects.values() if v == ""] == [""]
    assert read_project_data(write_project_data(data)) == data


def test_nullable_metadata_follows_the_first_instance():
    def flag_types(first: int | None) -> tuple[TypeInfo, ...]:
        refs = (
            GroupObjectRefValue("a", flags=first),
            GroupObjectRefValue("b", flags=4),
        )
        document = read_document(
            write_project_data(ProjectData(APP, group_object_refs=refs))
        )
        (info,) = {
            c
            for c in document.classes.values()
            if c.name.endswith("GroupObjectRefInstance")
        }
        return info.types

    assert flag_types(None)[3] == TypeInfo(
        3,
        "System.Nullable`1[[System.Byte, mscorlib, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089]]",
    )
    assert flag_types(1)[3] == TypeInfo(3, "System.Byte")


def test_boxed_values_keep_their_runtime_type():
    values: list[BoxedValue] = [
        Number(-5),
        Number(4294967295, NumberType.UINT32),
        Number(-(2**40), NumberType.INT64),
        Number(2**64 - 1, NumberType.UINT64),
        Number(0.25, NumberType.SINGLE),
        Number(-0.1, NumberType.DOUBLE),
        "Wert",
        "",
        None,
        ControlType.SCENES_ACTUATOR,
    ]
    data = ProjectData(
        APP,
        pages=(
            NavigationItem(
                parameters=tuple(ParameterSnapshot(value=v) for v in values)
            ),
        ),
    )
    document = read_document(write_project_data(data))
    assert read_project_data(write_project_data(data)) == data
    kinds = {
        k
        for (identity, name), k in document.primitives.items()
        if name == "<Value>k__BackingField"
    }
    assert kinds == {6, 8, 9, 11, 15, 16}
    enums = [
        i
        for i, o in document.objects.items()
        if isinstance(o, Record) and o.type_name.endswith("ControlType")
    ]
    # Enum fields are written in place (negative ids), the boxed enum as its own object.
    assert sum(i > 0 for i in enums) == 1
    assert sum(i < 0 for i in enums) == 2


def test_page_controls_keep_their_fields():
    control = Control("Decke", -1, 10200, 1300, 3, 15, 4, 3, True)
    data = ProjectData(APP, pages=(NavigationItem(id=10200, controls=(control,)),))
    assert read_project_data(write_project_data(data)).pages[0].controls == (control,)


@pytest.mark.parametrize(
    "data",
    [
        ProjectData(APP, alarm_messages=(SpecialApplication(2**31),)),
        ProjectData(APP, pages=(NavigationItem(controls=(Control(position=-1),)),)),
        ProjectData(
            APP,
            pages=(NavigationItem(parameters=(ParameterSnapshot(value=Number(1.5)),)),),
        ),
        ProjectData(APP, group_object_refs=(GroupObjectRefValue(flags=256),)),
    ],
)
def test_write_rejects_out_of_range_values(data: ProjectData):
    with pytest.raises(ValueError, match="Invalid SmartTouch project data"):
        write_project_data(data)


def test_read_rejects_other_graphs():
    with pytest.raises(ValueError, match="Invalid SmartTouch project data"):
        read_project_data(b"\x00" * 40)
    other = Document(
        Reference(1),
        {1: Record("Other", {"x": 1})},
        0,
        classes={1: ClassInfo("Other", ("x",), (TypeInfo(0, 8),))},
    )
    with pytest.raises(ValueError, match="Unexpected SmartTouch type Other"):
        read_project_data(write_document(other))
    blob = bytearray(write_project_data(ProjectData(APP)))
    position = blob.index(b"PanelRootExpanded")
    blob[position : position + 5] = b"Panel"[::-1]
    with pytest.raises(ValueError, match="Missing SmartTouch member"):
        read_project_data(bytes(blob))


def test_read_rejects_unsupported_boxed_value():
    data = write_project_data(
        ProjectData(
            APP,
            pages=(NavigationItem(parameters=(ParameterSnapshot(value=Number(1)),)),),
        )
    )
    document = read_document(data)
    key = next(k for k in document.primitives if k[1] == "<Value>k__BackingField")
    document.primitives[key] = 1
    record = document.objects[key[0]]
    assert isinstance(record, Record)
    record.members["<Value>k__BackingField"] = True
    with pytest.raises(ValueError, match="Unsupported SmartTouch value"):
        read_project_data(write_document(document))


def test_nrbf_writer_runs_null_items_and_writes_strings_in_place():
    def document(items: list[Any]) -> Document:
        return Document(
            Reference(1),
            {1: items, 2: "text"},
            0,
            arrays={1: ArrayInfo(16, TypeInfo(2))},
        )

    def body(items: list[Any]) -> bytes:
        data = write_document(document(items))
        assert read_document(data).objects[1] == items
        return data[17 + 9 : -1]

    assert body([None]) == b"\x0a"
    assert body([None] * 2) == b"\x0d\x02"
    assert body([None] * 255) == b"\x0d\xff"
    assert body([None] * 256) == b"\x0e\x00\x01\x00\x00"
    # The first use of a string writes it, later ones refer to it.
    assert body([Reference(2), None, Reference(2)]) == (
        b"\x06\x02\x00\x00\x00\x04text\x0a\x09\x02\x00\x00\x00"
    )
