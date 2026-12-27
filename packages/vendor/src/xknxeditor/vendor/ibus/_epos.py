"""Epos: the function property protocol of ABB's newer actuators (SA/S, SAH/S, JRA/S x.x.x.2)
and the device descriptions it works with.

Every channel of such a device runs one channel function; its inputs, outputs and parameters
are addressed by index, and an input can be disabled by the device's parameters. ABB's
i-bus Tool carries these descriptions as XML inside its extension assemblies. They are not
part of the editor: :func:`load_descriptions` reads them out of the i-bus Tool's installer
package or one of its assemblies (``Extension.Sahs.dll``, ``Extension.NGFC.dll``) without
running anything, and the modules of the devices find them with :func:`description`.
"""

from __future__ import annotations

import math
import os
import struct
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Protocol, cast

import dnfile

from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Action,
    Column,
    Device,
    Edits,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Row,
    Table,
    Value,
    Values,
)

OBJECT = 0
DEVICE_INFO, PARAMETERS, INPUTS, OUTPUTS, STATES = 208, 209, 218, 223, 227
# The data an answer carries after its length byte on every connection (15-octet APDUs).
FRAME = 9

_STOP, _START, _REVOKE = 0, 1, 2
_SESSION, _SELECTED_FUNCTION = 18, 9
_READ_ONE, _READ_MANY, _READ_LIST, _READ_TEXT, _SIMULATE = 1, 2, 6, 4, 134
_TEXT_CONTROLS = str.maketrans("", "", "\x00\x04\x13\x1a")
_FILES = ".Description.Xml.Files."
_INSTALLER = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# The assemblies with descriptions have a few MB; bigger files of an installer are skipped.
_LARGEST_ASSEMBLY = 64 << 20
# All description files of an assembly or installer package together, in bytes.
_MOST_DESCRIPTIONS = 256 << 20
_TOO_LARGE = "The device descriptions are too large"
_DEFINITIONS = "DeviceDefinitions."
_COMMON = ("datapoint_types.xml", "pairings.xml", "parameters.xml")
_NONE = 0xFFFF
DISABLED = "The parameters of the device disable this option"


@dataclass(frozen=True)
class Term:
    """One element of a condition in postfix order: a parameter (of ``channel``, 0 for the
    channel of the input), a constant, or an operator (``and``, ``or``, ``not``,
    ``equal``, ``notequal``); anything else makes the condition false."""

    kind: str
    value: int = 0
    channel: int = 0


_OPERATIONS: dict[str, Callable[[int, int], bool]] = {
    "and": lambda a, b: bool(a) and bool(b),
    "or": lambda a, b: bool(a) or bool(b),
    "equal": lambda a, b: a == b,
    "notequal": lambda a, b: a != b,
}


def evaluate(terms: Sequence[Term], value: Callable[[int, int], int]) -> bool:
    """A condition with ``value(channel, index)`` the parameters; ValueError when it is
    malformed."""
    stack: list[int] = []
    try:
        for term in terms:
            if term.kind == "parameter":
                stack.append(value(term.channel, term.value))
            elif term.kind == "constant":
                stack.append(term.value)
            elif term.kind == "not":
                stack.append(int(not stack.pop()))
            elif term.kind in _OPERATIONS:
                right, left = stack.pop(), stack.pop()
                stack.append(int(_OPERATIONS[term.kind](left, right)))
            else:
                raise ValueError(f"Unsupported term {term.kind}")
    except IndexError as exc:
        raise ValueError("Malformed condition") from exc
    if len(stack) != 1:
        raise ValueError("Malformed condition")
    return bool(stack[0])


@dataclass(frozen=True)
class Point:
    """An input, output or parameter of a channel function: its index, the size of a
    parameter in bytes (``length`` characters for a text), and the condition under which
    an input or output is enabled."""

    index: int
    size: int = 0
    condition: tuple[Term, ...] | None = None
    length: int = 0


@dataclass(frozen=True)
class Function:
    id: int
    inputs: Mapping[str, Point]
    outputs: Mapping[str, Point]
    parameters: Mapping[str, Point]
    # The size of each parameter by index (for conditions).
    sizes: Mapping[int, int]


@dataclass(frozen=True)
class Description:
    """What one kind of device has: its channel functions, and per channel the functions
    it can run."""

    functions: Mapping[int, Function]
    channels: Mapping[int, tuple[int, ...]]


@dataclass(frozen=True)
class _Common:
    pairings: Mapping[int, str]
    parameters: Mapping[int, tuple[str, int]]


def _number(text: str | None) -> int:
    if text is None:
        return _NONE
    try:
        return int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid number {text!r} in a description") from exc


def _xml(data: bytes) -> ET.Element:
    try:
        return ET.fromstring(data.removeprefix(b"\xef\xbb\xbf"))
    except ET.ParseError as exc:
        raise ValueError(f"Invalid description XML: {exc}") from exc


def _common(files: Mapping[str, bytes]) -> _Common:
    sizes = {
        _number(e.get("id")): _number(e.get("length")) // 8
        for e in _xml(files["datapoint_types.xml"]).iter("datapointType")
    }
    return _Common(
        pairings={
            _number(e.get("id")): e.get("handle", "")
            for e in _xml(files["pairings.xml"]).iter("pairing")
        },
        parameters={
            _number(e.get("id")): (
                e.get("handle", ""),
                sizes.get(_number(e.get("datapointTypeId")), 0),
            )
            for e in _xml(files["parameters.xml"]).iter("parameter")
        },
    )


def _term(element: ET.Element) -> Term:
    """A condition element; one without its values makes the condition malformed."""
    tag = element.tag
    if tag in ("operandParameterValueUnsigned", "operandChannelParameterValueUnsigned"):
        index, channel = element.get("index"), element.get("channelIndex")
        if index is None or (channel is None and "Channel" in tag):
            return Term("malformed")
        return Term(
            "parameter", _number(index), 0 if channel is None else _number(channel)
        )
    if tag == "operandUnsignedByte":
        value = element.get("value")
        if value is None or not 0 <= _number(value) <= 0xFF:
            return Term("malformed")
        return Term("constant", _number(value))
    return Term(
        tag.removeprefix("operator").lower() if tag.startswith("operator") else tag
    )


def _conditions(element: ET.Element | None) -> dict[int, tuple[Term, ...]]:
    if element is None:
        return {}
    return {
        _number(d.get("index")): tuple(_term(t) for t in d)
        for d in element.iter("dependency")
    }


def _points(
    element: ET.Element,
    path: str,
    pairings: Mapping[int, str],
    conditions: Callable[[int], tuple[Term, ...] | None],
) -> dict[str, Point]:
    return {
        pairings[pairing]: Point(
            _number(p.get("index")),
            condition=conditions(_number(p.get("dependencyIndex"))),
        )
        for p in element.iterfind(path)
        if (pairing := _number(p.get("pairingId"))) in pairings
    }


def _function(
    element: ET.Element, common: _Common, shared: Mapping[int, tuple[Term, ...]]
) -> Function:
    own = _conditions(element.find("compressedDependencies"))

    def condition(index: int) -> tuple[Term, ...] | None:
        return (shared if index >> 8 == 0x80 else own).get(index)

    parameters: dict[str, Point] = {}
    for p in element.iterfind("parameters/*"):
        info = common.parameters.get(_number(p.get("id")))
        if info is None:
            continue
        index = _number(p.get("index"))
        parameters[info[0]] = (
            Point(index, length=_number(p.get("size")))
            if p.tag == "parameterArray"
            else Point(index, info[1])
        )
    return Function(
        _number(element.get("id")),
        _points(element, "inputs/input", common.pairings, condition),
        _points(element, "outputs/output", common.pairings, condition),
        parameters,
        {p.index: p.size for p in parameters.values()},
    )


def parse_description(data: bytes, common: _Common) -> Description:
    device = _xml(data).find("device")
    if device is None:
        raise ValueError("A device description without a device")
    shared = _conditions(device.find("compressedDependencies"))
    functions = (
        _function(e, common, shared) for e in device.iterfind("functions/function")
    )
    channels = {
        _number(c.get("index")): tuple(
            _number(r.get("id")) for r in c.iter("functionReference")
        )
        for c in device.iterfind("channels/channel")
    }
    return Description({f.id: f for f in functions}, channels)


@dataclass(frozen=True)
class _Loaded:
    """The description files of a family and what they share, replaced as one, with the
    descriptions parsed of them so far."""

    files: dict[str, bytes]
    common: _Common
    parsed: dict[str, Description] = field(default_factory=dict[str, Description])


_loaded: dict[str, _Loaded] = {}


def set_descriptions(resources: Mapping[str, bytes]) -> tuple[str, ...]:
    """Keep the description files among ``resources`` (named as in the assemblies, e.g.
    ``Extension.Sahs.Description.Xml.Files.pairings.xml``); the families found, e.g.
    ``("Extension.Sahs",)``. ValueError when there are none or they are invalid."""
    found: dict[str, dict[str, bytes]] = {}
    for name, data in resources.items():
        family, separator, file = name.partition(_FILES)
        if separator and family:
            found.setdefault(family, {})[file] = bytes(data)
    found = {
        family: files
        for family, files in found.items()
        if any(name.startswith(_DEFINITIONS) for name in files)
    }
    if not found:
        raise ValueError("No device descriptions of ABB's i-bus Tool found")
    commons: dict[str, _Common] = {}
    for family, files in found.items():
        missing = [name for name in _COMMON if name not in files]
        if missing:
            raise ValueError(f"The descriptions of {family} lack {missing[0]}")
        commons[family] = _common(files)
    for family, files in found.items():
        _loaded[family] = _Loaded(files, commons[family])
    return tuple(sorted(found))


class _RowStruct(Protocol):
    Implementation_CodedIndex: int


class _Row(Protocol):
    Name: object
    Offset: int
    struct: _RowStruct


class _Table(Protocol):
    rows: Iterable[_Row]


class _Tables(Protocol):
    ManifestResource: _Table | None


class _NetStruct(Protocol):
    ResourcesRva: int


class _Net(Protocol):
    struct: _NetStruct
    mdtables: _Tables | None


class _Pe(Protocol):
    net: _Net | None

    def parse_data_directories(self) -> None: ...

    def get_data(self, rva: int, length: int) -> bytes: ...

    def close(self) -> None: ...


def read_resources(data: bytes) -> dict[str, bytes]:
    """The description files among the embedded resources of a .NET assembly, read without
    loading it. ValueError when they have more than ``_MOST_DESCRIPTIONS`` bytes together."""
    try:
        # Lazily: else the content of every resource is copied here already.
        pe = cast(
            _Pe,
            cast(object, dnfile.dnPE(data=data, fast_load=True, clr_lazy_load=True)),
        )
    except Exception as exc:
        raise ValueError(f"The file is not an assembly: {exc}") from exc

    def content(rva: int, size: int) -> bytes:
        try:
            return bytes(pe.get_data(rva, size))
        except Exception:  # not in the file
            return b""

    found: dict[str, bytes] = {}
    total = 0
    try:
        pe.parse_data_directories()
        net = pe.net
        if net is None:
            raise ValueError("The file is not a .NET assembly")
        table = net.mdtables.ManifestResource if net.mdtables is not None else None
        for row in table.rows if table is not None else ():
            name = str(row.Name)
            # One with an implementation is in another file.
            if _FILES not in name or row.struct.Implementation_CodedIndex:
                continue
            start = net.struct.ResourcesRva + row.Offset
            size = int.from_bytes(content(start, 4), "little")
            total += min(size, len(data))
            if total > _MOST_DESCRIPTIONS:
                raise ValueError(_TOO_LARGE)
            file = content(start + 4, size)
            if file and len(file) == size:
                found[name] = file
    finally:
        pe.close()
    return found


def read_descriptions(path: str | os.PathLike[str]) -> dict[str, bytes]:
    """The description files of an i-bus Tool assembly (e.g. its ``Extension.Sahs.dll``) or
    of every assembly in the i-bus Tool's installer package (``.msi``), read without running
    anything, for :func:`set_descriptions`. ValueError for a file that is neither."""
    from xknxeditor.prod.vd.msi import cabinets
    from xknxeditor.vendor.rcp.importer import cabinet_files

    data = Path(path).read_bytes()
    if not data.startswith(_INSTALLER):
        return read_resources(data)
    marker = _FILES.encode()
    found = cabinets(data)
    del data
    descriptions: dict[str, bytes] = {}
    total = 0
    read: set[bytes] = set()
    # One assembly after the other: only their descriptions are kept.
    for cabinet in found:
        for _, file in cabinet_files(
            cabinet, lambda _, size: size <= _LARGEST_ASSEMBLY
        ):
            if marker not in file or (digest := sha256(file).digest()) in read:
                continue
            read.add(digest)
            files = read_resources(file)
            total += sum(map(len, files.values()))
            if total > _MOST_DESCRIPTIONS:
                raise ValueError(_TOO_LARGE)
            descriptions.update(files)
    return descriptions


def load_descriptions(path: str | os.PathLike[str]) -> tuple[str, ...]:
    """Keep the device descriptions of an i-bus Tool assembly or installer package (see
    :func:`read_descriptions`); the families found. ValueError for a file without any."""
    return set_descriptions(read_descriptions(path))


def description_files() -> dict[str, bytes]:
    """The description files kept, named as :func:`set_descriptions` takes them."""
    return {
        f"{family}{_FILES}{name}": data
        for family, loaded in _loaded.items()
        for name, data in loaded.files.items()
    }


def has_description(family: str, name: str) -> bool:
    """Whether the description ``name`` of ``family`` is loaded."""
    loaded = _loaded.get(family)
    return loaded is not None and f"{_DEFINITIONS}{name}.xml" in loaded.files


def clear_descriptions() -> None:
    _loaded.clear()


def description(family: str, name: str) -> Description | None:
    """The description ``name`` (e.g. ``S_2_1_0``) of ``family``; None when it is not
    loaded."""
    loaded = _loaded.get(family)
    data = None if loaded is None else loaded.files.get(f"{_DEFINITIONS}{name}.xml")
    if loaded is None or data is None:
        return None
    parsed = loaded.parsed.get(name)
    if parsed is None:
        try:
            parsed = parse_description(data, loaded.common)
        except ValueError as exc:
            raise IbusError(f"The device description {name} is invalid: {exc}") from exc
        loaded.parsed[name] = parsed
    return parsed


def _channel(channel: int) -> bytes:
    return channel.to_bytes(2, "big")


def _parts(
    pid: int, pairs: Sequence[tuple[int, int]], size: int
) -> list[tuple[list[tuple[int, int]], int]]:
    """The requests for one value of several channels and the trailing length each
    carries: one request when it fits a frame (states then count one more byte per
    channel), else parts that fit."""
    whole = 2 + len(pairs) * (size + (pid == STATES))
    if 3 * len(pairs) + 1 <= FRAME and whole <= FRAME:
        return [(list(pairs), whole)]
    parts: list[list[tuple[int, int]]] = []
    part: list[tuple[int, int]] = []
    for pair in pairs:
        part.append(pair)
        if 3 * len(part) + 4 > FRAME or 2 + (len(part) + 1) * size > FRAME:
            parts.append(part)
            part = []
    if part:
        parts.append(part)
    return [(part, 2 + len(part) * size) for part in parts]


class Epos:
    """Requests to one device whose channels ``description`` describes; it keeps what it
    read (channel functions, parameters) for the time of one page."""

    def __init__(self, bus: Bus, description: Description) -> None:
        self.bus = bus
        self.description = description
        self._functions: dict[int, int] = {}
        self._values: dict[tuple[int, int], int] = {}
        self._open = False

    async def _request(
        self,
        pid: int,
        service: int,
        body: bytes,
        size: int | range,
        *,
        echo: bool = True,
    ) -> bytes:
        """The data of the answer after service, length and the channel it echoes (two
        bytes it need not echo without ``echo``); it has to have ``size`` bytes."""
        answer = await self.bus.function(
            OBJECT, pid, bytes((0, service, len(body))) + body
        )
        data = answer[4:]
        sizes = range(size, size + 1) if isinstance(size, int) else size
        if (
            len(answer) < 4
            or answer[0] != service
            or answer[1] != len(answer) - 2
            or (echo and answer[2:4] != body[:2])
            or len(data) not in sizes
        ):
            raise IbusError(
                f"The device answered service {service} of property {pid} with "
                f"{answer.hex(' ') or 'nothing'}"
            )
        return data

    async def _session(self, control: int) -> bytes:
        return await self._request(
            DEVICE_INFO, _SESSION, _channel(0) + bytes((control,)), 5
        )

    async def start(self, *, write: bool = False) -> None:
        """Start a client session; ``write`` needs one that may change the device. A
        session asked for is ended by :meth:`close`."""
        self._open = True
        state = (await self._session(_START))[1]
        if state not in (1, 2):
            raise IbusError("The device refused a client session")
        if write and state != 2:
            raise IbusError("The device grants the client session no write access")

    async def close(self, *, quiet: bool = False) -> None:
        """End the client session asked for; ``quiet`` keeps a failure from replacing an
        error being handled."""
        if not self._open:
            return
        self._open = False
        try:
            await self._control(_STOP)
        except Exception:
            if not quiet:
                raise

    async def _control(self, control: int) -> None:
        await self.bus.function(
            OBJECT,
            DEVICE_INFO,
            bytes((0, _SESSION, 3)) + _channel(0) + bytes((control,)),
        )

    async def revoke(self) -> None:
        """Ask the device to take back the changes of the client session; this ends
        the session."""
        self._open = False
        await self._control(_REVOKE)

    async def function_id(self, channel: int) -> int:
        """The function the device runs on ``channel`` (0 or 0xFFFF for none); one the
        description does not allow there is an error."""
        if channel not in self._functions:
            data = await self._request(
                DEVICE_INFO,
                _SELECTED_FUNCTION,
                _channel(channel) + bytes((FRAME,)),
                range(2, FRAME - 1, 2),
            )
            for offset in range(0, len(data), 2):
                number = channel + offset // 2
                function = int.from_bytes(data[offset : offset + 2], "big")
                if function not in (
                    0,
                    _NONE,
                    *self.description.channels.get(number, ()),
                ):
                    raise IbusError(
                        f"The device runs function {function:#06x} on channel "
                        f"{number}, which its description does not have there"
                    )
                self._functions[number] = function
        return self._functions[channel]

    async def function(self, channel: int) -> Function | None:
        return self.description.functions.get(await self.function_id(channel))

    async def _required(self, channel: int) -> Function:
        function = await self.function(channel)
        if function is None:
            raise IbusError(f"Channel {channel} of the device runs no function")
        return function

    async def _read(
        self, channel: int, function: Function, indexes: Iterable[int]
    ) -> None:
        missing = sorted(
            index
            for index in set(indexes)
            if (channel, index) not in self._values
            and 0 < function.sizes.get(index, 0) <= FRAME - 2
        )
        batches: list[list[int]] = []
        total = FRAME
        for index in missing:
            size = function.sizes[index]
            if total + size > FRAME - 2:
                batches.append([])
                total = 0
            batches[-1].append(index)
            total += size
        for batch in batches:
            sizes = [function.sizes[index] for index in batch]
            data = await self._request(
                PARAMETERS, _READ_LIST, _channel(channel) + bytes(batch), sum(sizes)
            )
            offset = 0
            for index, size in zip(batch, sizes, strict=True):
                self._values[(channel, index)] = int.from_bytes(
                    data[offset : offset + size], "big"
                )
                offset += size

    async def parameters(self, channel: int, handles: Iterable[str]) -> dict[str, int]:
        """The values of the parameters ``handles`` of ``channel`` the function has."""
        function = await self._required(channel)
        points = {
            h: function.parameters[h] for h in handles if h in function.parameters
        }
        await self._read(channel, function, (p.index for p in points.values()))
        return {
            handle: self._values[(channel, point.index)]
            for handle, point in points.items()
            if (channel, point.index) in self._values
        }

    async def settings(
        self, channel: int, template: int, prefix: str, names: Mapping[str, str]
    ) -> dict[str, int]:
        """The parameters ``prefix + name`` of ``channel``; a name mapped to the parameter
        ``prefix + flag`` takes, while that flag is 1, ``prefix + "TEMPLATE_" + name`` of the
        ``template`` channel."""
        flags = {flag for flag in names.values() if flag}
        own = await self.parameters(
            channel, [prefix + name for name in (*names, *flags)]
        )
        shared = [
            n for n, flag in names.items() if flag and own.get(prefix + flag) == 1
        ]
        common = (
            await self.parameters(template, [f"{prefix}TEMPLATE_{n}" for n in shared])
            if shared
            else {}
        )
        found: dict[str, int] = {}
        for name in names:
            value = (
                common.get(f"{prefix}TEMPLATE_{name}")
                if name in shared
                else own.get(prefix + name)
            )
            if value is not None:
                found[name] = value
        return found

    async def channel_parameters(
        self, channels: Sequence[int], handle: str
    ) -> dict[int, int]:
        """One parameter of several channels of the same function."""
        if not channels:
            return {}
        if len({await self.function_id(c) for c in channels}) != 1:
            raise IbusError("The channels run different functions")
        point = (await self._required(channels[0])).parameters.get(handle)
        if point is None:
            raise IbusError(f"Parameter {handle} is not in the device description")
        values = await self._many(
            PARAMETERS, [(c, point.index) for c in channels], point.size
        )
        result = {
            c: int.from_bytes(v, "big") for c, v in zip(channels, values, strict=True)
        }
        self._values.update({(c, point.index): v for c, v in result.items()})
        return result

    async def _many(
        self, pid: int, pairs: Sequence[tuple[int, int]], size: int
    ) -> list[bytes]:
        values: list[bytes] = []
        for part, length in _parts(pid, pairs, size):
            body = b"".join(_channel(c) + bytes((i,)) for c, i in part)
            data = await self._request(
                pid,
                _READ_MANY,
                body + bytes((length,)),
                range(len(part) * size, length - 1),
                echo=False,
            )
            values += [data[k * size : (k + 1) * size] for k in range(len(part))]
        return values

    async def state(self, channel: int, index: int, size: int = 1) -> bytes:
        """State ``index`` of ``channel`` (with a larger ``size``, the states after it)."""
        if size > FRAME - 2:
            raise ValueError("A state read too long for a frame")
        body = _channel(channel) + bytes((index, 2 + size))
        return await self._request(STATES, _READ_ONE, body, size)

    async def states(
        self, channel: int, first: int, sizes: Sequence[int]
    ) -> list[bytes]:
        """Consecutive states from ``first``, read in as few requests as fit a frame."""
        values: list[bytes] = []
        index = first
        while len(values) < len(sizes):
            count, total = 0, 0
            while (
                len(values) + count < len(sizes)
                and total + sizes[len(values) + count] <= FRAME - 2
            ):
                total += sizes[len(values) + count]
                count += 1
            count = max(count, 1)
            data = await self.state(
                channel, index, sum(sizes[len(values) : len(values) + count])
            )
            for size in sizes[len(values) : len(values) + count]:
                values.append(data[:size])
                data = data[size:]
            index += count
        return values

    async def channel_states(
        self, channels: Sequence[int], index: int, size: int = 1
    ) -> dict[int, bytes]:
        """One state of several channels."""
        values = await self._many(STATES, [(c, index) for c in channels], size)
        return dict(zip(channels, values, strict=True))

    async def output(self, channel: int, handle: str, size: int = 1) -> bytes:
        """The value of output ``handle`` of ``channel``."""
        point = (await self._required(channel)).outputs.get(handle)
        if point is None:
            raise IbusError(f"Output {handle} is not in the device description")
        body = _channel(channel) + bytes((point.index, 2 + size))
        return await self._request(OUTPUTS, _READ_ONE, body, size)

    async def text(self, channel: int, handle: str) -> str:
        """A text parameter of ``channel``."""
        point = (await self._required(channel)).parameters.get(handle)
        if point is None or not point.length:
            raise IbusError(f"Text {handle} is not in the device description")
        chunk = FRAME - 2
        data = b""
        for start in range(0, point.length, chunk):
            count = min(chunk, point.length - start)
            body = _channel(channel) + bytes((point.index, start, count))
            data += await self._request(PARAMETERS, _READ_TEXT, body, count)
        return data.decode("cp1252", "replace").translate(_TEXT_CONTROLS).strip()

    async def _condition(
        self, channel: int, condition: tuple[Term, ...] | None
    ) -> bool:
        if condition is None:
            return True
        needed: dict[int, set[int]] = {}
        for term in condition:
            if term.kind == "parameter":
                needed.setdefault(term.channel or channel, set()).add(term.value)
        for other, indexes in needed.items():
            await self._read(other, await self._required(other), indexes)
        try:
            return evaluate(condition, lambda c, i: self._values[(c or channel, i)])
        except (ValueError, KeyError):
            return False

    async def _input(self, channel: int, handle: str) -> Point:
        point = (await self._required(channel)).inputs.get(handle)
        if point is None:
            raise IbusError(f"Input {handle} is not in the device description")
        return point

    async def enabled(self, channel: int, handle: str) -> bool:
        """Whether the parameters of the device enable input ``handle`` of ``channel``."""
        point = await self._input(channel, handle)
        return await self._condition(channel, point.condition)

    async def send(
        self,
        channel: int,
        handle: str,
        value: int,
        size: int = 1,
        *,
        gated: bool = True,
    ) -> None:
        """Have input ``handle`` of ``channel`` take ``value`` as if it had received it;
        ``gated`` refuses an input the parameters disable."""
        point = await self._input(channel, handle)
        if gated and not await self._condition(channel, point.condition):
            raise IbusError(DISABLED)
        body = (
            _channel(channel) + bytes((point.index, size)) + value.to_bytes(size, "big")
        )
        await self.bus.function(OBJECT, INPUTS, bytes((0, _SIMULATE, len(body))) + body)


def uint(data: bytes) -> int:
    return int.from_bytes(data, "big")


def sint(data: bytes) -> int:
    return int.from_bytes(data, "big", signed=True)


def bit(value: int, position: int) -> bool:
    return bool(value >> position & 1)


def compressed_energy(word: int) -> float:
    """An energy value of the history in kWh: an 11-bit mantissa and a 4-bit exponent."""
    return ((word & 0x7FF) << (word >> 11 & 0xF)) / 100000


def packed_date(data: bytes) -> str | None:
    """A date and time packed into 4 bytes; None for none."""
    if len(data) < 4 or data[:4] in (b"\xff" * 4, bytes(4)):
        return None
    w = uint(data[:4])
    return (
        f"{w >> 17 & 0x1F}.{w >> 22 & 0xF}.{2020 + (w >> 26 & 0x3F)} / "
        f"{w & 0x1F:02}:{w >> 5 & 0x3F:02}:{w >> 11 & 0x3F:02}"
    )


def percent(value: int, full: int) -> int:
    """``value`` of ``full`` in percent, rounded."""
    return math.floor(100 * value / full + 0.5)


def from_percent(value: float) -> int:
    """A percentage as a byte of 255."""
    return math.floor(255 * value / 100)


def row_number(row: str | None, first: int, last: int, what: str) -> int:
    """The number of a row key, written without leading zeros, from ``first`` to ``last``."""
    if (
        row is None
        or not (row.isascii() and row.isdigit())
        or str(int(row)) != row
        or not first <= int(row) <= last
    ):
        raise ValueError(f"Unknown {what}")
    return int(row)


def float16(value: int) -> int:
    """A 2-byte KNX float of ``value`` hundredths; 0x7FFF when it is out of range."""
    if not -67108864 <= value <= 67076096:
        return 0x7FFF
    exponent = 0
    while not -2048 <= value <= 2047:
        value >>= 1
        exponent += 1
    return (0x8000 if value < 0 else 0) | exponent << 11 | value & 0x7FF


def float32(value: float) -> int:
    return uint(struct.pack(">f", value))


NONE = Label("None")
ON, OFF = Label("On"), Label("Off")
LOGIC_FUNCTIONS = {
    0: NONE,
    1: Label("AND"),
    2: Label("OR"),
    3: Label("XOR"),
    4: Label("Gate"),
    5: Label("Threshold"),
    6: Label("1-bit inverter"),
}
_GATES, _THRESHOLD, _INVERTER = (1, 2, 3, 4), 5, 6
_LOGIC = 0xE004
UNUSED_LOGIC = Label("The device runs no logic on this channel")


@dataclass(frozen=True)
class Threshold:
    """A threshold type: what its value means, its range, the suffix of its inputs and how
    the value is written (``percent``, ``byte``, ``word``, ``float16``, ``float32`` or
    ``dword``)."""

    label: Label
    unit: str
    minimum: float
    maximum: float
    suffix: int
    kind: str

    def encode(self, value: float) -> tuple[int, int]:
        """The value an input takes and its size."""
        if self.kind == "percent":
            return round(value * 255 / 100), 1
        if self.kind == "float16":
            return float16(int(value * 100)), 2
        if self.kind == "float32":
            return float32(value), 4
        return int(value), {"byte": 1, "word": 2}.get(self.kind, 4)

    def decode(self, data: bytes) -> float:
        """A threshold state (4 bytes); a negative one (of a type with a negative minimum)
        comes as FF FF and the complement of its magnitude."""
        raw = uint(data)
        if self.minimum < 0 and data[:2] == b"\xff\xff":
            raw = -(0xFFFF - uint(data[2:]))
        if self.kind == "percent":
            return round(100 * raw / 255)
        if self.kind == "float16":
            return raw / 100
        if self.kind == "float32":
            return raw / 1000
        return raw


THRESHOLD_LABELS = (
    Label("Percent"),
    Label("Counter pulses"),
    Label("Temperature"),
    Label("Brightness"),
    Label("Current"),
    Label("Power"),
    Label("Energy"),
    Label("Wind speed"),
)
_PERCENT, _PULSES, _TEMPERATURE, _BRIGHTNESS, _CURRENT, _POWER, _ENERGY, _WIND = (
    THRESHOLD_LABELS
)
_MAX = 2147483647


def thresholds(*, wind: bool) -> dict[int, Threshold]:
    """The threshold types by parameter value; with ``wind`` the types of the JRA/S, whose
    wind speed (12) takes the input suffix 5 and moves the types from 6 on by one."""

    def suffix(kind: int) -> int:
        if not wind or kind < 6:
            return kind - 1
        return 5 if kind == 12 else kind

    types = {
        1: (_PERCENT, "%", 0, 100, "percent"),
        2: (_PULSES, "", 0, 255, "byte"),
        3: (_PULSES, "", 0, 65535, "word"),
        4: (_TEMPERATURE, "°C", -100, 250, "float16"),
        5: (_BRIGHTNESS, "lx", 0, 100000, "float16"),
        6: (_CURRENT, "mA", 0, 240000, "float16"),
        7: (_CURRENT, "A", 0, 24, "float32"),
        8: (_POWER, "W", 0, 10000, "float32"),
        9: (_POWER, "kW", 0, 10, "float16"),
        10: (_ENERGY, "Wh", 0, _MAX, "dword"),
        11: (_ENERGY, "kWh", 0, _MAX, "dword"),
    }
    if wind:
        types[12] = (_WIND, "m/s", 0, 100, "float16")
    return {
        kind: Threshold(label, unit, low, high, suffix(kind), encoding)
        for kind, (label, unit, low, high, encoding) in types.items()
    }


_BIT = Param("value", "Value", "bool")
_LEVEL = Param("value", "Value", "float", minimum=-100, maximum=_MAX)


def logic_page(count: int) -> Page:
    """The logic channels: their functions, and the result and inputs of one of them."""
    return Page(
        "logic",
        "Logic",
        (
            Table("channels", "Logic Channels", (Column("function", "Function"),)),
            Values(
                "logic",
                "Logic Channel",
                (
                    Field("function", "Function"),
                    Field("result", "Result"),
                    Field("negated", "Result Negated"),
                    Field("type", "Threshold Type"),
                    Field("upper", "Upper Threshold"),
                    Field("lower", "Lower Threshold"),
                    Field("unit", "Unit"),
                ),
            ),
        ),
        (
            Action("input_a", "Set Input A", (_BIT,)),
            Action("input_b", "Set Input B", (_BIT,)),
            Action("inverter_input", "Set Inverter Input", (_BIT,)),
            Action("threshold_input", "Set Input Value", (_LEVEL,)),
            Action("upper_threshold", "Set Upper Threshold", (_LEVEL,)),
            Action("lower_threshold", "Set Lower Threshold", (_LEVEL,)),
        ),
        item=Param("channel", "Logic Channel", minimum=1, maximum=count, default=1),
    )


@dataclass(frozen=True)
class Logic:
    """The logic channels of a device: ``count`` channels from ``first``, their inputs and
    parameters named ``AL_<prefix>_...``/``PID_<prefix>_...``."""

    prefix: str
    first: int
    count: int
    types: Mapping[int, Threshold]

    def _name(self, kind: str, name: str) -> str:
        return f"{kind}_{self.prefix}_{name}"

    def _channel(self, item: ParamValue | None) -> int:
        number = logic_page(self.count).item
        assert number is not None
        return (
            self.first + int(number.check(number.default if item is None else item)) - 1
        )

    async def _type(self, epos: Epos, channel: int) -> Threshold | None:
        name = self._name("PID", "THRESHOLD_TYPE")
        return self.types.get((await epos.parameters(channel, (name,))).get(name, 0))

    async def read(self, epos: Epos, item: ParamValue | None) -> PageState:
        channel = self._channel(item)
        channels = [self.first + k for k in range(self.count)]
        used = [c for c in channels if await epos.function_id(c) == _LOGIC]
        modes = await epos.channel_parameters(used, self._name("PID", "FUNCTION_LOGIC"))
        rows = [
            Row(
                str(c - self.first + 1),
                c - self.first + 1,
                {"function": LOGIC_FUNCTIONS.get(modes.get(c, 0), NONE)},
            )
            for c in channels
        ]
        if channel not in modes:
            return PageState(
                values={"logic": {"function": NONE}},
                rows={"channels": rows},
                notes=[UNUSED_LOGIC],
            )
        mode = modes[channel]
        values: dict[str, Value] = {"function": LOGIC_FUNCTIONS.get(mode, NONE)}
        if mode in (*_GATES, _INVERTER):
            output = "STATUS_LOGIC_1" if mode == _INVERTER else "STATUS_LOGIC"
            result = await epos.output(channel, self._name("AL", output))
            values["result"] = ON if result[0] == 1 else OFF
            if mode != _INVERTER:
                name = self._name("PID", "INVERT")
                values["negated"] = (await epos.parameters(channel, (name,))).get(
                    name
                ) == 1
        elif mode == _THRESHOLD:
            result = await epos.output(channel, self._name("AL", "STATUS_THRESHOLD"))
            values["result"] = ON if result[0] == 1 else OFF
            kind = await self._type(epos, channel)
            if kind is not None:
                values["type"] = kind.label
                values["unit"] = kind.unit
                values["upper"] = kind.decode(await epos.state(channel, 2, 4))
                values["lower"] = kind.decode(await epos.state(channel, 1, 4))
        return PageState(values={"logic": values}, rows={"channels": rows})

    async def run(
        self,
        epos: Epos,
        action: str,
        item: ParamValue | None,
        args: Mapping[str, ParamValue],
    ) -> None:
        channel = self._channel(item)
        await epos.start(write=True)
        if await epos.function_id(channel) != _LOGIC:
            raise IbusError(str(UNUSED_LOGIC))
        name = self._name("PID", "FUNCTION_LOGIC")
        mode = (await epos.parameters(channel, (name,))).get(name, 0)
        value = args["value"]
        if action in ("input_a", "input_b", "inverter_input"):
            allowed = (_INVERTER,) if action == "inverter_input" else _GATES
            if mode not in allowed:
                raise IbusError("The logic channel does not have this input")
            handle = {"input_a": "LOGIC_A", "input_b": "LOGIC_B"}.get(
                action, "LOGIC_A_1"
            )
            await epos.send(channel, self._name("AL", handle), int(bool(value)))
            return
        kind = await self._type(epos, channel) if mode == _THRESHOLD else None
        if kind is None:
            raise IbusError("The logic channel is no threshold")
        level = float(value)
        if not kind.minimum <= level <= kind.maximum:
            raise ValueError(
                f"The value must be between {kind.minimum:g} and {kind.maximum:g}"
            )
        suffix = f"_{kind.suffix}" if kind.suffix else ""
        number, size = kind.encode(level)
        if action == "threshold_input":
            await epos.send(
                channel, self._name("AL", f"THRESHOLD{suffix}"), number, size
            )
            return
        allowed_name = self._name("PID", "CHANGE_THRESHOLD_IBUS_TOOL")
        if (await epos.parameters(channel, (allowed_name,))).get(allowed_name) != 1:
            raise IbusError(DISABLED)
        upper = action == "upper_threshold"
        other = kind.decode(await epos.state(channel, 1 if upper else 2, 4))
        if (level < other) if upper else (level > other):
            raise ValueError(
                "The upper threshold must not be below the lower threshold"
            )
        limit = "UPPERLIMIT" if upper else "LOWERLIMIT"
        await epos.send(
            channel,
            self._name("AL", f"THRESHOLD_{limit}{suffix}"),
            number,
            size,
            gated=False,
        )


def _edits(
    action: Action, table: Table | None, row: str | None, edits: Edits | None
) -> dict[str, dict[str, ParamValue]]:
    """The edits of an apply action checked against the editable columns; a row action
    needs a row, other actions take neither."""
    apply = table is not None and action is table.apply
    if (row is not None) != (table is not None and not apply):
        raise ValueError(
            f"Action {action.key} needs a row"
            if row is None
            else f"Action {action.key} takes no row"
        )
    if not apply:
        if edits:
            raise ValueError(f"Action {action.key} takes no edits")
        return {}
    assert table is not None
    columns = {c.key: c.edit for c in table.columns if c.edit is not None}
    checked: dict[str, dict[str, ParamValue]] = {}
    for key, cells in (edits or {}).items():
        for column, value in cells.items():
            edit = columns.get(column)
            if edit is None:
                raise ValueError(f"Unknown column {column}")
            checked.setdefault(key, {})[column] = edit.check(value)
    if not checked:
        raise ValueError("Nothing to apply")
    return checked


def _item(page: Page, item: ParamValue | None) -> ParamValue | None:
    if page.item is None:
        return item
    return page.item.check(page.item.default if item is None else item)


class EposDevice(Device):
    """A device whose pages need its description from ABB's i-bus Tool (``family``,
    ``definition``); without it the pages show ``needed``."""

    family = ""
    needed = Label("")

    def __init__(self, product: Product, version: int, definition: str) -> None:
        super().__init__(product, version)
        self.definition = definition

    def _epos(self, bus: Bus) -> Epos | None:
        known = description(self.family, self.definition)
        return None if known is None else Epos(bus, known)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        item = _item(self.page(page), item)
        channel = self.check_channel(channel)
        epos = self._epos(bus)
        if epos is None:
            return PageState(notes=[self.needed])
        try:
            await epos.start()
            state = await self.show(epos, page, channel, item)
        except BaseException:
            await epos.close(quiet=True)
            raise
        await epos.close()
        return state

    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Edits | None = None,
        item: ParamValue | None = None,
    ) -> PageState | None:
        shown = self.page(page)
        found, table = shown.action(action)
        args = found.check(args)
        checked = _edits(found, table, row, edits)
        item = _item(shown, item)
        channel = self.check_channel(channel)
        epos = self._epos(bus)
        if epos is None:
            raise IbusError(str(self.needed))
        try:
            state = await self.act(
                epos, page, action, channel, args, row, checked, item
            )
        except BaseException:
            await epos.close(quiet=True)
            raise
        await epos.close()
        return state

    async def show(
        self, epos: Epos, page: str, channel: int, item: ParamValue | None
    ) -> PageState:
        raise NotImplementedError

    async def act(
        self,
        epos: Epos,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        row: str | None,
        edits: Edits,
        item: ParamValue | None,
    ) -> PageState | None:
        """Run ``action`` (``row`` given for a row action, ``edits`` checked against the
        table's columns); it checks the row and the edited rows itself and starts a write
        session before its first change. A page state when it reads the page again."""
        raise NotImplementedError


LABELS = (NONE, ON, OFF, UNUSED_LOGIC, *LOGIC_FUNCTIONS.values(), *THRESHOLD_LABELS)
