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
    panel_blob,
    panel_stream,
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
    panel_from_dict,
    panel_to_dict,
    project_stream,
    read_panel,
    sections,
)
from xknxeditor.vendor.rcp import blob as rcp_blob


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
        (6, "3 Bytes", "DPST-10-1"),
        (7, "3 Bytes", "DPST-11-1"),
        (12, "1 Byte", "DPT-5"),
        (19, "2 Bytes", "DPT-7"),
        (20, "2 Bytes", "DPT-9"),
        (28, "14 Bytes", "DPT-16"),
        (29, "4 Bytes", "DPT-14"),
        (0, None, ""),
    ],
)
def test_object_types(object_type: int, size: str | None, dpt: str) -> None:
    assert (object_size(object_type), object_dpt(object_type)) == (size, dpt)


def test_the_stream_itself_is_read() -> None:
    assert len(read_panel(panel_stream()).objects) == 5


def test_round_trip_through_dict(panel: Panel) -> None:
    data = panel_to_dict(panel)
    assert data["format"] == "busch-jaeger-rcp"
    assert panel_from_dict(data) == panel


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"format": "other", "version": 1},
        {"format": "busch-jaeger-rcp", "version": 99},
        {"format": "busch-jaeger-rcp", "version": 1, "functions": "x"},
    ],
)
def test_bad_dicts(data: dict[str, object]) -> None:
    with pytest.raises(RcpError):
        panel_from_dict(data)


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
    assert graph.items(5) == []
    assert graph.mapping(5) == {}
    assert graph.member(plain, "a", "b") is None


def test_dangling_reference_is_damage() -> None:
    from xknxeditor.vendor.powertool.nrbf import Document, Record, Reference
    from xknxeditor.vendor.rcp import read_project

    root = Record("BJE.rcp.RCPData.InnerProject", {"project": Reference(9)})
    with pytest.raises(RcpError, match="damaged"):
        read_project(Document(Reference(1), {1: root}, 0))
