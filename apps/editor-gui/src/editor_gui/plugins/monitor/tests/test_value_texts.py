"""Values in the words of a person: the same in the Group Monitor, its Group Objects tab, the last
values of the project, and what is copied, printed and filtered. No KNX hardware is involved."""

from __future__ import annotations

import enum
import inspect
import random
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import xknx.dpt
from imgui_bundle import imgui
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTArray, DPTBinary
from xknx.dpt.dpt import DPTComplex, DPTComplexData, DPTEnumData
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.plugins.monitor.ui import MonitorPanel
from editor_gui.strings import in_locale
from editor_gui.widgets.dpt_value import DptValueInput
from editor_gui.widgets.group_objects_widgets import GroupObjectsTable
from xknxeditor.app import local_time
from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import dpt_from_token, transcoder_for
from xknxeditor.app.dpt_formats import (
    BitFormat,
    CompositeFormat,
    DptFormat,
    FieldFormat,
    master_formats,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.monitor import formatting
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    PRINT_COLUMNS,
    GroupAddressEntry,
    ProjectIndex,
    decoded_value,
    decoded_value_text,
    dpt_code,
    group_value_text,
    record_cells,
)
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.plugins.monitor.xmlio import export_xml
from xknxeditor.app.regional import RegionalFormat
from xknxeditor.app.word_search import has_words, search_words
from xknxeditor.prod import parse_master_xml

Payload = DPTBinary | DPTArray
GERMAN = RegionalFormat(
    decimal=",",
    group=".",
    short_date="dd.MM.yyyy",
    day_month="d. MMMM",
)
_PRODUCT = "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
# Types whose values are texts.
_TEXT_TYPES = (4, 16, 24, 28, 234)
TIME = DPTArray((0x2D, 30, 5))  # Monday, 13:30:05


@pytest.fixture(autouse=True)
def _german(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_time, "regional_format", lambda: GERMAN)
    monkeypatch.setattr(formatting, "regional_format", lambda: GERMAN)


@pytest.fixture(scope="module")
def master() -> Any:
    """The KNX master data of a product in the repository."""
    path = next(
        parent / _PRODUCT
        for parent in Path(__file__).parents
        if (parent / _PRODUCT).exists()
    )
    with zipfile.ZipFile(path) as archive:
        return parse_master_xml(archive.read("knx_master.xml"))


@pytest.fixture(scope="module")
def formats(master: Any) -> dict[str, DptFormat]:
    return master_formats(master)


# --- every type ------------------------------------------------------------------------------


def _class_names() -> set[str]:
    """The names of all values xknx decodes to."""
    names: set[str] = set()
    todo: list[type] = [DPTComplexData, DPTEnumData]
    while todo:
        kind = todo.pop()
        names.add(kind.__name__)
        todo.extend(kind.__subclasses__())
    return names


def _payloads(bits: int) -> Iterator[Payload]:
    """All zeros, all ones and some values between, of a type of ``bits`` bits."""
    if bits <= 6:
        yield from (DPTBinary(value) for value in range(1 << bits))
        return
    size = bits // 8
    yield DPTArray((0,) * size)
    yield DPTArray((0xFF,) * size)
    chosen = random.Random(bits)
    for _ in range(60):
        # Small octets too: random ones are hardly ever a date or a time.
        limit = chosen.choice((8, 32, 256))
        yield DPTArray(tuple(chosen.randrange(limit) for _ in range(size)))


def test_no_type_of_the_master_data_shows_program_text(
    master: Any, formats: dict[str, DptFormat]
) -> None:
    program = re.compile(rf"\b({'|'.join(_class_names())})\b[.(]|<\w+\.|\w=")
    types = master.raw.datapoint_types.datapoint_type
    assert len(types) > 40
    readable: set[str] = set()
    for dpt in types:
        subtypes = dpt.datapoint_subtypes.datapoint_subtype
        for token in (f"DPT-{dpt.number}", *(subtype.id for subtype in subtypes)):
            for payload in _payloads(dpt.size_in_bit):
                for known in (formats, {}):
                    text = group_value_text(payload, token, known)
                    assert text
                    if dpt.number in _TEXT_TYPES:
                        continue  # a text from the bus may be anything
                    assert not program.search(text), (token, text)
                if decoded_value_text(payload, token, formats):
                    readable.add(token)
    for token in formats:
        main = int(token.split("-")[1])
        if token.startswith("DPST-") and main not in _TEXT_TYPES:
            assert token in readable


def test_every_compound_type_of_xknx_has_a_text() -> None:
    """Also those the master data does not have; the fields are named, none has a class name."""
    seen = 0
    for _name, kind in inspect.getmembers(xknx.dpt, inspect.isclass):
        if not issubclass(kind, DPTComplex) or not kind.dpt_main_number:
            continue
        transcoder = cast("type[DPTComplex[Any]]", kind)
        token = f"DPST-{transcoder.dpt_main_number}-{transcoder.dpt_sub_number}"
        if transcoder.dpt_sub_number is None or transcoder_for(token) is not transcoder:
            continue
        bits = transcoder.payload_length
        bits *= 1 if transcoder.payload_type is DPTBinary else 8
        texts = [decoded_value_text(p, token) for p in _payloads(bits)]
        assert any(texts), token
        assert not any(name in text for text in texts for name in ("None", "_")), token
        seen += 1
    assert seen > 40


# --- short forms -----------------------------------------------------------------------------


@pytest.mark.parametrize("with_master", [True, False])
@pytest.mark.parametrize(
    ("token", "payload", "text"),
    [
        ("DPST-2-1", DPTBinary(0b11), "Forced: On"),
        ("DPST-2-1", DPTBinary(0b10), "Forced: Off"),
        ("DPST-2-8", DPTBinary(0b11), "Forced: Down"),
        ("DPST-2-9", DPTBinary(0b11), "Forced: Close"),
        ("DPST-2-12", DPTBinary(0b10), "Forced: Not inverted"),
        # Without control the value means nothing.
        ("DPST-2-1", DPTBinary(0b01), "Not forced"),
        ("DPST-3-7", DPTBinary(0b1001), "Increase 100%"),
        ("DPST-3-7", DPTBinary(0b0011), "Decrease 25%"),
        ("DPST-3-7", DPTBinary(0b1100), "Increase 12,5%"),
        ("DPST-3-7", DPTBinary(0b1000), "Stop"),
        ("DPST-3-7", DPTBinary(0b0000), "Stop"),
        ("DPST-3-8", DPTBinary(0b0001), "Up 100%"),
        ("DPST-3-8", DPTBinary(0b1010), "Down 50%"),
        ("DPST-3-8", DPTBinary(0b1000), "Stop"),
        ("DPST-10-1", TIME, "Monday, 13:30:05"),
        ("DPST-10-1", DPTArray((0x0D, 30, 5)), "13:30:05"),
        ("DPST-11-1", DPTArray((25, 12, 26)), "25.12.2026"),
        # A day the month does not have is shown as it was sent.
        ("DPST-11-1", DPTArray((31, 2, 26)), "2026-02-31"),
        ("DPST-18-1", DPTArray((0x04,)), "Scene 5"),
        ("DPST-18-1", DPTArray((0x84,)), "Learn scene 5"),
        ("DPST-232-600", DPTArray((255, 128, 0)), "R 255, G 128, B 0"),
        ("DPST-251-600", DPTArray((255, 128, 0, 7, 0, 15)), "R 255, G 128, B 0, W 7"),
        ("DPST-251-600", DPTArray((255, 128, 0, 7, 0, 0b1110)), "R 255, G 128, B 0"),
        ("DPST-251-600", DPTArray((255, 128, 0, 7, 0, 0)), "Not valid"),
        # Addresses that only have the main type.
        ("DPT-2", DPTBinary(0b11), "Forced: On"),
        ("DPT-3", DPTBinary(0b1011), "Increase 25%"),
        ("DPT-10", TIME, "Monday, 13:30:05"),
        ("10", TIME, "Monday, 13:30:05"),
        ("DPT-11", DPTArray((25, 12, 26)), "25.12.2026"),
        ("DPT-18", DPTArray((0x84,)), "Learn scene 5"),
        ("DPT-232", DPTArray((1, 2, 3)), "R 1, G 2, B 3"),
        ("DPT-251", DPTArray((1, 2, 3, 4, 0, 15)), "R 1, G 2, B 3, W 4"),
    ],
)
def test_short_forms(
    formats: dict[str, DptFormat],
    with_master: bool,
    token: str,
    payload: Payload,
    text: str,
) -> None:
    known = formats if with_master else {}
    assert decoded_value_text(payload, token, known) == text


def _moment(hour: int = 0xAD, flags: int = 0) -> DPTArray:
    """Friday, 25.12.2026 13:30:05 (19.001)."""
    return DPTArray((126, 12, 25, hour, 30, 5, flags, 0))


@pytest.mark.parametrize(
    ("payload", "text"),
    [
        (_moment(), "Friday, 25.12.2026 13:30:05"),
        (_moment(flags=0x80), "Friday, 25.12.2026 13:30:05, Fault"),
        (_moment(flags=0x10), "Friday, 25. December 13:30:05"),
        (_moment(flags=0x08), "Friday, 2026 13:30:05"),
        (_moment(flags=0x04), "25.12.2026 13:30:05"),
        (_moment(flags=0x02), "Friday, 25.12.2026"),
        (_moment(flags=0x1A), "Friday"),
        (_moment(flags=0x1C), "13:30:05"),
        (_moment(flags=0x1E), "Not valid"),
        # Any day, and the end of a day.
        (_moment(0x0D), "25.12.2026 13:30:05"),
        (DPTArray((126, 12, 25, 24, 0, 0, 0, 0)), "25.12.2026 24:00:00"),
        # February 29 without its year.
        (DPTArray((0, 2, 29, 0, 0, 0, 0x16, 0)), "29. February"),
    ],
)
@pytest.mark.parametrize("token", ["DPST-19-1", "DPT-19"])
def test_date_and_time(token: str, payload: Payload, text: str) -> None:
    assert decoded_value_text(payload, token) == text


def test_the_short_forms_follow_the_regional_format_and_the_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    us = RegionalFormat(short_date="M/d/yyyy", long_time="h:mm:ss tt")
    monkeypatch.setattr(local_time, "regional_format", lambda: us)
    monkeypatch.setattr(formatting, "regional_format", lambda: us)
    assert decoded_value_text(TIME, "DPST-10-1") == "Monday, 1:30:05 PM"
    assert decoded_value_text(_moment(), "DPST-19-1") == "Friday, 12/25/2026 1:30:05 PM"
    assert decoded_value_text(DPTBinary(12), "DPST-3-7", decimal=".") == (
        "Increase 12.5%"
    )
    with in_locale("de"):
        assert decoded_value_text(TIME, "DPST-10-1") == "Montag, 1:30:05 PM"
        assert decoded_value_text(DPTBinary(8), "DPST-3-8") == "Stopp"


# --- the other types of several fields -------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "payload", "text"),
    [
        (
            "DPST-222-100",
            DPTArray((0x0C, 0x1A, 0x07, 0x6C, 0x7F, 0xFF)),
            "Comfort: 21,00 °C; Standby: 19,00 °C; Economy: Not valid",
        ),
        (
            "DPST-206-100",
            DPTArray((0, 90, 3)),
            "Mode: Economy; Delay Time: 90 min",
        ),
        (
            "DPST-240-800",
            DPTArray((255, 0, 0b01)),
            "Height Position: 100%; Slats Position: Not valid",
        ),
        ("DPST-26-1", DPTArray((0x44,)), "Scene Number: 5; Active: No"),
        (
            "DPST-242-600",
            DPTArray((0x80, 0, 0x40, 0, 200, 0b10)),
            "X Axis: 0,50001; Y Axis: 0,25000; Brightness: Not valid",
        ),
        (
            "DPST-249-600",
            DPTArray((0, 25, 0x0B, 0xB8, 9, 0b110)),
            "Fade Time: 2,5 s; Color Temperature: 3000 K; Brightness: Not valid",
        ),
        # The unit and the power of ten of a counter belong to its value.
        (
            "DPST-229-1",
            DPTArray((0, 0, 0x30, 0x39, 0x01, 0)),
            "Counter Value: 123,45 Wh; Out of Service: No; Fault: No; Overridden: No; "
            "In Alarm: No; Alarm Un Ack: No",
        ),
        (
            "DPST-273-2",
            DPTArray((0x0F, 0, 60, 0xCC, 0x0C, 0x1A, 0x07, 0x6C)),
            "Delay Time: 60 min; Probability: 80%; Maximum Value: 21,00 m/s; "
            "Minimum Value: 19,00 m/s",
        ),
    ],
)
def test_other_types_name_their_fields(token: str, payload: Payload, text: str) -> None:
    assert decoded_value_text(payload, token) == text


def test_a_type_only_the_master_data_describes(formats: dict[str, DptFormat]) -> None:
    # xknx reads 6.020 as its main type, a number.
    assert decoded_value_text(DPTArray((0b10000010,)), "DPST-6-20", formats) == (
        "Status A: Set; Status B: Clear; Status C: Clear; Status D: Clear; "
        "Status E: Clear; Mode 1 is active"
    )
    address = DPTArray((0xFE, 0x80, *([0] * 13), 1))
    for token in ("DPST-285-1", "DPT-285"):
        assert decoded_value_text(address, token, formats) == "fe80::1"


def test_the_fields_of_the_master_data() -> None:
    fields = (
        FieldFormat("reserved", 3),
        FieldFormat("bit", 1, "Lamp", cleared="off", set="on"),
        FieldFormat("enum", 4, "Mode", texts=((1, "night"),)),
        FieldFormat("signed", 8, "Shift", unit="K", coefficient=0.5),
        FieldFormat("unsigned", 8, "Level", unit="%", offset=1),
    )
    composite: dict[str, DptFormat] = {"DPST-999-1": CompositeFormat(fields)}

    def text(*octets: int) -> str:
        return decoded_value_text(DPTArray(octets), "DPST-999-1", composite)

    assert text(0x11, 0xFD, 9) == "Lamp: On; Mode: Night; Shift: -1,50 K; Level: 10%"
    # A number without a text, and a whole one.
    assert text(0x02, 0x04, 0) == "Lamp: Off; Mode: 2; Shift: 2 K; Level: 1%"
    assert text(0x02, 0x04) == ""
    composite["DPST-999-1"] = CompositeFormat((*fields, FieldFormat("string", 8)))
    assert text(1, 2, 3, 4) == ""


# --- length ----------------------------------------------------------------------------------


@pytest.mark.parametrize("with_master", [True, False])
@pytest.mark.parametrize(
    ("token", "payload", "text"),
    [
        ("DPST-5-1", DPTArray((1, 2)), "01 02"),
        ("DPST-5-1", DPTBinary(5), "$05"),
        ("DPST-9-1", DPTArray((0x0C,)), "$0C"),
        ("DPST-8-10", DPTArray((1, 2, 3)), "01 02 03"),
        ("DPST-10-1", DPTArray((1, 2)), "01 02"),
        ("DPST-232-600", DPTArray((1, 2, 3, 4)), "01 02 03 04"),
        ("DPST-20-102", DPTArray((1, 2)), "01 02"),
        ("DPST-285-1", DPTArray((1, 2)), "01 02"),
        # One bit as a whole octet, and more bits than the type has.
        ("DPST-1-1", DPTArray((1,)), "$01"),
        ("DPST-1-8", DPTArray((0,)), "$00"),
        ("DPT-1", DPTArray((1,)), "$01"),
        ("DPST-1-1", DPTBinary(3), "$03"),
        # Only the main type.
        ("DPT-5", DPTArray((1, 2)), "01 02"),
        ("DPT-10", DPTArray((1,)), "$01"),
        ("DPT-206", DPTArray((0, 90, 3)), "00 5A 03"),
        # A time that is none.
        ("DPST-10-1", DPTArray((0x1F, 0, 0)), "1F 00 00"),
        # No type.
        (None, DPTBinary(1), "$01"),
    ],
)
def test_a_value_that_does_not_fit_is_shown_raw(
    formats: dict[str, DptFormat],
    with_master: bool,
    token: str | None,
    payload: Payload,
    text: str,
) -> None:
    known = formats if with_master else {}
    assert group_value_text(payload, token, known) == text
    assert decoded_value(payload, token, known, ",") == ("", "")


@pytest.mark.parametrize(
    ("token", "payload"),
    [
        # Types xknx does not know: the length is that of the master data.
        ("DPST-20-1", DPTArray((0, 0))),
        ("DPST-20-1", DPTBinary(0)),
        ("DPST-23-1", DPTArray((0,))),
        ("DPST-23-1", DPTBinary(4)),
    ],
)
def test_the_length_of_the_master_data(
    formats: dict[str, DptFormat], token: str, payload: Payload
) -> None:
    assert decoded_value_text(payload, token, formats) == ""


def test_a_bit_of_an_unknown_type() -> None:
    known: dict[str, DptFormat] = {"DPST-999-1": BitFormat("off", "on")}
    assert decoded_value_text(DPTBinary(1), "DPST-999-1", known) == "on"
    assert decoded_value_text(DPTArray((1,)), "DPST-999-1", known) == ""


# --- everywhere the same ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "code"),
    [
        ("DPST-1-1", "1.001"),
        ("DPT-5", "5.xxx"),
        ("DPST-251-600", "251.600"),
        (None, ""),
    ],
)
def test_the_number_of_a_type(token: str | None, code: str) -> None:
    assert dpt_code(token) == code


_VALUES: list[tuple[str, str, Payload, str]] = [
    ("1/2/1", "DPST-1-1", DPTBinary(1), "On"),
    ("1/2/2", "DPST-5-1", DPTArray((128,)), "50,2%"),
    ("1/2/3", "DPST-9-1", DPTArray((0x0C, 0x1A)), "21,00 °C"),
    ("1/2/4", "DPST-20-102", DPTArray((1,)), "Comfort"),
    ("1/2/5", "DPST-10-1", TIME, "Monday, 13:30:05"),
    ("1/2/6", "DPST-3-7", DPTBinary(11), "Increase 25%"),
    ("1/2/7", "DPT-18", DPTArray((0x84,)), "Learn scene 5"),
    ("1/2/8", "DPST-1-1", DPTArray((1,)), "$01"),
    ("1/2/9", "DPST-26-1", DPTArray((4,)), "Scene Number: 5; Active: Yes"),
]


def _frame(address: str, payload: Payload) -> bytes:
    data = CEMILData.init_from_telegram(
        Telegram(
            destination_address=GroupAddress(address), payload=GroupValueWrite(payload)
        ),
        src_addr=IndividualAddress("1.1.1"),
    )
    return CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()


@pytest.fixture
def service(master: Any, monkeypatch: pytest.MonkeyPatch) -> MonitorService:
    """A monitor that received :data:`_VALUES`."""
    monkeypatch.setattr("xknxeditor.app.regional.regional_format", lambda: GERMAN)
    connection = ConnectionService()
    monkeypatch.setattr(type(connection), "master", master, raising=False)
    service = MonitorService(connection)
    for address, _token, payload, _text in _VALUES:
        service.on_raw_cemi(_frame(address, payload))
    return service


def _index(formats: dict[str, DptFormat]) -> ProjectIndex:
    return ProjectIndex(
        group_addresses={
            GroupAddress(address).raw: GroupAddressEntry(address, "Name", token)
            for address, token, _payload, _text in _VALUES
        },
        formats=formats,
    )


def test_the_group_monitor_shows_prints_and_finds_the_text(
    service: MonitorService, formats: dict[str, DptFormat]
) -> None:
    index = _index(formats)
    records = service.channel(MonitorKind.GROUP).log.snapshot()
    telegrams = [record for record in records if record.kind is RecordKind.TELEGRAM]
    # What is copied and printed are these cells (see test_telegram_table).
    shown = [record_cells(record, index, None) for record in telegrams]
    info = COLUMN_INDEX["info"]
    assert info in PRINT_COLUMNS
    assert [cells[info] for cells in shown] == [text for *_rest, text in _VALUES]

    def found(words: str) -> list[MonitorRecord]:
        return [r for r in telegrams if has_words(search_words(words), r.haystack)]

    assert found("monday 13:30") == [telegrams[4]]
    assert found("increase") == [telegrams[5]]
    assert found("KNXTime") == []


def test_the_last_value_is_that_of_the_group_monitor(service: MonitorService) -> None:
    """What the tree of group addresses shows, with the type of the group address."""
    for address, token, _payload, text in _VALUES:
        latest = service.latest_text(address, token)
        assert latest is not None
        assert latest[0] == text
    assert service.latest_text("7/7/7", "DPST-1-1") is None


def test_the_last_value_at_a_group_object(service: MonitorService) -> None:
    """With the type of the object, not of the group address."""
    table = GroupObjectsTable(
        set_flag=lambda *_: None,
        on_link=lambda *_: None,
        on_unlink=lambda *_: None,
        get_latest_value=service.latest_text,
    )

    def shown(address: str, token: str) -> str:
        com_object = ComObject(
            id="O-1",
            name="Object",
            dpt=dpt_from_token(token),
            flags=ComObjectFlags.default_input(),
            supported_dpts=[],
            number=1,
            object_size="",
            priority="Low",
            db_id=1,
        )
        links = [(5, 6, f"{address}  Name", True)]
        return table._latest_values(links, com_object)[5][0]  # pyright: ignore[reportPrivateUsage]

    for address, token, _payload, text in _VALUES:
        assert shown(address, token) == text
    # Of a product that names only the main type, or another type than the group address.
    assert shown("1/2/5", "DPT-10") == "Monday, 13:30:05"
    assert shown("1/2/6", "DPST-3-8") == "Down 25%"
    assert shown("1/2/5", "") == "2D 1E 05"


def test_the_group_objects_tab(
    service: MonitorService,
    formats: dict[str, DptFormat],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_addresses = [
        SimpleNamespace(
            id=number,
            address=address,
            raw=GroupAddress(address).raw,
            name="Name",
            datapoint_type=token,
        )
        for number, (address, token, _payload, _text) in enumerate(_VALUES)
    ]
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1200, 800)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        panel = MonitorPanel(
            service,
            service._connection,  # pyright: ignore[reportPrivateUsage]
            lambda: cast(Any, group_addresses),
            lambda: _index(formats),
        )
        screen = Screen(monkeypatch, panel._render_group_objects)  # pyright: ignore[reportPrivateUsage]
        screen.frame()
        for _address, token, _payload, text in _VALUES:
            assert screen.shows(text), text
            assert screen.shows(dpt_code(token)), token
            assert not screen.shows(token)
    finally:
        imgui.destroy_context(ctx)


def test_every_name_of_xknx_has_a_text() -> None:
    """Directions and weekdays are looked up by their names in xknx."""
    from xknx.dpt.dpt_1 import Step, UpDown
    from xknx.dpt.dpt_10 import KNXDay
    from xknx.dpt.dpt_19 import KNXDayOfWeek

    def names(kind: type[enum.Enum]) -> list[str]:
        return [member.name.lower() for member in kind]

    assert all(S.direction(name) for name in (*names(Step), *names(UpDown)))
    for kind, none in ((KNXDay, "no_day"), (KNXDayOfWeek, "any_day")):
        assert [name for name in names(kind) if not S.weekday(name)] == [none]


# --- in another language ---------------------------------------------------------------------

_SWITCHED: list[tuple[str, str, Payload, str, str]] = [
    ("2/1/1", "DPST-1-1", DPTBinary(0), "Off", "Aus"),
    ("2/1/2", "DPST-1-19", DPTBinary(0), "closed", "Geschlossen"),
    ("2/1/3", "DPST-1-19", DPTBinary(1), "open", "Offen"),
    ("2/1/4", "DPST-1-9", DPTBinary(0), "Open", "Öffnen"),
    ("2/1/5", "DPST-20-102", DPTArray((1,)), "Comfort", "Komfort"),
    ("2/1/6", "DPST-2-1", DPTBinary(3), "Forced: On", "Zwangsgeführt: Ein"),
    ("2/1/7", "DPST-2-8", DPTBinary(2), "Forced: Up", "Zwangsgeführt: Auf"),
    # Only the main type: the words it is entered with.
    ("2/1/8", "DPT-1", DPTBinary(1), "On", "Ein"),
    # Every other type keeps its English text, and so does a value without one.
    ("2/1/9", "DPST-20-1", DPTArray((0,)), "autonomous", "autonomous"),
    ("2/1/10", "DPST-20-102", DPTArray((9,)), "9", "9"),
]


@pytest.mark.parametrize("known", [True, False], ids=["master data", "without"])
def test_the_common_values_are_translated(
    formats: dict[str, DptFormat], known: bool
) -> None:
    used = formats if known else {}
    for _address, token, payload, english, german in _SWITCHED:
        if not known and (token == "DPT-1" or token.startswith("DPST-20-")):
            continue  # xknx names them otherwise
        assert decoded_value_text(payload, token, used).casefold() == english.casefold()
        with in_locale("de"):
            assert (
                decoded_value_text(payload, token, used).casefold() == german.casefold()
            )


def test_every_window_shows_the_word_and_the_filter_finds_both(
    master: Any, formats: dict[str, DptFormat], monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = ConnectionService()
    connection.master = master
    service = MonitorService(connection)
    for address, _token, payload, *_texts in _SWITCHED:
        service.on_raw_cemi(_frame(address, payload))
    index = ProjectIndex(
        group_addresses={
            GroupAddress(address).raw: GroupAddressEntry(address, f"Name {n}", token)
            for n, (address, token, *_rest) in enumerate(_SWITCHED)
        },
        formats=formats,
    )
    records = [
        record
        for record in service.channel(MonitorKind.GROUP).log.snapshot()
        if record.kind is RecordKind.TELEGRAM
    ]
    info = COLUMN_INDEX["info"]
    exported = export_xml(records)
    # Without a restart, and back.
    for locale in ("en", "de", "en"):
        monkeypatch.setattr("xknxeditor.app.i18n._current_locale", locale)
        for record, (address, token, _payload, *texts) in zip(
            records, _SWITCHED, strict=True
        ):
            text = texts[locale == "de"]
            assert record_cells(record, index, locale)[info] == text
            latest = service.latest_text(address, token)
            assert latest is not None
            assert latest[0] == text
            assert has_words(search_words(f"{address} {text}"), record.haystack)
            assert has_words(search_words(f"{address} {texts[0]}"), record.haystack)
        assert export_xml(records) == exported


def test_a_value_to_send_has_the_word_of_the_monitor(
    formats: dict[str, DptFormat],
) -> None:
    from editor_gui.widgets.dpt_value import _editor_for  # pyright: ignore[reportPrivateUsage]

    tokens = [f for f in formats if f.startswith("DPST-1-")] + ["DPST-20-102", "DPT-1"]
    assert len(tokens) > 20
    for token in tokens:
        for known in (formats, {}):
            english: Any = _editor_for(token, known)
            with in_locale("de"):
                german: Any = _editor_for(token, known)
                for label, payload in german.options:
                    assert label == decoded_value_text(payload, token, known)
            # The same values, in the same order.
            assert [p for _, p in german.options] == [p for _, p in english.options]


def test_changing_the_language_keeps_what_is_entered(
    formats: dict[str, DptFormat], monkeypatch: pytest.MonkeyPatch
) -> None:
    def language(locale: str) -> None:
        monkeypatch.setattr("xknxeditor.app.i18n._current_locale", locale)

    value = DptValueInput("value")
    value.set_payload("DPST-20-102", formats, DPTArray((1,)))
    language("de")
    assert value.can_write("DPST-20-102", formats)
    editor: Any = value._editor  # pyright: ignore[reportPrivateUsage]
    assert editor.options[editor.selected][0] == "Komfort"
    assert value.payload() == DPTArray((1,))

    language("en")
    value.set_payload("DPST-2-1", formats, DPTBinary(3))
    assert value.field_labels("DPST-2-1", formats) == ["Control", "Value"]
    language("de")
    assert value.field_labels("DPST-2-1", formats) == ["Zwangsgeführt", "Wert"]
    fields: Any = value._editor  # pyright: ignore[reportPrivateUsage]
    assert fields.fields[1].option_labels == ["Aus", "Ein"]
    assert value.payload() == DPTBinary(3)

    # A number being typed is left alone.
    value.set_payload("DPST-9-1", formats, DPTArray((0x0C, 0x1A)))
    language("en")
    assert value.can_write("DPST-9-1", formats)
    assert value.payload() == DPTArray((0x0C, 0x1A))
