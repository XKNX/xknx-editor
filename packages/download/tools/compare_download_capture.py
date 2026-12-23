"""Compare an ETS telegram dump with the download xknx-editor would run.

The editor's own download runs offline against a device played back from the dump (see
``capture_replay.py``); no telegram is sent. Run from the repository root:

  uv run python packages/download/tools/compare_download_capture.py \\
    --ets /path/to/ets-group-monitor.xml \\
    --project /path/to/project.xknx \\
    --device 1.1.4
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from capture_replay import READS, Comparison, SimulatedDevice, load_control, replay
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.exceptions import XKNXException
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import (
    APCI,
    IndividualAddressSerialWrite,
    IndividualAddressWrite,
    MemoryExtendedRead,
    MemoryExtendedWrite,
    MemoryRead,
    MemoryWrite,
    PropertyValueWrite,
    Restart,
    SecureAPDU,
    UserMemoryWrite,
)
from xknx.telegram.tpci import TPCI, TAck, TConnect, TDataConnected, TDisconnect

from xknxeditor.download.errors import DownloadError
from xknxeditor.download.merge import device_mask_version
from xknxeditor.download.preflight import FILTER_TABLE_KEY, USER_MEMORY_KEY
from xknxeditor.download.programmer import FREE_ACCESS_KEY
from xknxeditor.download.response_matching import answers
from xknxeditor.download.scope import DownloadScope

if TYPE_CHECKING:
    from xknxeditor.download.image import DownloadImage
    from xknxeditor.prod import Application, MasterData
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.ui import UiNode
    from xknxeditor.proj.core.service import ProjectService
    from xknxeditor.proj.models import Device

_LOAD_EVENTS = {1: "LOAD", 2: "COMPLETE", 3: "ADDITIONAL", 4: "UNLOAD"}
_SEGMENTS = {
    0: "ABS_DATA",
    1: "ABS_STACK",
    2: "ABS_TASK",
    3: "TASK_PTR",
    4: "TASK_CTRL_1",
    5: "TASK_CTRL_2",
    0x0A: "RELATIVE",
    0x0B: "DATA_RELATIVE",
}
_COMMUNICATION_BIT = 0x04
_GROUP_OBJECT_HEADER = 5
_GROUP_OBJECT_RECORD = 4
_MAX_LINES = 40
_DATA_FRAMES = (0x11, 0x29, 0x2E)
# From here on the message codes of the interface's own management, not of telegrams.
_LOCAL_MANAGEMENT = 0xF0
_TO_A_GROUP = 0x80
# Sequence numbers of a connection, and how far ahead one is still a later telegram.
_NUMBERS = 16
_AHEAD = _NUMBERS // 2


@dataclass(frozen=True)
class ManagementOp:
    """One management telegram the tool sent."""

    service: str
    address: int = 0
    data: bytes = b""
    count: int = 0
    object_index: int = 0
    property_id: int = 0


@dataclass
class ControlRecord:
    """One decoded load-control write."""

    where: str
    lsm: int | None
    event: str
    segment: str | None = None
    address: int | None = None
    length: int | None = None
    memory_type: int | None = None
    attributes: int | None = None
    pei: int | None = None
    application_id: str | None = None
    raw: str = ""


@dataclass
class EtsTrace:
    """What a successful ETS programming did to one device."""

    device: str
    tool: str
    telegrams: int
    undecoded: int
    # How many of those are from or to the device, or do not tell.
    missing: int = 0
    # How often the numbers of the telegrams from or to the device skip some.
    gaps: int = 0
    # Answers of the device that do not belong to the request before them.
    unpaired: int = 0
    # ETS gave the device its individual address before.
    addressed: bool = False
    acks: int = 0
    # Every service exchanged with the device, with whether the device sent it.
    exchange: list[tuple[bool, APCI]] = field(default_factory=list[tuple[bool, APCI]])
    ops: list[ManagementOp] = field(default_factory=list[ManagementOp])
    controls: list[ControlRecord] = field(default_factory=list[ControlRecord])
    control_address: int | None = None


@dataclass(frozen=True)
class GroupObjectData:
    """What a project sets for one group object."""

    ref_id: str
    instance_ref_id: str = ""
    # Communication, read, write, transmit, update, read on init; None as in the product.
    flags: tuple[bool | None, ...] = (None,) * 6
    priority: str | None = None
    # Raw group addresses, each with whether the object sends to it.
    links: tuple[tuple[int, bool], ...] = ()


@dataclass(frozen=True)
class DeviceData:
    """What a download needs from the project, besides the product data."""

    address: str
    hardware2program_ref_id: str | None = None
    application_program_ref_id: str | None = None
    code_page: str | None = None
    # The device has data of a manufacturer's plug-in.
    plugin_data: bool = False
    # Reference and value.
    parameters: tuple[tuple[str, str], ...] = ()
    # Instance and module.
    modules: tuple[tuple[str, str], ...] = ()
    group_objects: tuple[GroupObjectData, ...] = ()
    # The project's key for devices with access protection.
    access_key: int = FREE_ACCESS_KEY


class MissingProductData(ValueError):
    """The catalog does not have the device's application program."""


@dataclass(frozen=True)
class EditorDownload:
    """What the editor downloads into a device."""

    application: Application
    image: DownloadImage
    application2: Application | None = None
    master: MasterData | None = None
    # The project's key for devices with access protection.
    access_key: int = FREE_ACCESS_KEY
    # The product is configured by a plug-in of its manufacturer: for some of them the GUI
    # makes the image from the plug-in's data, which this tool does not.
    plugin: bool = False


@dataclass(frozen=True)
class Frame:
    """One telegram of the dump; no payload for the transport layer's own."""

    source: object
    target: object
    payload: APCI | None
    tpci: TPCI
    # The cEMI frame as recorded, in hex.
    raw: str = ""


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        trace = decode_ets(Path(args.ets), args.device)
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"Could not read the ETS dump: {exc}", file=sys.stderr)
        return 2
    if not args.project:
        _print_trace(trace)
        print("\nNo project given; the download was not compared.")
        return 0
    try:
        editor = editor_download(
            Path(args.project),
            Path(args.catalog) if args.catalog else default_catalog(),
            trace.device,
            args.password,
        )
    except (OSError, ValueError, KeyError, DownloadError) as exc:
        _print_trace(trace)
        print(f"\nCould not build the editor's download: {exc}", file=sys.stderr)
        return 2
    return report(trace, editor, asyncio.run(compare_download(trace, editor)))


def report(trace: EtsTrace, editor: EditorDownload, result: Comparison) -> int:
    """Print both downloads and how they differ; 0 when they match."""
    # The mask tells where its load control is; without one it is a guess.
    address = load_control(device_mask_version(editor.application)).address
    trace.control_address = address
    trace.controls = _control_records(trace.ops, address)
    _print_trace(trace)
    _print_editor(editor)
    return _print_compare(trace, result)


def verdict(trace: EtsTrace, result: Comparison) -> str:
    """``match``, ``diffs``, or ``incomplete`` when the dump does not tell."""
    if trace.unpaired:
        return "incomplete"
    if not result.matches:
        return "diffs"
    return "incomplete" if trace.missing or trace.gaps else "match"


async def compare_download(
    trace: EtsTrace,
    editor: EditorDownload,
    *,
    scope: DownloadScope = DownloadScope.FULL,
) -> Comparison:
    """Run the editor's download against the recorded device and compare the outcome."""
    return await replay(
        trace.exchange,
        trace.device,
        editor.application,
        editor.image,
        application2=editor.application2,
        master=editor.master,
        scope=scope,
        access_key=editor.access_key,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ets", required=True, help="ETS group-monitor XML dump")
    parser.add_argument("--project", help="Saved .xknx project that was programmed")
    parser.add_argument("--device", help="Individual address, if the dump has several")
    parser.add_argument("--catalog", help="catalog.xknxcatalog (default: the editor's)")
    parser.add_argument(
        "--password", help="Project password, when the file is protected"
    )
    return parser


def default_catalog() -> Path:
    import platformdirs

    return Path(platformdirs.user_data_dir("xknx-editor")) / "catalog.xknxcatalog"


def decode_ets(path: Path, device: str | None) -> EtsTrace:
    """The management telegrams ETS exchanged with one device."""
    frames, undecoded = read_frames(path)
    chosen, tool = _choose_device(frames, device)
    trace = EtsTrace(
        device=chosen,
        tool=tool,
        telegrams=len(frames) + len(undecoded),
        undecoded=len(undecoded),
        missing=sum(_may_concern(raw, chosen) for raw in undecoded),
    )
    frames, unlisted = _in_order(frames, chosen)
    frames, gaps = _once(frames, chosen)
    trace.gaps = gaps + unlisted
    request: APCI | None = None
    # Giving the device its address ends with a restart, which is no step of the download.
    address_written = changed = False
    for frame in frames:
        if isinstance(
            frame.payload, IndividualAddressWrite | IndividualAddressSerialWrite
        ):
            address_written |= str(frame.payload.address) == chosen
        if not between_devices(frame) or chosen not in (
            str(frame.source),
            str(frame.target),
        ):
            continue
        if frame.payload is None:
            trace.acks += 1
            continue
        if isinstance(frame.payload, SecureAPDU):
            raise ValueError(_SECURED.format(chosen))
        from_device = str(frame.source) == chosen
        if not from_device and not isinstance(frame.payload, READS):
            if (
                isinstance(frame.payload, Restart)
                and address_written
                and not (changed or trace.addressed)
            ):
                trace.addressed = True
                continue
            changed = True
        trace.exchange.append((from_device, frame.payload))
        if from_device:
            trace.unpaired += request is None or not answers(request, frame.payload)
        else:
            request = frame.payload
            _absorb(trace, frame.payload)
    trace.control_address = _guess_control_address(trace.ops)
    trace.controls = _control_records(trace.ops, trace.control_address)
    return trace


_SECURED = (
    "ETS programmed {} with KNX Data Secure: the dump holds its telegrams encrypted, "
    "so there is nothing to compare"
)


def _may_concern(raw: str, device: str) -> bool:
    """Whether a telegram that could not be decoded is one from or to ``device``, as far as
    its addresses tell."""
    try:
        octets = bytes.fromhex(raw)
    except ValueError:
        return True
    if octets[0] >= _LOCAL_MANAGEMENT:
        return False
    # Message code, additional information, two control octets, source, target.
    telegram = octets[2 + octets[1] :] if len(octets) > 1 else b""
    if octets[0] not in _DATA_FRAMES or len(telegram) < 6:
        return True
    if telegram[1] & _TO_A_GROUP:
        return False
    ends = (telegram[2:4], telegram[4:6])
    return IndividualAddress(device).to_knx() in ends


def read_frames(path: Path) -> tuple[list[Frame], list[str]]:
    """The telegrams of the dump, and those that could not be decoded."""
    frames: list[Frame] = []
    undecoded: list[str] = []
    for _event, element in ET.iterparse(path, events=("end",)):
        if element.tag.split("}")[-1] != "Telegram":
            continue
        raw = element.attrib.get("RawData")
        element.clear()
        if not raw:
            continue
        try:
            data = CEMIFrame.from_knx(bytes.fromhex(raw)).data
        except (XKNXException, ValueError):
            undecoded.append(raw)
            continue
        if isinstance(data, CEMILData):
            frames.append(
                Frame(data.src_addr, data.dst_addr, data.payload, data.tpci, raw)
            )
    if not frames:
        raise ValueError(f"{path} has no Telegram RawData elements")
    return frames, undecoded


def between_devices(frame: Frame) -> bool:
    return isinstance(frame.target, IndividualAddress)


class _Requests:
    """The requests of one tool on its connection to the device, by sequence number."""

    def __init__(self, following: int | None) -> None:
        # The next number; None while the dump has not shown the connection's numbers.
        self.following = following
        # Where the requests belong that the device acknowledged before they were listed.
        self.places: dict[int, list[Frame]] = {}

    def ahead(self, number: int) -> bool:
        return (
            self.following is not None and (number - self.following) % _NUMBERS < _AHEAD
        )

    def unlisted(self) -> bool:
        """Whether the last request acknowledged never got listed."""
        return any(self.ahead(number) for number in self.places)


def _in_order(frames: list[Frame], device: str) -> tuple[list[Frame], int]:
    """``frames`` with each request before the acknowledgement of ``device`` to it, and how
    many connections end with an acknowledged request that is not listed.

    An interface confirms what it sent to its own device only after the device's answer, and
    the dump may list requests as they are confirmed. The device acknowledges a request with
    its sequence number, so one listed behind that acknowledgement belongs before it."""
    out: list[list[Frame]] = []
    unlisted = 0
    connections: dict[str, _Requests] = {}
    for frame in frames:
        source, target, tpci = str(frame.source), str(frame.target), frame.tpci
        tool = target if source == device else source
        if device not in (source, target):
            out.append([frame])
            continue
        requests = connections.setdefault(tool, _Requests(None))
        if isinstance(tpci, TConnect | TDisconnect):
            unlisted += requests.unlisted()
            connections[tool] = _Requests(0 if isinstance(tpci, TConnect) else None)
        elif isinstance(tpci, TAck) and source == device:
            number = tpci.sequence_number
            if requests.ahead(number) and number not in requests.places:
                requests.places[number] = []
                out.append(requests.places[number])
        elif isinstance(tpci, TDataConnected) and target == device:
            number = tpci.sequence_number
            if requests.following is None or requests.ahead(number):
                requests.following = (number + 1) % _NUMBERS
            if (place := requests.places.pop(number, None)) is not None:
                place.append(frame)
                continue
        out.append([frame])
    unlisted += sum(requests.unlisted() for requests in connections.values())
    return [frame for place in out for frame in place], unlisted


def _once(frames: list[Frame], device: str) -> tuple[list[Frame], int]:
    """``frames`` without repetitions, and how often one from or to ``device`` is missing.

    A frame sent again, or listed again as confirmed, has the sequence number and the
    content of one shortly before it on its connection; a new one has the next number."""
    out: list[Frame] = []
    gaps = 0
    last: dict[tuple[str, str], int] = {}
    contents: dict[tuple[str, str], dict[int, bytes]] = {}
    for frame in frames:
        way = (str(frame.source), str(frame.target))
        if isinstance(frame.tpci, TConnect | TDisconnect):
            for ends in (way, (way[1], way[0])):
                last.pop(ends, None)
                contents.pop(ends, None)
                if isinstance(frame.tpci, TConnect):
                    last[ends] = -1
        elif isinstance(frame.tpci, TDataConnected) and frame.payload is not None:
            number, content = (
                frame.tpci.sequence_number,
                bytes(frame.payload.to_knx()),
            )
            before = last.get(way)
            sent = contents.setdefault(way, {})
            if before is not None:
                if (before - number) % _NUMBERS < _AHEAD and sent.get(
                    number
                ) == content:
                    continue
                if device in way:
                    gaps += number != (before + 1) % _NUMBERS
            last[way] = number
            sent[number] = content
        out.append(frame)
    return out, gaps


def _choose_device(frames: list[Frame], requested: str | None) -> tuple[str, str]:
    counts: Counter[str] = Counter()
    secured: Counter[str] = Counter()
    tools: dict[str, Counter[str]] = {}
    for frame in frames:
        if not between_devices(frame):
            continue
        address = str(frame.target)
        if isinstance(frame.payload, SecureAPDU):
            secured[address] += 1
        if not isinstance(
            frame.payload,
            (MemoryWrite, MemoryExtendedWrite, UserMemoryWrite, PropertyValueWrite),
        ):
            continue
        counts[address] += 1
        tools.setdefault(address, Counter())[str(frame.source)] += 1
    if requested and requested not in counts:
        if secured[requested]:
            raise ValueError(_SECURED.format(requested))
        known = ", ".join(counts) or "none"
        raise ValueError(f"{requested} received no management writes (saw {known})")
    if not counts:
        if secured:
            raise ValueError(_SECURED.format(secured.most_common(1)[0][0]))
        raise ValueError("the dump has no memory or property writes to a device")
    address = requested or counts.most_common(1)[0][0]
    return address, tools[address].most_common(1)[0][0]


def _absorb(trace: EtsTrace, payload: APCI) -> None:
    """Note what ETS sent, for the printed sequence."""
    if isinstance(payload, (MemoryWrite, MemoryExtendedWrite, UserMemoryWrite)):
        op = ManagementOp("memory-write", payload.address, payload.data)
    elif isinstance(payload, (MemoryRead, MemoryExtendedRead)):
        op = ManagementOp("memory-read", payload.address, count=payload.count)
    elif isinstance(payload, PropertyValueWrite):
        op = ManagementOp(
            "property-write",
            data=payload.data,
            object_index=payload.object_index,
            property_id=payload.property_id,
        )
    elif isinstance(payload, Restart):
        op = ManagementOp("restart")
    else:
        return
    trace.ops.append(op)


def _guess_control_address(ops: list[ManagementOp]) -> int | None:
    """Where memory writes look like load events, without a project that tells the mask."""
    candidates = Counter(
        op.address
        for op in ops
        if op.service == "memory-write"
        and len(op.data) in (10, 11)
        and (op.data[0] & 0x0F) in _LOAD_EVENTS
    )
    return candidates.most_common(1)[0][0] if candidates else None


def _control_records(
    ops: list[ManagementOp], control_address: int | None
) -> list[ControlRecord]:
    records: list[ControlRecord] = []
    for op in ops:
        if (
            op.service == "memory-write"
            and op.address == control_address
            and len(op.data) in (10, 11)
        ):
            decoded = _decode_memory_control(op.data)
        elif op.service == "property-write" and op.property_id == 5:
            decoded = _decode_property_control(op)
        else:
            continue
        if decoded is not None:
            records.append(decoded)
    return records


def _decode_memory_control(data: bytes) -> ControlRecord | None:
    event = _LOAD_EVENTS.get(data[0] & 0x0F)
    if event is None:
        return None
    record = ControlRecord(
        where="memory",
        lsm=data[0] >> 4,
        event=event,
        raw=data.hex(),
    )
    if event != "ADDITIONAL" or len(data) < 3:
        return record
    # An 11-octet M112 record inserts a reserved 0 after the segment type.
    payload = data[3:] if len(data) == 11 else data[2:]
    _fill_segment(record, data[1], payload)
    return record


def _decode_property_control(op: ManagementOp) -> ControlRecord | None:
    event = _LOAD_EVENTS.get(op.data[0] if op.data else -1)
    if event is None:
        return None
    record = ControlRecord(
        where=f"property obj {op.object_index}",
        lsm=None,
        event=event,
        raw=op.data.hex(),
    )
    if event == "ADDITIONAL" and len(op.data) >= 2:
        _fill_segment(record, op.data[1], op.data[2:])
    return record


def _fill_segment(record: ControlRecord, segment_type: int, payload: bytes) -> None:
    record.segment = _SEGMENTS.get(segment_type, f"0x{segment_type:02x}")
    if segment_type in (0, 1) and len(payload) >= 7:
        record.address = int.from_bytes(payload[0:2], "big")
        record.length = int.from_bytes(payload[2:4], "big")
        record.memory_type = payload[5]
        record.attributes = payload[6]
    elif segment_type in (0x0A, 0x0B) and len(payload) >= 4:
        record.length = int.from_bytes(payload[0:4], "big")
    elif segment_type == 2 and len(payload) >= 8:
        record.address = int.from_bytes(payload[0:2], "big")
        record.pei = payload[2]
        record.application_id = payload[3:8].hex()


def editor_download(
    project_path: Path,
    catalog_path: Path,
    device_address: str,
    password: str | None,
) -> EditorDownload:
    """What the editor downloads into the saved device (see :func:`device_download`)."""
    if not catalog_path.is_file():
        raise ValueError(f"catalog not found: {catalog_path}")
    return device_download(
        project_device(project_path, device_address, password), catalog_path
    )


def project_device(
    project_path: Path, device_address: str, password: str | None
) -> DeviceData:
    """What the saved project tells of a device for its download."""
    from xknxeditor.proj.core.service import ProjectService

    projects = ProjectService()
    project_id = projects.open(project_path, password)
    try:
        device = _project_device(projects, project_id, device_address)
        return DeviceData(
            address=device_address,
            hardware2program_ref_id=device.hardware2program_ref_id,
            application_program_ref_id=device.application_program_ref_id,
            code_page=projects.project_code_page(project_id),
            plugin_data=bool(device.binary_data),
            parameters=tuple((row.ref_id, row.value) for row in device.parameters),
            modules=tuple(
                (row.instance_id, row.ref_id) for row in device.module_instances
            ),
            group_objects=tuple(
                GroupObjectData(
                    row.ref_id,
                    row.instance_ref_id or "",
                    (
                        row.communication_flag,
                        row.read_flag,
                        row.write_flag,
                        row.transmit_flag,
                        row.update_flag,
                        row.read_on_init_flag,
                    ),
                    row.priority,
                    tuple(
                        (link.group_address.address, link.is_sending)
                        for link in row.links
                    ),
                )
                for row in device.com_objects
            ),
            access_key=projects.bcu_key(project_id),
        )
    finally:
        projects.close(project_id)


def device_download(device: DeviceData, catalog_path: Path) -> EditorDownload:
    """What the editor downloads into the device: the image the GUI builds, the product's
    second application program and the mask's master data. Raises
    :class:`MissingProductData` when the catalog lacks the application."""
    from xknxeditor.catalog.core.service import CatalogService
    from xknxeditor.download.factory_image import (
        parse_factory_image,
        parse_factory_stamp,
    )
    from xknxeditor.download.image import GroupCommunication, build_image
    from xknxeditor.download.project_data import GroupObjectLink, with_sending_links
    from xknxeditor.namespaces.intermediate.com_object_instance_ref_t import (
        ComObjectInstanceRef,
    )
    from xknxeditor.namespaces.intermediate.com_object_priority_t import (
        ComObjectPriority,
    )
    from xknxeditor.namespaces.intermediate.enable_t import Enable
    from xknxeditor.namespaces.intermediate.module_instance_t import ModuleInstance
    from xknxeditor.namespaces.intermediate.parameter_instance_ref_t import (
        ParameterInstanceRef,
    )
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.proj.core.identity import qualified_com_object_ref

    catalog = CatalogService(catalog_path)
    application_id = device.application_program_ref_id
    if device.hardware2program_ref_id:
        application_id = (
            catalog.get_program_application_id(device.hardware2program_ref_id)
            or application_id
        )
    if not application_id:
        raise ValueError(f"{device.address} has no application program")
    application = catalog.get_application(application_id)
    if application is None:
        raise MissingProductData(f"application {application_id} is not in the catalog")
    factory = application2 = None
    if device.hardware2program_ref_id:
        application2 = catalog.get_second_application(device.hardware2program_ref_id)
        loaded = catalog.get_factory_image(device.hardware2program_ref_id)
        factory = parse_factory_image(loaded.image if loaded else None)
        if factory is not None and loaded is not None:
            factory = replace(factory, stamp=parse_factory_stamp(loaded.stamp))
    program, tree, program_pin = application.resolved(pin=True)

    def enable(value: bool | None) -> Enable | None:
        if value is None:
            return None
        return Enable.ENABLED if value else Enable.DISABLED

    com_objects: list[ComObjectInstanceRef] = []
    refs: list[str] = []
    for row in device.group_objects:
        ref_id = qualified_com_object_ref(
            row.ref_id, row.instance_ref_id, application.id
        )
        refs.append(ref_id)
        if row.priority is None and all(flag is None for flag in row.flags):
            com_objects.append(ComObjectInstanceRef(ref_id=ref_id))
            continue
        communication, read, write, transmit, update, read_on_init = row.flags
        com_objects.append(
            ComObjectInstanceRef(
                ref_id=ref_id,
                priority=ComObjectPriority(row.priority)
                if row.priority is not None
                else None,
                communication_flag=enable(communication),
                read_flag=enable(read),
                write_flag=enable(write),
                transmit_flag=enable(transmit),
                update_flag=enable(update),
                read_on_init_flag=enable(read_on_init),
            )
        )
    ui = DynamicUI(
        program,
        parameter_instance_refs=[
            ParameterInstanceRef(ref_id=ref_id, value=value)
            for ref_id, value in device.parameters
        ],
        module_instances=[
            ModuleInstance(id=instance_id, ref_id=ref_id)
            for instance_id, ref_id in device.modules
        ],
        com_object_instance_refs=com_objects,
        tree_builder=tree,
        program_pin=program_pin,
        keep_assigned=True,
    )
    ui.project_code_page = device.code_page
    # The values may be from before the product's own calculations, as in an import.
    ui.calculate_anew()
    plugin = device.plugin_data or _has_plugin(application)
    # An object the parameters hide keeps its links in the project, not in the device.
    shown = set(refs) if plugin else _shown_com_objects(ui)
    links = [
        GroupObjectLink(
            com_object_ref_id=ref_id, group_address=group_address, sending=sending
        )
        for ref_id, row in zip(refs, device.group_objects, strict=True)
        if ref_id in shown
        for group_address, sending in row.links
    ]
    area, line, octet = (int(part) for part in device.address.split("."))
    image = build_image(
        application,
        ui=ui,
        group_communication=GroupCommunication(
            device_address=(area << 12) | (line << 8) | octet,
            links=with_sending_links(links),
        ),
        factory_image=factory,
    )
    return EditorDownload(
        application,
        image,
        application2,
        _master_data(catalog_path),
        device.access_key,
        plugin,
    )


def _shown_com_objects(ui: DynamicUI) -> set[str]:
    """The group objects the device has with its parameters."""
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    found: set[str] = set()
    pending: list[UiNode] = list(ui.ui())
    while pending:
        node = pending.pop()
        if isinstance(node, UiComObject):
            found.add(node.ref_id)
        elif isinstance(node, UiTab | UiParameterBlock):
            pending.extend(node.children)
    return found


def _master_data(catalog_path: Path) -> MasterData | None:
    """The editor's master data, from beside the catalog: it holds the procedures of the
    masks, which an application may leave to them."""
    from xknxeditor.prod import parse_master_xml

    for folder in (catalog_path.parent, default_catalog().parent):
        path = folder / "knx_master.xml"
        if path.is_file():
            return parse_master_xml(path.read_bytes())
    print("\nNo knx_master.xml beside the catalog: the mask's procedures are missing.")
    return None


def _project_device(
    projects: ProjectService, project_id: str, device_address: str
) -> Device:
    from xknxeditor.proj.core.addressing import format_ia

    found: list[str] = []
    for device in projects.devices(project_id, with_contents=True):
        if device.address is None or device.segment is None:
            continue
        line = device.segment.line
        address = format_ia(line.area.address, line.address, device.address)
        if address == device_address:
            return device
        found.append(address)
    raise ValueError(
        f"{device_address} is not in the project. Devices: {', '.join(found)}"
    )


def _has_plugin(application: Application) -> bool:
    extension = application.program.static.extension
    return any(
        getattr(extension, name, None)
        for name in ("ets_download_plugin", "ets_ui_plugin", "ets_data_handler")
    )


def _print_trace(trace: EtsTrace) -> None:
    print(f"device {trace.device}  tool {trace.tool}")
    print(
        f"telegrams {trace.telegrams}  acks {trace.acks}  undecoded {trace.undecoded}  "
        f"memory writes {sum(1 for op in trace.ops if op.service == 'memory-write')}"
    )
    if trace.control_address is not None:
        print(f"load control memory 0x{trace.control_address:04x}")
    for record in trace.controls:
        _print_control(record)
    print("management sequence:")
    _print_sequence(trace)


def _print_control(record: ControlRecord) -> None:
    parts = [
        f"  {record.where} LSM{record.lsm} {record.event}"
        if record.lsm is not None
        else f"  {record.where} {record.event}"
    ]
    if record.segment:
        parts.append(record.segment)
    if record.address is not None:
        parts.append(f"@0x{record.address:04x}")
    if record.length is not None:
        parts.append(f"len {record.length}")
    if record.memory_type is not None:
        parts.append(f"mem {record.memory_type}")
    if record.attributes is not None:
        parts.append(f"attr 0x{record.attributes:02x}")
    if record.pei is not None:
        parts.append(f"pei {record.pei}")
    if record.application_id:
        parts.append(f"app {record.application_id}")
    parts.append(record.raw)
    print(" ".join(parts))


def _print_sequence(trace: EtsTrace) -> None:
    pending: list[ManagementOp] = []

    def flush() -> None:
        if not pending:
            return
        start = min(op.address for op in pending)
        end = max(op.address + len(op.data) for op in pending)
        total = sum(len(op.data) for op in pending)
        print(
            f"  memory 0x{start:04x}..0x{end:04x} ({total} bytes, {len(pending)} writes)"
        )
        pending.clear()

    for op in trace.ops:
        if op.service == "memory-write" and op.address != trace.control_address:
            pending.append(op)
            continue
        flush()
        if op.service == "memory-read":
            print(f"  read 0x{op.address:04x} count {op.count}")
        elif op.service == "property-write" and op.property_id != 5:
            print(
                f"  property obj {op.object_index} pid {op.property_id} "
                f"{op.data.hex() or '(empty)'}"
            )
        elif op.service == "restart":
            print("  restart")
    flush()


def _print_editor(editor: EditorDownload) -> None:
    application = editor.application
    print(
        f"\neditor application {application.id}  "
        f"mask {device_mask_version(application)}  "
        f"style {application.load_procedure_style}"
    )
    if editor.application2 is not None:
        print(f"second application {editor.application2.id}")
    if editor.plugin:
        print(
            "NOTE this product has an ETS plug-in of its manufacturer. The GUI may make "
            "its image from the plug-in's data, which is not done here: differences can "
            "come from that."
        )


def _print_compare(trace: EtsTrace, result: Comparison) -> int:
    ets = result.ets
    print(
        f"\nbytes ETS wrote {len(ets.events)}  "
        f"compared {result.compared}  "
        f"diffs {len(result.diffs)}  uncovered {len(result.uncovered)}  "
        f"written other values before {len(result.rewritten)}  "
        f"would overwrite bytes ETS kept {len(result.clobber)}  "
        f"only the editor writes {len(result.extra)}  "
        f"or reads {len(result.unread)}  "
        f"written at another step {len(result.misplaced)}"
    )
    if trace.undecoded:
        print(
            f"NOTE telegrams of the dump that could not be decoded: {trace.undecoded}, of "
            f"which from or to this device: {trace.missing}. What they did is missing here."
        )
    if trace.gaps:
        print(
            f"NOTE telegrams from or to this device are missing from the dump, the numbers "
            f"of the others skip them. Gaps: {trace.gaps}."
        )
    if trace.unpaired:
        print(
            f"NOTE answers of this device that do not belong to the request before them: "
            f"{trace.unpaired}. The dump lists requests behind their answers, so what the "
            "device answered to which request is unknown, and the differences here can "
            "come from that."
        )
    if trace.addressed:
        print(
            "NOTE ETS gave the device its individual address first; the restart after "
            "that is left out."
        )
    if result.access:
        ours, theirs = result.access
        print(
            f"the editor gets access level {ours}, ETS got {theirs} (0 is full access): "
            "the project lacks the key ETS used, and the device may refuse the download."
        )
    if result.stopped:
        print(f"the editor's download stopped: {result.stopped}")
    if result.unanswered:
        print("the editor asked the device what the dump does not tell:")
        print("  " + _some(result.unanswered))
    diffs = [
        (address, ours, theirs, _classify(address, ours, theirs, trace, ets))
        for address, ours, theirs in result.diffs
    ]
    _print_diffs(diffs, ets)
    for keys, text in (
        (result.uncovered, "ETS wrote bytes the editor does not write:"),
        (
            result.rewritten,
            "both leave these bytes the same, but write other values there before:",
        ),
        (
            result.clobber,
            "the editor would change bytes ETS read and left in place, be it for a time:",
        ),
        (result.extra, "the editor writes bytes ETS neither wrote nor read:"),
        (
            result.unread,
            "the editor reads bytes ETS neither wrote nor read (a write that depends on "
            "what the device holds, or a check):",
        ),
        (result.misplaced, "both write these bytes, but at another step:"),
    ):
        if keys:
            print(text)
            print("  " + _ranges(keys, ets))
    if result.sequence:
        print("the sequence differs (- ETS, + editor):")
        for line in result.sequence[:_MAX_LINES]:
            print("  " + _short(line))
        if len(result.sequence) > _MAX_LINES:
            print(f"  … {len(result.sequence) - _MAX_LINES} more lines")
    _print_hints(diffs, result)
    outcome = verdict(trace, result)
    print(f"RESULT {outcome}")
    return 0 if outcome == "match" else 1


def _short(line: str) -> str:
    return line if len(line) <= 160 else f"{line[:160]}… ({len(line)} characters)"


def _some(texts: list[str]) -> str:
    more = f", … {len(texts) - 12} more" if len(texts) > 12 else ""
    return ", ".join(texts[:12]) + more


def _place(key: int, device: SimulatedDevice) -> str:
    """A memory address with its address space and the object it belongs to."""
    if key >= FILTER_TABLE_KEY:
        return f"filter table 0x{key - FILTER_TABLE_KEY:04x}"
    if key >= USER_MEMORY_KEY:
        return f"user memory 0x{key - USER_MEMORY_KEY:04x}"
    for index, size in device.allocated.items():
        base = device.base(index)
        if base is not None and base <= key < base + size:
            return f"0x{key:04x} (object {index} offset {key - base})"
    return f"0x{key:04x}"


def _classify(
    address: int, ours: int, theirs: int, trace: EtsTrace, ets: SimulatedDevice
) -> str:
    if ours ^ theirs != _COMMUNICATION_BIT:
        return "other"
    for record in trace.controls:
        if record.segment not in ("ABS_DATA", "ABS_STACK"):
            continue
        if record.address is None or record.length is None:
            continue
        if not record.address <= address < record.address + record.length:
            continue
        offset = address - record.address
        count = ets.memory.get(record.address)
        if (
            count is not None
            and offset >= _GROUP_OBJECT_HEADER
            and (offset - _GROUP_OBJECT_HEADER) % _GROUP_OBJECT_RECORD == 0
            and _GROUP_OBJECT_HEADER + count * _GROUP_OBJECT_RECORD <= record.length
        ):
            return "group_object_communication"
    return "communication_bit"


def _print_diffs(diffs: list[tuple[int, int, int, str]], ets: SimulatedDevice) -> None:
    for address, ours, theirs, kind in diffs[:_MAX_LINES]:
        print(f"  {_place(address, ets)} {kind} editor 0x{ours:02x} ets 0x{theirs:02x}")
    if len(diffs) > _MAX_LINES:
        print(f"  … {len(diffs) - _MAX_LINES} more diffs")


def _ranges(addresses: list[int], ets: SimulatedDevice) -> str:
    spans: list[list[int]] = []
    for address in sorted(addresses):
        if spans and address == spans[-1][1] + 1:
            spans[-1][1] = address
        else:
            spans.append([address, address])
    texts = [
        _place(start, ets)
        if start == end
        else f"{_place(start, ets)} to {_place(end, ets)}"
        for start, end in spans
    ]
    return _some(texts)


def _task_ids(lines: list[str], sign: str) -> set[str]:
    """The application ids in the task segments of the differing steps."""
    found: set[str] = set()
    for line in lines:
        if line[0] != sign or " ADDITIONAL " not in line:
            continue
        data = bytes.fromhex(line.rsplit(" ", 1)[1])
        record = ControlRecord(where="", lsm=None, event="ADDITIONAL")
        _fill_segment(record, data[1], data[3:] if len(data) == 11 else data[2:])
        if record.application_id:
            found.add(record.application_id)
    return found


def _print_hints(diffs: list[tuple[int, int, int, str]], result: Comparison) -> None:
    kinds = {kind for _address, _ours, _ets, kind in diffs}
    if "group_object_communication" in kinds or "communication_bit" in kinds:
        print(
            "HINT group-object communication bit: unused table slots still have "
            "bit 0x04. See reference.md."
        )
    theirs, ours = _task_ids(result.sequence, "-"), _task_ids(result.sequence, "+")
    if theirs and ours and theirs != ours:
        print(
            f"HINT task-segment application id: ETS sends {', '.join(sorted(theirs))}, "
            f"the editor {', '.join(sorted(ours))}. See reference.md."
        )
    if result.uncovered:
        print(
            "HINT uncovered: if these addresses are the start of the association "
            "table and the editor has the same bytes at the declared association "
            "address, see reference.md (packed association table). Otherwise follow "
            "the load-control record for this address, then the mask flavour in "
            "resources.py."
        )
    if "other" in kinds:
        print(
            "HINT unclassified byte diffs: inspect the addresses above before editing."
        )


if __name__ == "__main__":
    sys.exit(main())
