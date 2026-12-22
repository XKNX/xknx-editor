"""The capture comparison (``tools/compare_download_capture.py``): the editor's own download
runs against a device played back from an ETS recording, and what both leave behind is compared.

``fixtures/wire_capture*.json`` holds what ETS wrote to a System B device; the other
recordings are made here from a simulated device.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import io
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.address import GroupAddress
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    AuthorizeResponse,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    IndividualAddressWrite,
    LinkRead,
    MemoryExtendedWrite,
    MemoryExtendedWriteResponse,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyExtDescriptionRead,
    PropertyExtDescriptionResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteConRes,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
    Restart,
    ReturnCode,
    SecureAPDU,
    UserManufacturerInfoRead,
    UserMemoryWrite,
)
from xknx.telegram.tpci import (
    TPCI,
    TAck,
    TConnect,
    TDataBroadcast,
    TDataConnected,
    TDataIndividual,
)
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download.image import DownloadImage, RelativeSegment, build_image
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.preflight import memory_key
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.tables import Association
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.prod import Application, MasterData

from .conftest import FakeDevice
from .test_full_segment_writes import _absolute
from .test_second_program import _PEI_DATA, _pei_program
from .test_wire_audit import (
    MAPPING,
    WIRE,
    WIRE_WRITES,
    CaptureDevice,
    capture_application,
    capture_master,
)

_TOOLS = Path(__file__).parents[1] / "tools"
_PRODUCT = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_DEVICE = "1.1.5"
_TOOL = "1.1.250"

# (sent by the device, payload)
Exchange = list[tuple[bool, APCI]]


@pytest.fixture(name="tool")
def _tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(_TOOLS))
    return importlib.import_module("compare_download_capture")


@pytest.fixture(autouse=True)
def _forget_tools() -> Any:
    yield
    for name in ("compare_download_capture", "capture_replay"):
        sys.modules.pop(name, None)


@pytest.fixture(name="system_b", scope="module")
def _system_b() -> tuple[Application, DownloadImage]:
    """The captured device's application and image; loading them takes a second."""
    return capture_application()


class Recorder:
    """The bus between a tool and ``device``, writing down both directions."""

    def __init__(self, device: FakeDevice) -> None:
        self.device = device
        self.exchange: Exchange = []

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        self.exchange.append((False, payload))
        await self.device.send_data(payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        self.exchange.append((False, payload))
        telegram = await self.device.request(payload, expected)
        assert isinstance(telegram.payload, APCI)
        self.exchange.append((True, telegram.payload))
        return telegram


def _frame(from_device: bool, payload: APCI | None, tpci: TPCI) -> str:
    source, target = (_DEVICE, _TOOL) if from_device else (_TOOL, _DEVICE)
    telegram = Telegram(
        IndividualAddress(target),
        payload=payload,
        source_address=IndividualAddress(source),
        tpci=tpci,
    )
    frame = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND,
        data=CEMILData.init_from_telegram(telegram),
    )
    return frame.to_knx().hex()


def _xml(path: Path, frames: list[str]) -> Path:
    rows = "".join(f'<Telegram RawData="{frame}" />' for frame in frames)
    path.write_text(
        f'<CommunicationLog xmlns="http://knx.org/xml/telegrams/01">{rows}'
        "</CommunicationLog>"
    )
    return path


def _recording(path: Path, exchange: Exchange) -> Path:
    """A group monitor export of ``exchange``, over one connection."""
    frames = [_frame(False, None, TConnect())]
    sequence = {False: 0, True: 0}
    for from_device, payload in exchange:
        number = sequence[from_device]
        frames.append(_frame(from_device, payload, TDataConnected(number)))
        frames.append(_frame(not from_device, None, TAck(number)))
        sequence[from_device] = (number + 1) % 16
    return _xml(path, frames)


async def _ets_system_b() -> Exchange:
    """What ETS sent the captured System B device, with the reads its writes depend on."""
    bus = Recorder(CaptureDevice())
    pending = [4, 3, 1, 2]
    for row in WIRE_WRITES:
        if row[0] == "property":
            _, index, pid, data = row
            await bus.request(
                PropertyValueWrite(index, pid, 1, 1, bytes.fromhex(data)),
                PropertyValueResponse,
            )
            continue
        # Every segment is allocated by now: where did the device place them?
        while pending:
            await bus.request(
                PropertyValueRead(pending.pop(0), 7, 1, 1), PropertyValueResponse
            )
        _, address, data = row
        await bus.send_data(MemoryWrite(address, bytes.fromhex(data)))
    for index in (1, 2, 3, 4):
        await bus.request(PropertyValueRead(index, 27, 1, 1), PropertyValueResponse)
    # The fixture lists property and memory writes only.
    await bus.send_data(Restart())
    return bus.exchange


def _master() -> MasterData:
    return cast(MasterData, SimpleNamespace(raw=capture_master()))


async def _compare(
    tool: ModuleType,
    recording: Path,
    application: Application,
    image: DownloadImage,
    *,
    master: MasterData | None = None,
    application2: Application | None = None,
    scope: DownloadScope = DownloadScope.APPLICATION,
) -> Any:
    trace = tool.decode_ets(recording, None)
    return await tool.compare_download(
        trace,
        tool.EditorDownload(application, image, application2, master),
        scope=scope,
    )


def _changed(
    exchange: Exchange,
    matches: Callable[[APCI], bool],
    change: Callable[[Any], APCI | None],
) -> Exchange:
    """``exchange`` with the first matching telegram changed, or left out for ``None``."""
    index = next(n for n, (_, payload) in enumerate(exchange) if matches(payload))
    from_device, payload = exchange[index]
    new = change(payload)
    replacement = [] if new is None else [(from_device, new)]
    return [*exchange[:index], *replacement, *exchange[index + 1 :]]


def _writes(address: int) -> Callable[[APCI], bool]:
    return lambda p: (
        isinstance(p, MemoryWrite) and p.address <= address < p.address + len(p.data)
    )


async def test_the_captured_ets_download_of_a_system_b_device_matches(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    recording = _recording(tmp_path / "ets.xml", await _ets_system_b())
    result = await _compare(tool, recording, app, image, master=_master())
    assert result.stopped is None
    assert (result.diffs, result.uncovered) == ([], [])
    assert (result.clobber, result.extra, result.misplaced) == ([], [], [])
    assert result.sequence == []
    assert result.matches
    # Every octet of the four tables, none left out as not covered.
    assert result.compared == sum(
        len(bytes.fromhex(row["data"])) for row in WIRE.values()
    )


async def test_an_octet_ets_wrote_differently_is_found_at_the_devices_address(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    address = WIRE["3"]["base"] + 1
    exchange = _changed(
        await _ets_system_b(),
        _writes(address),
        lambda p: MemoryWrite(
            p.address, bytes(b ^ (n == 1) for n, b in enumerate(p.data))
        ),
    )
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    ours = bytes.fromhex(WIRE["3"]["data"])[1]
    assert result.diffs == [(address, ours, ours ^ 1)]
    assert not result.matches


async def test_octets_only_the_editor_writes_are_a_difference(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    base = WIRE["3"]["base"]
    exchange = _changed(await _ets_system_b(), _writes(base), lambda p: None)
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    # Zeros the editor reads first: whether it writes them depends on what the device holds,
    # which the recording does not tell. They count as a difference too.
    data = bytes.fromhex(WIRE["3"]["data"])[:12]
    assert sorted({*result.extra, *result.unread}) == [base + n for n in range(12)]
    assert set(result.extra) >= {base + n for n, octet in enumerate(data) if octet}
    assert not result.matches


async def test_only_reading_what_ets_never_touched_is_no_match(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange = await _ets_m112(monkeypatch)
    # The editor compares these octets, expecting the zeros a made-up answer would give.
    app = _m112('<LdCtrlCompareMem Address="20480" Size="2" InlineData="0000" />')
    result = await _compare(
        tool,
        _recording(tmp_path / "ets.xml", exchange),
        app,
        build_image(app),
        scope=DownloadScope.FULL,
    )
    assert result.stopped is None
    assert result.unread == [0x5000, 0x5001]
    assert not result.matches


async def test_octets_ets_read_and_left_are_not_to_change(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    exchange = await _ets_system_b()
    base = WIRE["3"]["base"]
    index = next(n for n, (_, p) in enumerate(exchange) if _writes(base)(p))
    exchange[index : index + 1] = [
        (False, MemoryRead(base, 12)),
        (True, MemoryResponse(base, b"\xaa" * 12)),
    ]
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    assert result.clobber == [base + n for n in range(12)]
    assert not result.matches


async def test_the_same_bytes_in_another_order_are_a_difference(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    exchange = await _ets_system_b()
    completes = [
        n
        for n, (_, p) in enumerate(exchange)
        if isinstance(p, PropertyValueWrite) and p.property_id == 5 and p.data[0] == 2
    ]
    first, second = completes[:2]
    exchange[first : first + 2], exchange[second : second + 2] = (
        exchange[second : second + 2],
        exchange[first : first + 2],
    )
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    assert (result.diffs, result.uncovered, result.extra) == ([], [], [])
    assert any("COMPLETE" in line for line in result.sequence)
    assert not result.matches


async def test_memory_written_at_another_step_is_a_difference(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    exchange = await _ets_system_b()
    base = WIRE["4"]["base"]
    index = next(n for n, (_, p) in enumerate(exchange) if _writes(base)(p))
    moved = exchange.pop(index)
    last = max(
        n
        for n, (_, p) in enumerate(exchange)
        if isinstance(p, PropertyValueWrite) and p.property_id == 5
    )
    exchange.insert(last + 2, moved)
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    assert (result.diffs, result.sequence) == ([], [])
    assert result.misplaced == [base + n for n in range(len(moved[1].data))]  # type: ignore[attr-defined]
    assert not result.matches


async def test_a_property_ets_wrote_differently_is_a_difference(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    exchange = _changed(
        await _ets_system_b(),
        lambda p: isinstance(p, PropertyValueWrite) and p.property_id == 13,
        lambda p: PropertyValueWrite(4, 13, 1, 1, bytes.fromhex("00fa020011")),
    )
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    assert [line[0] for line in result.sequence] == ["-", "+"]
    assert "00fa020011" in result.sequence[0]
    assert "00fa020010" in result.sequence[1]


async def test_repeated_and_confirmed_frames_count_once(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    path = _recording(tmp_path / "ets.xml", await _ets_system_b())
    rows = path.read_text().split("<Telegram ")
    path.write_text(
        "<Telegram ".join([rows[0], *(r for x in rows[1:-1] for r in (x, x)), rows[-1]])
    )
    result = await _compare(tool, path, app, image, master=_master())
    assert result.matches, result


async def test_a_recording_without_the_tables_place_says_so(
    tool: ModuleType, system_b: tuple[Application, DownloadImage], tmp_path: Path
) -> None:
    app, image = system_b
    exchange = [
        (from_device, p)
        for from_device, p in await _ets_system_b()
        if not (
            isinstance(p, PropertyValueRead | PropertyValueResponse)
            and p.property_id == 7
        )
    ]
    result = await _compare(
        tool, _recording(tmp_path / "ets.xml", exchange), app, image, master=_master()
    )
    assert result.stopped is not None
    assert "property 4/7" in result.unanswered
    assert not result.matches


async def _editor_download(
    monkeypatch: pytest.MonkeyPatch,
    device: FakeDevice,
    app: Application,
    image: DownloadImage,
    **options: Any,
) -> Exchange:
    """What the editor and ``device`` exchange in a download."""
    dl = importlib.import_module("xknxeditor.download.download")
    bus = Recorder(device)

    class OfflineConnection:
        async def open(self) -> Recorder:
            return bus

        async def close(self) -> None:
            pass

    with monkeypatch.context() as patch:
        patch.setattr(dl, "_connection_manager", lambda *a: OfflineConnection())
        await dl.download(cast(XKNX, object()), _DEVICE, app, image=image, **options)
    return bus.exchange


async def test_a_product_with_a_second_program(
    tool: ModuleType,
    system_b: tuple[Application, DownloadImage],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, image = system_b
    device = CaptureDevice()
    device.table_references[5] = 0x6000
    device.load_states[5] = LoadState.LOADED
    exchange = await _editor_download(
        monkeypatch,
        device,
        app,
        image,
        master=_master(),
        scope=DownloadScope.APPLICATION,
        application2=_pei_program(),
    )
    recording = _recording(tmp_path / "ets.xml", exchange)
    both = await _compare(
        tool, recording, app, image, master=_master(), application2=_pei_program()
    )
    assert both.matches, both
    alone = await _compare(tool, recording, app, image, master=_master())
    assert alone.uncovered == [0x6000 + n for n in range(len(_PEI_DATA))]
    assert any("object 5" in line for line in alone.sequence)


_M112_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect /><LdCtrlUnload LsmIdx="3" /><LdCtrlLoad LsmIdx="3" />
  <LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="16384" Size="8" Access="0"
      MemType="3" SegFlags="128" />
  <LdCtrlTaskSegment LsmIdx="3" Address="16384" />
  <LdCtrlLoadCompleted LsmIdx="3" />{more}<LdCtrlDisconnect />
</LoadProcedure></LoadProcedures>"""


def _m112(more: str = "") -> Application:
    app = _absolute()
    app.program.load_procedure_style = LoadProcedureStyle.PRODUCT_PROCEDURE
    app.program.static.load_procedures = XmlParser().from_string(
        _M112_PROCEDURE.format(more=more), LoadProcedures
    )
    return app


async def _ets_m112(monkeypatch: pytest.MonkeyPatch) -> Exchange:
    app = _m112()
    return await _editor_download(
        monkeypatch, FakeDevice(descriptor=0x0705), app, build_image(app)
    )


async def test_a_segment_is_compared_as_a_full_download_writes_it(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    exchange = await _ets_m112(monkeypatch)
    full = DownloadScope.FULL
    path = tmp_path / "ets.xml"
    result = await _compare(
        tool, _recording(path, exchange), app, build_image(app), scope=full
    )
    assert result.matches, result
    # The segment without the two octets the mask keeps for itself, although the product
    # data gives only two of them.
    assert result.compared == 6
    # An octet neither the product data nor a parameter gives counts as well.
    changed = _changed(
        exchange,
        _writes(0x4007),
        lambda p: MemoryWrite(
            p.address,
            bytes(0x55 if p.address + n == 0x4007 else b for n, b in enumerate(p.data)),
        ),
    )
    changed = [(d, p) for d, p in changed if not isinstance(p, MemoryResponse)]
    result = await _compare(
        tool, _recording(path, changed), app, build_image(app), scope=full
    )
    assert result.diffs == [(0x4007, 0x00, 0x55)]


async def test_what_the_device_refused_ets_it_refuses_the_editor(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange = await _ets_m112(monkeypatch)
    exchange += [
        (False, PropertyValueWrite(9, 60, 1, 1, b"\x01")),
        (True, PropertyValueResponse(9, 60, 0, 1, b"")),
    ]
    app = _m112(
        '<LdCtrlWriteProp ObjIdx="9" PropId="60" InlineData="01" Verify="true" />'
    )
    result = await _compare(
        tool,
        _recording(tmp_path / "ets.xml", exchange),
        app,
        build_image(app),
        scope=DownloadScope.FULL,
    )
    assert result.stopped is not None
    assert "9" in result.stopped and "60" in result.stopped
    assert not result.matches


@pytest.mark.parametrize("described", [True, False])
async def test_group_links_in_the_format_the_device_uses(
    tool: ModuleType,
    system_b: tuple[Application, DownloadImage],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    described: bool,
) -> None:
    app, image = system_b
    links = (
        Association(group_address_index=0, group_object_number=1),
        Association(group_address_index=1, group_object_number=7),
    )
    narrow = bytes.fromhex("000201010207")
    tables = tuple(
        RelativeSegment(MAPPING[2], narrow, b"\xff" * 6, associations=links)
        if segment.object_type == MAPPING[2]
        else segment
        for segment in image.relative_segments
    )
    image = DownloadImage(
        image.segments,
        image.properties,
        tables,
        object_segments=image.object_segments,
        application_segments=image.application_segments,
    )
    device = CaptureDevice()
    device.property_element_sizes[2, 23] = 4
    exchange = await _editor_download(monkeypatch, device, app, image, master=_master())
    wide = b"\x00\x02" + bytes.fromhex("0001000100020007")
    base = device.table_references[2]
    assert bytes(device.memory[base + n] for n in range(10)) == wide
    if not described:
        # The size of the table ETS allocated tells the format too.
        exchange = [
            (from_device, p)
            for from_device, p in exchange
            if not isinstance(p, PropertyDescriptionRead | PropertyDescriptionResponse)
        ]
    result = await _compare(
        tool,
        _recording(tmp_path / "ets.xml", exchange),
        app,
        image,
        master=_master(),
        scope=DownloadScope.FULL,
    )
    assert result.matches, result


async def test_a_written_property_reads_back_as_written(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    more = (
        '<LdCtrlWriteProp ObjIdx="3" PropId="60" InlineData="02" Verify="false" />'
        '<LdCtrlUnload LsmIdx="3" />'
        '<LdCtrlCompareProp ObjIdx="3" PropId="60" InlineData="02" />'
    )
    app = _m112(more)
    exchange = await _editor_download(
        monkeypatch, FakeDevice(descriptor=0x0705), app, build_image(app)
    )
    # ETS did not read it back, but read the value from before the download.
    exchange = [
        (from_device, p)
        for from_device, p in exchange
        if not (
            isinstance(p, PropertyValueRead | PropertyValueResponse)
            and p.property_id == 60
        )
    ]
    exchange[:0] = [
        (False, PropertyValueRead(3, 60, 1, 1)),
        (True, PropertyValueResponse(3, 60, 1, 1, b"\x01")),
    ]
    result = await _compare(
        tool,
        _recording(tmp_path / "ets.xml", exchange),
        app,
        build_image(app),
        scope=DownloadScope.FULL,
    )
    assert result.stopped is None
    assert result.matches, result


async def test_a_mask_with_its_load_control_in_memory(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    app.program.mask_version = "MV-0701"
    exchange = await _editor_download(
        monkeypatch, FakeDevice(descriptor=0x0701), app, build_image(app)
    )
    path = tmp_path / "ets.xml"
    full = DownloadScope.FULL
    result = await _compare(
        tool, _recording(path, exchange), app, build_image(app), scope=full
    )
    assert result.matches, result
    # The load events are steps, not memory.
    assert 0x0104 not in result.ets.written
    assert set(result.ets.written) <= set(range(0x4000, 0x4008))
    completes = _changed(
        exchange,
        lambda p: (
            isinstance(p, MemoryWrite) and p.address == 0x0104 and p.data[0] == 0x32
        ),
        lambda p: None,
    )
    result = await _compare(
        tool, _recording(path, completes), app, build_image(app), scope=full
    )
    assert [line.split(" 02")[0] for line in result.sequence] == ["+ LSM 3 COMPLETE"]


async def test_the_user_memory_is_a_memory_of_its_own(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange = await _ets_m112(monkeypatch)
    exchange.append((False, UserMemoryWrite(0x4000, b"\x55")))
    app = _m112()
    result = await _compare(
        tool,
        _recording(tmp_path / "ets.xml", exchange),
        app,
        build_image(app),
        scope=DownloadScope.FULL,
    )
    assert result.diffs == []
    assert result.uncovered == [memory_key(0x4000, user=True)]


async def _against(
    tool: ModuleType, tmp_path: Path, exchange: Exchange, app: Application
) -> Any:
    """A full download of ``app`` compared with ``exchange``."""
    path = _recording(tmp_path / "ets.xml", exchange)
    return await _compare(tool, path, app, build_image(app), scope=DownloadScope.FULL)


async def _download_of(
    monkeypatch: pytest.MonkeyPatch, app: Application, device: FakeDevice | None = None
) -> Exchange:
    device = device or FakeDevice(descriptor=0x0705)
    return await _editor_download(monkeypatch, device, app, build_image(app))


# Address 0x010D of a BCU 1 (RunError): 00 stops the application, FF starts it.
_STOP = '<LdCtrlWriteMem Address="269" Size="1" Verify="false" InlineData="00" />'
_START = '<LdCtrlWriteMem Address="269" Size="1" Verify="false" InlineData="FF" />'
_DATA = '<LdCtrlWriteMem Address="16384" Size="8" Verify="false" />'


def _bcu1(*controls: str) -> Application:
    app = _absolute()
    app.program.mask_version = "MV-0012"
    app.program.load_procedure_style = LoadProcedureStyle.PRODUCT_PROCEDURE
    app.program.static.load_procedures = XmlParser().from_string(
        "<LoadProcedures><LoadProcedure><LdCtrlConnect />"
        + "".join(controls)
        + "<LdCtrlRestart /><LdCtrlDisconnect /></LoadProcedure></LoadProcedures>",
        LoadProcedures,
    )
    return app


async def test_what_an_octet_is_written_on_the_way_counts(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _bcu1(_STOP, _DATA, _START)
    exchange = await _download_of(monkeypatch, app, FakeDevice(descriptor=0x0012))
    same = await _against(tool, tmp_path, exchange, app)
    assert same.matches, same
    # The application runs while it is programmed.
    running = await _against(tool, tmp_path, exchange, _bcu1(_DATA, _START))
    assert running.rewritten == [0x010D]
    assert not running.matches
    # The application starts before its data is there.
    early = await _against(tool, tmp_path, exchange, _bcu1(_STOP, _START, _DATA))
    assert early.rewritten == []
    assert set(early.misplaced) >= {0x4000, 0x4007}
    assert not early.matches


async def test_an_octet_the_device_held_already_may_be_left_out(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The editor reads the segment and writes only what differs; ETS writes it all."""
    app = _m112()
    exchange = await _download_of(monkeypatch, app)
    index = next(n for n, (_, p) in enumerate(exchange) if _writes(0x4003)(p))
    write = cast(MemoryWrite, exchange[index][1])
    exchange[index:index] = [
        (False, MemoryRead(write.address, len(write.data))),
        (True, MemoryResponse(write.address, write.data)),
    ]
    result = await _against(tool, tmp_path, exchange, app)
    assert result.matches, result


async def test_an_octet_the_editor_never_touches_is_uncovered_whatever_it_held(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    exchange = await _download_of(monkeypatch, app)
    exchange[:0] = [
        (False, MemoryRead(0x5000, 2)),
        (True, MemoryResponse(0x5000, b"\x12\x34")),
    ]
    exchange.append((False, MemoryWrite(0x5000, b"\x12\x34")))
    result = await _against(tool, tmp_path, exchange, app)
    assert result.uncovered == [0x5000, 0x5001]
    assert not result.matches


def _answered(
    exchange: Exchange, asked: Callable[[Any], bool], answer: APCI
) -> Exchange:
    """``exchange`` with ``answer`` given to the first request ``asked`` picks."""
    out = list(exchange)
    index = next(n for n, (_, p) in enumerate(out) if asked(p))
    assert out[index + 1][0]
    out[index + 1] = (True, answer)
    return out


async def test_a_load_event_the_device_failed_on_fails_the_editor_too(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    exchange = _answered(
        await _download_of(monkeypatch, app),
        lambda p: (
            isinstance(p, PropertyValueWrite) and p.property_id == 5 and p.data[0] == 2
        ),
        PropertyValueResponse(3, 5, 1, 1, b"\x03"),
    )
    result = await _against(tool, tmp_path, exchange, app)
    assert result.stopped is not None
    assert "ERROR" in result.stopped
    assert not result.matches


async def test_load_states_are_told_in_the_order_the_device_told_them(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    exchange = await _download_of(monkeypatch, app)
    complete = next(
        n
        for n, (_, p) in enumerate(exchange)
        if isinstance(p, PropertyValueWrite) and p.property_id == 5 and p.data[0] == 2
    )
    loading = PropertyValueResponse(3, 5, 1, 1, b"\x02")
    exchange[complete + 1] = (True, loading)
    # Asked for as long as the check takes, or not at all.
    polled = list(exchange)
    polled[complete + 2 : complete + 2] = [
        (False, PropertyValueRead(3, 5, 1, 1)),
        (True, loading),
        (False, PropertyValueRead(3, 5, 1, 1)),
        (True, PropertyValueResponse(3, 5, 1, 1, b"\x01")),
    ]
    for recorded in (exchange, polled):
        result = await _against(tool, tmp_path, recorded, app)
        assert result.matches, result


async def test_a_device_that_changed_what_it_was_written_does_so_again(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112(
        '<LdCtrlWriteProp ObjIdx="3" PropId="60" InlineData="02" Verify="true" />'
    )
    exchange = await _download_of(monkeypatch, app)
    assert (await _against(tool, tmp_path, exchange, app)).matches
    kept = _answered(
        exchange,
        lambda p: isinstance(p, PropertyValueWrite) and p.property_id == 60,
        PropertyValueResponse(3, 60, 1, 1, b"\x01"),
    )
    result = await _against(tool, tmp_path, kept, app)
    assert result.stopped is not None
    write = next(p for _, p in exchange if _writes(0x4005)(p))
    assert isinstance(write, MemoryWrite)
    other = bytes(b ^ (write.address + n == 0x4005) for n, b in enumerate(write.data))
    kept = _answered(exchange, _writes(0x4005), MemoryResponse(write.address, other))
    result = await _against(tool, tmp_path, kept, app)
    assert result.stopped is not None
    assert "echo mismatch" in result.stopped


class _Busy(FakeDevice):
    """Clears property 3/60 and sets memory 0x5000 once it was asked for them."""

    def __init__(self) -> None:
        super().__init__(descriptor=0x0705)
        self.asked: set[int] = set()

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        telegram = await super().request(payload, expected)
        if isinstance(payload, PropertyValueRead) and payload.property_id == 60:
            self.properties[3, 60] = b"\0"
        elif isinstance(payload, MemoryRead) and payload.address == 0x5000:
            self.memory[0x5000] = 1
        return telegram


@pytest.mark.parametrize(
    "wait",
    [
        '<LdCtrlWriteProp ObjIdx="3" PropId="60" InlineData="01" Verify="true" />'
        '<LdCtrlCompareProp ObjIdx="3" PropId="60" InlineData="00"'
        ' RetryInterval="10" TimeOut="1" />',
        '<LdCtrlCompareMem Address="20480" Size="1" InlineData="01"'
        ' RetryInterval="10" TimeOut="1" />',
    ],
)
async def test_a_step_that_waits_for_the_device(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wait: str
) -> None:
    app = _m112(wait)
    exchange = await _download_of(monkeypatch, app, _Busy())
    result = await _against(tool, tmp_path, exchange, app)
    assert result.stopped is None
    assert result.matches, result


async def test_the_size_of_a_property_is_known_from_writing_it(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112(
        '<LdCtrlWriteProp ObjIdx="3" PropId="60" InlineData="02" Verify="true" />'
    )
    exchange = [
        (from_device, p)
        for from_device, p in await _download_of(monkeypatch, app)
        if not isinstance(p, PropertyDescriptionRead | PropertyDescriptionResponse)
    ]
    result = await _against(tool, tmp_path, exchange, app)
    assert result.matches, result


class _ExtendedProperties(FakeDevice):
    """Takes the extended property services."""

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyExtDescriptionRead):
            return self._telegram(
                PropertyExtDescriptionResponse(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    pdt=17,
                    max_nr_of_elem=100,
                )
            )
        if isinstance(payload, PropertyExtValueWriteCon):
            return self._telegram(_ext_result(payload, ReturnCode.E_SUCCESS))
        return await super().request(payload, expected)


def _ext_result(
    write: PropertyExtValueWriteCon, code: ReturnCode
) -> PropertyExtValueWriteConRes:
    return PropertyExtValueWriteConRes(
        interface_object_type=write.interface_object_type,
        object_instance=write.object_instance,
        property_id=write.property_id,
        nr_of_elem=write.nr_of_elem,
        start_index=write.start_index,
        return_code=code,
    )


async def test_extended_property_writes_compare_whatever_the_telegram_length(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112(
        '<LdCtrlWriteProp ObjType="3" PropId="60" StartElement="1" Count="12"'
        ' InlineData="000102030405060708090a0b" Verify="true" />'
    )
    app.program.is_secure_enabled = True
    device = _ExtendedProperties({0: 0, 1: 1, 2: 2, 3: 3}, 0x0705)
    device.properties[0, 56] = (55).to_bytes(2, "big")
    exchange = await _download_of(monkeypatch, app, device)

    def rewritten(change: Callable[[bytes], bytes], code: ReturnCode) -> Exchange:
        """ETS writing it in two telegrams, without asking for the description."""
        out: Exchange = []
        for from_device, p in exchange:
            if isinstance(p, PropertyExtValueWriteCon):
                for first in (0, 6):
                    half = PropertyExtValueWriteCon(
                        interface_object_type=p.interface_object_type,
                        object_instance=p.object_instance,
                        property_id=p.property_id,
                        nr_of_elem=6,
                        start_index=1 + first,
                        data=change(p.data)[first : first + 6],
                    )
                    out += [(False, half), (True, _ext_result(half, code))]
            elif "PropertyExt" not in type(p).__name__:
                out.append((from_device, p))
        return out

    result = await _against(tool, tmp_path, exchange, app)
    assert result.matches, result
    halves = rewritten(bytes, ReturnCode.E_SUCCESS)
    result = await _against(tool, tmp_path, halves, app)
    assert result.matches, result
    other = rewritten(lambda data: data[:-1] + b"\xff", ReturnCode.E_SUCCESS)
    result = await _against(tool, tmp_path, other, app)
    assert [line[0] for line in result.sequence] == ["-", "+"]
    refused = rewritten(bytes, ReturnCode.E_MEMORY_ERROR)
    result = await _against(tool, tmp_path, refused, app)
    assert result.stopped is not None


async def test_the_restart_after_programming_the_address_is_no_step(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    path = _recording(
        tmp_path / "ets.xml",
        [
            (False, DeviceDescriptorRead(0)),
            (True, DeviceDescriptorResponse(0, 0x0705)),
            (False, Restart()),
            *await _download_of(monkeypatch, app),
        ],
    )
    # Without the address programming before it, the restart is a difference.
    result = await _compare(tool, path, app, build_image(app), scope=DownloadScope.FULL)
    assert result.sequence == ["- restart"]
    broadcast = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND,
        data=CEMILData.init_from_telegram(
            Telegram(
                GroupAddress(0),
                payload=IndividualAddressWrite(IndividualAddress(_DEVICE)),
                source_address=IndividualAddress(_TOOL),
                tpci=TDataBroadcast(),
            )
        ),
    )
    row = f'<Telegram RawData="{broadcast.to_knx().hex()}" />'
    path.write_text(path.read_text().replace("<Telegram ", row + "<Telegram ", 1))
    result = await _compare(tool, path, app, build_image(app), scope=DownloadScope.FULL)
    assert result.matches, result


async def test_asking_for_information_is_no_step(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112()
    exchange: Exchange = [
        (False, UserManufacturerInfoRead()),
        (False, LinkRead(group_object_number=1, start_index=1)),
        *await _download_of(monkeypatch, app),
    ]
    result = await _against(tool, tmp_path, exchange, app)
    assert result.matches, result


def _wrapped(before: str, after: str) -> Application:
    """The product with ``before`` ahead of its load events and ``after`` behind them."""
    app = _m112()
    app.program.static.load_procedures = XmlParser().from_string(
        _M112_PROCEDURE.format(more=after).replace(
            "<LdCtrlConnect />", "<LdCtrlConnect />" + before
        ),
        LoadProcedures,
    )
    return app


def _write_to(address: int, data: str) -> str:
    return (
        f'<LdCtrlWriteMem Address="{address}" Size="{len(data) // 2}" Verify="false"'
        f' InlineData="{data}" />'
    )


def _compare_at(address: int, data: str, more: str = "") -> str:
    return (
        f'<LdCtrlCompareMem Address="{address}" Size="{len(data) // 2}"'
        f' InlineData="{data}" {more}/>'
    )


def _holding(memory: dict[int, int], descriptor: int = 0x0705) -> FakeDevice:
    device = FakeDevice(descriptor=descriptor)
    device.memory.update(memory)
    return device


@pytest.mark.parametrize(
    "read",
    [
        '<LdCtrlLoadImageMem Address="20480" Size="2" />',
        _compare_at(0x5000, "1234"),
    ],
)
async def test_reading_an_octet_does_not_stand_for_writing_it(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: str
) -> None:
    back = '<LdCtrlWriteMem Address="20480" Size="2" Verify="false" />'
    if "Compare" in read:
        back = _write_to(0x5000, "1234")
    app = _wrapped(read, back)
    exchange = await _download_of(
        monkeypatch, app, _holding({0x5000: 0x12, 0x5001: 0x34})
    )
    assert (await _against(tool, tmp_path, exchange, app)).matches
    result = await _against(tool, tmp_path, exchange, _wrapped(read, ""))
    assert result.uncovered == [0x5000, 0x5001]


async def test_a_flag_that_was_set_already_is_to_be_written_all_the_same(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped = _compare_at(0x010D, "00")
    app = _bcu1(stopped, _STOP, _DATA, _START)
    exchange = await _download_of(monkeypatch, app, _holding({0x010D: 0}, 0x0012))
    result = await _against(tool, tmp_path, exchange, _bcu1(stopped, _DATA, _START))
    assert result.rewritten == [0x010D]


async def test_an_optimistic_write_may_leave_out_what_the_device_holds(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MV-0701 has no verify mode: the editor compares first and writes what differs."""
    app = _m112()
    app.program.mask_version = "MV-0701"
    exchange = await _download_of(monkeypatch, app, FakeDevice(descriptor=0x0701))
    index = next(n for n, (_, p) in enumerate(exchange) if _writes(0x4005)(p))
    write = cast(MemoryWrite, exchange[index][1])
    octet = write.data[0x4005 - write.address]

    def held(p: APCI) -> APCI:
        """What the device answered, with the octet there from the start."""
        if not isinstance(p, MemoryResponse):
            return p
        data = (octet if p.address + n == 0x4005 else b for n, b in enumerate(p.data))
        return MemoryResponse(p.address, bytes(data))

    exchange = [(from_device, held(p)) for from_device, p in exchange]
    result = await _against(tool, tmp_path, exchange, app)
    assert 0x4005 not in result.editor.written
    assert result.matches, result


@pytest.mark.parametrize(
    ("ets", "editor"),
    [
        # The application stops before the unload, or only after the load.
        ((_STOP, _START), ("", _STOP + _START)),
        # The same value twice, or once.
        ((_write_to(0x5000, "55"),) * 2, ("", _write_to(0x5000, "55"))),
        (("", _write_to(0x5000, "55")), (_write_to(0x5000, "55"),) * 2),
    ],
)
async def test_every_write_of_an_octet_has_its_step(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ets: tuple[str, str],
    editor: tuple[str, str],
) -> None:
    exchange = await _download_of(monkeypatch, _wrapped(*ets))
    assert (await _against(tool, tmp_path, exchange, _wrapped(*ets))).matches
    result = await _against(tool, tmp_path, exchange, _wrapped(*editor))
    assert {0x010D, 0x5000} & set(result.misplaced)
    assert not result.matches


async def test_a_command_given_twice_counts_twice(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Commanded(FakeDevice):
        """Clears the command at 0x5000 once it is done."""

        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, MemoryRead) and payload.address == 0x5000:
                self.memory[0x5000] = 0
            return await super().request(payload, expected)

    done = _compare_at(0x5000, "00", 'RetryInterval="10" TimeOut="1" ')
    twice = _m112(_write_to(0x5000, "01") + done + _write_to(0x5000, "01"))
    exchange = await _download_of(monkeypatch, twice, Commanded(descriptor=0x0705))
    result = await _against(tool, tmp_path, exchange, twice)
    assert result.matches, result
    once = _m112(_write_to(0x5000, "01") + done)
    assert not (await _against(tool, tmp_path, exchange, once)).matches


async def test_what_ets_only_read_is_not_to_change_even_for_a_time(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = _compare_at(0x010D, "FF")
    exchange = await _download_of(
        monkeypatch, _bcu1(running, _DATA), _holding({0x010D: 0xFF}, 0x0012)
    )
    result = await _against(
        tool, tmp_path, exchange, _bcu1(running, _STOP, _DATA, _START)
    )
    assert result.clobber == [0x010D]


async def test_writing_what_ets_saw_the_device_holds_is_no_difference(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ETS compared first and left the first value out, the editor writes both."""
    app = _bcu1(_STOP, _DATA, _START)
    exchange = await _download_of(monkeypatch, app, FakeDevice(descriptor=0x0012))
    index = next(n for n, (_, p) in enumerate(exchange) if _writes(0x010D)(p))
    exchange[index : index + 1] = [
        (False, MemoryRead(0x010D, 1)),
        (True, MemoryResponse(0x010D, b"\0")),
    ]
    result = await _against(tool, tmp_path, exchange, app)
    assert result.matches, result


async def test_a_property_read_before_and_after_a_restart(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _m112(
        '<LdCtrlRestart /><LdCtrlCompareProp ObjIdx="0" PropId="57" InlineData="02" />'
    )
    device = FakeDevice(descriptor=0x0705)
    device.properties[0, 57] = b"\x02"
    exchange = await _download_of(monkeypatch, app, device)
    exchange[:0] = [
        (False, PropertyValueRead(0, 57, 1, 1)),
        (True, PropertyValueResponse(0, 57, 1, 1, b"\x01")),
    ]
    result = await _against(tool, tmp_path, exchange, app)
    assert result.stopped is None
    assert result.matches, result


async def test_a_property_another_one_changes(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same answer twice, then another one after a write to another property."""

    class Switched(FakeDevice):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, PropertyValueWrite) and payload.property_id == 51:
                self.properties[0, 78] = b"\x02"
            return await super().request(payload, expected)

    def holds(value: str) -> str:
        return f'<LdCtrlCompareProp ObjIdx="0" PropId="78" InlineData="{value}" />'

    app = _m112(
        holds("01") * 2
        + '<LdCtrlWriteProp ObjIdx="9" PropId="51" InlineData="01" Verify="true" />'
        + holds("02")
    )
    device = Switched(descriptor=0x0705)
    device.properties[0, 78] = b"\x01"
    exchange = await _download_of(monkeypatch, app, device)
    result = await _against(tool, tmp_path, exchange, app)
    assert result.stopped is None
    assert result.matches, result


def _with_extended_services(app: Application) -> Application:
    app = copy.copy(app)
    app.program = copy.deepcopy(app.program)
    options = app.program.static.options
    assert options is not None
    options.supports_extended_memory_services = True
    return app


async def test_memory_services_the_device_never_answered(
    tool: ModuleType,
    system_b: tuple[Application, DownloadImage],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    standard, image = system_b
    extended = _with_extended_services(standard)
    path = tmp_path / "ets.xml"

    async def download(app: Application) -> Exchange:
        return await _editor_download(
            monkeypatch,
            CaptureDevice(),
            app,
            image,
            master=_master(),
            scope=DownloadScope.APPLICATION,
        )

    recording = _recording(path, await download(standard))
    result = await _compare(tool, recording, extended, image, master=_master())
    assert result.stopped is not None
    assert "extended memory services" in result.unanswered

    exchange = await download(extended)
    recording = _recording(path, exchange)
    result = await _compare(tool, recording, extended, image, master=_master())
    assert result.matches, result
    # The device refused a write that ETS then repeated; the editor would stop there.
    index = next(
        n for n, (_, p) in enumerate(exchange) if isinstance(p, MemoryExtendedWrite)
    )
    write = cast(MemoryExtendedWrite, exchange[index][1])
    refusal = MemoryExtendedWriteResponse(0xF1, write.address)
    exchange[index:index] = [(False, write), (True, refusal)]
    recording = _recording(path, exchange)
    result = await _compare(tool, recording, extended, image, master=_master())
    assert result.stopped is not None
    assert "0xf1" in result.stopped


def _project(tmp_path: Path) -> tuple[Path, Path]:
    """A saved project with one device at 1.1.5, and the catalog with its product."""
    from xknxeditor.catalog import CatalogService
    from xknxeditor.proj import ProjectService

    content = _PRODUCT.read_bytes()
    catalog = tmp_path / "catalog.xknxcatalog"
    service = CatalogService(catalog)
    service.import_knxprod(content)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        (tmp_path / "knx_master.xml").write_bytes(archive.read("knx_master.xml"))
    product = service.list_products()[0]
    path = tmp_path / "project.xknx"
    projects = ProjectService()
    pid = projects.create(path, "P-ABCD")
    area = next(a for a in projects.topology(pid, 0).areas if a.address == 1)
    segment = next(line for line in area.lines if line.address == 1).segments[0].id
    projects.add_device(
        pid,
        segment,
        product.product_ref_id,
        address=5,
        hardware2program_ref_id=product.hardware2program_ref_id,
        application_program_ref_id=product.application_id,
    )
    projects.close(pid)
    return path, catalog


def test_the_command_line(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, catalog = _project(tmp_path)
    exchange = _system_b_exchange(tool, monkeypatch, project, catalog)
    ets = tmp_path / "ets.xml"
    arguments = ["--project", str(project), "--catalog", str(catalog)]

    assert tool.main(["--ets", str(_recording(ets, exchange)), *arguments]) == 0
    out = capsys.readouterr().out
    assert "RESULT match" in out
    assert "diffs 0  uncovered 0" in out

    # A write ETS did elsewhere, and none of the load events after it.
    last = max(n for n, (_, p) in enumerate(exchange) if isinstance(p, Restart))
    exchange[last:] = [(False, MemoryWrite(0x0200, b"\x01"))]
    assert tool.main(["--ets", str(_recording(ets, exchange)), *arguments]) == 1
    out = capsys.readouterr().out
    assert "RESULT diffs" in out
    assert "0x0200" in out
    assert "+ restart" in out

    assert tool.main(["--ets", str(ets)]) == 0
    assert "not compared" in capsys.readouterr().out
    assert tool.main(["--ets", str(ets), "--device", "1.1.9", *arguments]) == 2
    assert "1.1.9 received no management writes" in capsys.readouterr().err
    assert (
        tool.main(["--ets", str(ets), "--project", str(project), "--catalog", "no"])
        == 2
    )
    assert "catalog not found" in capsys.readouterr().err


async def test_a_telegram_missing_from_the_dump_is_no_match(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = _m112()
    path = _recording(tmp_path / "ets.xml", await _download_of(monkeypatch, app))
    rows = path.read_text().split("<Telegram ")

    async def run(kept: list[str]) -> tuple[int, str]:
        path.write_text("<Telegram ".join(kept))
        trace = tool.decode_ets(path, None)
        editor = tool.EditorDownload(app, build_image(app))
        code = tool._print_compare(trace, await tool.compare_download(trace, editor))
        return code, capsys.readouterr().out

    assert (await run(rows))[0] == 0
    # The answer to one property write: nothing the editor does depends on it.
    number = next(
        n
        for n, row in enumerate(rows)
        if n > 4 and _payload(row) is PropertyValueResponse
    )
    code, out = await run(rows[:number] + rows[number + 1 :])
    assert code == 1
    assert "RESULT incomplete" in out
    assert "missing" in out


def _late_requests(exchange: Exchange, *, listed_twice: bool = False) -> list[str]:
    """The rows of a dump that lists each request only behind the device's answer to it, as
    confirmed by an interface that ETS programs through its own tunnel."""
    rows = [_frame(False, None, TConnect())]
    numbers = {False: 0, True: 0}
    held: list[str] = []
    for from_device, payload in exchange:
        number = numbers[from_device]
        numbers[from_device] = (number + 1) % 16
        row = _frame(from_device, payload, TDataConnected(number))
        ack = _frame(not from_device, None, TAck(number))
        if from_device:
            rows += [row, ack, *held]
            held = []
            continue
        rows += [*held, *([row] if listed_twice else []), ack]
        held = [row]
    return rows + held


@pytest.mark.parametrize("listed_twice", [False, True])
async def test_requests_listed_behind_their_answers(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listed_twice: bool,
) -> None:
    app = _m112()
    exchange = await _download_of(monkeypatch, app)
    rows = _late_requests(exchange, listed_twice=listed_twice)
    path = _xml(tmp_path / "ets.xml", rows)
    trace = tool.decode_ets(path, None)
    assert [type(p) for _, p in trace.exchange] == [type(p) for _, p in exchange]
    assert (trace.gaps, trace.unpaired) == (0, 0)
    result = await _compare(tool, path, app, build_image(app), scope=DownloadScope.FULL)
    assert result.stopped is None
    assert result.matches, result


async def test_an_acknowledged_request_that_is_not_listed_is_missing(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last one: no later number shows the gap."""
    rows = _late_requests(await _download_of(monkeypatch, _m112()))[:-1]
    assert tool.decode_ets(_xml(tmp_path / "ets.xml", rows), None).gaps == 1


async def test_answers_that_do_not_fit_their_request_are_no_result(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without a connection there are no numbers to put the telegrams in order by."""
    app = _m112()
    rows = [
        _frame(from_device, payload, TDataIndividual())
        for from_device, payload in await _download_of(monkeypatch, app)
    ]
    answers = [
        n for n, row in enumerate(rows) if _payload(row) is PropertyValueResponse
    ]
    for n in answers:
        rows[n - 1], rows[n] = rows[n], rows[n - 1]
    trace = tool.decode_ets(_xml(tmp_path / "ets.xml", rows), None)
    assert trace.unpaired
    editor = tool.EditorDownload(app, build_image(app))
    code = tool._print_compare(trace, await tool.compare_download(trace, editor))
    assert code == 1
    out = capsys.readouterr().out
    assert "RESULT incomplete" in out
    assert "behind" in out


def _payload(row: str) -> type[APCI] | None:
    """The service of a telegram, or of its row in a dump."""
    raw = row.split('"')[1] if "RawData" in row else row
    try:
        data = CEMIFrame.from_knx(bytes.fromhex(raw)).data
    except ValueError:
        return None
    assert isinstance(data, CEMILData)
    return type(data.payload) if data.payload is not None else None


def _locked(exchange: Exchange, key: int) -> Exchange:
    """``exchange`` with a device that only opens with ``key``, which ETS uses."""
    return [
        (from_device, AuthorizeRequest(key) if isinstance(p, AuthorizeRequest) else p)
        for from_device, p in exchange
    ]


def test_a_device_with_access_protection(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from xknxeditor.proj import ProjectService

    project, catalog = _project(tmp_path)
    exchange = _system_b_exchange(tool, monkeypatch, project, catalog)
    assert any(isinstance(p, AuthorizeRequest) for _, p in exchange)
    ets = _recording(tmp_path / "ets.xml", _locked(exchange, 0x12345678))
    arguments = [
        *("--ets", str(ets), "--project", str(project), "--catalog", str(catalog))
    ]
    # The project does not hold the key: the device would refuse the editor's writes.
    assert tool.main(arguments) == 1
    assert "access level" in capsys.readouterr().out
    monkeypatch.setattr(ProjectService, "bcu_key", lambda *_: 0x12345678)
    assert tool.main(arguments) == 0

    # ETS itself was let in with a lower level by the free key first.
    first = next(
        n for n, (_, p) in enumerate(exchange) if isinstance(p, AuthorizeRequest)
    )
    tried: Exchange = [
        *_locked(exchange, 0x12345678)[:first],
        (False, AuthorizeRequest(0xFFFFFFFF)),
        (True, AuthorizeResponse(15)),
        *_locked(exchange, 0x12345678)[first:],
    ]
    _recording(ets, tried)
    assert tool.main(arguments) == 0


def test_a_telegram_of_the_device_that_cannot_be_read_is_no_match(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, catalog = _project(tmp_path)
    exchange = _system_b_exchange(tool, monkeypatch, project, catalog)
    ets = _recording(tmp_path / "ets.xml", exchange)
    recorded = ets.read_text()
    arguments = ["--project", str(project), "--catalog", str(catalog)]

    def run(raw: str) -> tuple[int, str]:
        row = f'<Telegram RawData="{raw}" /></CommunicationLog>'
        ets.write_text(recorded.replace("</CommunicationLog>", row))
        code = tool.main(["--ets", str(ets), *arguments])
        return code, capsys.readouterr().out

    cut = _frame(False, MemoryWrite(0x0200, b"\x01\x02"), TDataConnected(9))[:-2]
    code, out = run(cut)
    assert code == 1
    assert "RESULT incomplete" in out
    # Nor is one whose addresses are gone.
    assert run("2900ff")[0] == 1
    # The same between two other devices changes nothing here.
    other = cut.replace("1105", "1109", 1)
    assert other != cut
    code, out = run(other)
    assert code == 0
    assert "RESULT match" in out


def _system_b_exchange(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, project: Path, catalog: Path
) -> Exchange:
    """The download of the project's device into a simulated one."""
    editor = tool.editor_download(project, catalog, _DEVICE, None)
    device = FakeDevice({**MAPPING, 0: 0}, 0x07B0)
    device.table_references = {index: 0x4000 * index for index in range(1, 6)}
    device.property_element_sizes[2, 23] = 4
    return asyncio.run(
        _editor_download(
            monkeypatch, device, editor.application, editor.image, master=editor.master
        )
    )


_APP = "M-0008_A-7072-21-5CC3-O000A"
_FREE = 7701


def _changed_product(tmp_path: Path, change: Callable[[str], str]) -> Path:
    """The product with its application program changed."""
    path = tmp_path / "product.knxprod"
    with zipfile.ZipFile(_PRODUCT) as old, zipfile.ZipFile(path, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if "_A-" in name and name.endswith(".xml"):
                data = change(data.decode()).encode()
            new.writestr(name, data)
    return path


def _once_in(text: str, old: str, new: str) -> str:
    assert old in text, old
    return text.replace(old, new, 1)


def _with_verify_parameters(xml: str) -> str:
    """Parameter 9002 gets the value of 9001 by an Assign, and 9003 tells whether it is 1;
    both are kept in memory, 9004 is a text in the project's code page."""
    for offset in range(_FREE, _FREE + 8):
        xml = xml.replace(f'"{offset}"', f'"{offset + 80}"')
    xml = _once_in(
        xml,
        "<ParameterTypes>",
        f'<ParameterTypes><ParameterType Id="{_APP}_PT-verify" Name="verify">'
        '<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0"'
        ' maxInclusive="255" /></ParameterType>'
        f'<ParameterType Id="{_APP}_PT-text" Name="text">'
        '<TypeText SizeInBit="24" /></ParameterType>',
    )

    def parameter(number: int, kind: str, value: str, offset: int | None) -> str:
        memory = (
            f'<Memory CodeSegment="{_APP}_RS-04-00000" Offset="{offset}"'
            ' BitOffset="0" />'
            if offset is not None
            else ""
        )
        return (
            f'<Parameter Id="{_APP}_P-{number}" Name="v{number}"'
            f' ParameterType="{_APP}_PT-{kind}" Text="v" Value="{value}">{memory}'
            "</Parameter>"
        )

    numbers = (9001, 9002, 9003, 9004)
    xml = _once_in(
        xml,
        "<Parameters>",
        "<Parameters>"
        + parameter(9001, "verify", "2", None)
        + parameter(9002, "verify", "2", _FREE)
        + parameter(9003, "verify", "0", _FREE + 1)
        + parameter(9004, "text", "", _FREE + 2),
    )
    xml = _once_in(
        xml,
        "<ParameterRefs>",
        "<ParameterRefs>"
        + "".join(
            f'<ParameterRef Id="{_APP}_P-{n}_R-{n}" RefId="{_APP}_P-{n}" />'
            for n in numbers
        ),
    )
    xml = _once_in(
        xml,
        "<ParameterCalculations>",
        f'<ParameterCalculations><ParameterCalculation Id="{_APP}_PC-9001" Name="v"'
        ' Language="JavaScript"><LRTransformation>s = 0; if (a == 1) { s = 1; }'
        "</LRTransformation><RLTransformation>//no</RLTransformation><LParameters>"
        f'<ParameterRefRef RefId="{_APP}_P-9002_R-9002" AliasName="a" />'
        "</LParameters><RParameters>"
        f'<ParameterRefRef RefId="{_APP}_P-9003_R-9003" AliasName="s" />'
        "</RParameters></ParameterCalculation>",
    )
    block = xml.index(f'<ParameterBlock Id="{_APP}_PB-4"')
    end = xml.index(">", block) + 1
    shown = "".join(f'<ParameterRefRef RefId="{_APP}_P-{n}_R-{n}" />' for n in numbers)
    assign = (
        f'<Assign TargetParamRefRef="{_APP}_P-9002_R-9002"'
        f' SourceParamRefRef="{_APP}_P-9001_R-9001" />'
    )
    return (xml[:end] + shown + assign + xml[end:]).replace(
        'TextParameterEncoding="utf-8"',
        'TextParameterEncodingSelector="UseProjectCodePage"',
    )


def test_parameters_are_evaluated_as_in_the_editor(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj import ProjectService

    product = _changed_product(tmp_path, _with_verify_parameters)
    monkeypatch.setattr(sys.modules[__name__], "_PRODUCT", product)
    path, catalog = _project(tmp_path)
    projects = ProjectService()
    pid = projects.open(path)
    device = projects.devices(pid)[0].id
    # Saved with a target the Assign's source does not give, and what it calculated.
    projects.set_parameter(pid, device, f"{_APP}_P-9002_R-9002", "1")
    projects.set_parameter(pid, device, f"{_APP}_P-9003_R-9003", "1")
    projects.set_parameter(pid, device, f"{_APP}_P-9004_R-9004", "Φως")
    projects.set_project_code_page(pid, "iso-8859-7")
    projects.close(pid)
    image = tool.editor_download(path, catalog, _DEVICE, None).image
    memory = image.application_segments[0].memory.data
    assert memory[_FREE : _FREE + 2].hex() == "0200"
    assert memory[_FREE + 2 : _FREE + 5] == "Φως".encode("iso-8859-7")


def test_links_of_objects_the_parameters_hide_are_left_out(
    tool: ModuleType, tmp_path: Path
) -> None:
    from xknxeditor.catalog import CatalogService
    from xknxeditor.proj import ProjectService

    path, catalog = _project(tmp_path)
    service = CatalogService(catalog)
    product = service.list_products()[0]
    application = service.get_application(product.application_id)
    assert application is not None
    ui = application.dynamic_ui()
    assert ui is not None
    shown = tool._shown_com_objects(ui)
    refs = application.program.static.com_object_refs
    assert refs is not None
    hidden = next(r.id for r in refs.com_object_ref if r.id not in shown)
    visible = next(iter(shown))

    projects = ProjectService()
    pid = projects.open(path)
    segment = projects.devices(pid)[0].segment_id
    projects.add_device(
        pid,
        segment,
        product.product_ref_id,
        address=6,
        hardware2program_ref_id=product.hardware2program_ref_id,
        application_program_ref_id=product.application_id,
        com_objects=[(visible, None), (hidden, None)],
    )
    device = next(d for d in projects.devices(pid) if d.address == 6)
    for number, row in enumerate(device.com_objects, 0x0901):
        address = projects.create_group_address(pid, 0, number, "a")
        projects.link_com_object(pid, row.id, address, sending=True)
    projects.close(pid)
    image = tool.editor_download(path, catalog, "1.1.6", None).image
    (addresses,) = [s.data for s in image.relative_segments if s.object_type == 1]
    assert addresses.hex() == "00010901"


def test_a_priority_set_in_the_project_is_in_the_image(
    tool: ModuleType, tmp_path: Path
) -> None:
    from xknxeditor.catalog import CatalogService
    from xknxeditor.proj import ProjectService

    path, catalog = _project(tmp_path)
    product = CatalogService(catalog).list_products()[0]
    application = CatalogService(catalog).get_application(product.application_id)
    assert application is not None
    ui = application.dynamic_ui()
    assert ui is not None
    projects = ProjectService()
    pid = projects.open(path)
    projects.add_device(
        pid,
        projects.devices(pid)[0].segment_id,
        product.product_ref_id,
        address=6,
        hardware2program_ref_id=product.hardware2program_ref_id,
        application_program_ref_id=product.application_id,
        com_objects=[(next(iter(tool._shown_com_objects(ui))), None)],
    )
    (row,) = next(d for d in projects.devices(pid) if d.address == 6).com_objects
    address = projects.create_group_address(pid, 0, 0x0901, "a")
    projects.link_com_object(pid, row.id, address, sending=True)

    def table() -> bytes:
        image = tool.editor_download(path, catalog, "1.1.6", None).image
        (data,) = [s.data for s in image.relative_segments if s.object_type == 9]
        return data

    product_table = table()
    assert projects.set_com_object_priority(pid, row.id, "Alert")
    changed = [
        (old & 0x03, new & 0x03, (old ^ new) & ~0x03)
        for old, new in zip(product_table, table(), strict=True)
        if old != new
    ]
    projects.close(pid)
    # Only the priority bits of one flag byte: Low is 3, Alert 2.
    assert changed == [(3, 2, 0)]


def test_a_product_with_its_own_ets_plugin_is_pointed_out(
    tool: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    app = _m112()
    image = build_image(app)
    tool._print_editor(tool.EditorDownload(app, image, plugin=True))
    assert "ETS plug-in" in capsys.readouterr().out
    tool._print_editor(tool.EditorDownload(app, image))
    assert "ETS plug-in" not in capsys.readouterr().out


def test_undecoded_telegrams_are_counted(tool: ModuleType, tmp_path: Path) -> None:
    write = _frame(False, MemoryWrite(0x4000, b"\x01"), TDataConnected(0))
    trace = tool.decode_ets(_xml(tmp_path / "ets.xml", [write, "2900ff"]), None)
    assert (trace.telegrams, trace.undecoded) == (2, 1)


def test_a_secured_recording_is_refused(tool: ModuleType, tmp_path: Path) -> None:
    secured = SecureAPDU.from_knx(bytes.fromhex("03f1100000000000010203040506070809"))
    path = _recording(tmp_path / "ets.xml", [(False, secured)])
    with pytest.raises(ValueError, match="KNX Data Secure"):
        tool.decode_ets(path, _DEVICE)
