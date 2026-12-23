"""Keep ETS recordings of downloads as small test cases and compare them again later.

``create`` makes a case of one device from an ETS recording and its project; ``compare``
checks every case of a folder. Nothing here connects to a bus. See README.md.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from contextlib import closing, suppress
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    IndividualAddressSerialWrite,
    IndividualAddressWrite,
    KeyWrite,
    PropertyExtValueResponse,
    PropertyValueResponse,
)

from xknxeditor.download.errors import DownloadError
from xknxeditor.download.ip_secure import (
    IP_PARAMETER_OBJECT,
    PID_BACKBONE_KEY,
    PID_DEVICE_AUTHENTICATION_CODE,
    PID_PASSWORD_HASHES,
)
from xknxeditor.download.merge import device_mask_version, legacy_configuration
from xknxeditor.download.programmer import FREE_ACCESS_KEY
from xknxeditor.download.scope import mask_object_types
from xknxeditor.download.secure_config import (
    PID_GRP_KEY_TABLE,
    PID_P2P_KEY_TABLE,
    PID_SECURITY_PROXY_GRP_KEY_TABLE,
    PID_TOOL_KEY,
    ROUTER_OBJECT,
    SECURITY_OBJECT,
)

sys.path.insert(0, str(Path(__file__).parents[2] / "packages" / "download" / "tools"))

import compare_download_capture as capture
from capture_replay import Comparison, SimulatedDevice

_FORMAT = 1
_RECORDING = "ets.xml"
_DEVICE = "device.json"
_PID_OBJECT_TYPE = 1
_PID_LOAD_STATE = 5
_PID_SERIAL_NUMBER = 11
# The properties with keys, by object type.
_KEYS = {
    ROUTER_OBJECT: {PID_SECURITY_PROXY_GRP_KEY_TABLE},
    IP_PARAMETER_OBJECT: {
        PID_BACKBONE_KEY,
        PID_DEVICE_AUTHENTICATION_CODE,
        PID_PASSWORD_HASHES,
    },
    SECURITY_OBJECT: {PID_P2P_KEY_TABLE, PID_GRP_KEY_TABLE, PID_TOOL_KEY},
}
_KEY_LENGTH = 16
# Shorter names turn up in memory by chance.
_NAME_LENGTH = 4
_NAME_COLUMNS = {
    "name",
    "description",
    "comment",
    "text_override",
    "description_override",
    "customized_text",
    "function_text_override",
    "usage_text",
    "user_name",
}
_ENCODINGS = ("utf-8", "latin-1", "utf-16-le", "utf-16-be")


class Refused(ValueError):
    """No test case can be made of this recording and project."""


@dataclass(frozen=True)
class Case:
    """A test case: a folder with the recording and what the project tells of the device."""

    folder: Path
    application: str
    number: int
    version: int
    device: capture.DeviceData

    @property
    def needs(self) -> str:
        return (
            f"application {self.application} (number 0x{self.number:04X}, "
            f"version {self.version >> 4}.{self.version & 0x0F})"
        )

    def save(self) -> None:
        device = asdict(self.device)
        del device["access_key"]
        content = {
            "format": _FORMAT,
            "application": self.application,
            "number": self.number,
            "version": self.version,
            "device": device,
        }
        (self.folder / _DEVICE).write_text(
            json.dumps(content, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    @classmethod
    def load(cls, folder: Path) -> Case:
        content: dict[str, Any] = json.loads(
            (folder / _DEVICE).read_text(encoding="utf-8")
        )
        if content.pop("format") != _FORMAT:
            raise ValueError("this case has another format, create it again")
        device: dict[str, Any] = content.pop("device")
        rows: list[dict[str, Any]] = device["group_objects"]
        for row in rows:
            row["flags"] = tuple(row["flags"])
            row["links"] = tuple((address, sends) for address, sends in row["links"])
        device["group_objects"] = tuple(capture.GroupObjectData(**row) for row in rows)
        for name in ("parameters", "modules"):
            device[name] = tuple((first, second) for first, second in device[name])
        # A field these do not know raises: nothing else may be in a case.
        return cls(folder=folder, device=capture.DeviceData(**device), **content)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    catalog = Path(args.catalog) if args.catalog else capture.default_catalog()
    cases = Path(args.cases) if args.cases else default_cases()
    if not catalog.is_file():
        print(f"Catalog not found: {catalog}", file=sys.stderr)
        return 2
    if args.command == "compare":
        return compare(cases, catalog, details=args.details)
    try:
        create(
            Path(args.ets),
            Path(args.project),
            args.device,
            catalog,
            cases,
            password=args.password,
            name=args.name,
            keep_names=args.keep_names,
        )
    except (
        OSError,
        ValueError,
        LookupError,
        DownloadError,
        ET.ParseError,
        sqlite3.Error,
    ) as error:
        print(f"No test case created: {error}", file=sys.stderr)
        return 2
    return 0


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--cases", help=f"folder of the test cases (default: {default_cases()})"
    )
    common.add_argument("--catalog", help="catalog.xknxcatalog (default: the editor's)")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("create", parents=[common], help="make a test case")
    new.add_argument("--ets", required=True, help="ETS group-monitor XML")
    new.add_argument("--project", required=True, help="saved .xknx project")
    new.add_argument("--device", required=True, help="individual address (1.1.4)")
    new.add_argument("--password", help="project password, when the file is protected")
    new.add_argument("--name", help="folder name of the case")
    new.add_argument(
        "--keep-names",
        action="store_true",
        help="create the case although names of the project are part of what ETS wrote",
    )
    check = commands.add_parser("compare", parents=[common], help="check all cases")
    check.add_argument(
        "--details", action="store_true", help="print the full report of what differs"
    )
    return parser


def default_cases() -> Path:
    """Outside the repository, so that no recording gets committed by accident."""
    return capture.default_catalog().parent / "download-cases"


# --- create -----------------------------------------------------------------


def create(
    ets: Path,
    project: Path,
    address: str,
    catalog: Path,
    cases: Path,
    *,
    password: str | None = None,
    name: str | None = None,
    keep_names: bool = False,
) -> Path:
    """Make a test case of the device at ``address`` in a new folder of ``cases``."""
    trace = capture.decode_ets(ets, address)
    if trace.missing or trace.gaps or trace.unpaired:
        raise Refused(
            "the recording is incomplete, telegrams from or to the device are missing, "
            "unreadable or out of order. Record the download again"
        )
    device, names, project_serials = _from_project(project, address, password)
    device = _resolvable(device, catalog)
    editor = _editor(device, catalog)
    folder = cases / (name or f"{editor.application.id}_{address}")
    if folder.parent != cases or folder.name.startswith("."):
        raise Refused(f"{name!r} is not a folder name")
    if folder.exists():
        raise Refused(f"{folder} exists already, choose another --name")
    program = editor.application.program
    kept, serials = _reduced(
        capture.read_frames(ets)[0], address, _object_types(editor)
    )
    result = asyncio.run(capture.compare_download(trace, editor))
    cases.mkdir(parents=True, exist_ok=True)
    # The case gets its name only once it is checked.
    with tempfile.TemporaryDirectory(prefix=".new-", dir=cases) as temporary:
        case = Case(
            Path(temporary) / folder.name,
            editor.application.id,
            program.application_number,
            program.application_version,
            device,
        )
        case.folder.mkdir()
        case.save()
        _write_recording(case.folder / _RECORDING, kept)
        contents = _contents(case, result.ets)
        _check_serials(contents, serials | project_serials)
        found = _names_in(case, contents, names)
        if found and not keep_names:
            raise Refused(
                f"names of the project are part of what ETS wrote: {', '.join(found)}. "
                "Use a test project with made-up names, or --keep-names for a case you "
                "keep to yourself"
            )
        again = _run(Case.load(case.folder), catalog)
        if _outcome(trace, result) != _outcome(again.trace, again.result):
            raise Refused("the reduced recording does not compare like the whole one")
        case.folder.rename(folder)
    print(f"Created {folder}")
    print(f"{len(kept)} of {trace.telegrams} telegrams kept, {case.needs}")
    print(f"Result: {_summary(trace, result)}")
    _print_what_stays(case, trace.tool, found, editor.plugin)
    return folder


def _from_project(
    project: Path, address: str, password: str | None
) -> tuple[capture.DeviceData, set[str], set[bytes]]:
    """What the download needs of the project, and what must not be in the case: the names
    and the serial numbers. Refuses a project with keys."""
    from xknxeditor.proj.core.service import ProjectService
    from xknxeditor.proj.models import Base

    if not project.is_file():
        raise FileNotFoundError(f"project not found: {project}")
    with tempfile.TemporaryDirectory() as temporary:
        # Opening a project can update its file, so this reads a copy.
        path = Path(temporary) / "project.xknx"
        with (
            closing(
                sqlite3.connect(f"{project.resolve().as_uri()}?mode=ro", uri=True)
            ) as source,
            closing(sqlite3.connect(path)) as copy,
        ):
            source.backup(copy)
        projects = ProjectService()
        project_id = projects.open(path, password)
        try:
            attributes = projects.project(project_id).extra_attributes or {}
            secrets = {
                "KNX Secure keys or passwords": projects.has_secure_data(project_id),
                "an access key (BCU key)": projects.bcu_key(project_id)
                != FREE_ACCESS_KEY,
                "a password of the project log": bool(
                    attributes.get("ProjectTracingPassword")
                ),
            }
        finally:
            projects.close(project_id)
        if held := [text for text, there in secrets.items() if there]:
            raise Refused(
                f"the project holds {' and '.join(held)}. Use a test project without"
            )
        device = capture.project_device(path, address, password)
        names: set[str] = set()
        serials: set[bytes] = set()
        with closing(sqlite3.connect(path)) as db:
            for table in Base.metadata.sorted_tables:
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                for column in columns & _NAME_COLUMNS:
                    rows = db.execute(f"SELECT DISTINCT {column} FROM {table}")
                    names |= {value.strip() for (value,) in rows if value}
            for (value,) in db.execute("SELECT serial_number FROM devices"):
                if value:
                    serials.add(base64.b64decode(value))
    names = {
        text
        for text in names
        if len(text) >= _NAME_LENGTH and any(c.isalpha() for c in text)
    }
    return device, names, serials


def _resolvable(device: capture.DeviceData, catalog: Path) -> capture.DeviceData:
    """``device`` without a hardware program the catalog does not have: the download goes by
    the application program then, and the case must not ask for more."""
    from xknxeditor.catalog import CatalogService

    program = device.hardware2program_ref_id
    if program and CatalogService(catalog).get_program_application_id(program) is None:
        return replace(device, hardware2program_ref_id=None)
    return device


def _object_types(editor: capture.EditorDownload) -> dict[int, int]:
    assert editor.master is not None
    application = editor.application
    return mask_object_types(
        editor.master.raw,
        device_mask_version(application),
        legacy=legacy_configuration(application),
    )


def _reduced(
    frames: Iterable[capture.Frame], address: str, object_types: Mapping[int, int]
) -> tuple[list[str], set[bytes]]:
    """The telegrams from and to the device without its serial number, and that number.
    Refuses a recording with keys."""
    types = {0: 0, **object_types}
    kept: list[str] = []
    serials: set[bytes] = set()
    for frame in frames:
        payload = frame.payload
        if isinstance(payload, IndividualAddressWrite | IndividualAddressSerialWrite):
            # ETS gives the device its address: the comparison leaves out what follows.
            if str(payload.address) != address:
                continue
        elif not capture.between_devices(frame) or address not in (
            str(frame.source),
            str(frame.target),
        ):
            continue
        if (
            isinstance(payload, PropertyValueResponse)
            and payload.property_id == _PID_OBJECT_TYPE
            and len(payload.data) == 2
        ):
            types[payload.object_index] = int.from_bytes(payload.data, "big")
        if payload is not None and (secret := _secret(payload, types)):
            raise Refused(f"the recording holds {secret}")
        # The additional information tells the time, and in RF a serial number.
        raw = bytes.fromhex(frame.raw)
        raw = raw[:1] + b"\x00" + raw[2 + raw[1] :]
        if payload is not None and (serial := _serial_number(payload)):
            serials.add(serial)
            raw = _with_payload(raw, _without_serial_number(payload))
        kept.append(raw.hex())
    return kept, serials


def _secret(payload: APCI, types: Mapping[int, int]) -> str | None:
    """What keeps a telegram out of a test case."""
    if isinstance(payload, AuthorizeRequest | KeyWrite):
        return "an access key (BCU key)" if payload.key != FREE_ACCESS_KEY else None
    pid, data = getattr(payload, "property_id", None), getattr(payload, "data", None)
    if not data or pid is None:
        return None
    kind = getattr(payload, "interface_object_type", None)
    if kind is None:
        kind = types.get(getattr(payload, "object_index", -1))
    if kind == IP_PARAMETER_OBJECT and pid not in (_PID_OBJECT_TYPE, _PID_LOAD_STATE):
        return (
            "the IP settings of the device (its name, addresses or keys), which the "
            "comparison does not cover"
        )
    if kind is not None:
        key = pid in _KEYS.get(kind, ())
    else:
        # Nothing tells what object it is: go by the length.
        key = len(data) >= _KEY_LENGTH and any(pid in pids for pids in _KEYS.values())
    if key:
        return f"what may be a KNX Secure key (property {pid})"
    return None


def _serial_number(payload: APCI) -> bytes | None:
    if isinstance(payload, IndividualAddressSerialWrite):
        return bytes(payload.serial)
    if (isinstance(payload, PropertyValueResponse) and payload.object_index == 0) or (
        isinstance(payload, PropertyExtValueResponse)
        and payload.interface_object_type == 0
    ):
        return (
            bytes(payload.data) if payload.property_id == _PID_SERIAL_NUMBER else None
        )
    return None


def _without_serial_number(payload: Any) -> APCI:
    name = "serial" if isinstance(payload, IndividualAddressSerialWrite) else "data"
    return replace(payload, **{name: bytes(len(getattr(payload, name)))})


def _with_payload(raw: bytes, payload: APCI) -> bytes:
    frame = CEMIFrame.from_knx(raw)
    assert isinstance(frame.data, CEMILData)
    frame.data.payload = payload
    return frame.to_knx()


def _write_recording(path: Path, frames: Iterable[str]) -> None:
    rows = "".join(f'  <Telegram RawData="{raw}" />\n' for raw in frames)
    path.write_text(
        f'<CommunicationLog xmlns="http://knx.org/xml/telegrams/01">\n{rows}'
        "</CommunicationLog>\n",
        encoding="utf-8",
    )


def _contents(case: Case, device: SimulatedDevice) -> list[bytes]:
    """The telegrams of the case, and what they tell in one piece: a text or a number can be
    spread over several of them."""
    contents: list[bytes] = []
    # What follows on from the telegram before, for each direction, and the memory at the end.
    parts: dict[object, tuple[object, bytearray]] = {}
    memory = [(key, bytes([octet])) for key, octet in sorted(device.memory.items())]
    pieces = [("memory", key, key + 1, octet) for key, octet in memory]
    for frame in capture.read_frames(case.folder / _RECORDING)[0]:
        contents.append(bytes.fromhex(frame.raw))
        payload: Any = frame.payload
        data = getattr(payload, "data", None)
        if not data:
            continue
        way = f"{frame.source}"
        if (start := getattr(payload, "address", None)) is not None:
            pieces.append((way, start, start + len(data), data))
        elif (start := getattr(payload, "start_index", None)) is not None:
            count = getattr(payload, "count", None) or getattr(payload, "nr_of_elem", 1)
            way += f" {type(payload).__name__} {_property_of(payload)}"
            pieces.append((way, start, start + count, data))
    for way, start, end, data in pieces:
        expected, run = parts.get(way, (None, bytearray()))
        if start != expected:
            contents.append(bytes(run))
            run = bytearray()
        run += data
        parts[way] = (end, run)
    return [*contents, *(bytes(run) for _, run in parts.values())]


def _property_of(payload: Any) -> tuple[object, ...]:
    names = ("object_index", "interface_object_type", "object_instance", "property_id")
    return tuple(getattr(payload, name, None) for name in names)


def _check_serials(contents: Iterable[bytes], serials: Iterable[bytes]) -> None:
    """Refuse a finished case that still holds a serial number."""
    for serial in serials:
        # Unset ones tell nothing and are everywhere.
        if len(set(serial)) > 1 and any(serial in content for content in contents):
            raise Refused(
                "a serial number is also in other telegrams of the recording, where it "
                "cannot be removed"
            )


def _names_in(case: Case, contents: Iterable[bytes], names: Iterable[str]) -> list[str]:
    """The names of the project that the finished case holds: in parameter values, or in
    its telegrams."""
    values = [value for _, value in case.device.parameters]
    return sorted(
        name
        for name in names
        if any(name in value for value in values)
        or any(text in content for text in _encoded(name) for content in contents)
    )


def _encoded(name: str) -> list[bytes]:
    texts: list[bytes] = []
    for encoding in _ENCODINGS:
        with suppress(UnicodeEncodeError):
            texts.append(name.encode(encoding))
    return texts


def _print_what_stays(case: Case, tool: str, names: list[str], plugin: bool) -> None:
    device = case.device
    addresses = {link for row in device.group_objects for link, _ in row.links}
    print(
        "\nBefore you pass this case on, it still holds:\n"
        f"- the individual addresses {device.address} and {tool} (ETS)\n"
        f"- the group addresses of the device ({len(addresses)}): they are in the memory "
        "ETS wrote and its checksums, so they cannot be replaced\n"
        f"- all parameter values of the device ({len(device.parameters)}), also a PIN or "
        "a password"
    )
    texts = [value for _, value in device.parameters if any(map(str.isalpha, value))]
    if texts:
        print(
            "  with these texts, check them for names and passwords: "
            + ", ".join(map(repr, texts))
        )
    if names:
        print(f"- names of the project: {', '.join(names)}")
    if plugin:
        print(
            "- what the manufacturer's plug-in wrote, which can include names you entered"
        )
    print("Its serial number, other bus traffic, names and times are removed.")


# --- compare ----------------------------------------------------------------


@dataclass(frozen=True)
class _Run:
    trace: capture.EtsTrace
    editor: capture.EditorDownload
    result: Comparison


def compare(cases: Path, catalog: Path, *, details: bool = False) -> int:
    """Compare every case of the folder; 0 when none differs."""
    folders = (
        sorted(p for p in cases.iterdir() if p.is_dir() and p.name[0] != ".")
        if cases.is_dir()
        else []
    )
    if not folders:
        print(f"No test cases in {cases}", file=sys.stderr)
        return 2
    counts = dict.fromkeys(("match", "differs", "failed", "skipped"), 0)
    for folder in folders:
        try:
            run = _run(Case.load(folder), catalog)
            text = _summary(run.trace, run.result)
            outcome = "match" if text == "match" else "differs"
            if details and outcome == "differs":
                capture.report(run.trace, run.editor, run.result)
                print()
        except capture.MissingProductData as error:
            outcome, text = "skipped", str(error)
        except Exception as error:
            # Also a crash of the download itself: the other cases still count.
            outcome, text = "failed", f"{type(error).__name__}: {error}"
        counts[outcome] += 1
        print(f"{outcome:8} {folder.name}" + (f"  {text}" if text != outcome else ""))
    print("\n" + ", ".join(f"{count} {outcome}" for outcome, count in counts.items()))
    return 1 if counts["differs"] or counts["failed"] else 0


def _run(case: Case, catalog: Path) -> _Run:
    from xknxeditor.catalog import CatalogService
    from xknxeditor.prod.errors import ArchiveError

    program = case.device.hardware2program_ref_id
    service = CatalogService(catalog)
    try:
        missing = (
            program and service.get_program_application_id(program) != case.application
        ) or service.application_facts(case.application) is None
    except ArchiveError:
        # The catalog knows the product, but its file is gone or damaged.
        missing = True
    if missing:
        raise capture.MissingProductData(f"the catalog lacks {case.needs}")
    trace = capture.decode_ets(case.folder / _RECORDING, case.device.address)
    editor = _editor(case.device, catalog)
    return _Run(trace, editor, asyncio.run(capture.compare_download(trace, editor)))


def _editor(device: capture.DeviceData, catalog: Path) -> capture.EditorDownload:
    editor = capture.device_download(device, catalog)
    if editor.master is None:
        raise capture.MissingProductData("no knx_master.xml beside the catalog")
    return editor


def _outcome(trace: capture.EtsTrace, result: Comparison) -> dict[str, object]:
    """All the comparison found, without the simulated devices."""
    found = {
        field.name: getattr(result, field.name)
        for field in fields(result)
        if field.name not in ("ets", "editor")
    }
    return {
        **found,
        "verdict": capture.verdict(trace, result),
        "addressed": trace.addressed,
        "exchange": len(trace.exchange),
    }


def _summary(trace: capture.EtsTrace, result: Comparison) -> str:
    """``match``, or what differs in a few words."""
    outcome = capture.verdict(trace, result)
    if outcome != "diffs":
        return outcome
    octets = {address for address, _, _ in result.diffs}.union(
        result.uncovered,
        result.rewritten,
        result.clobber,
        result.extra,
        result.unread,
        result.misplaced,
    )
    parts = [
        f"memory bytes that differ: {len(octets)}" if octets else "",
        f"steps that differ: {len(result.sequence)}" if result.sequence else "",
        "worse access level" if result.access else "",
        f"the editor's download stopped: {result.stopped}" if result.stopped else "",
    ]
    return ", ".join(filter(None, parts))


if __name__ == "__main__":
    sys.exit(main())
