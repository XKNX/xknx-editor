"""The Epos protocol and the device descriptions of the newer ABB actuators, against a device
that answers as such a device does, with descriptions built for the tests."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from xknxeditor.vendor.ibus import _epos
from xknxeditor.vendor.ibus._epos import (
    DISABLED,
    Epos,
    EposDevice,
    Logic,
    Term,
    compressed_energy,
    evaluate,
    float16,
    float32,
    from_percent,
    packed_date,
    percent,
    row_number,
    sint,
    thresholds,
)
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Action,
    Column,
    Edits,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Table,
)

FAMILY = "Extension.Test"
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


def numbered(handles: Iterable[str]) -> dict[str, int]:
    """Handles with the indexes 1, 2, ... in their order."""
    return {handle: index for index, handle in enumerate(handles, 1)}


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


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    _epos.clear_descriptions()
    yield
    _epos.clear_descriptions()


_SWITCH = Fn(
    0xE001,
    inputs=numbered(("AL_ON", "AL_GATED", "AL_OTHER", "AL_BROKEN")),
    outputs={"AL_STATUS": 1},
    parameters={
        "PID_ENABLE": (1, 1),
        "PID_TIME": (2, 2),
        "PID_USE_TEMPLATE": (3, 1),
        "PID_TEMPLATE_TIME": (4, 2),
        **{f"PID_{h}": (k, 1) for k, h in enumerate("ABCDEFGH", 5)},
        "PID_LONG": (13, 4),
    },
    texts={"PID_NAME": (14, 10)},
    conditions={
        "AL_GATED": "p1 c1 equal",
        "AL_OTHER": "p3.1 c0 notequal p1 not or",
        "AL_BROKEN": "equal",
    },
)


def _device(running: Mapping[int, int] | None = None) -> tuple[FakeEpos, Epos]:
    fake = load(
        FAMILY, "T_1_0", (_SWITCH,), running or {1: 0xE001, 2: 0xE001, 3: 0xE001}
    )
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    return fake, Epos(Bus(fake, interval=0), description)


def test_descriptions_are_parsed_from_the_resources() -> None:
    files = description_files(FAMILY, "T_1_0", (_SWITCH,), {1: (0xE001,), 2: ()})
    assert _epos.set_descriptions({**files, "Other.resource": b"x"}) == (FAMILY,)
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    assert description.channels == {1: (0xE001,), 2: ()}
    function = description.functions[0xE001]
    assert function.inputs["AL_ON"].index == 1
    assert function.inputs["AL_ON"].condition is None
    assert function.inputs["AL_GATED"].condition == (
        Term("parameter", 1),
        Term("constant", 1),
        Term("equal"),
    )
    assert function.inputs["AL_OTHER"].condition is not None
    assert function.inputs["AL_OTHER"].condition[0] == Term("parameter", 1, 3)
    assert function.outputs == {"AL_STATUS": _epos.Point(1)}
    assert function.parameters["PID_TIME"] == _epos.Point(2, 2)
    assert function.parameters["PID_LONG"].size == 4
    assert function.parameters["PID_NAME"] == _epos.Point(14, length=10)
    assert _epos.description(FAMILY, "T_1_0") is description
    assert _epos.description(FAMILY, "T_2_0") is None
    assert _epos.description("Extension.Missing", "T_1_0") is None


def test_descriptions_without_device_files_or_common_files_are_refused() -> None:
    files = description_files(FAMILY, "T_1_0", (_SWITCH,), {1: (0xE001,)})
    with pytest.raises(ValueError, match="No device descriptions"):
        _epos.set_descriptions(
            {k: v for k, v in files.items() if "Definitions" not in k}
        )
    with pytest.raises(ValueError, match=r"lack pairings\.xml"):
        _epos.set_descriptions({k: v for k, v in files.items() if "pairings" not in k})
    broken = dict(files)
    broken[f"{FAMILY}{_FILES}parameters.xml"] = b"<parameters"
    with pytest.raises(ValueError, match="Invalid description XML"):
        _epos.set_descriptions(broken)
    assert _epos.description(FAMILY, "T_1_0") is None


def test_an_invalid_device_description_is_an_error_when_used() -> None:
    files = description_files(FAMILY, "T_1_0", (_SWITCH,), {1: (0xE001,)})
    files[f"{FAMILY}{_FILES}DeviceDefinitions.T_1_0.xml"] = b"<nothing/>"
    _epos.set_descriptions(files)
    with pytest.raises(IbusError, match="T_1_0 is invalid"):
        _epos.description(FAMILY, "T_1_0")
    files[f"{FAMILY}{_FILES}DeviceDefinitions.T_1_0.xml"] = (
        b'<d><device><functions><function id="0xZZ"/></functions></device></d>'
    )
    _epos.set_descriptions(files)
    with pytest.raises(IbusError, match="Invalid number"):
        _epos.description(FAMILY, "T_1_0")


def test_new_descriptions_replace_the_parsed_ones() -> None:
    _device()
    assert _epos.description(FAMILY, "T_1_0") is not None
    other = Fn(0xE002, inputs={"AL_X": 1})
    _epos.set_descriptions(description_files(FAMILY, "T_1_0", (other,), {1: (0xE002,)}))
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    assert set(description.functions) == {0xE002}


def test_a_file_that_is_no_assembly_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "Extension.Sahs.dll"
    path.write_bytes(b"MZ but not really")
    with pytest.raises(ValueError, match="is not an assembly"):
        _epos.load_descriptions(path)


@pytest.mark.parametrize(
    ("variable", "family", "name"),
    [
        ("IBUS_SAHS_DLL", "Extension.Sahs", "S_2_1_0"),
        ("IBUS_NGFC_DLL", "Extension.NGFC", "S_230_2_4_1_0"),
    ],
)
def test_the_descriptions_of_an_installed_tool(
    variable: str, family: str, name: str
) -> None:
    path = os.environ.get(variable)
    if not path:
        pytest.skip(f"{variable} does not name an assembly of ABB's i-bus Tool")
    assert family in _epos.load_descriptions(path)
    description = _epos.description(family, name)
    assert description is not None
    assert description.functions


@pytest.mark.parametrize(
    ("terms", "result"),
    [
        (("p1", "c1", "equal"), True),
        (("p1", "c2", "equal"), False),
        (("p1", "c2", "notequal"), True),
        (("p1", "not"), False),
        (("p2", "not"), True),
        (("p1", "p2", "and"), False),
        (("p1", "p2", "or"), True),
        (("c0",), False),
    ],
)
def test_conditions(terms: tuple[str, ...], result: bool) -> None:
    def term(text: str) -> Term:
        if text.startswith("p"):
            return Term("parameter", int(text[1:]))
        if text.startswith("c"):
            return Term("constant", int(text[1:]))
        return Term(text)

    values = {1: 1, 2: 0}
    assert evaluate([term(t) for t in terms], lambda _, i: values[i]) is result


def test_malformed_conditions_are_errors() -> None:
    with pytest.raises(ValueError, match="Malformed"):
        evaluate([Term("and")], lambda _, i: 0)
    with pytest.raises(ValueError, match="Unsupported"):
        evaluate([Term("constant", 1), Term("xor")], lambda _, i: 0)
    with pytest.raises(ValueError, match="Malformed"):
        evaluate([], lambda _, i: 0)


async def test_sessions() -> None:
    fake, epos = _device()
    await epos.start()
    await epos.start(write=True)
    assert fake.requests[0] == (208, bytes((0, 18, 3, 0, 0, 1)))
    fake.session = 1
    await epos.start()
    with pytest.raises(IbusError, match="no write access"):
        await epos.start(write=True)
    fake.session = 0
    with pytest.raises(IbusError, match="refused a client session"):
        await epos.start()
    await epos.revoke()
    assert fake.requests[-1] == (208, bytes((0, 18, 3, 0, 0, 2)))
    assert fake.controls[-1] == 2


async def test_an_unexpected_answer_is_an_error() -> None:
    class Silent(FakeEpos):
        async def invoke_function_property(
            self, object_index: int, property_id: int, data: bytes
        ) -> bytes:
            return b""

    description = _device()[1].description
    epos = Epos(Bus(Silent([_SWITCH], {}), interval=0), description)
    with pytest.raises(
        IbusError, match="answered service 18 of property 208 with nothing"
    ):
        await epos.start()


async def test_the_functions_of_consecutive_channels_come_in_one_answer() -> None:
    fake, epos = _device({5: 0xE001, 6: 0xE001})
    assert await epos.function_id(5) == 0xE001
    assert await epos.function_id(6) == 0xE001
    assert await epos.function_id(7) == 0xFFFF
    assert fake.requests == [(208, bytes((0, 9, 3, 0, 5, _epos.FRAME)))]
    assert await epos.function(7) is None
    with pytest.raises(IbusError, match="Channel 7 of the device runs no function"):
        await epos.parameters(7, ("PID_ENABLE",))


async def test_parameters_are_read_in_lists_that_fit_a_frame() -> None:
    fake, epos = _device()
    fake.set(1, "PID_TIME", 0x1234)
    fake.set(1, "PID_LONG", 0x01020304)
    for k, handle in enumerate("ABCDEFGH"):
        fake.set(1, f"PID_{handle}", k)
    names = ["PID_TIME", "PID_LONG", *(f"PID_{h}" for h in "ABCDEFGH"), "PID_MISSING"]
    found = await epos.parameters(1, names)
    assert found["PID_TIME"] == 0x1234
    assert found["PID_LONG"] == 0x01020304
    assert [found[f"PID_{h}"] for h in "ABCDEFGH"] == list(range(8))
    assert "PID_MISSING" not in found
    lists = [data for pid, data in fake.requests if pid == 209]
    assert lists == [
        bytes((0, 6, 8, 0, 1, 2, 5, 6, 7, 8, 9)),
        bytes((0, 6, 6, 0, 1, 10, 11, 12, 13)),
    ]
    # Read values are kept.
    await epos.parameters(1, ("PID_TIME",))
    assert len([pid for pid, _ in fake.requests if pid == 209]) == 2


async def test_settings_take_shared_values_from_the_template_channel() -> None:
    fake, epos = _device()
    fake.set(1, "PID_TIME", 10)
    fake.set(2, "PID_TIME", 20)
    fake.set(2, "PID_USE_TEMPLATE", 1)
    fake.set(3, "PID_TEMPLATE_TIME", 30)
    fake.set(2, "PID_ENABLE", 1)
    names = {"TIME": "USE_TEMPLATE", "ENABLE": ""}
    assert await epos.settings(1, 3, "PID_", names) == {"TIME": 10, "ENABLE": 0}
    assert await epos.settings(2, 3, "PID_", names) == {"TIME": 30, "ENABLE": 1}


async def test_one_parameter_of_several_channels_in_frames() -> None:
    fake, epos = _device()
    fake.set(1, "PID_TIME", 1)
    fake.set(3, "PID_TIME", 3)
    requests = len(fake.requests)
    assert await epos.channel_parameters([1, 2, 3], "PID_TIME") == {1: 1, 2: 0, 3: 3}
    parts = [data for _, data in fake.requests[requests:] if data[1] == 2]
    assert parts == [
        bytes((0, 2, 7, 0, 1, 2, 0, 2, 2, 6)),
        bytes((0, 2, 4, 0, 3, 2, 4)),
    ]
    # The values read are kept for the channels.
    assert await epos.parameters(3, ("PID_TIME",)) == {"PID_TIME": 3}
    assert len(fake.requests) == requests + 3
    assert await epos.channel_parameters([], "PID_TIME") == {}
    with pytest.raises(IbusError, match="PID_NONE is not in the device description"):
        await epos.channel_parameters([1], "PID_NONE")


async def test_states() -> None:
    fake, epos = _device()
    fake.state_sizes[0xE001] = {7: 2, 9: 2, 10: 2}
    fake.state(1, 6, 1)
    fake.state(1, 7, 0x0203, 2)
    fake.state(1, 8, 4)
    fake.state(1, 9, 0x0506, 2)
    fake.state(1, 10, 0x0708, 2)
    values = await epos.states(1, 6, [1, 2, 1, 2, 2])
    assert values == [b"\x01", b"\x02\x03", b"\x04", b"\x05\x06", b"\x07\x08"]
    assert [d for p, d in fake.requests if p == 227] == [
        bytes((0, 1, 4, 0, 1, 6, 8)),
        bytes((0, 1, 4, 0, 1, 10, 4)),
    ]
    assert await epos.state(1, 7, 2) == b"\x02\x03"
    with pytest.raises(ValueError, match="too long"):
        await epos.state(1, 1, 8)
    assert await epos.channel_states([], 1) == {}
    fake.state(2, 3, 9)
    assert await epos.channel_states([1, 2], 3) == {1: b"\x00", 2: b"\x09"}
    # One request when it fits a frame: one byte more per channel is allowed.
    assert fake.requests[-1] == (227, bytes((0, 2, 7, 0, 1, 3, 0, 2, 3, 6)))


async def test_several_channels_are_read_in_parts_that_fit_a_frame() -> None:
    fake, epos = _device()
    fake.state(3, 3, 7)
    fake.state_sizes[0xE001] = {5: 4}
    start = len(fake.requests)
    assert await epos.channel_states([1, 2, 3], 3) == {
        1: b"\x00",
        2: b"\x00",
        3: b"\x07",
    }
    assert await epos.channel_states([1, 2], 5, 4) == {1: bytes(4), 2: bytes(4)}
    assert await epos.channel_parameters([1, 2], "PID_ENABLE") == {1: 0, 2: 0}
    assert [d for _, d in fake.requests[start:] if d[1] == 2] == [
        bytes((0, 2, 7, 0, 1, 3, 0, 2, 3, 4)),
        bytes((0, 2, 4, 0, 3, 3, 3)),
        bytes((0, 2, 4, 0, 1, 5, 6)),
        bytes((0, 2, 4, 0, 2, 5, 6)),
        bytes((0, 2, 7, 0, 1, 1, 0, 2, 1, 4)),
    ]


async def test_one_parameter_of_channels_of_different_functions_is_an_error() -> None:
    other = Fn(0xE002, parameters={"PID_ENABLE": (1, 1)})
    fake = load(FAMILY, "T_1_0", (_SWITCH, other), {1: 0xE001, 2: 0xE002})
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    epos = Epos(Bus(fake, interval=0), description)
    with pytest.raises(IbusError, match="different functions"):
        await epos.channel_parameters([1, 2], "PID_ENABLE")
    assert [p for p, _ in fake.requests] == [208]


async def test_outputs_and_texts() -> None:
    fake, epos = _device()
    fake.output(1, "AL_STATUS", 1)
    assert await epos.output(1, "AL_STATUS") == b"\x01"
    assert fake.requests[-1] == (223, bytes((0, 1, 4, 0, 1, 1, 3)))
    with pytest.raises(IbusError, match="Output AL_NONE"):
        await epos.output(1, "AL_NONE")
    fake.set(1, "PID_NAME", "Hall\x04 East")
    assert await epos.text(1, "PID_NAME") == "Hall East"
    assert [d for p, d in fake.requests if p == 209 and d[1] == 4] == [
        bytes((0, 4, 5, 0, 1, 14, 0, 7)),
        bytes((0, 4, 5, 0, 1, 14, 7, 3)),
    ]
    with pytest.raises(IbusError, match="Text PID_TIME"):
        await epos.text(1, "PID_TIME")


async def test_inputs_disabled_by_the_parameters_are_refused() -> None:
    fake, epos = _device()
    assert await epos.enabled(1, "AL_ON")
    assert not await epos.enabled(1, "AL_GATED")
    with pytest.raises(IbusError, match=DISABLED):
        await epos.send(1, "AL_GATED", 1)
    assert fake.sends == []
    await epos.send(1, "AL_GATED", 1, gated=False)
    assert fake.sent == [(1, "AL_GATED", 1)]
    assert fake.sends == [bytes((0, 134, 5, 0, 1, 2, 1, 1))]
    # A malformed condition disables its input.
    assert not await epos.enabled(1, "AL_BROKEN")
    with pytest.raises(IbusError, match="Input AL_NONE"):
        await epos.send(1, "AL_NONE", 1)


async def test_conditions_read_the_parameters_they_need() -> None:
    fake, epos = _device()
    fake.set(2, "PID_ENABLE", 1)
    # Parameter 1 of channel 3 is 0 and parameter 1 of channel 2 is 1: disabled.
    assert not await epos.enabled(2, "AL_OTHER")
    fake2, epos2 = _device()
    fake2.set(3, "PID_ENABLE", 1)
    fake2.set(2, "PID_ENABLE", 1)
    assert await epos2.enabled(2, "AL_OTHER")
    await epos2.send(2, "AL_OTHER", 0x0102, 2)
    assert fake2.sends[-1] == bytes((0, 134, 6, 0, 2, 3, 2, 1, 2))


def test_numbers() -> None:
    assert sint(b"\xff\x9c") == -100
    assert compressed_energy(0x0801) == 2 / 100000
    assert compressed_energy(0x7FF) == 2047 / 100000
    assert packed_date(b"\xff\xff\xff\xff") is None
    assert packed_date(bytes(4)) is None
    assert packed_date(b"\x01") is None
    word = 5 << 26 | 3 << 22 | 17 << 17 | 30 << 11 | 15 << 5 | 8
    assert packed_date(word.to_bytes(4, "big")) == "17.3.2025 / 08:15:30"
    assert percent(510, 1020) == 50
    assert percent(5, 1020) == 0
    assert percent(6, 1020) == 1
    assert from_percent(50) == 127
    assert from_percent(100) == 255
    assert float16(0) == 0
    assert float16(2047) == 0x07FF
    assert float16(2100) == 0x0800 | 1050
    assert float16(-100) == 0x8000 | (-100 & 0x7FF)
    assert float16(70000000) == 0x7FFF
    assert float32(1.5) == 0x3FC00000


@pytest.mark.parametrize(
    ("row", "number"), [("0", 0), ("3", 3), ("01", None), ("4", None), (None, None)]
)
def test_row_numbers(row: str | None, number: int | None) -> None:
    if number is None:
        with pytest.raises(ValueError, match="Unknown output"):
            row_number(row, 0, 3, "output")
    else:
        assert row_number(row, 0, 3, "output") == number


def test_threshold_types() -> None:
    plain, wind = thresholds(wind=False), thresholds(wind=True)
    assert 12 not in plain
    assert [plain[k].suffix for k in (1, 5, 6, 11)] == [0, 4, 5, 10]
    assert [wind[k].suffix for k in (1, 5, 6, 11, 12)] == [0, 4, 6, 11, 5]
    assert plain[1].encode(50) == (128, 1)
    assert plain[1].decode((128).to_bytes(4, "big")) == 50
    assert plain[3].encode(1000) == (1000, 2)
    assert plain[4].encode(21.5) == (float16(2150), 2)
    # A negative value comes as FF FF and the complement of its magnitude.
    assert plain[4].decode(bytes.fromhex("ffffff05")) == -2.5
    assert plain[4].decode(bytes.fromhex("fffffdd9")) == -5.5
    assert plain[4].decode(bytes.fromhex("0000ff05")) == 652.85
    assert plain[5].decode(bytes.fromhex("ffffff05")) == 42949670.45
    assert wind[12].encode(12) == (float16(1200), 2)
    assert plain[7].encode(2.5) == (float32(2.5), 4)
    assert plain[7].decode((2500).to_bytes(4, "big")) == 2.5
    assert plain[10].encode(70000) == (70000, 4)
    assert plain[10].decode((70000).to_bytes(4, "big")) == 70000


_LOGIC = Fn(
    0xE004,
    inputs=numbered(
        f"AL_TLOGIC_{n}"
        for n in (
            "LOGIC_A",
            "LOGIC_B",
            "LOGIC_A_1",
            "THRESHOLD",
            "THRESHOLD_3",
            "THRESHOLD_UPPERLIMIT_3",
            "THRESHOLD_LOWERLIMIT_3",
        )
    ),
    outputs=numbered(
        f"AL_TLOGIC_{n}" for n in ("STATUS_LOGIC", "STATUS_LOGIC_1", "STATUS_THRESHOLD")
    ),
    parameters={
        f"PID_TLOGIC_{n}": (k, 1)
        for k, n in enumerate(
            (
                "FUNCTION_LOGIC",
                "INVERT",
                "THRESHOLD_TYPE",
                "CHANGE_THRESHOLD_IBUS_TOOL",
            ),
            1,
        )
    },
)


def _logic() -> tuple[FakeEpos, Epos, Logic]:
    fake = load(FAMILY, "L_1_0", (_LOGIC,), {4: 0xE004, 5: 0xE004})
    description = _epos.description(FAMILY, "L_1_0")
    assert description is not None
    epos = Epos(Bus(fake, interval=0), description)
    return fake, epos, Logic("TLOGIC", 4, 2, thresholds(wind=False))


async def test_logic_gates() -> None:
    fake, epos, logic = _logic()
    fake.set(4, "PID_TLOGIC_FUNCTION_LOGIC", 1)
    fake.set(4, "PID_TLOGIC_INVERT", 1)
    fake.set(5, "PID_TLOGIC_FUNCTION_LOGIC", 6)
    fake.output(4, "AL_TLOGIC_STATUS_LOGIC", 1)
    state = await logic.read(epos, None)
    assert [(r.key, r.cells["function"]) for r in state.rows["channels"]] == [
        ("1", _epos.LOGIC_FUNCTIONS[1]),
        ("2", _epos.LOGIC_FUNCTIONS[6]),
    ]
    assert state.values["logic"] == {
        "function": _epos.LOGIC_FUNCTIONS[1],
        "result": _epos.ON,
        "negated": True,
    }
    inverter = await logic.read(epos, 2)
    assert inverter.values["logic"]["result"] == _epos.OFF
    await logic.run(epos, "input_b", 1, {"value": True})
    await logic.run(epos, "inverter_input", 2, {"value": False})
    assert fake.sent == [(4, "AL_TLOGIC_LOGIC_B", 1), (5, "AL_TLOGIC_LOGIC_A_1", 0)]
    with pytest.raises(IbusError, match="does not have this input"):
        await logic.run(epos, "inverter_input", 1, {"value": True})
    with pytest.raises(IbusError, match="no threshold"):
        await logic.run(epos, "threshold_input", 1, {"value": 1.0})
    with pytest.raises(ValueError):
        await logic.read(epos, 3)


async def test_logic_thresholds() -> None:
    fake, epos, logic = _logic()
    fake.set(4, "PID_TLOGIC_FUNCTION_LOGIC", 5)
    fake.set(4, "PID_TLOGIC_THRESHOLD_TYPE", 4)
    fake.states[(4, 1)] = bytes.fromhex("ffffff05")
    fake.state(4, 2, 2500, 4)
    state = await logic.read(epos, 1)
    assert state.values["logic"] == {
        "function": _epos.LOGIC_FUNCTIONS[5],
        "result": _epos.OFF,
        "type": _epos.THRESHOLD_LABELS[2],
        "unit": "°C",
        "upper": 25.0,
        "lower": -2.5,
    }
    await logic.run(epos, "threshold_input", 1, {"value": 21.5})
    assert fake.sends[-1] == bytes((0, 134, 6, 0, 4, 5, 2)) + float16(2150).to_bytes(
        2, "big"
    )
    with pytest.raises(IbusError, match=DISABLED):
        await logic.run(epos, "upper_threshold", 1, {"value": 30.0})
    fake.set(4, "PID_TLOGIC_CHANGE_THRESHOLD_IBUS_TOOL", 1)
    epos = Epos(epos.bus, epos.description)
    with pytest.raises(ValueError, match="must not be below"):
        await logic.run(epos, "upper_threshold", 1, {"value": -5.0})
    with pytest.raises(ValueError, match="between -100 and 250"):
        await logic.run(epos, "lower_threshold", 1, {"value": -150.0})
    await logic.run(epos, "upper_threshold", 1, {"value": 30.0})
    assert fake.sent[-1] == (4, "AL_TLOGIC_THRESHOLD_UPPERLIMIT_3", float16(3000))


def test_examples_of_the_modules_resolve_every_action() -> None:
    from xknxeditor.vendor.ibus import ngfc, sahs

    for module in (sahs, ngfc):
        for example in module.examples():
            for page in example.pages():
                assert example.page(page.key) is page
                for action in page.actions:
                    assert page.action(action.key) == (action, None)
                for block in page.blocks:
                    if not isinstance(block, Table):
                        continue
                    for action in (*block.actions, *filter(None, (block.apply,))):
                        assert page.action(action.key) == (action, block)


async def test_devices_without_descriptions_show_a_note() -> None:
    from xknxeditor.vendor.ibus import ngfc, sahs

    for module in (sahs, ngfc):
        example = module.examples()[0]
        bus = Bus(FakeEpos([], {}), interval=0)
        state = await example.read(bus, "status", 0)
        assert state == PageState(notes=[module.DESCRIPTIONS_NEEDED])
        with pytest.raises(IbusError, match="device descriptions"):
            await example.run(bus, "status", "revoke", 0, {})
        with pytest.raises(ValueError):
            await example.read(bus, "logic", 0, item=99)


@pytest.mark.parametrize(
    ("pid", "service", "answer"),
    [
        # A state of another channel.
        (227, 1, bytes((1, 3, 0, 2, 1))),
        # A declared length that is not the answer's.
        (227, 1, bytes((1, 9, 0, 1, 1))),
        # More data than asked for.
        (227, 1, bytes((1, 4, 0, 1, 1, 2))),
        # Another service.
        (227, 1, bytes((2, 3, 0, 1, 1))),
        (227, 1, b""),
    ],
)
async def test_an_invalid_state_is_an_error(
    pid: int, service: int, answer: bytes
) -> None:
    fake, epos = _device()
    fake.answers[(pid, service)] = answer
    with pytest.raises(IbusError, match="answered service 1 of property 227"):
        await epos.state(1, 3)


@pytest.mark.parametrize(
    "answer",
    [
        bytes((18, 6, 0, 0, 1, 2, 0, 0)),
        bytes((18, 7, 0, 1, 1, 2, 0, 0, 0)),
        bytes((18, 8, 0, 0, 1, 2, 0, 0, 0, 0)),
    ],
)
async def test_an_invalid_session_answer_grants_nothing(answer: bytes) -> None:
    fake, epos = _device()
    fake.answers[(208, 18)] = answer
    with pytest.raises(IbusError, match="answered service 18"):
        await epos.start(write=True)


async def test_invalid_answers_of_functions_texts_and_lists_are_errors() -> None:
    fake, epos = _device()
    fake.answers[(208, 9)] = bytes((9, 5, 0, 1, 0xE0, 0x01, 0xE0))
    with pytest.raises(IbusError, match="answered service 9"):
        await epos.function_id(1)
    fake.answers[(208, 9)] = bytes((9, 2, 0, 1))
    with pytest.raises(IbusError, match="answered service 9"):
        await epos.function_id(1)
    fake.set(1, "PID_NAME", "Hall")
    fake.answers[(209, 4)] = bytes((4, 2, 0, 1))
    with pytest.raises(IbusError, match="answered service 4"):
        await epos.text(1, "PID_NAME")
    fake.answers[(209, 6)] = bytes((6, 3, 0, 1, 1))
    with pytest.raises(IbusError, match="answered service 6"):
        await epos.parameters(1, ("PID_ENABLE", "PID_TIME"))
    fake.answers[(227, 2)] = bytes((2, 3, 0, 0, 1))
    with pytest.raises(IbusError, match="answered service 2"):
        await epos.channel_states([1, 2], 3)


async def test_a_function_the_description_does_not_have_on_a_channel_is_an_error() -> (
    None
):
    fake = load(FAMILY, "T_1_0", (_SWITCH,), {1: 0xE001}, {1: (0xE001,), 2: ()})
    fake.running[2] = 0xE001
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    epos = Epos(Bus(fake, interval=0), description)
    with pytest.raises(IbusError, match="function 0xe001 on channel 2"):
        await epos.function_id(1)


def _condition(element: str) -> tuple[Term, ...] | None:
    files = description_files(
        FAMILY,
        "T_1_0",
        (Fn(0xE001, inputs={"AL_ON": 1}, conditions={"AL_ON": element}),),
        {1: (0xE001,)},
    )
    _epos.set_descriptions(files)
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    return description.functions[0xE001].inputs["AL_ON"].condition


@pytest.mark.parametrize(
    "element",
    [
        "<operandUnsignedByte/>",
        "c256",
        "<operandParameterValueUnsigned/>",
        "p1 <operandChannelParameterValueUnsigned/> equal",
    ],
)
def test_a_condition_with_missing_or_invalid_values_is_malformed(
    element: str,
) -> None:
    condition = _condition(element)
    assert condition is not None
    with pytest.raises(ValueError, match=r"[Mm]alformed"):
        evaluate(condition, lambda _, i: 1)


def test_a_condition_must_leave_one_value() -> None:
    with pytest.raises(ValueError, match="Malformed"):
        evaluate([Term("constant", 1), Term("constant", 1)], lambda _, i: 0)


def test_an_unresolved_dependency_leaves_the_input_enabled() -> None:
    files = description_files(
        FAMILY,
        "T_1_0",
        (Fn(0xE001, inputs={"AL_ON": 1}, conditions={"AL_ON": "c0"}),),
        {1: (0xE001,)},
    )
    key = f"{FAMILY}{_FILES}DeviceDefinitions.T_1_0.xml"
    files[key] = files[key].replace(b'dependencyIndex="1"', b'dependencyIndex="9"')
    _epos.set_descriptions(files)
    description = _epos.description(FAMILY, "T_1_0")
    assert description is not None
    assert description.functions[0xE001].inputs["AL_ON"].condition is None


async def test_an_unused_logic_channel() -> None:
    fake = load(FAMILY, "L_1_0", (_LOGIC,), {4: 0xE004}, {4: (0xE004,), 5: (0xE004,)})
    description = _epos.description(FAMILY, "L_1_0")
    assert description is not None
    epos = Epos(Bus(fake, interval=0), description)
    logic = Logic("TLOGIC", 4, 2, thresholds(wind=False))
    fake.set(4, "PID_TLOGIC_FUNCTION_LOGIC", 2)
    state = await logic.read(epos, 2)
    assert state.notes == [_epos.UNUSED_LOGIC]
    assert [r.cells["function"] for r in state.rows["channels"]] == [
        _epos.LOGIC_FUNCTIONS[2],
        _epos.NONE,
    ]
    # Only the channel running the logic is asked for its function.
    assert [d for p, d in fake.requests if p == 209] == [bytes((0, 2, 4, 0, 4, 1, 3))]
    assert (await logic.read(epos, 1)).values["logic"]["function"] == (
        _epos.LOGIC_FUNCTIONS[2]
    )
    with pytest.raises(IbusError, match="runs no logic"):
        await logic.run(epos, "input_a", 2, {"value": True})
    assert fake.sent == []


_PROBE_PAGE = Page(
    "probe",
    "Probe",
    (
        Table(
            "rows",
            "Rows",
            (Column("value", "Value", edit=Param("value", "Value", maximum=10)),),
            (Action("pick", "Pick"),),
            Action("apply", "Apply"),
        ),
    ),
    (Action("go", "Go"), Action("write", "Write"), Action("revoke", "Revoke")),
)


class _Probe(EposDevice):
    """A device whose page reads a state and whose actions record what they got."""

    family = FAMILY
    needed = Label("Needed")

    def __init__(self) -> None:
        super().__init__(Product("Probe", ("A",)), 0x10, "T_1_0")
        self.ran: list[tuple[str | None, Edits]] = []
        self.wait = False

    def pages(self) -> tuple[Page, ...]:
        return (_PROBE_PAGE,)

    async def show(
        self, epos: Epos, page: str, channel: int, item: ParamValue | None
    ) -> PageState:
        await epos.state(1, 3)
        if self.wait:
            await asyncio.Event().wait()
        return PageState()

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
        self.ran.append((row, edits))
        if action == "revoke":
            await epos.revoke()
        elif action == "write":
            await epos.start(write=True)
            await epos.send(1, "AL_ON", 1)
            return await self.show(epos, page, channel, item)
        return None


def _probe() -> tuple[_Probe, FakeEpos, Bus]:
    fake = _device()[0]
    return _Probe(), fake, Bus(fake, interval=0)


async def test_a_page_read_ends_its_session() -> None:
    probe, fake, bus = _probe()
    assert await probe.read(bus, "probe", 0) == PageState()
    assert fake.controls == [1, 0]
    assert fake.requests[-1] == (208, bytes((0, 18, 3, 0, 0, 0)))


async def test_the_session_ends_when_a_read_fails() -> None:
    probe, fake, bus = _probe()
    fake.answers[(227, 1)] = b""
    with pytest.raises(IbusError, match="answered service 1"):
        await probe.read(bus, "probe", 0)
    assert fake.controls == [1, 0]


async def test_a_failing_stop_does_not_hide_the_error() -> None:
    class Failing(FakeEpos):
        async def invoke_function_property(
            self, object_index: int, property_id: int, data: bytes
        ) -> bytes:
            if data[1] == 18 and data[-1] == 0:
                raise IbusError("stop failed")
            return await super().invoke_function_property(
                object_index, property_id, data
            )

    probe = _Probe()
    fake = Failing([_SWITCH], {1: 0xE001})
    _device()
    fake.answers[(227, 1)] = b""
    with pytest.raises(IbusError, match="answered service 1"):
        await probe.read(Bus(fake, interval=0), "probe", 0)
    with pytest.raises(IbusError, match="stop failed"):
        await probe.read(Bus(fake, interval=0), "probe", 0)


async def test_the_session_ends_when_a_read_is_cancelled() -> None:
    probe, fake, bus = _probe()
    probe.wait = True
    task = asyncio.create_task(probe.read(bus, "probe", 0))
    while not any(p == 227 for p, _ in fake.requests):
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.controls == [1, 0]


async def test_an_action_ends_its_session_also_without_write_access() -> None:
    probe, fake, bus = _probe()
    state = await probe.run(bus, "probe", "write", 0, {})
    assert state == PageState()
    assert fake.controls == [1, 0]
    assert fake.sent == [(1, "AL_ON", 1)]
    fake.session = 1
    with pytest.raises(IbusError, match="no write access"):
        await probe.run(bus, "probe", "write", 0, {})
    assert fake.controls == [1, 0, 1, 0]
    assert fake.sent == [(1, "AL_ON", 1)]


async def test_a_revoke_ends_the_session_itself() -> None:
    probe, fake, bus = _probe()
    assert await probe.run(bus, "probe", "revoke", 0, {}) is None
    assert fake.controls == [2]


@pytest.mark.parametrize(
    ("action", "row", "edits", "error"),
    [
        ("go", "0", None, "takes no row"),
        ("go", None, {"1": {"value": 1}}, "takes no edits"),
        ("pick", None, None, "needs a row"),
        ("pick", "1", {"1": {"value": 1}}, "takes no edits"),
        ("apply", "1", {"1": {"value": 1}}, "takes no row"),
        ("apply", None, None, "Nothing to apply"),
        ("apply", None, {"1": {}}, "Nothing to apply"),
        ("apply", None, {"1": {"other": 1}}, "Unknown column other"),
        ("apply", None, {"1": {"value": "5"}}, "must be a number"),
        ("apply", None, {"1": {"value": 11}}, "between 0 and 10"),
    ],
)
async def test_actions_are_checked_before_the_device_is_asked(
    action: str, row: str | None, edits: Edits | None, error: str
) -> None:
    probe, fake, bus = _probe()
    with pytest.raises(ValueError, match=error):
        await probe.run(bus, "probe", action, 0, {}, row=row, edits=edits)
    assert fake.requests == []
    assert probe.ran == []


async def test_actions_get_their_row_and_the_checked_edits() -> None:
    probe, _, bus = _probe()
    await probe.run(bus, "probe", "pick", 0, {}, row="2")
    await probe.run(bus, "probe", "apply", 0, {}, edits={"1": {"value": 3.0}})
    assert probe.ran == [("2", {}), (None, {"1": {"value": 3}})]
