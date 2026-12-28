"""Device snapshots: what a device's application derived the last time it was evaluated (its group
objects), stored in the project so it opens without loading every application.

A snapshot's key covers everything the device was built from: the application (its stored product
file, which is named by its content hash), the language, the device's parameters, module instances
and group objects, and the code that evaluates them. A device whose content changed is evaluated
again. One whose snapshot only comes from other code (another editor version) opens from it and is
evaluated again in the background.
The data is JSON of plain values only, so a project from elsewhere cannot make the editor run code.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import DPT
from xknxeditor.download.tables import GroupTableLimits

if TYPE_CHECKING:
    from xknxeditor.prod import Application

# Bump when the snapshot data or what goes into the key changes.
SNAPSHOT_FORMAT = 1

_FLAG_FIELDS = tuple(f.name for f in dataclasses.fields(ComObjectFlags))
_CO_FIELDS = tuple(f.name for f in dataclasses.fields(ComObject))


@dataclasses.dataclass(frozen=True)
class DeviceSnapshot:
    """A device's application facts and its group objects as they were built."""

    application_name: str
    application_version: str
    manufacturer_id: str
    com_objects: list[ComObject]
    # The positions of the group objects visible with the device's parameters.
    visible: list[int]
    native: bool | None = None
    # None in a snapshot of an editor that did not store them.
    table_limits: GroupTableLimits | None = None


# Written into a frozen build by its build, which has the sources a frozen build does not ship.
BUNDLED_FINGERPRINT = "code_fingerprint.txt"


@cache
def code_fingerprint() -> str:
    """Identifies the code that evaluates applications into group objects (so a changed evaluation
    is never served from an older snapshot): the fingerprint of the sources stored in a frozen
    build, else that of the sources it runs from."""
    import xknxeditor.app

    try:
        bundled = Path(xknxeditor.app.__file__).parent / BUNDLED_FINGERPRINT
        return bundled.read_text(encoding="ascii").strip()
    except OSError:
        return source_fingerprint()


def source_fingerprint() -> str:
    """The editor version and the content of the sources that evaluate applications."""
    import xknxeditor.app
    import xknxeditor.prod

    digest = hashlib.sha256(xknxeditor.app.__version__.encode())
    app = Path(xknxeditor.app.__file__).parent
    sources = [
        *sorted(Path(xknxeditor.prod.__file__).parent.rglob("*.py")),
        app / "device.py",
        app / "dpt.py",
        app / "device_snapshot.py",
    ]
    for source in sources:
        try:
            digest.update(source.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()


def snapshot_key(source: tuple[Any, ...], application_source: str) -> str:
    """The key of the snapshot of a device built from ``source`` (its program refs, then the
    column values of its parameters, module instances and group objects, each row starting with
    its id) with the application read from ``application_source``: the hash of that content, then
    the fingerprint of the code that evaluated it."""
    return f"{_content_key(source, application_source)}.{code_fingerprint()}"


def snapshot_state(
    stored_key: str, source: tuple[Any, ...], application_source: str
) -> SnapshotState:
    """How a snapshot stored under ``stored_key`` fits the device built from ``source``."""
    content, _, fingerprint = stored_key.partition(".")
    if content != _content_key(source, application_source):
        return SnapshotState.OUTDATED
    if fingerprint != code_fingerprint():
        return SnapshotState.OTHER_CODE
    return SnapshotState.CURRENT


class SnapshotState(enum.Enum):
    # Built from this content by this code.
    CURRENT = enum.auto()
    # Built from this content by other code (another editor version): almost always still what
    # this code derives, so it is shown until the device has been evaluated again.
    OTHER_CODE = enum.auto()
    # Built from other content (the device or its application changed).
    OUTDATED = enum.auto()


def _content_key(source: tuple[Any, ...], application_source: str) -> str:
    program_refs = source[:-3]
    rows = [sorted(table, key=lambda values: values[0]) for table in source[-3:]]
    content = [SNAPSHOT_FORMAT, application_source, list(program_refs), rows]
    encoded = json.dumps(content, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _dpt(dpt: DPT) -> list[Any]:
    return [dpt.major, dpt.minor, dpt.name, dpt.label, dpt.has_subtype]


def _from_dpt(value: list[Any]) -> DPT:
    major, minor, name, label, has_subtype = value
    return DPT(major, minor, name, label, has_subtype)


def _encode_co(co: ComObject) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _CO_FIELDS:
        value = getattr(co, name)
        if name == "dpt":
            value = _dpt(value)
        elif name == "supported_dpts":
            value = [_dpt(d) for d in value]
        elif name == "flags":
            value = [getattr(value, f) for f in _FLAG_FIELDS]
        out[name] = value
    return out


def _decode_co(data: dict[str, Any]) -> ComObject:
    values: dict[str, Any] = {}
    for name in _CO_FIELDS:
        value = data[name]
        if name == "dpt":
            value = _from_dpt(value)
        elif name == "supported_dpts":
            value = [_from_dpt(d) for d in value]
        elif name == "flags":
            value = ComObjectFlags(**dict(zip(_FLAG_FIELDS, value, strict=True)))
        values[name] = value
    return ComObject(**values)


def _decode_limits(data: object) -> GroupTableLimits | None:
    if data is None:
        return None
    limits = [None if n is None else int(n) for n in cast(list[Any], data)]
    return GroupTableLimits(*limits)


def encode_snapshot(
    app: Application,
    com_objects: list[ComObject],
    visible: list[ComObject],
    *,
    native: bool = False,
    table_limits: GroupTableLimits | None = None,
) -> str:
    """The snapshot data of a device built with ``app``; ``visible`` are objects of
    ``com_objects``."""
    shown = {id(co) for co in visible}
    content: dict[str, Any] = {
        "format": SNAPSHOT_FORMAT,
        "application": [app.name, app.version, app.manufacturer_id],
        "com_objects": [_encode_co(co) for co in com_objects],
        "visible": [i for i, co in enumerate(com_objects) if id(co) in shown],
        "native": native,
    }
    if table_limits is not None:
        content["table_limits"] = dataclasses.astuple(table_limits)
    return json.dumps(content, separators=(",", ":"))


def decode_snapshot(data: str) -> DeviceSnapshot | None:
    """The snapshot stored as ``data``; ``None`` when it is not one this editor can use."""
    try:
        decoded: object = json.loads(data)
        if not isinstance(decoded, dict):
            return None
        content = cast(dict[str, Any], decoded)
        if content.get("format") != SNAPSHOT_FORMAT:
            return None
        name, version, manufacturer_id = content["application"]
        return DeviceSnapshot(
            application_name=str(name),
            application_version=str(version),
            manufacturer_id=str(manufacturer_id),
            com_objects=[_decode_co(co) for co in content["com_objects"]],
            visible=[int(i) for i in content["visible"]],
            native=content.get("native"),
            table_limits=_decode_limits(content.get("table_limits")),
        )
    except (ValueError, KeyError, TypeError, IndexError):
        return None
