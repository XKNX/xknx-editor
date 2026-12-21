"""The LkExt plug-in's stored configuration value (``244_Info``) and its data stream.

The synthetic byte strings are written out from the format description, not produced by the
code under test. The original data (a project with SmartSensor devices and devices of other
families, and plug-in export files) is optional local test data below ``.references``.
"""

import zipfile
from pathlib import Path

import pytest

from xknxeditor.vendor.lkext import (
    Blob,
    DBStream,
    LkExtError,
    Record,
    RecordType,
    Section,
    read_blob,
    read_stream,
    write_blob,
    write_stream,
)

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"

DEVICE_ID = 0x6000A
COMMENTS = (
    b"#Handle,Name,Typ,Parent,System,Next,"
    b"Param1,Param2,Param3,Param4,Param5,Param6,Param7,Param8,Param9,Param10,"
    b"Param11,Param12,Param13,Param14,Param15,Param16,Param17,Param18,Param19,"
    b"Bool1,Bool2,Bool3,Bool4,Bool5,Bool6,Bool7,Bool8,Bool9,Bool10,"
    b"String1,String2,String3,String4,String5,Endekennung\r\n"
    b"#Elka Elektronik GmbH\r\n"
)
FRESH = b"0," * 19 + b"false," * 10 + b",,,,,Ende"
SYSTEM_LINE = b"1,SmartSensor,109,0,1,0,1," + FRESH[2:]
OBJECT_LINE = (
    b'5,"""""",806,1,1,6,0,0,7,0,0,3,0,1,0,0,0,0,-1,12,0,0,0,63,0,'
    b'false,false,true,false,false,false,false,true,false,false,,"Schalten Ein",,,,Ende'
)
CONTINUATION_LINE = (
    b'6,"Next from 5",2,5,1,0,' + b"0," * 13 + b"13," + b"0," * 5 + b"false," * 10
) + b",,,,,Ende"
IMAGE_ENTRIES = (
    b"<Image0>\r\nName=Logo\r\nValue=00FF10\r\n\r\n</Image0>\r\n"
    b"<Image2>\r\nName=Second\r\nValue=A=B\r\n\r\n</Image2>\r\n"
)
COMP_DATA = b"\n\x00\x01S1\r\xff\xfe<CharSet>\r"
CHAR_SET = b"\r\nEZS\x00\x80\x81\r\n"
STREAM = (
    COMMENTS + b"<Version>\r\n"
    b"Application=0x5012\r\n"
    b"Version=SX Version: 1. 6 Typ:ECON/Smartsensor\r\n"
    b"SW-Created-Version=3.0.1.1\r\n"
    b"SW-Created-Date=20/12/2026 21:27:19\r\n"
    b"SW-Name=C:\\Programme\\Ger\xe4te\\x008_rbg.exe\r\n"
    b"SW-Version=3.0.1.1\r\n"
    b"</Version>\r\n"
    b"<Header>\r\n"
    b"fCompilerDataExtern=0\r\n"
    b"CompilerFile=SmartSensor393226.cmp\r\n"
    b"</Header>\r\n"
    b"<DB>\r\n"
    + b"".join(line + b"\r\n" for line in (SYSTEM_LINE, OBJECT_LINE, CONTINUATION_LINE))
    + b"</DB>\r\n"
    b"<Image>\r\n" + IMAGE_ENTRIES + b"\r\n</Image>\r\n"
    b"<CompData>\r\n" + COMP_DATA + b"\r\n</CompData>\r\n"
    b"<CharSet>\r\n" + CHAR_SET + b"\r\n</CharSet>\r\n"
    b"<GlobalParam>\r\n\r\n</GlobalParam>\r\n"
)
INFO = (("fBlobDataExtern", "0"), ("BlobFile", "SmartSensor393226.blob"))
INFO_TEXT = b"<BlobInfo>\r\nfBlobDataExtern=0\r\nBlobFile=SmartSensor393226.blob\r\n</BlobInfo>\r\n"
VERSION = (
    ("Application", "0x5012"),
    ("Version", "SX Version: 1. 6 Typ:ECON/Smartsensor"),
    ("SW-Created-Version", "3.0.1.1"),
    ("SW-Created-Date", "20/12/2026 21:27:19"),
    ("SW-Name", "C:\\Programme\\Geräte\\x008_rbg.exe"),
    ("SW-Version", "3.0.1.1"),
)
HEADER = (
    ("fCompilerDataExtern", "0"),
    ("CompilerFile", "SmartSensor393226.cmp"),
)
RECORDS = (
    Record(
        handle=1,
        name="SmartSensor",
        record_type=RecordType.SYSTEM,
        system=1,
        params=(1,) + (0,) * 18,
    ),
    Record(
        handle=5,
        name='""',
        record_type=RecordType.COM_OBJECT,
        parent=1,
        system=1,
        next=6,
        params=(0, 0, 7, 0, 0, 3, 0, 1, 0, 0, 0, 0, -1, 12, 0, 0, 0, 63, 0),
        bools=(False, False, True, False, False, False, False, True, False, False),
        strings=("", "Schalten Ein", "", "", ""),
    ),
    Record(
        handle=6,
        name="Next from 5",
        record_type=RecordType.CONTINUATION,
        parent=5,
        system=1,
        params=(0,) * 13 + (13,) + (0,) * 5,
    ),
)
SECTIONS = (
    Section.raw("Image", IMAGE_ENTRIES),
    Section.raw("CompData", COMP_DATA),
    Section.raw("CharSet", CHAR_SET),
    Section.raw("GlobalParam", b""),
)


def block(payload: bytes, device_id: int = DEVICE_ID) -> bytes:
    size = len(payload).to_bytes(4, "little")
    return device_id.to_bytes(4, "little") + size + payload


BLOCK = block(INFO_TEXT + STREAM)


def test_read_blob() -> None:
    blob = read_blob(BLOCK)

    assert blob == Blob(DEVICE_ID, INFO, DBStream(VERSION, HEADER, RECORDS, SECTIONS))
    stream = blob.stream
    assert stream is not None
    assert [section.tag for section in stream.sections] == [
        "Image",
        "CompData",
        "CharSet",
        "GlobalParam",
    ]
    assert stream.section("CompData") == Section(
        "CompData", b"\r\n" + COMP_DATA + b"\r\n"
    )


def test_write_blob() -> None:
    stream = DBStream(VERSION, HEADER, RECORDS, SECTIONS)

    assert write_stream(stream) == STREAM
    assert write_blob(Blob(DEVICE_ID, INFO, stream)) == BLOCK
    assert write_blob(read_blob(BLOCK)) == BLOCK


def test_section_content() -> None:
    stream = read_stream(STREAM)
    image = stream.section("Image")
    assert image is not None

    entries = image.sections()

    assert [entry.tag for entry in entries] == ["Image0", "Image2"]
    assert entries[1].pairs() == (("Name", "Second"), ("Value", "A=B"))
    contents = {section.tag: section.content for section in stream.sections}
    assert contents["CompData"] == COMP_DATA
    assert contents["CharSet"] == CHAR_SET
    assert contents["GlobalParam"] == b""
    assert stream.section("Missing") is None


@pytest.mark.parametrize(
    ("body", "content"),
    [
        (b"\r\n\nx\r", b"\nx"),
        (b"\nx\r\n", b"\nx"),
        (b"\rx", b"x"),
        (b"\r", b""),
        (b"\r\n", b""),
        (b"\r\n\r\n", b""),
        (b"x\n\r", b"x\n"),
    ],
)
def test_content_drops_one_line_break_at_each_end(body: bytes, content: bytes) -> None:
    assert Section("T", body).content == content


def test_older_layout_without_blob_info_and_header() -> None:
    stream = (
        COMMENTS
        + b"<Version>\r\nVersion=SX Version:1. 4 Typ:econ/Ts2_5\r\n</Version>\r\n"
        b"<DB>\r\n" + SYSTEM_LINE + b"\r\n</DB>\r\n"
        b"<CompData>\r\n\r\n</CompData>\r\n"
        b"<ExpandedTreeNodes 0>\r\n</ExpandedTreeNodes 0>\r\n"
        b"<ExpandedTreeNodes 1>\r\n163\r\n1\r\n</ExpandedTreeNodes 1>\r\n"
    )
    data = block(stream)

    blob = read_blob(data)

    assert blob.info is None
    assert blob.stream is not None
    assert blob.stream.header is None
    assert blob.stream.records == RECORDS[:1]
    assert blob.stream.sections == (
        Section("CompData", b"\r\n\r\n"),
        Section("ExpandedTreeNodes 0", b"\r\n"),
        Section("ExpandedTreeNodes 1", b"\r\n163\r\n1\r\n"),
    )
    assert [section.content for section in blob.stream.sections] == [
        b"",
        b"",
        b"163\r\n1",
    ]
    assert write_blob(blob) == data


def test_nested_sections() -> None:
    data = STREAM.replace(
        b"<Image>\r\n" + IMAGE_ENTRIES + b"\r\n</Image>\r\n",
        b"<FarbSchema>\r\n<Schema0>\r\nName=Schema 1\r\nBgKeysRed=15\r\n</Schema0>\r\n"
        b"<Schema1>\r\nName=Schema 2\r\n</Schema1>\r\n\r\n</FarbSchema>\r\n",
    )

    stream = read_stream(data)
    colours = stream.section("FarbSchema")

    assert colours is not None
    assert [schema.pairs() for schema in colours.sections()] == [
        (("Name", "Schema 1"), ("BgKeysRed", "15")),
        (("Name", "Schema 2"),),
    ]
    assert write_stream(stream) == data


def test_empty_stream_sections() -> None:
    data = (
        COMMENTS
        + b"<Version>\r\n</Version>\r\n<Header>\r\n</Header>\r\n<DB>\r\n</DB>\r\n"
    )

    stream = read_stream(data)

    assert stream == DBStream((), (), ())
    assert write_stream(stream) == data


def test_external_stream() -> None:
    data = block(
        b"<BlobInfo>\r\nfBlobDataExtern=1\r\nBlobFile=Ws393223.blob\r\n</BlobInfo>\r\n"
    )

    blob = read_blob(data)

    assert blob == Blob(
        DEVICE_ID, (("fBlobDataExtern", "1"), ("BlobFile", "Ws393223.blob"))
    )
    assert write_blob(blob) == data
    assert write_blob(Blob(1, None)) == b"\x01\x00\x00\x00\x00\x00\x00\x00"


def test_undefined_cp1252_bytes_round_trip() -> None:
    data = STREAM.replace(b"SmartSensor,109", b"Smart\x81Sensor,109")

    stream = read_stream(data)

    assert stream.records[0].name == "Smart\udc81Sensor"
    assert write_stream(stream) == data


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x01\x00\x00\x00", "too short"),
        (BLOCK[:-1], "header says"),
        (BLOCK + b"\x00", "header says"),
        (block(INFO_TEXT + COMMENTS[:20]), "no sections"),
        (block(STREAM.replace(b"<Version>", b"<Versions>")), "<Versions> has no end"),
        (block(STREAM.replace(b"</DB>", b"</Db>")), "<DB> has no end"),
        (
            block(STREAM.replace(b"</Header>\r\n", b"</Header>\r\nx")),
            "no section start",
        ),
        (
            block(STREAM.replace(b"</CharSet>\r\n", b"</CharSet>")),
            "not followed by a line",
        ),
        (block(COMMENTS + b"<DB>\r\n</DB>\r\n"), "does not start with <Version>"),
        (block(STREAM.replace(b"<DB>\r\n", b"<DB>")), "<DB> does not hold lines"),
        (block(STREAM.replace(b"Application=", b"Application ")), "key=value"),
        (block(STREAM.replace(b"1,SmartSensor,109,0,", b"1,")), "38 columns"),
    ],
)
def test_unreadable_data(data: bytes, message: str) -> None:
    with pytest.raises(LkExtError, match=message):
        read_blob(data)


@pytest.mark.parametrize(
    "stream",
    [
        DBStream((), None, (), (Section.raw("CharSet", b"x</CharSet>y"),)),
        DBStream((), None, (Record(1, "x", 2, strings=("</DB>", "", "", "", "")),)),
        DBStream((("Version", "</Version>"),), None, ()),
    ],
)
def test_body_must_not_hold_its_end_tag(stream: DBStream) -> None:
    with pytest.raises(ValueError, match="must not contain its end tag"):
        write_stream(stream)


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def test_original_blobs_round_trip() -> None:
    with _original_project() as project:
        names = [
            name for name in project.namelist() if name.endswith("_244.5FInfo.dat")
        ]
        blobs = {name: project.read(name) for name in names}
    assert len(blobs) == 9
    for name, data in blobs.items():
        blob = read_blob(data)
        number = int(name.split("_DI-")[1].split("_")[0])
        assert blob.device_id == 0x60000 + number, name
        assert blob.stream is not None, name
        assert write_blob(blob) == data, name


def test_original_exports_round_trip() -> None:
    with _original_project() as project:
        exports = {
            name: project.read(name)
            for name in project.namelist()
            if "/ExtraData/" in name and not name.endswith("/")
        }
    exports |= {path.name: path.read_bytes() for path in ORIGINALS.glob("*.rbg")}
    assert len(exports) >= 9
    for name, data in exports.items():
        assert write_stream(read_stream(data)) == data, name


def test_original_blob_holds_the_exported_stream() -> None:
    export = ORIGINALS / "01.rbg"
    with _original_project() as project:
        blob = read_blob(
            project.read("P-044D/BinaryData/P-044D-0_DI-11_244.5FInfo.dat")
        )
    if not export.is_file():
        pytest.skip("Optional original export file is not installed")

    assert blob.info == (
        ("fBlobDataExtern", "0"),
        ("BlobFile", "SmartSensor393227.blob"),
    )
    assert blob.stream is not None
    assert write_stream(blob.stream) == export.read_bytes()
