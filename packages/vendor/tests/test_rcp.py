"""The Busch-Jaeger/ABB SMARTtouch (RCP) reader, on a made-up panel the tests write."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib

import pytest

from packages.vendor.tests.rcp_fixtures import (
    DIM_VALUE,
    INTERNAL,
    NIGHT,
    SWITCH,
    SWITCH_STATUS,
    Obj,
    _channel,
    _definition,
    _function,
    _object,
    _parameter,
    _variable,
    array_list,
    document,
    enum,
    panel_blob,
    panel_stream,
    project_root,
    serialize,
    system_b_download,
)
from xknxeditor.vendor.rcp import (
    PAGES,
    Link,
    ObjectFlags,
    Panel,
    RcpError,
    object_dpt,
    object_size,
    project_stream,
    read_panel,
    read_project,
    sections,
)
from xknxeditor.vendor.rcp import blob as rcp_blob
from xknxeditor.vendor.rcp import reader as rcp_reader


@pytest.fixture(scope="module")
def panel() -> Panel:
    return read_panel(panel_blob())


def test_functions_in_display_order(panel: Panel) -> None:
    assert [(f.key, f.name) for f in panel.functions] == [
        ("Prod_BasicSettings", "Basic settings"),
        (PAGES, "Pages"),
        ("Prod_TimePrograms", "Prod_TimePrograms"),  # no text: its key
    ]
    assert panel.function("Prod_TimePrograms") is panel.functions[2]
    assert panel.function("missing") is None


def test_pages_and_controls(panel: Panel) -> None:
    first, second = panel.pages
    assert (first.title, first.kind, first.active) == ("Page 1: Kitchen", "Page", True)
    assert first.symbols == (("Symbol for page", 12),)
    control, unused = first.channels
    assert control.title == "Control 1: Ceiling light"
    assert (control.kind, control.active, control.application) == (
        "Push button",
        True,
        "App_CtrlSTaster",
    )
    assert control.key == "Prod_HomepageButtons+Ch_Page1+Ch_Control1"
    assert control.symbols == (("Symbol", 17),)
    assert (unused.active, unused.kind, unused.objects) == (False, "", ())
    # "Inaktiv" (German) also marks an unused channel; a kind without text comes from
    # the product data's application name.
    assert not second.active
    assert second.channels[0].kind == "Value"
    assert panel.start_page == "Page 2"


def test_settings(panel: Panel) -> None:
    general = panel.functions[0].channels[0]
    start = general.setting("Par_StartPageUse")
    assert start is not None
    assert (start.label, start.value, start.raw, start.kind) == (
        "Start page",
        "Page 2",
        1,
        "choice",
    )
    brightness = general.setting("Par_Brightness")
    assert brightness is not None
    assert (brightness.value, brightness.raw, brightness.kind) == (
        "42.5",
        42.5,
        "number",
    )
    display = general.setting("Par_Display")
    assert display is not None
    assert (display.kind, display.value, display.raw) == ("group", "", None)
    assert [(s.key, s.value, s.visible) for s in display.settings] == [
        ("Par_Contrast", "7", True),
        ("Par_Hidden", "3", False),
    ]
    assert general.setting("Par_Hidden") is display.settings[1]  # nested
    holidays = general.setting("Par_Holidays")
    assert holidays is not None
    assert holidays.kind == "table"
    assert general.setting("Par_None") is None
    mode = panel.pages[0].channels[0].setting("Par_Mode")
    assert mode is not None
    assert (mode.value, mode.raw) == ("Toggle", 0x20)  # 0x20 in mask 0x30: option 2
    delay = panel.functions[2].channels[0].setting("Par_Delay")
    assert delay is not None
    assert (delay.kind, delay.value) == ("time", "90")


def test_objects_are_numbered_in_tree_order(panel: Panel) -> None:
    objects = panel.objects
    assert [(o.number, o.name, o.size) for o in objects] == [
        (1, "Night mode", "1 Bit"),
        (2, "Switch", "1 Bit"),
        (3, "Value", "1 Byte"),  # the type of its group address
        (4, "Value", "2 Bytes"),
        (5, "Output", None),
    ]
    assert objects[1].key == "App_CtrlSTaster+Obj_Switch"
    assert objects[2].dpt == "DPT-5"
    assert objects[4].dpt == ""
    assert objects[1].links == (
        Link(SWITCH, "Light", True),
        Link(SWITCH_STATUS, "Light status", False),
    )
    assert objects[2].links[1] == Link(INTERNAL, "", True, internal=True)
    assert panel.links == 5
    assert panel.group_addresses == {
        SWITCH: "Light",
        SWITCH_STATUS: "Light status",
        DIM_VALUE: "Dim value",
        NIGHT: "Night",
    }


def test_flags_and_descriptor(panel: Panel) -> None:
    night, switch, value, unlinked, _ = panel.objects
    assert night.flags == ObjectFlags(True, False, True, False, True, False)
    assert switch.flags.transmit and not switch.flags.read
    assert value.flags.read_on_init
    # C only when linked; priority low (3)
    assert night.flags.descriptor(True) == 0x80 | 0x10 | 0x04 | 0x03
    assert night.flags.descriptor(False) == 0x80 | 0x10 | 0x03
    assert value.flags.descriptor(True) == 0x20 | 0x10 | 0x08 | 0x04 | 0x03
    assert unlinked.flags.descriptor(False) == 0x40 | 0x08 | 0x03


@pytest.mark.parametrize(
    ("object_type", "size", "dpt"),
    [
        (1, "1 Bit", "DPT-1"),
        (2, "4 Bit", "DPT-3"),
        (3, "1 Bit", "DPT-1"),
        (4, "1 Bit", "DPT-1"),
        (5, "2 Bit", "DPT-2"),
        (6, "3 Bytes", "DPST-10-1"),
        (7, "3 Bytes", "DPST-11-1"),
        (8, "2 Bytes", "DPT-9"),
        (9, "2 Bytes", "DPT-9"),
        (10, "2 Bytes", "DPT-9"),
        (11, "1 Byte", "DPT-5"),
        (12, "1 Byte", "DPT-5"),
        (13, "1 Byte", "DPT-5"),
        (14, "1 Byte", "DPT-5"),
        (15, "1 Byte", "DPT-5"),
        (16, "4 Bytes", "DPT-13"),
        (17, "4 Bytes", "DPT-12"),
        (18, "2 Bytes", "DPT-8"),
        (19, "2 Bytes", "DPT-7"),
        (20, "2 Bytes", "DPT-9"),
        (21, "2 Bytes", "DPT-9"),
        (22, "2 Bytes", "DPT-9"),
        (23, "2 Bytes", "DPT-9"),
        (24, "1 Byte", ""),
        (25, "2 Bytes", ""),
        (26, "3 Bytes", ""),
        (27, "4 Bytes", ""),
        (28, "14 Bytes", "DPT-16"),
        (29, "4 Bytes", "DPT-14"),
        (30, "14 Bytes", "DPT-16"),
        (0, None, ""),
        (99, None, ""),
    ],
)
def test_object_types(object_type: int, size: str | None, dpt: str) -> None:
    assert (object_size(object_type), object_dpt(object_type)) == (size, dpt)
    obj = _object("Object", "Object", object_type, "C")
    parsed = read_panel(
        serialize(_root([_channel("C", "C", "App", objects=[obj])]))
    ).objects[0]
    assert (parsed.size, parsed.dpt) == (size, dpt)


def test_the_stream_itself_is_read() -> None:
    assert len(read_panel(panel_stream()).objects) == 5


def test_sections() -> None:
    found = sections(panel_blob())
    assert set(found) == {"RCPX", "SYSB"}
    assert found["SYSB"] == b"\x01\x02\x03\x04"
    with pytest.raises(RcpError, match="Not a Busch-Jaeger RCP"):
        sections(b"SYSB" + struct.pack("<I", 0))
    with pytest.raises(RcpError, match="Not a Busch-Jaeger RCP"):
        sections(b"RCPX" + struct.pack("<I", 99))  # longer than the data


def _section(archive: bytes) -> bytes:
    return b"RCPX" + struct.pack("<I", len(archive)) + archive


def _local_entry(
    payload: bytes, method: int = 8, name: bytes = b"rcpblob.tmp"
) -> bytes:
    data = zlib.compress(payload)[2:-4] if method == 8 else payload
    header = struct.pack(
        "<4sHHHHHIIIHH",
        b"PK\x03\x04",
        20,
        0,
        method,
        0,
        0,
        zlib.crc32(payload),
        len(data),
        len(payload),
        len(name),
        0,
    )
    return header + name + data


def test_archive_without_central_directory() -> None:
    stream = panel_stream()
    assert project_stream(_section(_local_entry(stream))) == stream
    assert project_stream(_section(_local_entry(stream, method=0))) == stream


@pytest.mark.parametrize(
    ("archive", "message"),
    [
        (b"PK", "damaged"),
        (_local_entry(b"x", name=b"other.bin"), "damaged"),
        (_local_entry(b"x", method=12), "unknown compression"),
    ],
)
def test_damaged_archives(archive: bytes, message: str) -> None:
    with pytest.raises(RcpError, match=message):
        project_stream(_section(archive))


def test_damaged_deflate_data() -> None:
    entry = bytearray(_local_entry(b"\xff\xff\xff", method=0))
    entry[8] = 8  # deflate, with an invalid block type
    with pytest.raises(RcpError, match="damaged"):
        project_stream(_section(bytes(entry)))


def test_too_large_projects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rcp_blob, "MAX_PROJECT_SIZE", 10)
    with pytest.raises(RcpError, match="too large"):
        project_stream(system_b_download(b"x" * 100))
    with pytest.raises(RcpError, match="too large"):
        project_stream(_section(_local_entry(b"x" * 100)))


def test_not_a_project() -> None:
    with pytest.raises(RcpError, match="Not a Busch-Jaeger RCP project"):
        read_panel(serialize(Obj("Other.Root", {"a": 1})))
    with pytest.raises(RcpError, match="damaged"):
        read_panel(system_b_download(b"\x00garbage"))


def test_zip_with_other_entries_falls_back() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("other.txt", b"x")
    with pytest.raises(RcpError, match="damaged"):
        project_stream(_section(buffer.getvalue()))


def test_padding_of_the_tool_buffer_is_ignored() -> None:
    assert len(read_panel(panel_stream() + bytes(1000)).objects) == 5


def test_limits_of_the_shared_reader() -> None:
    from xknxeditor.vendor.powertool.nrbf import Limits, read_document

    stream = panel_stream()
    assert read_document(stream).root.id == 1  # a small project fits the default limits
    with pytest.raises(ValueError, match="record limit"):
        read_document(stream, Limits(records=10))
    with pytest.raises(ValueError, match="collection limit"):
        read_document(stream, Limits(cells=10))
    with pytest.raises(ValueError, match="oversized"):
        read_document(stream, Limits(size=100))


def test_graph_navigation_edge_cases() -> None:
    from xknxeditor.vendor.powertool.nrbf import Document, Record, Reference
    from xknxeditor.vendor.rcp.reader import _Graph

    plain = Record("Test.Plain", {"a": 1})
    graph = _Graph(Document(Reference(1), {1: plain, 2: b"\x01\x02"}, 0))
    assert graph.items(plain) == []  # not a list
    assert graph.items(Reference(2)) == [1, 2]
    assert graph.items(Record("List", {"_items": Reference(2), "_size": 1})) == [1]
    assert graph.items(5) == []
    assert graph.mapping(5) == {}
    assert graph.member(plain, "a", "b") is None


def test_dangling_reference_is_damage() -> None:
    from xknxeditor.vendor.powertool.nrbf import Document, Record, Reference
    from xknxeditor.vendor.rcp import read_project

    root = Record("BJE.rcp.RCPData.InnerProject", {"project": Reference(9)})
    with pytest.raises(RcpError, match="damaged"):
        read_project(Document(Reference(1), {1: root}, 0))


def _root(
    channels: list[Obj], products: Obj | None = None, names: list[Obj] | None = None
) -> Obj:
    return project_root(
        [_function("Function", "Function", 0, channels)], products, names
    )


@pytest.mark.parametrize("kind", [11, 22, 24, 25])
@pytest.mark.parametrize(
    "initialized,stored,expected",
    [
        (False, None, "Default"),
        (False, "ignored", "Default"),
        (True, "", ""),
        (True, "Caption", "Caption"),
    ],
)
def test_string_types_and_initialization(
    kind: int, initialized: bool, stored: str | None, expected: str
) -> None:
    parameter = _parameter(
        "App+Par_ButtonText",
        _definition("Text", "Text", kind, text_default="Default"),
        text=stored,
        string_initialized=initialized,
    )
    value = (
        read_panel(
            serialize(
                _root([_channel("Channel", "Channel", "App", parameters=[parameter])])
            )
        )
        .functions[0]
        .channels[0]
    )
    assert (value.settings[0].value, value.settings[0].raw, value.settings[0].kind) == (
        expected,
        stored,
        "text",
    )
    assert value.text == expected


@pytest.mark.parametrize(
    "initialized,stored,expected",
    [(False, 99.0, "12.5"), (True, 0.0, "0"), (True, 42.5, "42.5")],
)
def test_float_initialization(initialized: bool, stored: float, expected: str) -> None:
    parameter = _parameter(
        "App+Float",
        _definition("Float", "Float", 18, float_default=12.5),
        number=stored,
        float_initialized=initialized,
    )
    setting = (
        read_panel(
            serialize(_root([_channel("C", "C", "App", parameters=[parameter])]))
        )
        .functions[0]
        .channels[0]
        .settings[0]
    )
    assert (setting.value, setting.raw) == (expected, stored)


@pytest.mark.parametrize(
    "kind,raw,mask,shift,size,subtype,expected",
    [
        (10, 0x35, 0x30, 2, 1, 0, "12"),
        (10, 99, 0, 0, 1, 0, "0"),
        (9, 0xF0, 0x0F, 2, 1, 0, "-16"),
        (9, 0xFFFE, 0xFFFF, 0, 2, 0, "-2"),
        (9, 0xFFFFFFFD, 0xFFFFFFFF, 0, 4, 0, "-3"),
        (9, -4, 0xFFFFFFFFFFFFFFFF, 0, 8, 0, "-4"),
        (9, 0x130, 0xF0, 4, 1, 0, "3"),
        (20, 0x35, 0x30, 2, 1, 0, "12"),
        (20, 0x35, 0x30, 2, 1, 2, "53"),
    ],
)
def test_effective_numeric_values(
    kind: int, raw: int, mask: int, shift: int, size: int, subtype: int, expected: str
) -> None:
    parameter = _parameter(
        "App+Value",
        _definition(
            "Value", "Value", kind, mask=mask, shift=shift, size=size, subtype=subtype
        ),
        raw,
    )
    value = (
        read_project(
            document(_root([_channel("C", "C", "App", parameters=[parameter])]))
        )
        .functions[0]
        .channels[0]
    )
    assert (value.settings[0].value, value.settings[0].raw) == (expected, raw)
    if kind == 20:
        assert value.symbols == (("Value", int(expected)),)


@pytest.mark.parametrize("kind", [8, 23, 26])
def test_enum_uses_stored_shift_and_option_order(kind: int) -> None:
    parameter = _parameter(
        "App+Choice",
        _definition("Choice", "Choice", kind, "Var", mask=0x30, shift=2),
        0x21,
    )
    products = _variable("App+Var", {4: "First", 8: "Second", 0x21: "Raw"})
    names = [
        Obj("Name", {"key": 4, "name": "First", "newName": "Kitchen"}),
        Obj("Name", {"key": 8, "name": "Second", "newName": "Living room"}),
    ]
    channel = _channel("C", "C", "App", parameters=[parameter])
    setting = (
        read_panel(serialize(_root([channel], products, names)))
        .functions[0]
        .channels[0]
        .settings[0]
    )
    assert (setting.value, setting.raw) == (
        "Living room" if kind == 26 else "Second",
        0x21,
    )
    setting = (
        read_panel(serialize(_root([channel], products)))
        .functions[0]
        .channels[0]
        .settings[0]
    )
    assert setting.value == "Second"
    setting = (
        read_panel(serialize(_root([channel]))).functions[0].channels[0].settings[0]
    )
    assert setting.value == "8"


@pytest.mark.parametrize("kind", [12, 13, 14])
def test_timer_uses_effective_value_and_range_order(kind: int) -> None:
    definition = _definition("Timer", "Timer", kind, mask=0xFFF0, shift=4)
    definition.members["Timer+range"] = "Range"
    definition.members["Timer+factor"] = "Factor"
    range_definition = _definition("App+Range", "Range", 8, "Var_Range")
    products = Obj(
        "Products",
        {
            "range": range_definition,
            "variable": _variable("App+Var_Range", {30: "30 s", 1: "1 s"}),
        },
    )
    parameter = _parameter("App+Timer", definition, 0x1053, timer=True)
    setting = (
        read_panel(
            serialize(
                _root([_channel("C", "C", "App", parameters=[parameter])], products)
            )
        )
        .functions[0]
        .channels[0]
        .settings[0]
    )
    assert (setting.raw, setting.value, setting.kind) == (0x1053, "5", "time")
    parameter.members["paramValue"] = 0xF053
    with pytest.raises(RcpError, match="timer range"):
        read_panel(
            serialize(
                _root([_channel("C", "C", "App", parameters=[parameter])], products)
            )
        )


@pytest.mark.parametrize(
    "letter,field",
    [
        ("C", "communication"),
        ("R", "read"),
        ("W", "write"),
        ("T", "transmit"),
        ("U", "update"),
        ("I", "read_on_init"),
    ],
)
@pytest.mark.parametrize(
    "initialized,stored,default,expected",
    [
        (False, False, True, True),
        (False, True, False, False),
        (True, False, True, False),
        (True, True, False, True),
    ],
)
def test_each_object_flag_initialization(
    letter: str,
    field: str,
    initialized: bool,
    stored: bool,
    default: bool,
    expected: bool,
) -> None:
    obj = _object(
        "O",
        "O",
        1,
        letter if stored else "",
        initialized=letter if initialized else "",
        defaults=letter if default else "",
    )
    flags = (
        read_panel(serialize(_root([_channel("C", "C", "App", objects=[obj])])))
        .objects[0]
        .flags
    )
    assert getattr(flags, field) is expected


def test_object_type_only_follows_link_for_plain_octets() -> None:
    objects = [
        _object(str(t), str(t), t, "C", [(1, "Link", False, False)], link_type=12)
        for t in (0, 1, 24, 25, 26, 27, 30)
    ]
    panel = read_panel(serialize(_root([_channel("C", "C", "App", objects=objects)])))
    assert [o.object_type for o in panel.objects] == [0, 1, 12, 12, 12, 12, 12]


def test_channel_visibility_and_subchannel_type_defaults() -> None:
    leaf = _channel(
        "Child", "Child", "App", objects=[_object("Child", "Child", 1, "C")]
    )
    hidden = _channel(
        "Hidden",
        "Hidden",
        "App",
        hidden=True,
        visible=False,
        objects=[_object("Hidden", "Hidden", 1, "C")],
    )
    visible_partner = _channel(
        "Partner",
        "Partner",
        "App",
        hidden=True,
        visible=True,
        objects=[_object("Partner", "Partner", 1, "C")],
    )
    parent = _channel(
        "Parent",
        "Parent",
        "App",
        channels=[leaf],
        app_type=1,
        objects=[_object("Parent", "Parent", 1, "C")],
    )
    ordinary = _channel(
        "Invisible",
        "Invisible",
        "App",
        visible=False,
        objects=[_object("Invisible", "Invisible", 1, "C")],
    )
    root = _root([hidden, visible_partner, parent, ordinary])
    panel = read_panel(serialize(root))
    assert [(o.number, o.name) for o in panel.objects] == [
        (1, "Partner"),
        (2, "Parent"),
        (3, "Invisible"),
    ]
    assert [(c.name, c.visible) for f in panel.functions for c in f.channels] == [
        ("Partner", True),
        ("Parent", True),
        ("Invisible", False),
    ]
    parent.members["prjApplication"].members["typeInitialized"] = False
    root.members["products"] = Obj(
        "BJE.RCP.ProductDatabase.App", {"Application+type": enum("AppType", 0x20)}
    )
    hidden.members["setVisible"] = False
    hidden.members["channel"] = Obj(
        "Holder", {"channel": Obj("Product", {"Channel+visible": True})}
    )
    panel = read_panel(serialize(root))
    assert [(o.number, o.name) for o in panel.objects] == [
        (1, "Hidden"),
        (2, "Partner"),
        (3, "Parent"),
        (4, "Child"),
        (5, "Invisible"),
    ]


@pytest.mark.parametrize("tree", ["channels", "parameters"])
def test_cyclic_trees(tree: str) -> None:
    child = _channel("C", "C", "App", app_type=0x20)
    if tree == "channels":
        child.members["prjChannels"].members["ar"] = array_list([child])
    else:
        parameter = _parameter("App+P", _definition("P", "P", 7))
        parameter.members["prjParameters"].members["ar"] = array_list([parameter])
        child.members["prjApplication"].members["prjParameters"].members["ar"] = (
            array_list([parameter])
        )
    with pytest.raises(RcpError, match="cyclic"):
        read_panel(serialize(_root([child])))


@pytest.mark.parametrize("tree", ["channels", "parameters"])
def test_deep_and_shared_trees_are_bounded(
    tree: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.vendor.powertool.nrbf import Record

    child = Record(
        "Channel",
        {
            "prjApplication": Record(
                "Application", {"typeInitialized": True, "type": 0x20}
            )
        },
    )
    graph = document(_root([]))
    devices = next(
        v
        for v in graph.objects.values()
        if isinstance(v, Record) and v.type_name.endswith(".Device")
    )
    devices.members["prjChannels"] = [child]
    cursor = child
    field = "prjChannels"
    if tree == "parameters":
        cursor = Record("Parameter", {"parameter": Record("Holder", {})})
        child.members["prjApplication"].members["prjParameters"] = [cursor]
        field = "prjParameters"
    for _ in range(rcp_reader._MAX_DEPTH + 2):
        nested = Record(cursor.type_name, dict(cursor.members))
        cursor.members[field] = [nested]
        cursor = nested
    with pytest.raises(RcpError, match="too deep"):
        read_project(graph)
    monkeypatch.setattr(rcp_reader, "_MAX_TREE_NODES", 40)
    cursor = (
        child
        if tree == "channels"
        else child.members["prjApplication"].members["prjParameters"][0]
    )
    for _ in range(7):
        nested = Record(
            cursor.type_name, {k: v for k, v in cursor.members.items() if k != field}
        )
        cursor.members[field] = [nested, nested]
        cursor = nested
    with pytest.raises(RcpError, match="too large"):
        read_project(graph)


def test_cyclic_reference_and_collection_wrappers() -> None:
    from xknxeditor.vendor.powertool.nrbf import Document, Record, Reference

    for objects in ({1: Reference(1)}, {1: Record("List", {"_items": Reference(1)})}):
        graph = rcp_reader._Graph(Document(Reference(1), objects, 0))
        with pytest.raises(RcpError, match="cyclic"):
            graph.items(Reference(1))


def test_shared_skipped_channels_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rcp_reader, "_MAX_TREE_NODES", 40)
    hidden = _channel("Hidden", "Hidden", "App", hidden=True, visible=False)
    function = _function("Function", "Function", 0, [hidden] * 20)
    with pytest.raises(RcpError, match="too large"):
        read_project(document(project_root([function] * 20)))


def test_rcpx_section_need_not_be_first() -> None:
    original = panel_blob()
    prefix = b"SYSB" + struct.pack("<I", 3) + b"abc"
    assert read_panel(prefix + original) == read_panel(original)


@pytest.mark.parametrize("central", [False, True])
@pytest.mark.parametrize(
    "encrypted,method,message",
    [
        (True, 0, "encrypted"),
        (False, 99, "unknown compression"),
        (False, 12, "unknown compression"),
    ],
)
def test_zip_entry_rejections(
    central: bool, encrypted: bool, method: int, message: str
) -> None:
    if central:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("rcpblob.tmp", b"x")
        data = bytearray(buffer.getvalue())
        directory = data.index(b"PK\x01\x02")
        struct.pack_into("<HH", data, directory + 8, int(encrypted), method)
    else:
        data = bytearray(_local_entry(b"x", method=0))
    struct.pack_into("<HH", data, 6, int(encrypted), method)
    with pytest.raises(RcpError, match=message):
        project_stream(_section(bytes(data)))


@pytest.mark.parametrize("method", [0, 8])
@pytest.mark.parametrize("size", [0, 1, 100])
def test_fallback_checks_size_before_trimming(
    method: int, size: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rcp_blob, "MAX_PROJECT_SIZE", 10)
    data = bytearray(_local_entry(b"x" * 100, method=method))
    struct.pack_into("<I", data, 22, size)
    with pytest.raises(RcpError, match="too large"):
        project_stream(_section(bytes(data)))


def test_raw_stream_size_before_padding_trim(monkeypatch: pytest.MonkeyPatch) -> None:
    data = panel_stream()
    monkeypatch.setattr(rcp_reader, "MAX_PROJECT_SIZE", len(data))
    with pytest.raises(RcpError, match="too large"):
        read_panel(data + bytes(100))


@pytest.mark.parametrize("method", [0, 8])
def test_truncated_local_entry(method: int) -> None:
    with pytest.raises(RcpError, match="damaged"):
        project_stream(_section(_local_entry(b"hello", method=method)[:-2]))
