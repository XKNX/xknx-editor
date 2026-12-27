from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import pytest

from xknxeditor.vendor.ibus import _epos

_FILES = ".Description.Xml.Files."
_TYPES = {1: 1, 2: 2, 4: 3}


@dataclass
class Fn:
    """A channel function of a test description: its inputs and outputs by handle with
    their indexes, its parameters with index and size (texts with index and length) and
    the conditions of inputs ("p<index>", "p<channel>.<index>", "c<value>" and operators,
    separated by spaces)."""

    id: int
    inputs: Mapping[str, int] = field(default_factory=dict[str, int])
    outputs: Mapping[str, int] = field(default_factory=dict[str, int])
    parameters: Mapping[str, tuple[int, int]] = field(
        default_factory=dict[str, tuple[int, int]]
    )
    texts: Mapping[str, tuple[int, int]] = field(
        default_factory=dict[str, tuple[int, int]]
    )
    conditions: Mapping[str, str] = field(default_factory=dict[str, str])

    def input(self, handle: str) -> int:
        return self.inputs[handle]

    def input_at(self, index: int) -> str:
        return next(h for h, i in self.inputs.items() if i == index)

    def output(self, handle: str) -> int:
        return self.outputs[handle]

    def parameter(self, handle: str) -> int:
        return (self.parameters.get(handle) or self.texts[handle])[0]

    def size(self, index: int) -> int:
        return {i: size for i, size in self.parameters.values()}[index]


def _term(term: str) -> str:
    if term.startswith("p"):
        channel, _, index = term[1:].rpartition(".")
        if channel:
            return (
                f'<operandChannelParameterValueUnsigned channelIndex="{channel}" '
                f'index="{index}"/>'
            )
        return f'<operandParameterValueUnsigned index="{index}"/>'
    if term.startswith("c"):
        return f'<operandUnsignedByte value="{term[1:]}"/>'
    if term.startswith("<"):
        return term
    return f"<operator{term.capitalize()}/>"


def description_files(
    family: str,
    name: str,
    functions: Sequence[Fn],
    channels: Mapping[int, Sequence[int]],
) -> dict[str, bytes]:
    """The resources of an assembly with one device description ``name``."""
    pairings: dict[str, int] = {}
    parameters: dict[str, tuple[int, int]] = {}

    def pairing(handle: str) -> int:
        return pairings.setdefault(handle, len(pairings) + 1)

    def parameter(handle: str, kind: int) -> int:
        return parameters.setdefault(handle, (len(parameters) + 1, kind))[0]

    blocks: list[str] = []
    for fn in functions:
        dependencies: list[str] = []
        inputs: list[str] = []
        for handle in fn.inputs:
            index = 0xFFFF
            if handle in fn.conditions:
                index = len(dependencies) + 1
                terms = "".join(_term(t) for t in fn.conditions[handle].split())
                dependencies.append(f'<dependency index="{index}">{terms}</dependency>')
            inputs.append(
                f'<input index="{fn.input(handle)}" pairingId="{pairing(handle)}" '
                f'dependencyIndex="{index}"/>'
            )
        outputs = [
            f'<output index="{fn.output(h)}" pairingId="{pairing(h)}" '
            'dependencyIndex="0xFFFF"/>'
            for h in fn.outputs
        ]
        points = [
            f'<parameterUnsigned index="{index}" id="{parameter(h, _TYPES[size])}"/>'
            for h, (index, size) in fn.parameters.items()
        ]
        points += [
            f'<parameterArray index="{index}" id="{parameter(h, 10)}" size="{length}"/>'
            for h, (index, length) in fn.texts.items()
        ]
        blocks.append(
            f'<function id="0x{fn.id:04X}"><inputs>{"".join(inputs)}</inputs>'
            f"<outputs>{''.join(outputs)}</outputs>"
            f"<parameters>{''.join(points)}</parameters>"
            f"<compressedDependencies>{''.join(dependencies)}</compressedDependencies>"
            "</function>"
        )
    channel_xml = "".join(
        f'<channel index="{c}"><functionReferences>'
        + "".join(f'<functionReference id="0x{f:04X}"/>' for f in fids)
        + "</functionReferences></channel>"
        for c, fids in channels.items()
    )
    definition = (
        f"<deviceDefinition><device><functions>{''.join(blocks)}</functions>"
        f"<channels>{channel_xml}</channels></device></deviceDefinition>"
    )
    types = (
        "".join(
            f'<datapointType id="{k}" length="{8 * size}"/>'
            for size, k in _TYPES.items()
        )
        + '<datapointType id="10" length="192"/>'
    )
    prefix = family + _FILES
    return {
        prefix + "datapoint_types.xml": f"<types>{types}</types>".encode(),
        prefix + "pairings.xml": (
            "<pairings>"
            + "".join(f'<pairing id="{i}" handle="{h}"/>' for h, i in pairings.items())
            + "</pairings>"
        ).encode(),
        prefix + "parameters.xml": (
            "<parameters>"
            + "".join(
                f'<parameter id="{i}" handle="{h}" datapointTypeId="{k}"/>'
                for h, (i, k) in parameters.items()
            )
            + "</parameters>"
        ).encode(),
        f"{prefix}DeviceDefinitions.{name}.xml": b"\xef\xbb\xbf" + definition.encode(),
    }


class FakeEpos:
    """A device that answers Epos requests from its channel functions (``running``), its
    parameters, states, outputs and texts by index."""

    def __init__(
        self,
        functions: Sequence[Fn],
        running: Mapping[int, int],
        state_sizes: Mapping[int, Mapping[int, int]] | None = None,
    ) -> None:
        self.functions = {f.id: f for f in functions}
        self.running = dict(running)
        # The size of each state by function and index (1 when not given).
        self.state_sizes = dict(state_sizes or {})
        self.values: dict[tuple[int, int], int] = {}
        self.texts: dict[tuple[int, int], str] = {}
        self.states: dict[tuple[int, int], bytes] = {}
        self.outputs: dict[tuple[int, int], int] = {}
        self.session = 2
        self.requests: list[tuple[int, bytes]] = []
        self.sent: list[tuple[int, str, int]] = []
        # The session controls asked for (0 stop, 1 start, 2 revoke).
        self.controls: list[int] = []
        # Answers given once instead of the device's, by property and service.
        self.answers: dict[tuple[int, int], bytes] = {}

    def fn(self, channel: int) -> Fn:
        return self.functions[self.running[channel]]

    def set(self, channel: int, handle: str, value: int | str) -> None:
        index = self.fn(channel).parameter(handle)
        if isinstance(value, str):
            self.texts[(channel, index)] = value
        else:
            self.values[(channel, index)] = value

    def state(self, channel: int, index: int, value: int, size: int = 1) -> None:
        self.states[(channel, index)] = value.to_bytes(size, "big", signed=value < 0)

    def output(self, channel: int, handle: str, value: int) -> None:
        self.outputs[(channel, self.fn(channel).output(handle))] = value

    def _state_size(self, channel: int, index: int) -> int:
        function = self.running.get(channel, 0)
        return self.state_sizes.get(function, {}).get(index, 1)

    def _state(self, channel: int, index: int, size: int | None = None) -> bytes:
        stored = self.states.get((channel, index))
        if size is None:
            size = self._state_size(channel, index) if stored is None else len(stored)
        return (stored or b"").rjust(size, b"\0")[-size:]

    def _value(self, channel: int, index: int, size: int) -> bytes:
        return self.values.get((channel, index), 0).to_bytes(size, "big")

    @property
    def sends(self) -> list[bytes]:
        return [data for pid, data in self.requests if pid == _epos.INPUTS]

    async def read_property(self, *args: object, **kwargs: object) -> bytes:
        raise AssertionError("no property reads")

    async def write_property(self, *args: object, **kwargs: object) -> bytes:
        raise AssertionError("no property writes")

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        assert object_index == 0
        assert data[0] == 0 and data[2] == len(data) - 3, data.hex(" ")
        self.requests.append((property_id, data))
        service, body = data[1], data[3:]
        if (property_id, service) in self.answers:
            return self.answers.pop((property_id, service))
        data = self._data(property_id, service, body)
        return bytes((service, len(data))) + data

    def _data(self, property_id: int, service: int, body: bytes) -> bytes:
        """The data of the answer to a request, after the channel it echoes (two zero
        bytes for one of several channels)."""
        channel = int.from_bytes(body[:2], "big")
        echo = body[:2]
        if property_id == _epos.DEVICE_INFO and service == 18:
            self.controls.append(body[2])
            return echo + bytes((1, self.session, 0, 0, 0))
        if property_id == _epos.DEVICE_INFO and service == 9:
            ids = (self.running.get(channel + k, 0xFFFF) for k in range(3))
            return echo + b"".join(i.to_bytes(2, "big") for i in ids)
        if property_id == _epos.PARAMETERS and service == 6:
            fn = self.fn(channel)
            return echo + b"".join(
                self._value(channel, i, fn.size(i)) for i in body[2:]
            )
        if property_id in (_epos.PARAMETERS, _epos.STATES) and service == 2:
            pairs = [
                (int.from_bytes(body[k : k + 2], "big"), body[k + 2])
                for k in range(0, len(body) - 1, 3)
            ]
            values = b"".join(
                self._value(c, i, self.fn(c).size(i))
                if property_id == _epos.PARAMETERS
                else self._state(c, i)
                for c, i in pairs
            )
            assert 2 + len(values) <= body[-1], data_error(body)
            return bytes(2) + values
        if property_id == _epos.PARAMETERS and service == 4:
            index, start, count = body[2:5]
            text = self.texts.get((channel, index), "").encode("cp1252")
            return echo + text[start : start + count].ljust(count, b"\0")
        if property_id == _epos.STATES and service == 1:
            index, wanted = body[2], body[3] - 2
            data = b""
            while len(data) < wanted:
                data += self._state(channel, index)
                index += 1
            return echo + data[:wanted]
        if property_id == _epos.OUTPUTS and service == 1:
            value = self.outputs.get((channel, body[2]), 0)
            return echo + value.to_bytes(body[3] - 2, "big")
        if property_id == _epos.INPUTS and service == 134:
            index, size = body[2], body[3]
            handle = self.fn(channel).input_at(index)
            self.sent.append(
                (channel, handle, int.from_bytes(body[4 : 4 + size], "big"))
            )
            return echo
        raise AssertionError(f"unexpected request {property_id} {body.hex(' ')}")


def data_error(body: bytes) -> str:
    return f"a request that allows too short an answer: {body.hex(' ')}"


def load(
    family: str,
    name: str,
    functions: Sequence[Fn],
    running: Mapping[int, int],
    channels: Mapping[int, Sequence[int]] | None = None,
) -> FakeEpos:
    """Keep a description of ``functions``, allowed on ``channels`` (each channel the
    function it runs by default), and a device that runs them on their channels."""
    allowed = {c: (f,) for c, f in running.items()} if channels is None else channels
    _epos.set_descriptions(description_files(family, name, functions, allowed))
    return FakeEpos(functions, running)


def assert_real(variable: str, family: str, name: str) -> None:
    """The channels of the test description ``name`` allow the functions the real one in
    the assembly that ``variable`` names allows, and those functions have the points of
    the real ones (outputs only their index: nothing asks whether an output is
    enabled)."""
    path = os.environ.get(variable)
    if not path:
        pytest.skip(f"{variable} does not name an assembly of ABB's i-bus Tool")
    test = _epos.description(family, name)
    assert test is not None
    _epos.load_descriptions(path)
    real = _epos.description(family, name)
    assert real is not None
    for channel, functions in test.channels.items():
        assert real.channels.get(channel) == functions, channel
    for fid in {f for functions in test.channels.values() for f in functions}:
        mine, theirs = test.functions[fid], real.functions[fid]
        for points, others in (
            (mine.inputs, theirs.inputs),
            (mine.parameters, theirs.parameters),
        ):
            assert {h: others.get(h) for h in points} == dict(points), hex(fid)
        outputs = {h: theirs.outputs[h].index for h in mine.outputs}
        assert outputs == {h: p.index for h, p in mine.outputs.items()}, hex(fid)
