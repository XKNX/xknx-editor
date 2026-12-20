"""The requests of the ABB DALI gateways DG/S 1.1, DG/S 1.16.1 and DGN/S 1.16.1 against a
gateway that answers them in its parameter property."""

from __future__ import annotations

import pytest

from xknxeditor.vendor.ibus import parse_application
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.dali import DaliDevice
from xknxeditor.vendor.ibus.dali_legacy import (
    LegacyDevice,
    LegacyGateway,
    device,
    ecu_version,
    examples,
)
from xknxeditor.vendor.ibus.model import Device, IbusError, Label, Table


def _mask(ecgs: set[int]) -> bytes:
    octets = bytearray(8)
    for ecg in ecgs:
        octets[ecg // 8] |= 0x80 >> (ecg % 8)
    return bytes(octets)


class FakeGateway:
    """Takes the parameters of a request in property 202 and carries it out when its
    command byte is written into property 201; property 202 then holds the answer. A
    request written whole into property 201 is answered there, as by the DG/S x.64."""

    def __init__(self, ecgs: set[int], groups: dict[int, set[int]] | None = None):
        self.ecgs = ecgs
        self.groups = {g: set(m) for g, m in (groups or {}).items()}
        self.monitored = set(ecgs)
        self.lamp_failures: set[int] = set()
        self.ecg_failures: set[int] = set()
        self.on: set[int] = set()
        self.conflicts: set[int] = set()
        self.emergency: set[int] = set()
        # Configurations, levels and states by group; converter values by kind and ECG.
        self.configs: dict[int, int] = {}
        self.levels: dict[int, int] = {}
        self.statuses: dict[int, int] = {}
        self.converters: dict[tuple[int, int], bytes] = {}
        self.properties: dict[int, bytes] = {}
        self.ecu = b""
        self.refused: set[bytes] = set()
        self.params = b""
        self.content = bytes(9)
        self.answer = bytes(10)
        self.requests: list[bytes] = []
        self.writes: list[tuple[int, bytes]] = []
        self.state_reads = 0
        self.busy_reads = 0
        self.other_output = False

    def _respond(self, request: bytes) -> None:
        command, output = request[0], request[1] if len(request) > 1 else 0
        lists = {2: self.ecgs, 3: self.lamp_failures, 4: self.ecg_failures}
        lists |= {5: self.monitored, 134: self.on, 137: self.conflicts}
        if command in lists:
            self.content = bytes((output,)) + _mask(lists[command])
        elif command == 7 and request[2] == 135:
            members = self.groups.get(request[4], set())
            self.content = bytes((request[4] << 4 | output,)) + _mask(members)
        elif command == 7 and request[2] in (139, 140, 141):
            self._segment(output, request[2], request[3])
        elif command in (10, 11):
            members = self.groups.setdefault(request[4], set())
            (members.add if command == 10 else members.discard)(request[3])

    def _respond_whole(self, request: bytes) -> None:
        if request[0] == 7 and request[2] == 220:
            self.answer = bytes((220, request[1])) + _mask(self.emergency)
        elif request[0] == 7:
            kind, item = request[2], request[3]
            # A test result tells its converter.
            values = self.converters.get((kind, item), bytes((item,)) * (kind == 224))
            self.answer = bytes((kind, request[1], item)) + values.ljust(7, b"\0")
        else:
            if request[:2] == bytes((8, 232)):
                # A test is pending until it is stopped.
                ecg, test = request[3], request[4]
                self.converters[(223, ecg)] = bytes((0x08 | test if test else 0,))
            self.answer = bytes((128,)) + bytes(9)

    def _segment(self, output: int, kind: int, segment: int) -> None:
        source = {139: self.levels, 140: self.configs, 141: self.statuses}[kind]
        values = bytes(source.get(segment + i, 0) for i in range(8))
        # Levels give their first group, states and configurations their segment.
        headers = {139: segment << 4, 141: 0x80 if segment else 0, 140: 0}
        header = headers[kind]
        output = 1 - output if self.other_output else output
        self.content = bytes((header | output,)) + values

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        assert (object_index, count, start_index, verify) == (5, len(data), 1, False)
        assert property_id in (201, 202)
        self.writes.append((property_id, data))
        if property_id == 202:
            self.params = data
            return data
        if len(data) > 1:
            self.requests.append(data)
            if data in self.refused:
                return b""
            self._respond_whole(data)
            return data
        request = data + self.params
        self.requests.append(request)
        if request in self.refused:
            return b""
        self._respond(request)
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert start_index == 1
        if object_index == 0:
            assert (property_id, count) == (9, 9)
            return self.ecu
        assert object_index == 5
        if property_id == 201 and count == 10:
            return self.answer
        if property_id == 201:
            assert count == 1
            self.state_reads += 1
            if self.busy_reads:
                self.busy_reads -= 1
                return bytes((125,))
            return bytes((128,))
        if property_id == 202:
            assert count == 9
            return self.content
        return self.properties.get(property_id, b"")[:count]

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")


def _device_for(app_id: str) -> Device | None:
    parsed = parse_application(app_id)
    return None if parsed is None else device(*parsed)


def _legacy(app_id: str) -> LegacyDevice:
    found = _device_for(app_id)
    assert isinstance(found, LegacyDevice)
    return found


_DGS_1_1 = "M-0002_A-A019-11-0000"
_DGS_1_16 = "M-0002_A-A057-13-0000"
_DGNS = "M-0002_A-A076-11-0000"


def _bus(fake: FakeGateway) -> Bus:
    return Bus(fake, interval=0)


def _commands(fake: FakeGateway) -> list[bytes]:
    """The requests that are no reads."""
    return [r for r in fake.requests if r[0] not in (2, 3, 4, 5, 7, 134, 137)]


def _actions(found: DaliDevice, page: str) -> set[str]:
    page_found = found.page(page)
    return {a.key for a in page_found.actions} | {
        a.key
        for block in page_found.blocks
        if isinstance(block, Table)
        for a in (*block.actions, *((block.apply,) if block.apply else ()))
    }


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._RESOLVE_PAUSE", 0)
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._ADDRESSING_PAUSE", 0)
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._ADDRESSING_INTERVAL", 0.001)
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali_legacy._INTERVAL", 0)
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali_legacy._ADDRESSING_INTERVAL", 0)


@pytest.mark.parametrize(
    ("app_id", "name", "channels", "groups"),
    [
        (_DGS_1_1, "DG/S 1.1", ("A", "B"), 0),
        ("M-0007_A-A019-11-0000", "DG/S 1.1", ("A", "B"), 0),
        (_DGS_1_16, "DG/S 1.16.1", (), 16),
        ("M-0007_A-A057-13-0000", "DG/S 1.16.1", (), 16),
        (_DGNS, "DGN/S 1.16.1", (), 16),
        ("M-0007_A-A076-10-0000", "DGN/S 1.16.1", (), 16),
    ],
)
def test_applications(
    app_id: str, name: str, channels: tuple[str, ...], groups: int
) -> None:
    found = _legacy(app_id)
    assert found.product.name == name and found.channels == channels
    assert found.features.groups == groups and found.object_index == 5
    assert not found.capabilities.modes and not found.capabilities.select_request


@pytest.mark.parametrize(
    "app_id",
    [
        # Theben and Simon Electric use the application number for other devices.
        "M-0048_A-A057-13-0000",
        "M-0242_A-A057-10-0000",
        "M-002C_A-A019-11-0000",
        "M-0002_A-A0AA-10-0000",
    ],
)
def test_other_applications(app_id: str) -> None:
    assert _device_for(app_id) is None


def test_examples_have_consistent_pages() -> None:
    found = examples()
    assert [d.product.name for d in found] == [
        "DG/S 1.1",
        "DG/S 1.16.1",
        "DGN/S 1.16.1",
    ]
    for example in found:
        assert isinstance(example, DaliDevice)
        handlers = example._handlers  # type: ignore[reportPrivateUsage]
        for page in example.pages():
            for key in _actions(example, page.key):
                page.action(key)
                assert key in handlers, (example.product.name, page.key, key)


@pytest.mark.parametrize(
    ("app_id", "pages"),
    [
        (_DGS_1_1, ["dali", "general"]),
        (_DGS_1_16, ["dali", "general", "overview"]),
        (_DGNS, ["dali", "general", "overview", "emergency"]),
    ],
)
def test_pages(app_id: str, pages: list[str]) -> None:
    assert [p.key for p in _legacy(app_id).pages()] == pages


def test_actions() -> None:
    old = _actions(_legacy(_DGS_1_1), "dali")
    assert old == {"identify_ecg", "swap", "end_identification", "detect"}
    groups = _actions(_legacy(_DGS_1_16), "dali")
    assert {"add_to_group", "remove_from_group", "use_device_values"} <= groups
    assert {"reset_all", "start_addressing", "clear_all", "identify_group"} <= groups
    assert not {"assign", "clear_monitoring", "acknowledge_faults"} & groups
    emergency = _legacy(_DGNS)
    assert "assign" in _actions(emergency, "dali")
    assert "add_to_group" not in _actions(emergency, "dali")
    assert _actions(emergency, "emergency") == {
        "start_test",
        "stop_test",
        "set_emergency_level",
    }
    (test,) = emergency.page("emergency").action("start_test")[0].params
    assert [c.value for c in test.choices] == [1, 3, 2, 4]
    overview = _actions(_legacy(_DGS_1_16), "overview")
    assert overview == {"switch_on_group", "switch_off_group", "set_group_level"}
    # The old gateways write no report.
    for app_id in (_DGS_1_1, _DGS_1_16, _DGNS):
        assert "save_report" not in _actions(_legacy(app_id), "general")


async def test_a_request_writes_its_parameters_first_and_reads_its_answer() -> None:
    fake = FakeGateway({0, 9})
    gateway = _legacy(_DGS_1_1).gateway(_bus(fake), 1)
    assert isinstance(gateway, LegacyGateway)
    assert await gateway.mask(2, 130) == {0, 9}
    assert fake.writes == [(202, bytes((1,))), (201, bytes((2,)))]
    assert fake.state_reads == 1


async def test_general_page() -> None:
    fake = FakeGateway({0, 1, 9})
    fake.lamp_failures = {1}
    fake.conflicts = {9, 20}
    fake.ecu = bytes((1, 2, 3, 4, 0, 0, 0, 0, 0))
    fake.properties = {219: bytes((0x10,)), 220: bytes((1,))}
    state = await _legacy(_DGS_1_16).read(_bus(fake), "general", 0)
    assert state.values["output"] == {
        "ecgs": 3,
        "monitored": 3,
        "lamp_failures": 1,
        "ecg_failures": 0,
        "conflict": True,
    }
    assert state.values["gateway"] == {
        "ecu": "ECU3.4 v1.2",
        "automatic_addressing": True,
        "automatic_group": True,
    }
    old = await _legacy(_DGS_1_1).read(_bus(FakeGateway(set())), "general", 1)
    assert old.values["gateway"] == {"ecu": None}
    assert "conflict" not in old.values["output"]
    assert ecu_version(bytes((1, 6, 2, 0))) == "ECU2.0 v1.6"


async def test_dali_page() -> None:
    fake = FakeGateway({0, 1, 63}, {0: {0, 1}, 3: {1}})
    fake.on = {1}
    fake.conflicts = {63}
    fake.ecg_failures = {63}
    fake.properties = {203: b"Hall\0", 206: b" Desk \0"}
    state = await _legacy(_DGS_1_16).read(_bus(fake), "dali", 0)
    rows = {r.key: r.cells for r in state.rows["ecgs"]}
    assert rows["1"] == {
        "groups": "1, 4",
        "present": True,
        "on": True,
        "lamp_failure": False,
        "ecg_failure": False,
        "monitored": True,
        "conflict": False,
    }
    assert rows["63"]["conflict"] and rows["63"]["ecg_failure"]
    groups = state.rows["groups"]
    assert groups[0].cells == {"name": "Hall", "members": "1, 2"}
    assert groups[3].cells == {"name": "Desk", "members": "2"}
    assert bytes((7, 0, 135, 0, 15)) in fake.requests
    assert not any(r[:3] == bytes((7, 0, 237)) for r in fake.requests)


async def test_identify() -> None:
    fake = FakeGateway({5})
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    await found.run(bus, "dali", "identify_ecg", 0, {}, row="5")
    await found.run(bus, "dali", "identify_group", 0, {"group": 3})
    await found.run(bus, "dali", "end_identification", 0, {})
    levels = {"selected": 40, "unselected": 10}
    await found.run(bus, "dali", "identify_ecg", 0, levels, row="5")
    await found.run(bus, "dali", "end_identification", 0, {"unselected": 10})
    assert fake.requests == [
        bytes((8, 173, 0, 0, 0)),
        bytes((8, 133, 0, 5, 255)),
        bytes((9, 173, 0, 0, 0, 153, 0, 2, 255)),
        bytes((173, 0, 0, 0)),
        bytes((8, 173, 0, 0, 25)),
        bytes((8, 133, 0, 5, 102)),
        bytes((173, 0, 0, 25)),
    ]
    # A selection is written in two parts, its end whole into the command property.
    assert fake.writes[:2] == [(202, bytes((173, 0, 0, 0))), (201, bytes((8,)))]
    assert fake.writes[6] == (201, bytes((173, 0, 0, 0)))
    assert fake.state_reads == 0
    old = FakeGateway(set())
    await _legacy(_DGS_1_1).run(_bus(old), "dali", "identify_ecg", 1, {}, row="63")
    assert old.requests[-1] == bytes((8, 133, 1, 63, 255))


async def test_groups_change_one_at_a_time() -> None:
    fake = FakeGateway({1, 2}, {0: {1}})
    fake.properties = {219: bytes((0,))}
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    await found.run(bus, "dali", "add_to_group", 0, {"group": 3}, row="1")
    await found.run(bus, "dali", "remove_from_group", 0, {"group": 1}, row="1")
    assert fake.groups[2] == {1} and fake.groups[0] == set()
    assert _commands(fake) == [bytes((10, 0, 128, 1, 2)), bytes((11, 0, 128, 1, 0))]
    await found.run(bus, "dali", "clear_all", 0, {})
    assert fake.groups[2] == set()


async def test_the_last_group_takes_the_ecgs_without_a_group() -> None:
    fake = FakeGateway({1, 2}, {0: {1}, 15: {2}})
    fake.properties = {219: bytes((0x10,))}
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    with pytest.raises(IbusError, match="Group 16 takes the ECGs without a group"):
        await found.run(bus, "dali", "add_to_group", 0, {"group": 16}, row="1")
    await found.run(bus, "dali", "clear_all", 0, {})
    assert fake.groups[0] == set() and fake.groups[15] == {2}
    emergency = _legacy(_DGNS)
    fake = FakeGateway({1}, {15: {1}})
    fake.properties = {219: bytes((0x10,))}
    await emergency.run(_bus(fake), "dali", "assign", 0, {}, edits={"1": {"group": 2}})
    # The gateway takes the ECG out of the last group itself.
    assert _commands(fake) == [bytes((10, 0, 128, 1, 1))]
    with pytest.raises(ValueError, match="takes the ECGs without a group"):
        await emergency.run(
            _bus(fake), "dali", "assign", 0, {}, edits={"1": {"group": 16}}
        )
    fake.properties = {219: bytes((0,))}
    await emergency.run(_bus(fake), "dali", "assign", 0, {}, edits={"1": {"group": 16}})
    assert fake.groups[15] == {1} and fake.groups[1] == set()


async def test_a_gateway_that_does_not_tell_its_rules_changes_nothing() -> None:
    fake = FakeGateway({1, 3}, {0: {1}})
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    with pytest.raises(IbusError, match="does not tell whether it keeps"):
        await found.run(bus, "dali", "clear_all", 0, {})
    with pytest.raises(IbusError, match="does not tell whether it keeps"):
        await found.run(bus, "dali", "add_to_group", 0, {"group": 16}, row="3")
    for action, row in (("reset_ecg", "3"), ("reset_all", None)):
        with pytest.raises(IbusError, match="does not tell whether it addresses"):
            await found.run(bus, "dali", action, 0, {}, row=row)
    with pytest.raises(IbusError, match="does not tell whether it addresses"):
        await found.run(bus, "dali", "start_addressing", 0, {})
    assert not _commands(fake)
    general = await found.read(bus, "general", 0)
    assert general.values["gateway"]["automatic_addressing"] is None
    assert general.values["gateway"]["automatic_group"] is None


async def test_an_answer_for_another_group_or_output_changes_nothing() -> None:
    fake = FakeGateway({1}, {3: {1}})
    fake.properties = {219: bytes((0,))}
    respond = fake._respond  # type: ignore[reportPrivateUsage]

    def stale(request: bytes) -> None:
        respond(request)
        if request[:3] == bytes((7, 0, 135)) and request[4] == 3:
            fake.content = bytes((0x20,)) + fake.content[1:]

    fake._respond = stale  # type: ignore[method-assign]
    found = _legacy(_DGS_1_16)
    with pytest.raises(IbusError, match="did not answer request 7"):
        await found.run(_bus(fake), "dali", "clear_all", 0, {})
    fake._respond = respond  # type: ignore[method-assign]
    gateway = _legacy(_DGS_1_1).gateway(_bus(fake), 1)
    fake.content = bytes((0,)) + bytes(8)
    fake._respond = lambda request: None  # type: ignore[method-assign]
    with pytest.raises(IbusError, match="did not answer request 2 on output B"):
        await gateway.mask(2, 130)
    assert not _commands(fake)


async def test_reset_and_addressing() -> None:
    fake = FakeGateway({3, 7})
    fake.properties = {220: bytes((0,))}
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    await found.run(bus, "dali", "reset_all", 0, {})
    await found.run(bus, "dali", "start_addressing", 0, {})
    assert _commands(fake) == [
        bytes((8, 240, 0, 3, 1)),
        bytes((8, 240, 0, 7, 1)),
        bytes((8, 241, 0, 0, 0, 0, 0, 0, 0, 0)),
    ]
    assert (202, bytes((241,)) + bytes(8)) in fake.writes
    fake.properties = {220: bytes((1,))}
    with pytest.raises(IbusError, match="automatic DALI addressing"):
        await found.run(bus, "dali", "reset_ecg", 0, {}, row="3")
    with pytest.raises(IbusError, match="automatic DALI addressing"):
        await found.run(bus, "dali", "start_addressing", 0, {})


async def test_addressing_ends_after_its_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(LegacyGateway, "addressing_timeout", 0.01)
    fake = FakeGateway(set())
    fake.properties = {220: bytes((0,))}
    fake.busy_reads = 10**6
    with pytest.raises(IbusError, match="did not finish request 8"):
        await _legacy(_DGS_1_16).run(_bus(fake), "dali", "start_addressing", 0, {})


async def test_a_busy_gateway_is_asked_three_times() -> None:
    fake = FakeGateway({4})
    fake.busy_reads = 2
    gateway = _legacy(_DGS_1_16).gateway(_bus(fake), 0)
    assert await gateway.mask(2, 130) == {4}
    fake.busy_reads = 3
    with pytest.raises(IbusError, match="did not answer request 2 on output A"):
        await gateway.mask(2, 130)


async def test_a_refused_or_short_answer_is_an_error() -> None:
    fake = FakeGateway({4})
    fake.refused = {bytes((2, 0))}
    gateway = _legacy(_DGS_1_16).gateway(_bus(fake), 0)
    with pytest.raises(IbusError, match="refused request 2"):
        await gateway.mask(2, 130)
    fake.refused = set()
    fake.content = bytes(8)
    fake._respond = lambda request: None  # type: ignore[method-assign]
    with pytest.raises(IbusError, match="did not answer request 2"):
        await gateway.mask(2, 130)


async def test_other_requests() -> None:
    fake = FakeGateway({1, 2}, {0: {1}})
    fake.properties = {219: bytes((0,))}
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    await found.run(bus, "dali", "swap", 0, {"target": 5}, row="1")
    await found.run(bus, "dali", "detect", 0, {})
    await found.run(bus, "dali", "use_device_values", 0, {})
    await found.run(bus, "dali", "clear_group", 0, {}, row="0")
    assert _commands(fake) == [
        bytes((1, 0, 1, 4)),
        bytes((8, 218, 0, 0, 1)),
        bytes((8, 219, 0, 0, 1)),
        bytes((11, 0, 128, 1, 0)),
    ]
    # The resolution of conflicts is written whole into the command property.
    assert (201, bytes((8, 219, 0, 0, 1))) in fake.writes
    assert (202, bytes((219, 0, 0, 1))) not in fake.writes


async def test_set_identification() -> None:
    fake = FakeGateway(set())
    found = _legacy(_DGS_1_16)
    action = found.page("general").action("set_identification")[0]
    (mode,) = [p for p in action.params if p.key == "mode"]
    assert [c.value for c in mode.choices] == [0]
    args = action.check(
        {
            "mode": 0,
            "fade_time": 4,
            "flash_period": 2,
            "selected": 100,
            "unselected": 40,
        }
    )
    await found.run(_bus(fake), "general", "set_identification", 0, args)
    assert fake.writes == [
        (202, bytes((255, 102, 0x80))),
        (201, bytes((13,))),
        (202, bytes((203, 0, 0, 102))),
        (201, bytes((8,))),
    ]


async def test_overview() -> None:
    fake = FakeGateway({0, 1, 2}, {0: {0}, 9: {1}, 12: {2}})
    fake.levels = {0: 255, 9: 128}
    fake.configs = {0: 4, 9: 1, 12: 0}
    fake.statuses = {0: 0x01, 9: 0x63, 12: 0x02}
    fake.properties = {215: b"Stairs"}
    state = await _legacy(_DGS_1_16).read(_bus(fake), "overview", 0)
    rows = {r.key: r.cells for r in state.rows["groups"]}
    assert rows == {
        "0": {
            "name": None,
            "level": 100,
            "function": Label("Staircase"),
            "function_status": Label("Standby"),
        },
        "9": {
            "name": None,
            "level": 51,
            "function": Label("Slave"),
            "function_status": Label("Basis brightness"),
        },
        "12": {
            "name": "Stairs",
            "level": 0,
            "function": Label("None"),
            "function_status": Label("Active"),
        },
    }
    reads = [
        r for r in fake.requests if r[:3] in (bytes((7, 0, 139)), bytes((7, 0, 141)))
    ]
    assert reads == [bytes((7, 0, k, s)) for k in (139, 141) for s in (0, 8)]
    assert "ecgs" not in state.rows


async def test_an_overview_of_another_output_is_an_error() -> None:
    fake = FakeGateway({0}, {0: {0}})
    fake.other_output = True
    with pytest.raises(IbusError, match="did not answer request 7"):
        await _legacy(_DGS_1_16).read(_bus(fake), "overview", 0)


async def test_overview_actions() -> None:
    fake = FakeGateway({1}, {3: {1}, 15: {1}})
    found = _legacy(_DGS_1_16)
    bus = _bus(fake)
    await found.run(bus, "overview", "switch_on_group", 0, {}, row="3")
    await found.run(bus, "overview", "switch_off_group", 0, {}, row="3")
    await found.run(bus, "overview", "set_group_level", 0, {"level": 40}, row="15")
    assert _commands(fake) == [
        bytes((8, 190, 0, 3, 255, 0)),
        bytes((8, 190, 0, 3, 0, 0)),
        bytes((8, 190, 0, 15, 102, 0)),
    ]
    with pytest.raises(IbusError, match="has no ECGs"):
        await found.run(bus, "overview", "switch_on_group", 0, {}, row="4")
    with pytest.raises(ValueError, match="Unknown action"):
        await found.run(bus, "overview", "activate_group_function", 0, {}, row="3")


async def test_emergency() -> None:
    fake = FakeGateway({2, 5}, {0: {2}})
    fake.emergency = {2, 5}
    fake.lamp_failures = {5}
    fake.converters = {
        (221, 2): bytes((127,)),
        (223, 2): bytes((0b0000_0001,)),
        (222, 2): bytes((8,)),
        (224, 2): bytes((2, 1, 0x40)),
        (221, 5): bytes((255,)),
    }
    found = _legacy(_DGNS)
    bus = _bus(fake)
    dali_page = await found.read(bus, "dali", 0)
    emergency = {r.key for r in dali_page.rows["ecgs"] if r.cells["emergency"]}
    assert emergency == {"2", "5"} and len(dali_page.rows["ecgs"]) == 64
    assert (201, bytes((7, 0, 220))) in fake.writes
    state = await found.read(bus, "emergency", 0)
    rows = {r.key: r.cells for r in state.rows["devices"]}
    assert rows["2"] == {
        "lamp_failure": False,
        "level": 50,
        "test": Label("Function test"),
        "test_status": Label("Idle"),
        "manual": False,
        "automatic_test": True,
        "result": Label("Not passed"),
        "timeout": False,
        "converter_failure": False,
        "battery": None,
    }
    assert rows["5"]["level"] is None and rows["5"]["lamp_failure"]
    fake.requests.clear()
    await found.run(bus, "emergency", "start_test", 0, {"test": 4}, row="2")
    await found.run(bus, "emergency", "set_emergency_level", 0, {"level": 50}, row="5")
    await found.run(bus, "emergency", "set_emergency_level", 0, {"level": 100}, row="5")
    # Written whole into the command property; 100 % is the highest level, 254.
    assert _commands(fake) == [
        bytes((8, 232, 0, 2, 4)),
        bytes((8, 230, 0, 5, 127)) + bytes(5),
        bytes((8, 230, 0, 5, 254)) + bytes(5),
    ]
    assert (201, bytes((8, 232, 0, 2, 4))) in fake.writes
    with pytest.raises(IbusError, match="pending or running"):
        await found.run(bus, "emergency", "start_test", 0, {"test": 1}, row="2")
    with pytest.raises(IbusError, match="no emergency converter"):
        await found.run(bus, "emergency", "stop_test", 0, {}, row="1")


@pytest.mark.parametrize(("first", "level"), [(0, 50), (8, None)])
async def test_converter_values_come_four_at_a_time(
    first: int, level: int | None
) -> None:
    fake = FakeGateway({2})
    fake.emergency = {2}
    respond = fake._respond_whole  # type: ignore[reportPrivateUsage]

    def window(request: bytes) -> None:
        respond(request)
        if request[:3] == bytes((7, 0, 221)):
            fake.answer = bytes((221, 0, first, 0, 0, 127)) + bytes(4)

    fake._respond_whole = window  # type: ignore[method-assign]
    found = _legacy(_DGNS)
    if level is None:
        with pytest.raises(IbusError, match="did not answer request 7"):
            await found.read(_bus(fake), "emergency", 0)
        return
    state = await found.read(_bus(fake), "emergency", 0)
    assert state.rows["devices"][0].cells["level"] == level
