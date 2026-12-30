"""A path to the device that loses long frames (a coupler that passes less than the interface and
the device take, issues #245 and #215), and one that loses a single exchange. The download gets
the device into the same state as an undisturbed one, and an undisturbed one sends what it always
sent."""

from __future__ import annotations

import functools
import hashlib
import importlib
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import (
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    MemoryExtendedWrite,
    MemoryRead,
    MemoryWrite,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyValueRead,
    PropertyValueWrite,
)
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download.data_secure import SECURE_APDU_OVERHEAD, DeviceSecurity
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    InsufficientApduLength,
    ManagementAckTimeout,
    PartialDownloadError,
)
from xknxeditor.download.image import DownloadImage, RelativeSegment, build_image
from xknxeditor.download.long_frames import LongFrames
from xknxeditor.download.procedure import LoadProcedureRunner, MemoryServices
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.prod import Application, MasterData

from .conftest import FakeDevice
from .group_communication_support import MAPPING
from .wire_audit_support import WIRE, CaptureDevice, capture_master, seeded_application

_ADDRESS = "1.1.5"
_SIZE = 600
_DATA = bytes((7 * n + n // 256) % 256 for n in range(_SIZE))
_MCB_ENTRIES = 7
_PID_MAX_APDU_LENGTH = 56
_PID_MCB_TABLE = 27
_KEY = bytes(range(16))

_download = importlib.import_module("xknxeditor.download.download")
_master = functools.cache(capture_master)


@functools.cache
def _application(
    extended: bool, capture: str = ""
) -> tuple[Application, DownloadImage]:
    """The captured System B application with a segment that takes several long frames, and a
    read of its seven memory control blocks in one control (an answer of 61 octets). ``capture``
    is a load control before it."""
    app, ui = seeded_application((4, 0, _DATA))
    app.load_procedure_style = LoadProcedureStyle.MERGED_PROCEDURE  # type: ignore[misc]
    app.program.id = "M-00FA_A-1000-10-0001"
    assert app.program.static.options is not None
    app.program.static.options.supports_extended_memory_services = extended
    app.program.is_secure_enabled = False
    fragments = (
        (Path(__file__).parent / "fixtures/systemb_fragments.xml")
        .read_text()
        .replace('Size="16"', f'Size="{_SIZE}"')
        .replace(
            '<LdCtrlLoadImageProp ObjIdx="4" PropId="27"',
            f'{capture}<LdCtrlLoadImageProp ObjIdx="4" PropId="27" Count="{_MCB_ENTRIES}"',
        )
        .replace("00000010003200000000", f"{_SIZE:08X}003200000000")
    )
    app.load_procedures = XmlParser().from_string(fragments, LoadProcedures)  # type: ignore[misc]
    built = build_image(app, ui=ui)
    return app, DownloadImage(
        built.segments,
        built.properties,
        tuple(
            RelativeSegment(MAPPING[i], bytes.fromhex(WIRE[str(i)]["data"]))
            for i in (1, 2, 3)
        ),
        object_segments=built.object_segments,
        application_segments=built.application_segments,
    )


class _Device(CaptureDevice):
    """A System B device that takes and gives frames of up to ``apdu`` octets."""

    def __init__(self, apdu: int) -> None:
        super().__init__()
        self.apdu = apdu
        # The property type it describes each property with, when given.
        self.described: int | None = None
        self.properties[0, _PID_MAX_APDU_LENGTH] = apdu.to_bytes(2, "big")
        # Its segments lie apart, and hold other data than the download writes.
        self.table_references = {i: 0x1000 * i for i in range(1, 5)}
        self.memory = {0x1000 * i + n: 0xA5 for i in range(1, 5) for n in range(_SIZE)}

    def state(self) -> tuple[object, ...]:
        properties = {k: v for k, v in self.properties.items() if k != (0, 14)}
        return dict(self.memory), properties, dict(self.load_states), self.restarted

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        await FakeDevice.send_data(self, payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        answer = await FakeDevice.request(self, payload, expected)
        if isinstance(answer.payload, PropertyDescriptionResponse) and self.described:
            answer.payload.type_ = self.described
        if (
            isinstance(payload, PropertyValueRead)
            and payload.property_id == _PID_MCB_TABLE
            and payload.object_index == 4
        ):
            # It holds all seven entries, the ones after the first empty.
            entries = self.properties[4, _PID_MCB_TABLE].ljust(_MCB_ENTRIES * 8, b"\0")
            start = (payload.start_index - 1) * 8
            assert answer.payload is not None
            answer.payload.data = entries[start : start + payload.count * 8]  # type: ignore[attr-defined]
        return answer


def _reads_manufacturer(payload: APCI) -> bool:
    return isinstance(payload, PropertyValueRead) and (
        payload.object_index,
        payload.property_id,
    ) == (0, 12)


class _Path:
    """The way to the device. It loses the frames longer than ``limit`` octets, or only the
    device's (``answers_only``), and the exchange ``lose`` picks. A lost frame ends the connection:
    the sender's side without an acknowledgement, the device's when it hears nothing more."""

    def __init__(
        self,
        device: _Device,
        limit: int = 254,
        *,
        answers_only: bool = False,
        lose: Callable[[int, APCI], bool] = lambda _count, _payload: False,
        overhead: int = 0,
    ) -> None:
        self.device = device
        self.limit = limit
        self.answers_only = answers_only
        self.lose = lose
        self.overhead = overhead
        self.sent: list[APCI] = []
        self.lengths: list[int] = []
        self.connections = 0
        self.lost = 0
        self._open = False

    async def open(self) -> _Path:
        self.connections += 1
        self._open = True
        return self

    async def close(self) -> None:
        self._open = False

    def _send(self, payload: APCI) -> None:
        if not self._open:
            raise ManagementConnectionRefused("connection is closed")
        length = payload.calculated_length() + self.overhead
        assert length <= self.device.apdu
        self.sent.append(payload)
        self.lengths.append(length)
        if self.lose(len(self.sent), payload) or (
            length > self.limit and not self.answers_only
        ):
            self.lost += 1
            self._open = False
            raise ManagementAckTimeout("no ACK received")

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        self._send(payload)
        await self.device.send_data(payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        self._send(payload)
        answer = await self.device.request(payload, expected)
        assert answer.payload is not None
        length = cast(APCI, answer.payload).calculated_length() + self.overhead
        assert length <= self.device.apdu, "the device refuses it"
        if length > self.limit:
            self.lost += 1
            self._open = False
            raise ManagementConnectionTimeout("no response")
        return answer

    def digest(self) -> tuple[int, str]:
        """Of what was sent, without the one read of the manufacturer."""
        sent = [payload for payload in self.sent if not _reads_manufacturer(payload)]
        assert len(sent) == len(self.sent) - 1
        octets = b"".join(bytes(payload.to_knx()) for payload in sent)
        return len(sent), hashlib.sha256(octets).hexdigest()[:16]


@pytest.fixture(autouse=True)
def _connect(monkeypatch: pytest.MonkeyPatch) -> None:
    # The path is passed as the xknx instance.
    monkeypatch.setattr(_download, "_connection_manager", lambda path, *_: path)
    monkeypatch.setattr("xknxeditor.download.programmer._TRANSIENT_RETRY_DELAY", 0.0)


async def _run(
    path: _Path,
    *,
    extended: bool,
    scope: DownloadScope = DownloadScope.FULL,
    capture: str = "",
    **options: Any,
) -> DownloadResult:
    app, image = _application(extended, capture)
    if path.overhead:
        options["security"] = DeviceSecurity(IndividualAddress(_ADDRESS), _KEY)
    return await _download.download(
        cast(XKNX, path),
        _ADDRESS,
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=_master())),
        scope=scope,
        **options,
    )


async def _undisturbed(apdu: int, *, extended: bool, overhead: int = 0) -> _Device:
    device = _Device(apdu)
    await _run(_Path(device, overhead=overhead), extended=extended)
    for index, data in [
        (4, _DATA),
        *((i, bytes.fromhex(WIRE[str(i)]["data"])) for i in (1, 2, 3)),
    ]:
        base = device.table_references[index]
        assert bytes(device.memory[base + n] for n in range(len(data))) == data
    return device


# Telegrams and digest of an undisturbed full download before frames were ever shortened for the
# whole session: (extended memory services, device's APDU length, secured overhead). With the
# extended memory services it no longer reads and writes PID 14 (verify mode).
_UNDISTURBED = {
    (False, 15, 0): (138, "1db04a5420d8051a"),
    (False, 55, 0): (57, "adef5fe6d2a1b540"),
    (False, 55, 13): (66, "8c6f01b4a6893612"),
    (False, 254, 0): (53, "b68f5ca55cf0f191"),
    (False, 254, 13): (53, "b68f5ca55cf0f191"),
    (True, 15, 0): (155, "fdffacb690a7ede4"),
    (True, 55, 0): (56, "3b37306c1daceafb"),
    (True, 55, 13): (65, "c9ca88bd52026fda"),
    (True, 254, 0): (37, "0e08df3160811209"),
    (True, 254, 13): (37, "70bc885932e417c7"),
}


@pytest.mark.parametrize(("extended", "apdu", "overhead"), _UNDISTURBED)
async def test_an_undisturbed_download_sends_what_it_always_sent(
    extended: bool, apdu: int, overhead: int
) -> None:
    path = _Path(_Device(apdu), overhead=overhead)
    result = await _run(path, extended=extended)
    assert path.digest() == _UNDISTURBED[extended, apdu, overhead]
    assert result.memory_service_count is None
    assert result.longest_frame >= max(path.lengths)


@pytest.mark.parametrize("answers_only", [False, True])
@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize(
    ("apdu", "limit", "attempts"),
    # With each attempt the frames get shorter: 239, 55, 18 and 15 octets at most.
    [(254, 55, 2), (254, 15, 4), (55, 15, 3)],
)
async def test_a_path_that_loses_long_frames_is_downloaded_over(
    apdu: int, limit: int, attempts: int, extended: bool, answers_only: bool
) -> None:
    path = _Path(_Device(apdu), limit, answers_only=answers_only)
    result = await _run(path, extended=extended)
    assert path.device.state() == (await _undisturbed(apdu, extended=extended)).state()
    assert path.connections == path.lost + 1 <= attempts
    # A block of the memory extended services needs no long answer.
    if not (answers_only and extended):
        assert path.connections == attempts
    assert result.memory_service_count is not None
    assert result.longest_frame <= max(limit, result.memory_service_count + 3)


@pytest.mark.parametrize("answers_only", [False, True])
@pytest.mark.parametrize("extended", [False, True])
async def test_a_secured_download_over_a_path_that_passes_55_octets(
    extended: bool, answers_only: bool
) -> None:
    path = _Path(
        _Device(254), 55, answers_only=answers_only, overhead=SECURE_APDU_OVERHEAD
    )
    result = await _run(path, extended=extended)
    plain = await _undisturbed(254, extended=extended, overhead=SECURE_APDU_OVERHEAD)
    assert path.device.state() == plain.state()
    assert (path.connections, result.memory_service_count) == (2, 52)


async def test_a_secured_session_is_not_shortened_below_what_it_needs() -> None:
    path = _Path(_Device(254), 40, overhead=SECURE_APDU_OVERHEAD)
    with pytest.raises(PartialDownloadError):
        await _run(path, extended=True)
    # Nothing shorter than 55 octets would make a difference to the extended services, so the
    # last one is only repeated as it was.
    assert path.connections == 4


@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize(("apdu", "used"), [(15, None), (55, 15), (254, 52)])
async def test_one_lost_memory_write_does_not_end_the_download(
    apdu: int, used: int | None, extended: bool
) -> None:
    writes = 0

    def third_write(_count: int, payload: APCI) -> bool:
        nonlocal writes
        writes += isinstance(payload, MemoryWrite | MemoryExtendedWrite)
        return writes == 3 and isinstance(payload, MemoryWrite | MemoryExtendedWrite)

    path = _Path(_Device(apdu), lose=third_write)
    result = await _run(path, extended=extended)
    assert path.device.state() == (await _undisturbed(apdu, extended=extended)).state()
    # Repeated once: shorter where that is possible, else as it was.
    assert (path.connections, result.memory_service_count) == (2, used)


async def test_the_next_attempt_is_shorter_than_the_lost_frame() -> None:
    app, image = _application(False)
    runner = LoadProcedureRunner(
        app,
        image,
        connection_manager=_Path(_Device(254)),
        controls=[],
        max_apdu_length=239,
    )
    # 55 octets would carry one of 42 just the same.
    assert runner.shorter_memory_service_count(66) == 52
    assert runner.shorter_memory_service_count(42) == 15
    assert runner.shorter_memory_service_count(17) == 12
    assert runner.shorter_memory_service_count(15) is None


@pytest.mark.parametrize(
    ("services", "overhead", "lost", "count"),
    [
        # Short memory services anyway: the properties get shorter than the lost one.
        (MemoryServices(max_count=12), 0, 37, 15),
        # In a secured session the extended services stay as long, the standard ones a device
        # may fall back to do not.
        (MemoryServices(extended=True), 13, 55, None),
        (MemoryServices(extended=True, fallback=True), 13, 55, 15),
    ],
)
def test_what_gets_shorter_depends_on_the_memory_services(
    monkeypatch: pytest.MonkeyPatch,
    services: MemoryServices,
    overhead: int,
    lost: int,
    count: int | None,
) -> None:
    monkeypatch.setattr(
        "xknxeditor.download.procedure.memory_services", lambda _: services
    )
    app, image = _application(False)
    runner = LoadProcedureRunner(
        app,
        image,
        connection_manager=_Path(_Device(254)),
        controls=[],
        max_apdu_length=239 if not overhead else 55,
        apdu_overhead=overhead,
    )
    assert runner.shorter_memory_service_count(lost) == count


async def test_a_standard_frame_is_not_repeated_for_ever() -> None:
    path = _Path(_Device(15), lose=lambda _count, sent: isinstance(sent, MemoryWrite))
    with pytest.raises(PartialDownloadError):
        await _run(path, extended=False)
    assert path.connections == 4


@pytest.mark.parametrize("extended", [False, True])
async def test_several_disturbances_do_not_end_a_download_with_standard_frames(
    extended: bool,
) -> None:
    writes = 0

    def now_and_then(_count: int, payload: APCI) -> bool:
        nonlocal writes
        if not isinstance(payload, MemoryWrite | MemoryExtendedWrite):
            return False
        writes += 1
        return writes in (3, 8, 13)

    path = _Path(_Device(15), lose=now_and_then)
    result = await _run(path, extended=extended)
    assert (path.connections, result.memory_service_count) == (4, None)
    assert path.device.state() == (await _undisturbed(15, extended=extended)).state()


@pytest.mark.parametrize("described", [16, 47, None])
@pytest.mark.parametrize("limit", [55, 254])
async def test_shorter_frames_do_not_need_a_property_description(
    described: int | None, limit: int
) -> None:
    """A type without a known size, or a description that never comes: the property is read as
    one, as at full length."""
    capture = '<LdCtrlLoadImageProp ObjIdx="4" PropId="200" Count="4"/>'
    device = _Device(254)
    device.properties[4, 200] = bytes(range(8))
    device.property_element_sizes[4, 200] = 2
    device.described = described

    class Path_(_Path):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if described is None and isinstance(payload, PropertyDescriptionRead):
                raise ManagementConnectionTimeout("no response")
            return await super().request(payload, expected)

    path = Path_(device, limit)
    result = await _run(
        path,
        extended=False,
        capture=capture,
        # Also from the start, over a path that is well.
        memory_service_count=52 if limit == 254 else None,
    )
    assert result.memory_service_count == 52


async def test_a_lost_short_property_exchange_is_no_reason_for_shorter_frames() -> None:
    path = _Path(
        _Device(254), lose=lambda _count, sent: isinstance(sent, PropertyValueWrite)
    )
    with pytest.raises(PartialDownloadError):
        await _run(path, extended=False)
    assert path.connections == 1


@pytest.mark.parametrize("extended", [False, True])
async def test_a_known_limit_is_kept_to_from_the_start(extended: bool) -> None:
    path = _Path(_Device(254), 55)
    result = await _run(path, extended=extended, memory_service_count=52)
    assert (path.connections, path.lost) == (1, 0)
    assert result.memory_service_count == 52
    # A limit the device's own length is within already is none.
    path = _Path(_Device(15))
    result = await _run(path, extended=extended, memory_service_count=52)
    assert result.memory_service_count is None


@pytest.mark.parametrize("answers_only", [False, True])
@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize("limit", [55, 15])
async def test_a_preview_over_a_path_that_loses_long_frames(
    limit: int, extended: bool, answers_only: bool
) -> None:
    async def preview(path: _Path) -> object:
        app, image = _application(extended)
        return await _download.preflight(
            cast(XKNX, path),
            _ADDRESS,
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=_master())),
        )

    path = _Path(_Device(254), limit, answers_only=answers_only)
    before = path.device.state()
    assert await preview(path) == await preview(_Path(_Device(254)))
    assert path.lost
    assert path.device.state() == before


@pytest.mark.parametrize(
    ("extended", "overhead", "apdu", "caps"),
    [
        (False, 0, 254, [52, 15, 12]),
        # APDU 55 carries 52 octets: a cap it is within already is not tried.
        (False, 0, 55, [15, 12]),
        (False, 0, 15, []),
        (True, 0, 254, [52, 15, 12]),
        # A secured session stays at 55 octets, only its standard memory services get shorter.
        (False, 13, 254, [52, 15, 12]),
        (True, 13, 254, [52]),
        (True, 13, 55, []),
    ],
)
def test_each_attempt_is_shorter_than_the_one_before(
    extended: bool, overhead: int, apdu: int, caps: list[int]
) -> None:
    app, image = _application(extended)
    tried: list[int] = []
    cap: int | None = None
    while True:
        runner = LoadProcedureRunner(
            app,
            image,
            connection_manager=_Path(_Device(254)),
            controls=[],
            max_apdu_length=apdu,
            apdu_overhead=overhead,
            memory_service_count=cap,
        )
        assert runner.shortened is (cap is not None)
        assert runner.shorter_memory_service_count(0) is None
        cap = runner.shorter_memory_service_count(254)
        if cap is None:
            break
        tried.append(cap)
    assert tried == caps


async def test_a_long_property_element_still_goes_up_to_the_negotiated_length() -> None:
    programmer = DeviceProgrammer(FakeDevice(), max_apdu_length=15)
    with pytest.raises(InsufficientApduLength):
        programmer.property_chunk_size(16)
    programmer.negotiated_apdu_length = 55
    assert programmer.property_chunk_size(16) == 1
    assert programmer.extended_property_chunk_size(16) == 1
    # Shorter ones keep to the session's length.
    assert programmer.property_chunk_size(4) == 2
    assert programmer.fits_extended_property(4)
    assert not programmer.fits_extended_property(8)
    assert programmer.fits_extended_property(16)
    with pytest.raises(InsufficientApduLength, match="restricted to 55"):
        programmer.property_chunk_size(51)


@pytest.mark.parametrize("negotiate", [False, True])
async def test_a_shortened_session_knows_the_length_it_may_go_up_to(
    negotiate: bool,
) -> None:
    app, image = _application(False)
    runner = LoadProcedureRunner(
        app,
        image,
        connection_manager=_Path(_Device(55)),
        controls=[],
        max_apdu_length=239 if negotiate else 55,
        negotiate_apdu=negotiate,
        memory_service_count=12,
    )
    programmer = await runner._bus()  # pyright: ignore[reportPrivateUsage]
    assert programmer.max_apdu_length == 15
    assert programmer.property_chunk_size(16) == 1
    with pytest.raises(InsufficientApduLength, match="restricted to 55"):
        programmer.property_chunk_size(51)


def test_a_lost_frame_is_forgotten_once_an_exchange_gets_through() -> None:
    frames = LongFrames()
    long_read = MemoryRead(address=0x1000, count=60)
    short_read = PropertyValueRead(
        object_index=4, property_id=5, count=1, start_index=1
    )
    frames.failed(long_read)
    assert frames.lost == 63
    # Repeated on the same connection, it was answered.
    frames.passed(long_read)
    frames.failed(short_read)
    assert frames.lost == 0


def test_a_long_write_that_ended_the_connection_shows_in_the_exchange_after_it() -> (
    None
):
    frames = LongFrames()
    long_write = MemoryWrite(address=0x1000, data=bytes(60))
    short_write = MemoryWrite(address=0x103C, data=bytes(8))
    # Acknowledged only: the device may still have refused it by ending the connection.
    frames.acknowledged(long_write)
    assert frames.lost == 0
    frames.failed(short_write)
    assert frames.lost == 63
    frames.acknowledged(long_write)
    frames.acknowledged(short_write)
    frames.failed(short_write)
    assert frames.lost == 0


async def test_a_lost_long_answer_shows_in_the_exchange_after_it() -> None:
    path = _Path(_Device(254), 55)
    frames = LongFrames()
    connection = frames.watch(await path.open())
    short = PropertyValueRead(object_index=4, property_id=5, count=1, start_index=1)
    await connection.request(short, None)
    with pytest.raises(ManagementConnectionTimeout):
        await connection.request(
            PropertyValueRead(object_index=4, property_id=27, count=7, start_index=1),
            None,
        )
    # Given up for by who asked: the device has ended the connection by the next request.
    with pytest.raises(ManagementConnectionRefused):
        await connection.request(short, None)
    assert frames.lost == 255
    connection = frames.watch(await path.open())
    assert frames.lost == 0
    await connection.request(short, None)
    assert frames.lost == 0
