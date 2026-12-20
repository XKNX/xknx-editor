"""The requests of the ABB DALI Gateways DG/S x.64 and of the DALI part of the DLR light
controllers against a gateway that answers them."""

from __future__ import annotations

import asyncio
import re

import pytest

from xknxeditor.vendor.ibus import dali, parse_application
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.dali import (
    Capabilities,
    DaliDevice,
    DaliGateway,
    DlrxDevice,
    Gateway,
    assign,
    end_identification,
    identify,
    next_search_range,
    read_output,
    start_addressing,
)
from xknxeditor.vendor.ibus.model import (
    Device,
    IbusError,
    Label,
    PageState,
    Product,
    Report,
    Table,
)

_NEW = Capabilities(modes=True, select_request=True)
_OLD = Capabilities(modes=False, select_request=False)
# Lists the gateway answers with a mask of ECGs (or of groups).
_LIST_KINDS = frozenset({137, 138, 149, 220, 227, 228, 229})
_MODES_ON = [bytes((8, 244, 0, 0, 1)), bytes((8, 243, 0, 0, 1))]
_MODES_OFF = [bytes((8, 243, 0, 0, 0)), bytes((8, 244, 0, 0, 0))]
# Writes outside the DALI page are made in the configuration mode only.
_WRITE_ON, _WRITE_OFF = bytes((8, 243, 0, 0, 1)), bytes((8, 243, 0, 0, 0))
_DETAIL = ("ecg_detail", "group_detail")
_LATE = ("emergency", "report")


def _mask(ecgs: set[int]) -> bytes:
    octets = bytearray(8)
    for ecg in ecgs:
        octets[ecg // 8] |= 0x80 >> (ecg % 8)
    return bytes(octets)


class FakeGateway:
    """Answers requests as the gateway does: the answer replaces the property's content."""

    def __init__(
        self,
        ecgs: set[int],
        groups: dict[int, set[int]] | None = None,
        *,
        object_index: int = 7,
    ) -> None:
        self.object_index = object_index
        self.ecgs = ecgs
        self.groups = {g: set(m) for g, m in (groups or {}).items()}
        self.monitored = set(ecgs)
        self.lamp_failures: set[int] = set()
        self.ecg_failures: set[int] = set()
        self.individual: set[int] = set()
        self.on: set[int] = set()
        # Lists of request 7 by kind, answers of request 7 by kind and item (from byte 3).
        self.lists: dict[int, set[int]] = {}
        self.items: dict[tuple[int, int], bytes] = {}
        self.channel_status = (0, 0)
        self.device_info = bytes(4)
        self.names: dict[int, str] = {}
        self.properties: dict[int, bytes] = {}
        # Requests answered with an empty confirmation, requests that fail on the bus and
        # requests during which the operation is cancelled.
        self.refused: set[bytes] = set()
        self.failing: set[bytes] = set()
        self.cancelling: set[bytes] = set()
        self.content = bytes(10)
        self.name = bytes(40)
        self.writes: list[bytes] = []
        # Writes that wait for their event, and the writes that were confirmed.
        self.pausing: dict[bytes, asyncio.Event] = {}
        self.completed: list[bytes] = []
        self.busy_reads = 0
        self.ignore: set[int] = set()
        # The gateway keeps the ECGs without a group in group 16 itself.
        self.automatic_last = False
        # Kinds answered from the first item of the package of seven.
        self.aligned: set[int] = set()
        # Starts of name parts that read as nothing.
        self.missing_name_parts: set[int] = set()
        # Answers read first after a request, as of an earlier request.
        self.stale: dict[bytes, list[bytes]] = {}
        self._stale: list[bytes] = []

    def _answer(self, kind: int, flags: int, ecgs: set[int]) -> bytes:
        return bytes((kind, flags)) + _mask(ecgs)

    def _respond(self, data: bytes) -> None:
        output = data[1] if len(data) > 1 else 0
        lists = {2: (130, self.ecgs), 3: (131, self.lamp_failures)}
        lists |= {4: (132, self.ecg_failures), 5: (133, self.monitored)}
        lists |= {6: (134, self.on)}
        if data[0] in lists and len(data) == 2:
            kind, ecgs = lists[data[0]]
            self.content = self._answer(kind, output, ecgs)
        elif data[:4] == bytes((7, output, 237, 0)):
            self.content = self._answer(237, output, self.individual)
        elif data[0] == 7 and data[2] == 135:
            group = data[4]
            self.content = self._answer(
                135, group << 4 | output, self.groups.get(group, set())
            )
        elif data[0] == 7:
            self._lookup(output, data[2], data[3] if len(data) > 3 else 0)
        elif data[0] in (10, 11) and data[3] not in self.ignore:
            members = self.groups.setdefault(data[4], set())
            (members.add if data[0] == 10 else members.discard)(data[3])
            if self.automatic_last:
                self._keep_in_last_group(data[3])
            self.content = bytes((126,)) + bytes(9)
        elif data[:2] == bytes((8, 232)):
            # A test is pending until it is stopped.
            ecg, test = data[3], data[4]
            self.items[(223, ecg)] = bytes((0x08 | test if test else 0,))
        elif data[0] == 1 or (data[0] == 8 and data[1] in (219, 240, 241)):
            self.content = bytes((125,)) + bytes(9)

    def _keep_in_last_group(self, ecg: int) -> None:
        last = self.groups.setdefault(15, set())
        if any(ecg in m for g, m in self.groups.items() if g != 15):
            last.discard(ecg)
        else:
            last.add(ecg)

    def _lookup(self, output: int, kind: int, item: int) -> None:
        if kind in self.aligned:
            item = item & 0x80 | (item & 0x7F) // 7 * 7
        if kind in _LIST_KINDS:
            self.content = self._answer(kind, output, self.lists.get(kind, set()))
        elif kind == 246:
            self.content = bytes((246, output, *self.channel_status)) + bytes(6)
        elif kind == 247:
            self.content = bytes((247, 0)) + self.device_info + bytes(4)
        elif kind == 244:
            self.name = self.names.get(item, "").encode("cp1252").ljust(40, b"\0")
            self.content = bytes((244, output, item)) + self.name[:7]
        else:
            # A test result tells its converter.
            default = bytes((item,)) if kind == 224 else b""
            payload = self.items.get((kind, item), default)
            self.content = bytes((kind, output, item)) + payload.ljust(7, b"\0")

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
        assert (object_index, property_id, count, start_index, verify) == (
            self.object_index,
            201,
            len(data),
            1,
            False,
        )
        self.writes.append(data)
        if data in self.pausing:
            await self.pausing[data].wait()
        if data in self.cancelling:
            raise asyncio.CancelledError
        if data in self.failing:
            raise OSError("no confirmation")
        if data in self.refused:
            return b""
        self._respond(data)
        self._stale = list(self.stale.get(data, []))
        self.completed.append(data)
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert object_index == self.object_index
        if property_id != 201:
            return self.properties.get(property_id, b"")[:count]
        if start_index > 1:
            if start_index in self.missing_name_parts:
                return b""
            offset = 7 + start_index - 11
            return self.name[offset : offset + count]
        assert count == 10
        if self._stale:
            return self._stale.pop(0)
        content = self.content
        if content[0] in (125, 126):
            if self.busy_reads:
                self.busy_reads -= 1
            else:
                self.content = bytes((128,)) + content[1:]
        return content

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")


def _gateway(
    fake: FakeGateway, output: int = 0, capabilities: Capabilities = _NEW
) -> Gateway:
    return Gateway(Bus(fake, interval=0), 7, output, capabilities)


def _device_for(app_id: str | None) -> Device | None:
    parsed = parse_application(app_id)
    return None if parsed is None else dali.device(*parsed)


def _dali(app_id: str) -> DaliDevice:
    found = _device_for(app_id)
    assert isinstance(found, DaliDevice)
    return found


def _dlrx(name: str = "DLR/S 8.16.1M", groups: int = 16) -> DlrxDevice:
    """The DALI part of a DLR light controller (the light controller module has the
    device)."""
    return DlrxDevice(Product(name), 0x14, groups=groups)


def _bus(fake: FakeGateway) -> Bus:
    return Bus(fake, interval=0)


def _commands(fake: FakeGateway) -> list[bytes]:
    """The writes that are no reads."""
    return [w for w in fake.writes if w[0] not in (2, 3, 4, 5, 6, 7)]


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._RESOLVE_PAUSE", 0)
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._ADDRESSING_PAUSE", 0)
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._ADDRESSING_INTERVAL", 0.001)


@pytest.mark.parametrize(
    ("app_id", "name", "channels", "premium"),
    [
        ("M-0002_A-A0AB-14-D37B", "DG/S 2.64.1.1", ("A", "B"), False),
        ("M-0002_A-A0AA-10-085C", "DG/S 1.64.1.1", ("A",), False),
        ("M-0007_A-A0AB-13-0732", "DG/S 2.64.1.1", ("A", "B"), False),
        ("M-002C_A-A0AA-11-19E0", "DG/S 1.64.1.1", ("A",), False),
        ("M-0002_A-A0AC-20-1234", "DG/S 1.64.5.1", ("A",), True),
        ("M-0007_A-A0AD-14-0000", "DG/S 2.64.5.1", ("A", "B"), True),
    ],
)
def test_applications(
    app_id: str, name: str, channels: tuple[str, ...], premium: bool
) -> None:
    device = _device_for(app_id)
    assert isinstance(device, DaliGateway)
    assert device.product.name == name and device.channels == channels
    assert device.premium is premium


@pytest.mark.parametrize(
    ("name", "groups"), [("DLR/S 8.16.1M", 16), ("DLR/A 4.8.1.1", 8)]
)
def test_light_controller_dali_parts(name: str, groups: int) -> None:
    device = _dlrx(name, groups)
    assert device.channels == () and device.capabilities == _OLD
    assert device.features.groups == groups and device.object_index == 5
    assert [p.key for p in device.pages()] == ["dali", "general", "report"]


@pytest.mark.parametrize(
    "app_id",
    [
        "M-002C_A-A0AB-11-0000",  # Vimar sells the 1.64.1.1 only
        "M-0048_A-A0AB-14-0000",
        "M-0002_A-A0AF-14-0000",
        # The light controller module has the DLR light controllers.
        "M-0002_A-A058-14-0000",
        "M-0007_A-A071-14-0000",
        None,
        "",
    ],
)
def test_other_applications(app_id: str | None) -> None:
    assert _device_for(app_id) is None


def test_parse_application() -> None:
    assert parse_application("M-0002_A-A0AB-14-D37B") == (2, 0xA0AB, 0x14)
    assert parse_application("M-0002_A-A0AB-14-D37B-O0001") == (2, 0xA0AB, 0x14)
    assert parse_application("nothing") is None


@pytest.mark.parametrize(
    ("app_id", "modes", "select_request"),
    [
        ("M-0002_A-A0AB-13-0000", False, False),
        ("M-0002_A-A0AB-14-0000", True, True),
        ("M-0002_A-A0AC-14-0000", True, False),
        ("M-0002_A-A0AC-20-0000", True, True),
    ],
)
def test_capabilities(app_id: str, modes: bool, select_request: bool) -> None:
    assert _dali(app_id).capabilities == Capabilities(modes, select_request)


def test_examples_have_consistent_pages() -> None:
    examples = dali.examples()
    assert {(d.product.name, d.version) for d in examples} >= {
        ("DG/S 1.64.1.1", 0x10),
        ("DG/S 2.64.5.1", 0x20),
    }
    for device in (*examples, _dlrx(), _dlrx("DLR/A 4.8.1.1", 8)):
        assert isinstance(device, DaliDevice)
        handlers = device._handlers  # type: ignore[reportPrivateUsage]
        for page in device.pages():
            keys = [a.key for a in page.actions] + [
                a.key
                for block in page.blocks
                if isinstance(block, Table)
                for a in (*block.actions, *((block.apply,) if block.apply else ()))
            ]
            for key in keys:
                page.action(key)
                assert key in handlers, (device.product.name, page.key, key)


@pytest.mark.parametrize(
    ("app_id", "pages"),
    [
        (
            "M-0002_A-A0AA-10-0000",
            ["dali", "general", "overview", *_DETAIL, *_LATE],
        ),
        (
            "M-0002_A-A0AA-13-0000",
            ["dali", "general", "binary_search", "overview", *_DETAIL, *_LATE],
        ),
    ],
)
def test_pages_follow_the_version(app_id: str, pages: list[str]) -> None:
    assert [p.key for p in _dali(app_id).pages()] == pages


def _actions(device: DaliDevice, page: str) -> set[str]:
    found = device.page(page)
    return {a.key for a in found.actions} | {
        a.key
        for block in found.blocks
        if isinstance(block, Table)
        for a in (*block.actions, *((block.apply,) if block.apply else ()))
    }


def test_actions_follow_the_version() -> None:
    old = _actions(_dali("M-0002_A-A0AA-10-0000"), "dali")
    basic = _actions(_dali("M-0002_A-A0AA-14-0000"), "dali")
    premium = _actions(_dali("M-0002_A-A0AC-20-0000"), "dali")
    assert "acknowledge_faults" not in old and "acknowledge_faults" in basic
    assert "monitor_ecg" in basic and "save_variables" in basic
    assert "save_variables" in premium and "identify_converters" in premium
    assert not {"add_to_group", "remove_from_group"} & premium
    light = _actions(_dlrx(), "dali")
    assert {"assign", "swap", "reset_all", "start_addressing", "detect"} <= light
    assert not {"acknowledge_faults", "broadcast_on", "monitor_ecg"} & light
    emergency = _dali("M-0002_A-A0AC-16-0000").page("emergency")
    (test,) = emergency.action("start_test")[0].params
    assert [c.value for c in test.choices] == [1, 3, 2]
    emergency = _dali("M-0002_A-A0AC-14-0000").page("emergency")
    (test,) = emergency.action("start_test")[0].params
    assert [c.value for c in test.choices] == [1, 3, 2, 4]


async def test_read_lists_and_groups() -> None:
    fake = FakeGateway({0, 1, 9, 63}, {0: {0, 1}, 15: {63}})
    fake.lamp_failures = {9}
    fake.individual = {63}
    state = await read_output(_gateway(fake, 1))
    assert state.output == 1
    assert state.ecgs == {0, 1, 9, 63}
    assert state.lamp_failures == {9} and not state.ecg_failures
    assert state.groups[0] == {0, 1} and state.groups[15] == {63}
    assert state.group_of(63) == 15 and state.group_of(9) is None
    assert state.individual == {63}
    assert fake.writes[:4] == [b"\x02\x01", b"\x05\x01", b"\x03\x01", b"\x04\x01"]
    assert fake.writes[4] == bytes((7, 1, 237, 0))
    assert fake.writes[5] == bytes((7, 1, 135, 0, 0))
    assert fake.writes[20] == bytes((7, 1, 135, 0, 15))
    assert len(fake.writes) == 21


async def test_failed_and_monitored_ecgs_are_known_also_when_absent() -> None:
    fake = FakeGateway({1})
    fake.monitored = {1, 2}
    fake.ecg_failures = {2}
    fake.lamp_failures = {3}
    state = await read_output(_gateway(fake))
    assert state.ecgs == {1} and state.known == {1, 2, 3}


async def test_a_refused_request_is_an_error() -> None:
    fake = FakeGateway(set())
    fake.refused = {bytes((12, 0, 5))}
    with pytest.raises(IbusError, match="refused request 12"):
        await identify(_gateway(fake), 5)
    # Both modes are left again.
    assert fake.writes[-2:] == _MODES_OFF


async def test_an_answer_for_another_group_is_not_taken() -> None:
    fake = FakeGateway({0})
    stale = fake.write_property

    async def answer_group_zero(
        object_index: int, property_id: int, data: bytes, **kw: object
    ) -> bytes:
        confirmation = await stale(object_index, property_id, data, **kw)  # type: ignore[arg-type]
        if data[:3] == bytes((7, 0, 135)) and data[4] == 3:
            fake.content = bytes((135, 0)) + bytes(8)
        return confirmation

    fake.write_property = answer_group_zero  # type: ignore[method-assign]
    with pytest.raises(IbusError, match="did not answer request 7 on output A"):
        await read_output(_gateway(fake))


async def test_an_answer_for_another_item_is_not_taken() -> None:
    fake = FakeGateway({0})
    fake.items[(139, 5)] = bytes((255,))
    gateway = _gateway(fake)
    assert (await gateway.lookup(139, 5))[3] == 255
    stale = fake._lookup  # type: ignore[reportPrivateUsage]
    fake._lookup = lambda output, kind, item: stale(output, kind, item + 1)  # type: ignore[method-assign]
    with pytest.raises(IbusError, match="did not answer request 7"):
        await gateway.lookup(139, 5)


async def test_assign_moves_an_ecg_to_its_only_group() -> None:
    fake = FakeGateway({3, 4}, {1: {3}, 2: {3}})
    state = await assign(_gateway(fake), {3: 5, 4: 5})
    assert state.groups[5] == {3, 4} and not state.groups[1] and not state.groups[2]
    changes = [w for w in fake.writes if w[0] in (10, 11)]
    assert changes == [
        bytes((11, 0, 128, 3, 1, 0, 0, 0, 0, 0)),
        bytes((11, 0, 128, 3, 2, 0, 0, 0, 0, 0)),
        bytes((10, 0, 128, 3, 5)),
        bytes((10, 0, 128, 4, 5)),
    ]
    # Selection and configuration mode around the changes, left in reverse.
    modes = [w for w in fake.writes if w[0] == 8]
    assert modes == _MODES_ON + _MODES_OFF


async def test_assign_without_a_group_and_without_modes() -> None:
    fake = FakeGateway({3}, {1: {3}})
    state = await assign(_gateway(fake, capabilities=_OLD), {3: None})
    assert state.group_of(3) is None
    assert not [w for w in fake.writes if w[0] == 8]
    assert [w for w in fake.writes if w[0] in (10, 11)] == [
        bytes((11, 0, 128, 3, 1, 0, 0, 0, 0, 0))
    ]


async def test_assign_leaves_the_last_group_to_the_gateway() -> None:
    fake = FakeGateway({3, 4}, {1: {3}, 15: {4}})
    fake.automatic_last = True
    gateway = _gateway(fake, capabilities=_OLD)
    state = await assign(gateway, {3: None, 4: 2}, last_group=True)
    assert state.groups_of(3) == [15] and state.groups_of(4) == [2]
    # Nothing is taken out of the last group: the gateway does it.
    assert [w for w in fake.writes if w[0] in (10, 11)] == [
        bytes((11, 0, 128, 3, 1, 0, 0, 0, 0, 0)),
        bytes((10, 0, 128, 4, 2)),
    ]
    with pytest.raises(ValueError, match="without a group"):
        await assign(gateway, {3: 15}, last_group=True)


async def test_the_channel_status_tells_whether_the_last_group_is_kept() -> None:
    fake = FakeGateway({1, 2}, {0: {1}, 15: {2}})
    fake.channel_status = (1, 0)
    device = _dali("M-0002_A-A0AC-20-0000")
    bus = _bus(fake)
    with pytest.raises(ValueError, match="Group 16 takes the ECGs without a group"):
        await device.run(bus, "dali", "assign", 0, {}, edits={"1": {"group": 16}})
    await device.run(bus, "dali", "clear_ecg", 0, {}, row="2")
    assert fake.groups[15] == {2}
    await device.run(bus, "dali", "clear_all", 0, {})
    assert fake.groups[0] == set() and fake.groups[15] == {2}
    fake.channel_status = (0, 0)
    await device.run(bus, "dali", "clear_all", 0, {})
    assert fake.groups[15] == set()


async def test_the_last_group_can_be_cleared_but_never_reset() -> None:
    fake = FakeGateway({1, 2}, {15: {2}})
    fake.channel_status = (1, 0)
    device = _dali("M-0002_A-A0AC-20-0000")
    bus = _bus(fake)
    await device.run(bus, "dali", "clear_group", 0, {}, row="15")
    assert [w for w in fake.writes if w[0] == 11] == [
        bytes((11, 0, 128, 2, 15)) + bytes(5)
    ]
    for status in ((1, 0), (0, 0)):
        fake.channel_status = status
        with pytest.raises(IbusError, match="last group cannot be reset"):
            await device.run(bus, "dali", "reset_group", 0, {}, row="15")
    light = _dlrx("DLR/A 4.8.1.1", 8)
    light_fake = FakeGateway({1}, {7: {1}}, object_index=5)
    with pytest.raises(IbusError, match="last group cannot be reset"):
        await light.run(_bus(light_fake), "dali", "reset_group", 0, {}, row="7")
    assert not [w for w in fake.writes + light_fake.writes if w[:2] == bytes((8, 240))]


async def test_assign_waits_while_the_gateway_works() -> None:
    fake = FakeGateway({3})
    fake.busy_reads = 3
    state = await assign(_gateway(fake), {3: 0})
    assert state.groups[0] == {3}


async def test_assign_refuses_an_ecg_not_on_the_output_and_leaves_the_modes() -> None:
    fake = FakeGateway({3})
    with pytest.raises(IbusError, match=r"ECG 8 \(short address 7\)"):
        await assign(_gateway(fake), {7: 0})
    assert not [w for w in fake.writes if w[0] in (10, 11)]
    assert fake.writes[-2:] == _MODES_OFF


async def test_an_individually_controlled_ecg_joins_no_group_but_can_leave_one() -> (
    None
):
    fake = FakeGateway({3, 4}, {1: {4}})
    fake.individual = {3, 4}
    with pytest.raises(IbusError, match="controlled individually"):
        await assign(_gateway(fake), {3: 2})
    assert not [w for w in fake.writes if w[0] in (10, 11)]
    state = await assign(_gateway(fake), {4: None})
    assert state.group_of(4) is None


@pytest.mark.parametrize(
    "failing",
    [bytes((8, 243, 0, 0, 1)), bytes((8, 243, 0, 0, 0)), bytes((10, 0, 128, 3, 0))],
)
async def test_both_modes_are_left_whatever_fails(failing: bytes) -> None:
    fake = FakeGateway({3})
    fake.failing = {failing}
    with pytest.raises(IbusError, match="no confirmation"):
        await assign(_gateway(fake), {3: 0})
    assert fake.writes[-1] == bytes((8, 244, 0, 0, 0))
    assert bytes((8, 243, 0, 0, 0)) in fake.writes


@pytest.mark.parametrize("quiet", [False, True])
async def test_a_cancellation_leaving_the_first_mode_still_leaves_the_second(
    quiet: bool,
) -> None:
    fake = FakeGateway(set())
    fake.cancelling = {bytes((8, 243, 0, 0, 0))}
    fake.failing = {bytes((8, 244, 0, 0, 0))}
    with pytest.raises(asyncio.CancelledError):
        await _gateway(fake).leave(quiet=quiet)
    assert fake.writes == _MODES_OFF


async def test_a_cancellation_during_a_change_leaves_both_modes() -> None:
    fake = FakeGateway({3})
    fake.cancelling = {bytes((10, 0, 128, 3, 0)), bytes((8, 243, 0, 0, 0))}
    with pytest.raises(asyncio.CancelledError):
        await assign(_gateway(fake), {3: 0})
    assert fake.writes[-2:] == _MODES_OFF


async def test_a_cancelled_leave_completes_both_modes() -> None:
    fake = FakeGateway(set())
    release = asyncio.Event()
    fake.pausing = {_WRITE_OFF: release}
    leaving = asyncio.ensure_future(_gateway(fake).leave())
    while not fake.writes:
        await asyncio.sleep(0)
    leaving.cancel()
    await asyncio.sleep(0)
    assert not leaving.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await leaving
    assert fake.completed == _MODES_OFF


async def test_a_cancelled_identification_leaves_both_modes() -> None:
    fake = FakeGateway(set())
    fake.cancelling = {bytes((12, 0, 5))}
    with pytest.raises(asyncio.CancelledError):
        await identify(_gateway(fake), 5)
    assert fake.writes[-2:] == _MODES_OFF
    fake.writes.clear()
    fake.cancelling = {bytes((173, 0, 0, 0))}
    with pytest.raises(asyncio.CancelledError):
        await end_identification(_gateway(fake))
    assert fake.writes == [bytes((173, 0, 0, 0)), *_MODES_OFF]


async def test_ending_an_identification_leaves_the_modes_also_when_it_fails() -> None:
    fake = FakeGateway(set())
    fake.failing = {bytes((173, 0, 0, 0))}
    with pytest.raises(IbusError):
        await end_identification(_gateway(fake))
    assert fake.writes[-2:] == _MODES_OFF


async def test_assign_reports_a_change_the_gateway_did_not_take() -> None:
    fake = FakeGateway({3})
    fake.ignore = {3}
    fake.content = bytes((130,)) + bytes(9)
    with pytest.raises(IbusError, match="group of ECG 4"):
        await assign(_gateway(fake), {3: 0})


@pytest.mark.parametrize(
    ("ecg", "group"), [(64, 0), (-1, 0), (0, 16), (0, -1), (True, 0)]
)
async def test_assign_checks_the_numbers(ecg: int, group: int) -> None:
    fake = FakeGateway({0})
    with pytest.raises(ValueError):
        await assign(_gateway(fake), {ecg: group})
    assert not fake.writes


async def test_a_busy_gateway_ends_with_an_error() -> None:
    fake = FakeGateway({3})
    fake.busy_reads = 100
    with pytest.raises(IbusError, match="did not finish request 10"):
        await assign(_gateway(fake, capabilities=_OLD), {3: 0})


async def test_identify_with_request_12() -> None:
    fake = FakeGateway(set())
    gateway = _gateway(fake, 1)
    await identify(gateway, 5)
    await identify(gateway, 2, group=True)
    await end_identification(gateway)
    assert fake.writes == [
        bytes((8, 244, 1, 0, 1)),
        bytes((8, 243, 1, 0, 1)),
        bytes((12, 1, 5)),
        bytes((8, 244, 1, 0, 1)),
        bytes((8, 243, 1, 0, 1)),
        bytes((12, 1, 0x82)),
        bytes((173, 1, 0, 0)),
        bytes((8, 243, 1, 0, 0)),
        bytes((8, 244, 1, 0, 0)),
    ]


async def test_identify_with_two_commands() -> None:
    fake = FakeGateway(set())
    gateway = _gateway(fake, capabilities=_OLD)
    await identify(gateway, 5)
    await identify(gateway, 2, group=True)
    await end_identification(gateway)
    assert fake.writes == [
        bytes((9, 173, 0, 0, 0, 133, 0, 5, 255)),
        bytes((9, 173, 0, 0, 0, 153, 0, 2, 255, 0)),
        bytes((173, 0, 0, 0)),
    ]


async def test_identify_with_two_commands_takes_the_levels() -> None:
    fake = FakeGateway(set())
    gateway = _gateway(fake, capabilities=_OLD)
    await identify(gateway, 5, selected=102, unselected=25)
    await identify(gateway, 2, group=True, selected=204, unselected=3)
    await end_identification(gateway, 13)
    assert fake.writes == [
        bytes((9, 173, 0, 0, 25, 133, 0, 5, 102)),
        bytes((9, 173, 0, 0, 3, 153, 0, 2, 204, 0)),
        bytes((173, 0, 0, 13)),
    ]


async def test_the_identification_levels_follow_the_version() -> None:
    fake = FakeGateway(set())
    old = _dali("M-0002_A-A0AC-14-0000")
    args = {"selected": 40, "unselected": 10}
    await old.run(_bus(fake), "dali", "identify_ecg", 0, args, row="5")
    await old.run(_bus(fake), "dali", "identify_group", 0, args | {"group": 3})
    await old.run(_bus(fake), "dali", "end_identification", 0, {"unselected": 10})
    assert _commands(fake) == [
        *_MODES_ON,
        bytes((9, 173, 0, 0, 25, 133, 0, 5, 102)),
        *_MODES_ON,
        bytes((9, 173, 0, 0, 25, 153, 0, 2, 102, 0)),
        bytes((173, 0, 0, 25)),
        *_MODES_OFF,
    ]
    fake.writes.clear()
    new = _dali("M-0002_A-A0AC-20-0000")
    with pytest.raises(ValueError, match="Unknown argument"):
        await new.run(_bus(fake), "dali", "identify_ecg", 0, args, row="5")
    await new.run(_bus(fake), "dali", "end_identification", 0, {"unselected": 253})
    assert fake.writes == [bytes((173, 0, 0, 253)), *_MODES_OFF]
    (end,) = new.page("dali").action("end_identification")[0].params
    assert [c.label for c in end.choices][-2:] == ["100 %", "No change"]


async def test_premium_1_x_identifies_with_two_commands_in_its_modes() -> None:
    fake = FakeGateway(set())
    device = _dali("M-0002_A-A0AC-14-0000")
    await device.run(_bus(fake), "dali", "identify_ecg", 0, {}, row="5")
    assert fake.writes == [
        *_MODES_ON,
        bytes((9, 173, 0, 0, 0, 133, 0, 5, 255)),
    ]


async def test_an_address_without_an_ecg_can_be_identified() -> None:
    fake = FakeGateway({0})
    device = _dali("M-0002_A-A0AB-14-0000")
    await device.run(_bus(fake), "dali", "identify_ecg", 0, {}, row="40")
    assert fake.writes == [*_MODES_ON, bytes((12, 0, 40))]


@pytest.mark.parametrize(("number", "group"), [(64, False), (16, True), (-1, False)])
async def test_identify_checks_the_number(number: int, group: bool) -> None:
    with pytest.raises(ValueError):
        await identify(_gateway(FakeGateway(set())), number, group=group)


async def test_start_addressing_waits_and_reads_the_output() -> None:
    fake = FakeGateway({0, 1})
    fake.busy_reads = 2
    state = await start_addressing(_gateway(fake), timeout=5)
    assert state.ecgs == {0, 1}
    assert bytes((8, 241, 0, 0, 0)) in fake.writes


async def test_addressing_starts_half_a_second_after_the_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._ADDRESSING_PAUSE", 0.5)
    fake = FakeGateway({0})
    pauses: list[tuple[float, list[bytes]]] = []

    async def sleep(self: Bus, seconds: float) -> None:
        pauses.append((seconds, list(fake.writes)))

    monkeypatch.setattr(Bus, "sleep", sleep)
    await start_addressing(_gateway(fake), timeout=5)
    assert pauses[0] == (0.5, _MODES_ON)


async def test_start_addressing_ends_after_its_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("xknxeditor.vendor.ibus.dali._ADDRESSING_INTERVAL", 0.01)
    fake = FakeGateway({0})
    fake.busy_reads = 10_000
    with pytest.raises(IbusError, match="did not finish request 8"):
        await start_addressing(_gateway(fake), timeout=0.05)
    assert fake.writes[-1] == bytes((8, 244, 0, 0, 0))


async def test_device_reads_the_dali_page_and_writes_edited_groups() -> None:
    fake = FakeGateway({3, 4}, {1: {3}})
    fake.lamp_failures = {4}
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(fake)
    state = await device.read(bus, "dali", 1)
    # Every short address, also one without an ECG.
    rows = state.rows["ecgs"]
    assert [(r.key, r.label) for r in rows] == [(str(e), e + 1) for e in range(64)]
    assert rows[3].cells["group"] == 2 and rows[4].cells["group"] == 0
    assert rows[4].cells["lamp_failure"] is True and rows[0].cells["present"] is False
    written = await device.run(
        bus, "dali", "assign", 1, {}, edits={"3": {"group": 0}, "4": {"group": 16}}
    )
    assert written is not None
    cells = {r.key: r.cells["group"] for r in written.rows["ecgs"]}
    assert (cells["3"], cells["4"]) == (0, 16)


async def test_device_checks_the_channel_row_and_edits() -> None:
    device = _dali("M-0002_A-A0AA-14-0000")
    bus = _bus(FakeGateway({0}))
    with pytest.raises(ValueError, match="channel"):
        await device.read(bus, "dali", 1)
    with pytest.raises(ValueError, match="ECG"):
        await device.run(bus, "dali", "identify_ecg", 0, {}, row="64")
    with pytest.raises(ValueError, match="No group"):
        await device.run(bus, "dali", "assign", 0, {}, edits={})
    with pytest.raises(ValueError, match="Unknown action"):
        await device.run(bus, "dali", "nothing", 0, {})
    with pytest.raises(ValueError, match="Unknown page"):
        await device.read(bus, "nothing", 0)


@pytest.mark.parametrize("row", ["01", "+1", " 1", "1.0", "\u0661", "", None])
async def test_row_keys_are_written_without_leading_zeros(row: str | None) -> None:
    fake = FakeGateway({1})
    device = _dali("M-0002_A-A0AB-14-0000")
    with pytest.raises(ValueError, match="Unknown ECG"):
        await device.run(_bus(fake), "dali", "identify_ecg", 0, {}, row=row)
    with pytest.raises(ValueError, match="Unknown ECG"):
        await device.run(
            _bus(fake), "dali", "assign", 0, {}, edits={str(row): {"group": 1}}
        )
    with pytest.raises(ValueError, match="Unknown group"):
        await device.run(_bus(fake), "dali", "clear_group", 0, {}, row=row)
    assert not fake.writes


async def test_device_identifies_a_group_and_starts_addressing() -> None:
    fake = FakeGateway({0})
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(fake)
    assert await device.run(bus, "dali", "identify_group", 0, {"group": 3}) is None
    assert bytes((12, 0, 0x82)) in fake.writes
    assert await device.run(bus, "dali", "end_identification", 0, {}) is None
    state = await device.run(bus, "dali", "start_addressing", 0, {})
    assert state is not None
    assert [r.key for r in state.rows["ecgs"] if r.cells["present"]] == ["0"]
    assert bytes((7, 0, 246)) in fake.writes


async def test_reset_and_addressing_wait_for_automatic_addressing_to_be_off() -> None:
    fake = FakeGateway({0})
    fake.channel_status = (2, 0)
    device = _dali("M-0002_A-A0AB-14-0000")
    for action, row in (("start_addressing", None), ("reset_ecg", "0")):
        with pytest.raises(IbusError, match="automatic DALI addressing"):
            await device.run(_bus(fake), "dali", action, 0, {}, row=row)
    assert not _commands(fake)


async def test_general_page() -> None:
    fake = FakeGateway({0, 1, 2})
    fake.monitored = {0, 1}
    fake.lamp_failures = {2}
    fake.ecg_failures = {5}
    fake.lists[137] = {1, 9}
    fake.channel_status = (0b1010_0011, 0b1010)
    fake.device_info = bytes((0x2C, 0x01, 0x58, 0x02))
    device = _dali("M-0002_A-A0AC-20-0000")
    state = await device.read(_bus(fake), "general", 0)
    assert state.values["output"] == {
        "ecgs": 3,
        "monitored": 2,
        "lamp_failures": 1,
        "ecg_failures": 1,
        "conflict": True,
        "dali_fault": True,
    }
    gateway = state.values["gateway"]
    assert gateway["automatic_group"] is True and gateway["automatic_addressing"]
    assert gateway["burn_in"] is True and gateway["supply_failure"] is False
    assert gateway["unaddressed"] is True and gateway["faults_to_acknowledge"]
    assert gateway["standby_shutdown"] is False and gateway["type_conflict"] is False
    assert gateway["memory_used"] == 50.0 and gateway["out_of_memory"] is False
    assert bytes((7, 0, 247)) in fake.writes
    fields = {f.key for b in device.page("general").blocks for f in b.fields}  # type: ignore[union-attr]
    assert set(gateway) <= fields


async def test_the_general_conflict_includes_the_configuration() -> None:
    fake = FakeGateway({0, 1}, {0: {0}})
    fake.lists = {220: {1}, 227: {1}}
    device = _dali("M-0002_A-A0AC-20-0000")
    bus = _bus(fake)
    # An emergency converter configured as one needs no group.
    assert (await device.read(bus, "general", 0)).values["output"]["conflict"] is False
    fake.lists[220] = set()
    assert (await device.read(bus, "general", 0)).values["output"]["conflict"] is True
    fake.lists[220] = {1}
    fake.individual = {0}
    assert (await device.read(bus, "general", 0)).values["output"]["conflict"] is True


async def test_basic_1_0_has_no_memory_and_no_newer_status() -> None:
    fake = FakeGateway({0})
    device = _dali("M-0002_A-A0AA-10-0000")
    state = await device.read(_bus(fake), "general", 0)
    assert "memory_used" not in state.values["gateway"]
    assert bytes((7, 0, 247)) not in fake.writes
    fields = {f.key for b in device.page("general").blocks for f in b.fields}  # type: ignore[union-attr]
    assert "unaddressed" not in fields and "memory_used" not in fields


async def test_dali_page_shows_lists_and_warnings() -> None:
    fake = FakeGateway({0, 1, 2, 3, 4}, {0: {1, 4}})
    fake.individual = {0, 4}
    fake.on = {1}
    fake.lists = {
        137: {2},
        138: {3, 40},
        220: {3},
        227: {2, 5},
        228: {1},
        229: {0, 1},
        149: {0},
    }
    fake.names = {0x80: "Office"}
    device = _dali("M-0002_A-A0AC-20-0000")
    state = await device.read(_bus(fake), "dali", 0)
    rows = {r.key: r.cells for r in state.rows["ecgs"]}
    assert rows["1"]["on"] is True and rows["2"]["conflict"] is True
    assert rows["3"]["framing_errors"] is True and rows["3"]["emergency"] is True
    assert rows["0"]["colour"] is True and rows["0"]["individual"] is True
    # An address with a framing error only.
    assert rows["40"]["framing_errors"] is True and rows["40"]["present"] is False
    warnings = ("assignment_warning", "emergency_warning", "colour_warning")
    assert [rows["0"][k] for k in warnings] == [
        None,
        None,
        Label("Colour control supported but not configured"),
    ]
    assert [rows["1"][k] for k in warnings] == [None, None, None]
    assert [rows["2"][k] for k in warnings] == [
        Label("Controlled by group but in no group"),
        Label("Configured as emergency converter but not found"),
        None,
    ]
    # A converter found but not configured as one is no warning.
    assert rows["3"]["emergency_warning"] is None
    assert rows["4"]["assignment_warning"] == Label(
        "Controlled individually but in a group"
    )
    # Absent: nothing to warn about.
    assert [rows["5"][k] for k in warnings] == [None, None, None]
    assert not state.notes
    groups = state.rows["groups"]
    assert groups[0].cells == {"name": "Office", "members": "2, 5"}
    assert groups[1].cells == {"name": None, "members": ""}
    assert bytes((7, 0, 244, 0x80)) in fake.writes
    assert bytes((7, 0, 244, 0x81)) not in fake.writes


async def test_an_ecg_in_several_groups_is_noted() -> None:
    fake = FakeGateway({1}, {0: {1}, 3: {1}})
    state = await _dali("M-0002_A-A0AC-20-0000").read(_bus(fake), "dali", 0)
    assert state.notes == [Label("Some ECGs are in more than one group")]
    assert state.rows["ecgs"][1].cells["group"] == 1


async def test_names_are_read_in_parts() -> None:
    fake = FakeGateway({0})
    fake.names = {0x83: "A long name of the group 4 in the hall"}
    fake.lists[149] = {3}
    device = _dali("M-0002_A-A0AB-14-0000")
    gateway = device.gateway(_bus(fake), 0)
    assert await device.group_names(gateway, range(16)) == {
        3: "A long name of the group 4 in the hall"
    }


async def test_a_name_part_not_read_is_an_error() -> None:
    fake = FakeGateway({0})
    fake.names = {0x83: "A long name of the group 4 in the hall"}
    fake.lists[149] = {3}
    fake.missing_name_parts = {21}
    device = _dali("M-0002_A-A0AB-14-0000")
    with pytest.raises(IbusError, match="did not answer request 7"):
        await device.group_names(device.gateway(_bus(fake), 0), range(16))


@pytest.mark.parametrize(
    ("data", "name"),
    [(b"Hall\0junk", "Hall"), (b"  Hall  ", "Hall"), (b"K\xfcche\0", "K\u00fcche")],
)
def test_name_text(data: bytes, name: str) -> None:
    assert dali.name_text(data) == name


async def test_swap_refuses_a_missing_or_monitored_ecg() -> None:
    fake = FakeGateway({3})
    fake.monitored = set()
    device = _dali("M-0002_A-A0AB-14-0000")
    state = await device.run(_bus(fake), "dali", "swap", 0, {"target": 6}, row="3")
    assert state is not None
    assert bytes((1, 0, 3, 5)) in fake.writes
    with pytest.raises(IbusError, match="ECG 8"):
        await device.run(_bus(fake), "dali", "swap", 0, {"target": 6}, row="7")
    with pytest.raises(ValueError, match="itself"):
        await device.run(_bus(fake), "dali", "swap", 0, {"target": 4}, row="3")
    fake.monitored = {5}
    with pytest.raises(IbusError, match="monitored"):
        await device.run(_bus(fake), "dali", "swap", 0, {"target": 6}, row="3")
    # Before Basic 1.4 a monitored ECG can be moved.
    device = _dali("M-0002_A-A0AB-13-0000")
    await device.run(_bus(fake), "dali", "swap", 0, {"target": 6}, row="3")


async def test_clear_and_reset() -> None:
    fake = FakeGateway({1, 2, 3}, {0: {1, 2}, 4: {2, 3}})
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(fake)
    clear_ecg = device.page("dali").action("clear_ecg")[0]
    assert (
        clear_ecg.changes and clear_ecg.confirm == "Remove the ECG from all its groups?"
    )
    await device.run(bus, "dali", "clear_ecg", 0, {}, row="2")
    assert [w for w in fake.writes if w[0] == 11] == [
        bytes((11, 0, 128, 2, 0)) + bytes(5),
        bytes((11, 0, 128, 2, 4)) + bytes(5),
    ]
    fake.writes.clear()
    await device.run(bus, "dali", "clear_group", 0, {}, row="4")
    assert [w for w in fake.writes if w[0] == 11] == [
        bytes((11, 0, 128, 3, 4)) + bytes(5)
    ]
    fake.writes.clear()
    await device.run(bus, "dali", "clear_all", 0, {})
    assert [w for w in fake.writes if w[0] == 11] == [
        bytes((11, 0, 128, 1, 0)) + bytes(5)
    ]
    fake.writes.clear()
    fake.groups = {2: {1, 3}}
    await device.run(bus, "dali", "reset_group", 0, {}, row="2")
    assert [w for w in fake.writes if w[:2] == bytes((8, 240))] == [
        bytes((8, 240, 0, 1, 1)),
        bytes((8, 240, 0, 3, 1)),
    ]
    fake.writes.clear()
    await device.run(bus, "dali", "reset_all", 0, {})
    assert [w for w in fake.writes if w[:2] == bytes((8, 240))] == [
        bytes((8, 240, 0, e, 1)) for e in (1, 2, 3)
    ]
    fake.writes.clear()
    await _dali("M-0002_A-A0AC-20-0000").run(bus, "dali", "reset_all", 0, {})
    assert [w for w in fake.writes if w[:2] == bytes((8, 240))] == [
        bytes((8, 240, 0, 255, 1))
    ]


async def test_reset_all_at_once_waits_ten_attempts() -> None:
    fake = FakeGateway({1})
    fake.busy_reads = 8
    await _dali("M-0002_A-A0AC-20-0000").run(_bus(fake), "dali", "reset_all", 0, {})
    fake.busy_reads = 9
    with pytest.raises(IbusError, match="did not finish request 8"):
        await _dali("M-0002_A-A0AC-20-0000").run(_bus(fake), "dali", "reset_all", 0, {})


@pytest.mark.parametrize(
    ("action", "row", "sent"),
    [
        ("monitor_ecg", "5", (8, 218, 0, 0x85, 1)),
        ("stop_monitoring_ecg", "5", (8, 218, 0, 0x85, 0)),
        ("detect", None, (8, 218, 0, 0, 1)),
        ("clear_monitoring", None, (8, 218, 0, 0, 0)),
        ("use_gateway_values", None, (8, 219, 0, 0, 0)),
        ("use_device_values", None, (8, 219, 0, 0, 1)),
    ],
)
async def test_monitoring_and_conflicts_in_the_modes(
    action: str, row: str | None, sent: tuple[int, ...]
) -> None:
    fake = FakeGateway({5})
    state = await _dali("M-0002_A-A0AB-14-0000").run(
        _bus(fake), "dali", action, 0, {}, row=row
    )
    assert isinstance(state, PageState)
    assert _commands(fake) == [*_MODES_ON, bytes(sent), *_MODES_OFF]


async def test_resolving_conflicts_waits_until_the_gateway_has_finished() -> None:
    fake = FakeGateway({5})
    fake.busy_reads = 40
    device = _dali("M-0002_A-A0AB-14-0000")
    await device.run(_bus(fake), "dali", "use_device_values", 0, {})
    assert bytes((8, 219, 0, 0, 1)) in fake.writes


@pytest.mark.parametrize(
    ("page", "action", "args", "row", "edits", "item"),
    [
        ("dali", "swap", {"target": 2, "level": 1}, "0", None, None),
        ("dali", "swap", {"target": 65}, "0", None, None),
        ("dali", "swap", {"target": 2}, "64", None, None),
        ("dali", "swap", {"target": 2}, None, None, None),
        ("dali", "identify_group", {"group": 17}, None, None, None),
        ("dali", "detect", {}, "0", None, None),
        ("dali", "assign", {}, "0", {"0": {"group": 1}}, None),
        ("dali", "assign", {}, None, {"64": {"group": 1}}, None),
        ("dali", "assign", {}, None, {"0": {"group": 17}}, None),
        ("dali", "assign", {}, None, {"0": {"present": True}}, None),
        ("dali", "swap", {"target": 2}, "0", {"0": {"group": 1}}, None),
        ("dali", "end_identification", {"unselected": 254}, None, None, None),
        ("overview", "detect", {}, None, None, None),
        ("overview", "set_ecg_level", {"level": 101}, "3", None, None),
        ("binary_search", "search_step", {"lamp_on": 1}, None, None, None),
        ("ecg_detail", "set_level", {"level": 256}, None, None, 4),
        ("ecg_detail", "switch_on", {}, None, None, 65),
        ("emergency", "start_test", {"test": 9}, "2", None, None),
        ("general", "set_identification", {"mode": 1}, None, None, None),
        ("general", "save_report", {"format": 1}, None, None, None),
        ("general", "save_report", {}, "0", None, None),
        ("general", "save_report", {}, None, {"0": {"group": 1}}, None),
    ],
)
async def test_the_device_checks_every_input_before_the_bus(
    page: str,
    action: str,
    args: dict[str, int],
    row: str | None,
    edits: dict[str, dict[str, int]] | None,
    item: int | None,
) -> None:
    fake = FakeGateway({0, 3})
    device = _dali("M-0002_A-A0AC-20-0000")
    with pytest.raises(ValueError):
        await device.run(
            _bus(fake), page, action, 0, args, row=row, edits=edits, item=item
        )
    with pytest.raises(ValueError, match="channel"):
        await device.run(_bus(fake), "dali", "detect", 1, {})
    assert not fake.writes


@pytest.mark.parametrize(
    ("action", "sent"),
    [
        ("acknowledge_faults", (8, 245, 1, 0, 1)),
        ("broadcast_on", (8, 173, 1, 0, 255)),
        ("broadcast_off", (8, 173, 1, 0, 0)),
        ("identify_converters", (8, 240, 1, 255, 3)),
        ("save_variables", (8, 240, 1, 255, 2)),
    ],
)
async def test_dali_commands(action: str, sent: tuple[int, ...]) -> None:
    fake = FakeGateway(set())
    device = _dali("M-0002_A-A0AD-20-0000")
    assert await device.run(_bus(fake), "dali", action, 1, {}) is None
    on, off = (
        [bytes((8, m, 1, 0, 1)) for m in (244, 243)],
        [bytes((8, m, 1, 0, 0)) for m in (243, 244)],
    )
    assert fake.writes == [*on, bytes(sent), *off]


async def test_set_identification() -> None:
    fake = FakeGateway(set())
    new = _dali("M-0002_A-A0AB-14-0000")
    args = {"mode": 2, "fade_time": 4, "flash_period": 3, "selected": 204}
    args |= {"unselected": 253, "converters": 1}
    assert await new.run(_bus(fake), "general", "set_identification", 0, args) is None
    assert fake.writes == [
        _WRITE_ON,
        bytes((13, 204, 253, 0xF4)) + bytes(6),
        _WRITE_OFF,
    ]
    fake.writes.clear()
    old = _dali("M-0002_A-A0AB-13-0000")
    args = {"mode": 1, "fade_time": 5, "flash_period": 1}
    args |= {"selected": 50, "unselected": 10}
    await old.run(_bus(fake), "general", "set_identification", 0, args)
    assert fake.writes == [
        bytes((13, 127, 25, 0x45)) + bytes(6),
        bytes((8, 203, 0, 0, 25)) + bytes(5),
    ]
    fake.writes.clear()
    await old.run(_bus(fake), "general", "set_identification", 0, args | {"mode": 0})
    assert fake.writes[0] == bytes((13, 127, 25, 0x40)) + bytes(6)


def test_identification_inputs_follow_the_version() -> None:
    new, _ = _dali("M-0002_A-A0AB-14-0000").page("general").actions
    assert [c.value for c in new.params[0].choices] == [0, 2]
    assert {p.key for p in new.params} >= {"converters"}
    light, _ = _dlrx().page("general").actions
    assert [c.value for c in light.params[0].choices] == [0]


@pytest.mark.parametrize(
    ("first", "last", "on", "found"),
    [
        (0, 31, True, (0, 15)),
        (0, 31, False, (32, 47)),
        (32, 47, False, (48, 55)),
        (4, 5, True, (4, 4)),
        (4, 5, False, (6, 6)),
        (6, 6, True, (6, 6)),
        (6, 6, False, (7, 7)),
    ],
)
def test_next_search_range(
    first: int, last: int, on: bool, found: tuple[int, int]
) -> None:
    assert next_search_range(first, last, on) == found


@pytest.mark.parametrize(
    ("first", "last"),
    [(0, 2), (1, 2), (0, 63), (5, 4), (2, 3), (32, 63), (63, 63)],
)
def test_a_search_range_is_aligned(first: int, last: int) -> None:
    with pytest.raises(ValueError):
        next_search_range(first, last, True)


async def test_the_binary_search_finds_every_short_address() -> None:
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(FakeGateway(set()))
    for target in range(64):
        state = await device.run(bus, "binary_search", "start_search", 0, {})
        questions = 0
        while state is not None and state.values["search"]["found"] is None:
            first, last = (
                state.values["search"]["first"],
                state.values["search"]["last"],
            )
            assert isinstance(first, int) and isinstance(last, int)
            lamp_on = first - 1 <= target <= last - 1
            args = {"first": first, "last": last, "lamp_on": lamp_on}
            state = await device.run(bus, "binary_search", "search_step", 0, args)
            questions += 1
        assert state is not None and state.values["search"]["found"] == target + 1
        assert questions == 6


async def test_binary_search() -> None:
    fake = FakeGateway(set())
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(fake)
    state = await device.run(bus, "binary_search", "start_search", 0, {})
    assert state is not None
    assert state.values["search"] == {"first": 1, "last": 32, "found": None}
    assert fake.writes == [*_MODES_ON, bytes((15, 0)) + bytes((255,)) * 4 + bytes(4)]
    fake.writes.clear()
    args = {"first": 2, "last": 3, "lamp_on": False}
    with pytest.raises(ValueError):
        await device.run(bus, "binary_search", "search_step", 0, args)
    args = {"first": 33, "last": 64, "lamp_on": False}
    with pytest.raises(ValueError, match="Not a range"):
        await device.run(bus, "binary_search", "search_step", 0, args)
    args = {"first": 1, "last": 32, "lamp_on": 0}
    with pytest.raises(ValueError, match="true or false"):
        await device.run(bus, "binary_search", "search_step", 0, args)
    args = {"first": 1, "last": 32, "lamp_on": False}
    state = await device.run(bus, "binary_search", "search_step", 0, args)
    assert state is not None
    assert state.values["search"] == {"first": 33, "last": 48, "found": None}
    assert fake.writes[-1] == bytes((15, 0)) + bytes(4) + bytes((255, 255, 0, 0))
    args = {"first": 7, "last": 7, "lamp_on": True}
    state = await device.run(bus, "binary_search", "search_step", 0, args)
    assert state is not None and state.values["search"]["found"] == 7
    # The mask of request 15 has its lowest bit first.
    assert fake.writes[-1] == bytes((15, 0, 0x40)) + bytes(7)
    args = {"first": 7, "last": 7, "lamp_on": False}
    state = await device.run(bus, "binary_search", "search_step", 0, args)
    assert state is not None and state.values["search"]["found"] == 8
    await device.run(bus, "binary_search", "end_identification", 0, {})
    assert fake.writes[-3:] == [bytes((173, 0, 0, 0)), *_MODES_OFF]


async def test_overview() -> None:
    fake = FakeGateway({0, 8, 16}, {2: {0}, 9: {8}})
    fake.individual = {8}
    fake.lists[149] = {2}
    fake.lists[220] = {8, 16}
    fake.items[(222, 8)] = bytes((4,))
    fake.names = {0x82: "Hall", 8: "Desk"}
    fake.items[(140, 0x80)] = bytes((0, 0, 0x44, 0, 0, 0, 0))
    fake.items[(140, 0x87)] = bytes((0, 0, 1))
    fake.items[(139, 0x80)] = bytes((0, 0, 128))
    fake.items[(139, 0x87)] = bytes((0, 0, 255))
    fake.items[(141, 0x80)] = bytes((0, 0, 0b1110_1011))
    fake.items[(140, 7)] = bytes((0, 3))
    fake.items[(139, 0)] = bytes((52,))
    fake.items[(139, 7)] = bytes((0, 0))
    fake.items[(141, 7)] = bytes((0, 0x80))
    fake.items[(236, 0)] = bytes((0x80, 0x01))
    fake.items[(236, 8)] = bytes((0x01, 0x02))
    device = _dali("M-0002_A-A0AC-20-0000")
    state = await device.read(_bus(fake), "overview", 0)
    groups = {r.key: r.cells for r in state.rows["groups"]}
    assert set(groups) == {"2", "9"}
    assert groups["2"] == {
        "name": "Hall",
        "level": 51,
        "function": Label("Staircase"),
        "function_status": Label("Active"),
        "forced": True,
        "burn_in": True,
    }
    assert groups["9"]["name"] is None and groups["9"]["level"] == 100
    assert groups["9"]["function"] == Label("Slave")
    ecgs = {r.key: r.cells for r in state.rows["ecgs"]}
    assert ecgs["0"]["name"] is None and ecgs["0"]["group"] == 3
    assert ecgs["0"]["level"] == 21 and ecgs["0"]["device_type"] == "DALI DT0"
    assert ecgs["0"]["function"] == Label("None") and ecgs["0"]["emergency"] is False
    assert ecgs["8"]["name"] == "Desk" and ecgs["8"]["burn_in"] is None
    assert ecgs["8"]["device_type"] == "DALI DT1, DALI DT8"
    assert ecgs["8"]["function"] == Label("Light controller")
    assert ecgs["8"]["emergency"] is True
    # An emergency converter that does not also switch as an ECG shows no values here.
    assert ecgs["16"]["emergency"] is True and ecgs["16"]["group"] is None
    assert [ecgs["16"][k] for k in ("level", "function", "function_status")] == [
        None,
        None,
        None,
    ]
    # Packages of seven from their first item.
    reads = [w[2:] for w in fake.writes if w[0] == 7 and w[2] in (139, 140, 141)]
    assert reads[:3] == [bytes((140, 0x80)), bytes((140, 0x87)), bytes((139, 0x80))]


@pytest.mark.parametrize(
    ("action", "row", "args", "sent"),
    [
        ("switch_on_group", "2", {}, (8, 190, 0, 0x82, 255, 0)),
        ("switch_off_group", "2", {}, (8, 190, 0, 0x82, 0, 0)),
        ("set_group_level", "2", {"level": 40}, (8, 190, 0, 0x82, 102, 0)),
        ("switch_on_ecg", "7", {}, (8, 190, 0, 7, 255, 1)),
        ("switch_off_ecg", "7", {}, (8, 190, 0, 7, 0, 1)),
        ("set_ecg_level", "7", {"level": 100}, (8, 190, 0, 7, 255, 0)),
        ("activate_group_function", "2", {}, (8, 180, 0, 0x82, 1, 0, 0, 0, 0, 0)),
        ("deactivate_ecg_function", "7", {}, (8, 180, 0, 7, 0, 0, 0, 0, 0, 0)),
    ],
)
async def test_overview_actions(
    action: str, row: str, args: dict[str, int], sent: tuple[int, ...]
) -> None:
    fake = FakeGateway({7}, {2: {7}})
    fake.items[(140, 0x80)] = bytes((0, 0, 4))
    fake.items[(140, 7)] = bytes((2,))
    device = _dali("M-0002_A-A0AB-14-0000")
    assert await device.run(_bus(fake), "overview", action, 0, args, row=row) is None
    assert _commands(fake) == [_WRITE_ON, bytes(sent), _WRITE_OFF]


async def test_a_function_is_switched_only_where_there_is_one() -> None:
    fake = FakeGateway({7}, {2: {7}})
    fake.items[(140, 0x80)] = bytes((0, 0, 3))
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(fake)
    for row in ("2", "7"):
        action = f"activate_{'group' if row == '2' else 'ecg'}_function"
        with pytest.raises(IbusError, match="no additional function"):
            await device.run(bus, "overview", action, 0, {}, row=row)
    # The detail pages switch a slave or staircase function only.
    fake.items[(140, 7)] = bytes((2,))
    with pytest.raises(IbusError, match="no additional function"):
        await device.run(bus, "ecg_detail", "activate_function", 0, {}, item=8)
    assert not _commands(fake)
    await device.run(bus, "overview", "activate_ecg_function", 0, {}, row="7")
    fake.items[(140, 7)] = bytes((1,))
    await device.run(bus, "ecg_detail", "activate_function", 0, {}, item=8)
    assert (
        _commands(fake)
        == [
            _WRITE_ON,
            bytes((8, 180, 0, 7, 1)) + bytes(5),
            _WRITE_OFF,
        ]
        * 2
    )


async def test_the_overview_switches_no_emergency_converter_only() -> None:
    fake = FakeGateway({7}, {2: set()})
    fake.lists[220] = {7}
    device = _dali("M-0002_A-A0AB-14-0000")
    bus = _bus(fake)
    with pytest.raises(IbusError, match="is an emergency converter"):
        await device.run(bus, "overview", "switch_on_ecg", 0, {}, row="7")
    with pytest.raises(IbusError, match="has no ECGs"):
        await device.run(bus, "overview", "switch_on_group", 0, {}, row="2")
    with pytest.raises(IbusError, match="not on output"):
        await device.run(bus, "overview", "switch_on_ecg", 0, {}, row="8")
    assert not _commands(fake)
    # A converter that also switches its lamp as an ECG.
    fake.items[(222, 7)] = bytes((4,))
    await device.run(bus, "overview", "switch_on_ecg", 0, {}, row="7")
    assert _commands(fake) == [_WRITE_ON, bytes((8, 190, 0, 7, 255, 1)), _WRITE_OFF]


async def test_ecg_detail() -> None:
    fake = FakeGateway({3})
    fake.lamp_failures = {3}
    fake.items[(139, 3)] = bytes((26,))
    fake.items[(141, 3)] = bytes((0b1110_1010,))
    fake.items[(140, 0)] = bytes((0, 0, 0, 0x44))
    fake.items[(245, 3)] = (1234).to_bytes(4, "little") + (36).to_bytes(2, "little")
    fake.items[(236, 3)] = bytes((0x00, 0x81))
    fake.lists[229] = {3}
    fake.items[(230, 3)] = bytes((1, 0xA0, 0x0F, 0x58, 0x1B, 2, 0x22))
    fake.items[(231, 3)] = bytes((1, 0x10, 0x0E, 0, 0, 1))
    device = _dali("M-0002_A-A0AC-20-0000")
    state = await device.read(_bus(fake), "ecg_detail", 0, item=4)
    assert state.values["state"] == {
        "present": True,
        "on": True,
        "level": 10,
        "level_value": 26,
        "lamp_failure": True,
        "ecg_failure": False,
        "function": Label("Staircase"),
        "function_status": Label("Standby"),
        # Shown only where the configuration has them.
        "basis_brightness": False,
        "forced": False,
        "burn_in": True,
        "burn_in_configured": True,
        "operating_hours": 1234,
        "burn_in_left": 3.0,
        "device_type": "DALI DT0, DALI DT7",
    }
    assert state.values["colour"] == {
        "colour_configured": True,
        "colour_capable": True,
        "colour_type": Label("Colour temperature"),
        "colour_function": Label("Circadian"),
        "colour_function_active": True,
        "temperature_capable": True,
        "xy_capable": False,
        "rgbw_channels": 1,
        "warmest": 4000,
        "coolest": 7000,
        "colour_temperature": 3600,
    }
    assert not state.notes
    fake.items[(140, 0)] = bytes((0, 0, 0, 0x74))
    state = await device.read(_bus(fake), "ecg_detail", 0, item=4)
    assert state.values["state"]["basis_brightness"] is True
    assert state.values["state"]["forced"] is True
    state = await device.read(_bus(fake), "ecg_detail", 0, item=9)
    assert state.notes == [Label("The ECG is not on the output")]
    with pytest.raises(ValueError, match="ecg"):
        await device.read(_bus(fake), "ecg_detail", 0, item=65)


async def test_a_detail_value_is_found_in_the_package_answered() -> None:
    fake = FakeGateway({10})
    fake.aligned = {139, 141}
    fake.items[(139, 7)] = bytes((0, 0, 0, 128))
    fake.items[(141, 7)] = bytes((0, 0, 0, 0x80))
    state = await _dali("M-0002_A-A0AC-20-0000").read(
        _bus(fake), "ecg_detail", 0, item=11
    )
    assert state.values["state"]["level_value"] == 128
    assert state.values["state"]["level"] == 50 and state.values["state"]["on"]
    assert bytes((7, 0, 139, 10)) in fake.writes


async def test_the_detail_notes_an_emergency_converter_and_an_empty_group() -> None:
    fake = FakeGateway({3})
    fake.items[(236, 3)] = bytes((0, 2))
    device = _dali("M-0002_A-A0AC-20-0000")
    state = await device.read(_bus(fake), "ecg_detail", 0, item=4)
    assert state.notes == [
        Label("An emergency converter: its values are on the emergency page")
    ]
    fake.items[(222, 3)] = bytes((4,))
    assert not (await device.read(_bus(fake), "ecg_detail", 0, item=4)).notes
    state = await device.read(_bus(fake), "group_detail", 0, item=5)
    assert state.notes == [Label("The group has no ECGs")]


async def test_group_detail_without_timers_before_premium_2_0() -> None:
    fake = FakeGateway({3, 4}, {1: {3, 4}})
    fake.ecg_failures = {4}
    fake.items[(139, 0x81)] = bytes((255,))
    fake.items[(141, 0x81)] = bytes((0, 0, 0, 0, 0, 0, 0))
    fake.items[(230, 0x81)] = bytes((4,))
    fake.items[(231, 0x81)] = bytes((4, 0xFF, 0x80, 0x00, 0x11))
    device = _dali("M-0002_A-A0AC-16-0000")
    state = await device.read(_bus(fake), "group_detail", 0, item=2)
    values = state.values["state"]
    assert values["present"] is True and values["ecg_failure"] is True
    assert values["level"] == 100 and values["level_value"] == 255
    assert "operating_hours" not in values
    assert not [w for w in fake.writes if w[:3] == bytes((7, 0, 245))]
    # The colour status tells its own colour type; all four bytes are shown.
    assert state.values["colour"]["rgb"] == "FF800011"
    assert device.page("group_detail").item is not None
    assert "set_operating_hours" not in _actions(device, "group_detail")
    assert "set_operating_hours" in _actions(device, "ecg_detail")


@pytest.mark.parametrize(
    ("page", "item", "action", "args", "sent"),
    [
        ("ecg_detail", 4, "switch_on", {}, (8, 190, 0, 3, 255, 1)),
        ("group_detail", 2, "switch_off", {}, (8, 190, 0, 0x81, 0, 1)),
        ("ecg_detail", 4, "set_level", {"level": 51}, (8, 190, 0, 3, 51, 0)),
        ("ecg_detail", 4, "start_burn_in", {}, (8, 191, 0, 3, 1, 0, 0, 0, 0, 0)),
        ("group_detail", 2, "stop_burn_in", {}, (8, 191, 0, 0x81, 0, 0, 0, 0, 0, 0)),
        (
            "ecg_detail",
            4,
            "set_operating_hours",
            {"hours": 1000},
            (8, 155, 0, 3, 0xE8, 0x03),
        ),
        (
            "ecg_detail",
            4,
            "set_colour_temperature",
            {"temperature": 5000},
            (8, 185, 0, 3, 1, 0x88, 0x13),
        ),
        (
            "group_detail",
            2,
            "set_colour",
            {"red": 1, "green": 2, "blue": 3, "white": 50},
            (8, 185, 0, 0x81, 5, 1, 2, 3, 127),
        ),
    ],
)
async def test_detail_actions(
    page: str, item: int, action: str, args: dict[str, int], sent: tuple[int, ...]
) -> None:
    fake = FakeGateway({3}, {1: {3}})
    fake.lists[229] = {3}
    fake.items[(140, 0)] = bytes((0, 0, 0, 0x40))
    fake.items[(140, 0x80)] = bytes((0, 0x40))
    fake.items[(230, 3)] = bytes((1, 0xA0, 0x0F, 0x58, 0x1B))
    fake.items[(230, 0x81)] = bytes((5,))
    device = _dali("M-0002_A-A0AC-20-0000")
    assert await device.run(_bus(fake), page, action, 0, args, item=item) is None
    assert _commands(fake) == [_WRITE_ON, bytes(sent), _WRITE_OFF]


async def test_detail_actions_check_the_configuration() -> None:
    fake = FakeGateway({3, 4})
    fake.lists[229] = {3}
    fake.items[(230, 3)] = bytes((1, 0xA0, 0x0F, 0x58, 0x1B))
    device = _dali("M-0002_A-A0AC-20-0000")
    bus = _bus(fake)
    with pytest.raises(IbusError, match="Burn-in is not configured"):
        await device.run(bus, "ecg_detail", "start_burn_in", 0, {}, item=4)
    with pytest.raises(ValueError, match="between 4000 and 7000"):
        args = {"temperature": 3000}
        await device.run(bus, "ecg_detail", "set_colour_temperature", 0, args, item=4)
    with pytest.raises(IbusError, match="no RGB"):
        args = {"red": 1, "green": 2, "blue": 3, "white": 0}
        await device.run(bus, "ecg_detail", "set_colour", 0, args, item=4)
    with pytest.raises(IbusError, match="no colour temperature"):
        args = {"temperature": 5000}
        await device.run(bus, "ecg_detail", "set_colour_temperature", 0, args, item=5)
    fake.lists[229] = set()
    with pytest.raises(IbusError, match="does not report colour control"):
        args = {"temperature": 5000}
        await device.run(bus, "ecg_detail", "set_colour_temperature", 0, args, item=4)
    with pytest.raises(IbusError, match="not on output"):
        await device.run(bus, "ecg_detail", "switch_on", 0, {}, item=10)
    with pytest.raises(IbusError, match="has no ECGs"):
        await device.run(bus, "group_detail", "switch_on", 0, {}, item=3)
    fake.items[(236, 3)] = bytes((0, 2))
    with pytest.raises(IbusError, match="is an emergency converter"):
        await device.run(bus, "ecg_detail", "switch_on", 0, {}, item=4)
    assert not _commands(fake)


async def test_emergency_page() -> None:
    fake = FakeGateway({2, 5, 6})
    fake.lamp_failures = {5}
    fake.lists[220] = {2, 5, 6}
    # The converter values come four at a time from the first converter asked for.
    fake.items[(221, 2)] = bytes((127, 0, 0, 255))
    fake.items[(221, 5)] = bytes((254, 0, 0, 0))
    fake.items[(221, 6)] = bytes((255,))
    fake.items[(223, 2)] = bytes((0b0110_0001,))
    fake.items[(223, 5)] = bytes((0b1000_0011,))
    fake.items[(223, 6)] = bytes((0b0000_1100,))
    fake.items[(224, 2)] = bytes((2, 1, 0x51, 0, 200))
    fake.items[(224, 5)] = bytes((5, 4, 0x80, 100, 0))
    fake.items[(222, 2)] = bytes((8,))
    device = _dali("M-0002_A-A0AC-14-0000")
    state = await device.read(_bus(fake), "emergency", 0)
    rows = {r.key: r.cells for r in state.rows["devices"]}
    assert rows["2"] == {
        "lamp_failure": False,
        "level": 50,
        "test": Label("Function test"),
        "test_status": Label("Idle"),
        "manual": True,
        "rest": True,
        "inhibit": False,
        "automatic_test": True,
        "result": Label("Not passed"),
        "timeout": True,
        "converter_failure": True,
        "battery": None,
    }
    assert rows["5"]["level"] == 100 and rows["5"]["lamp_failure"] is True
    assert rows["5"]["test"] == Label("Duration test") and rows["5"]["inhibit"]
    assert rows["5"]["result"] == Label("Not passed") and rows["5"]["battery"] == 39.4
    assert rows["6"]["level"] is None and rows["6"]["test_status"] == Label("Pending")
    assert rows["6"]["result"] is None and rows["6"]["battery"] is None
    assert [w for w in fake.writes if w[:3] == bytes((7, 0, 221))] == [
        bytes((7, 0, 221, e)) for e in (2, 5, 6)
    ]


async def test_emergency_values_of_a_later_package_are_found() -> None:
    fake = FakeGateway({5})
    fake.lists[220] = {5}
    stale = fake._lookup  # type: ignore[reportPrivateUsage]

    def aligned(output: int, kind: int, item: int) -> None:
        stale(output, kind, item)
        if kind in (221, 222, 223):
            fake.content = bytes((kind, output, 4, 0, 52, 0, 0, 0, 0, 0))

    fake._lookup = aligned  # type: ignore[method-assign]
    state = await _dali("M-0002_A-A0AC-14-0000").read(_bus(fake), "emergency", 0)
    assert state.rows["devices"][0].cells["level"] == 21


def test_battery_test_results_and_immediate_battery() -> None:
    old = _dali("M-0002_A-A0AC-14-0000")
    cells = old.emergency_cells(False, 0, 4, bytes((8, 0, 254, 9)), 0)
    assert cells["result"] == Label("Not passed") and cells["battery"] == 100.0
    assert cells["timeout"] is None
    new = _dali("M-0002_A-A0AC-16-0000")
    cells = new.emergency_cells(False, 0, 0x0C, bytes((0, 0, 254, 0)), 0)
    assert cells["result"] is None and cells["battery"] == 0.0
    assert "rest" in cells


async def test_emergency_actions() -> None:
    fake = FakeGateway({2})
    fake.lists[220] = {2}
    device = _dali("M-0002_A-A0AC-20-0000")
    bus = _bus(fake)
    state = await device.run(bus, "emergency", "start_test", 0, {"test": 3}, row="2")
    assert state is not None and [r.key for r in state.rows["devices"]] == ["2"]
    await device.run(bus, "emergency", "stop_test", 0, {}, row="2")
    assert _commands(fake) == [
        _WRITE_ON,
        bytes((8, 232, 0, 2, 3)),
        _WRITE_OFF,
        _WRITE_ON,
        bytes((8, 232, 0, 2, 0)),
        _WRITE_OFF,
    ]
    # Only the DGN/S sets the emergency level.
    assert "set_emergency_level" not in _actions(device, "emergency")
    with pytest.raises(IbusError, match="no emergency converter"):
        await device.run(bus, "emergency", "stop_test", 0, {}, row="3")
    with pytest.raises(ValueError):
        device.page("emergency").action("start_test")[0].check({"test": 4})


@pytest.mark.parametrize(
    ("state", "startable"), [(0, True), (1, False), (2, False), (3, True)]
)
async def test_a_test_starts_when_idle_or_interrupted_and_stops_otherwise(
    state: int, startable: bool
) -> None:
    fake = FakeGateway({2})
    fake.lists[220] = {2}
    fake.items[(223, 2)] = bytes((state << 3 | 1,))
    device = _dali("M-0002_A-A0AC-20-0000")
    bus = _bus(fake)
    allowed, refused = ("start_test", "stop_test")[:: 1 if startable else -1]
    arguments = {"start_test": {"test": 1}, "stop_test": {}}
    with pytest.raises(IbusError, match="pending or running"):
        await device.run(bus, "emergency", refused, 0, arguments[refused], row="2")
    assert not _commands(fake)
    await device.run(bus, "emergency", allowed, 0, arguments[allowed], row="2")
    test = 1 if allowed == "start_test" else 0
    assert _commands(fake) == [_WRITE_ON, bytes((8, 232, 0, 2, test)), _WRITE_OFF]


async def test_a_test_result_of_another_converter_is_not_taken() -> None:
    fake = FakeGateway({2})
    fake.lists[220] = {2}
    fake.items[(224, 2)] = bytes((2, 0, 0x40))
    fake.items[(223, 2)] = bytes((1,))
    # The gateway still answers for converter 8 first.
    fake.stale = {bytes((7, 0, 224, 2)): [bytes((224, 0, 2, 7, 0, 0, 0, 0, 0, 0))]}
    device = _dali("M-0002_A-A0AC-14-0000")
    state = await device.read(_bus(fake), "emergency", 0)
    assert state.rows["devices"][0].cells["result"] == Label("Not passed")
    fake.stale = {}
    fake.items[(224, 2)] = bytes((7, 0, 0x40))
    with pytest.raises(IbusError, match="did not answer request 7"):
        await device.read(_bus(fake), "emergency", 0)


async def test_report() -> None:
    fake = FakeGateway({0, 1}, {0: {0, 1}})
    fake.ecg_failures = {9}
    fake.individual = {9}
    fake.lists[149] = {0}
    fake.names = {0x80: "Hall", 9: "Spare"}
    fake.items[(236, 0)] = bytes((0, 0x40))
    device = _dali("M-0002_A-A0AC-20-0000")
    state = await device.read(_bus(fake), "report", 0)
    ecgs = {r.key: r.cells for r in state.rows["ecgs"]}
    assert ecgs["0"] == {"name": None, "group": 1, "device_type": "DALI DT6"}
    assert ecgs["9"] == {"name": "Spare", "group": None, "device_type": ""}
    assert state.rows["groups"][0].cells == {"name": "Hall", "members": "1, 2"}


async def test_the_report_has_every_output_whichever_is_shown() -> None:
    fake = FakeGateway({0, 1}, {0: {0, 1}})
    fake.names = {0x80: "Hall"}
    device = _dali("M-0002_A-A0AB-14-0000")
    shown = await device.read(_bus(fake), "report", 1)
    fake.writes.clear()
    report = await device.run(_bus(fake), "general", "save_report", 1, {})
    assert isinstance(report, Report)
    assert re.fullmatch(r"DaliReport_\d{4}(_\d{2}){5}", report.name)
    assert [p.heading for p in report.parts] == [Label("Output A"), Label("Output B")]
    assert all(p.page is device.page("report") for p in report.parts)
    assert report.parts[1].state == shown
    # Both outputs are read, and nothing is changed.
    assert {w[1] for w in fake.writes if w[0] == 7} == {0, 1}
    assert not _commands(fake)
    assert not device.page("general").action("save_report")[0].changes


async def test_light_controller_report() -> None:
    fake = FakeGateway({0, 1}, {0: {0}}, object_index=5)
    fake.properties = {203: b"Hall\0\0"}
    report = await _dlrx().run(_bus(fake), "general", "save_report", 0, {})
    assert isinstance(report, Report)
    assert [p.heading for p in report.parts] == [Label("Output A")]
    assert report.parts[0].state.rows["groups"][0].cells == {
        "name": "Hall",
        "members": "1",
    }


async def test_light_controller_dali_part() -> None:
    fake = FakeGateway({0, 1}, {0: {0}}, object_index=5)
    fake.properties = {220: b"\x00", 203: b"Hall\0\0", 210: b"  Desk  "}
    device = _dlrx()
    bus = _bus(fake)
    general = await device.read(bus, "general", 0)
    assert general.values["gateway"] == {"automatic_addressing": False}
    assert "conflict" in general.values["output"]
    state = await device.read(bus, "dali", 0)
    rows = {r.key: r.cells for r in state.rows["ecgs"]}
    assert set(rows["0"]) == {
        "group",
        "present",
        "lamp_failure",
        "ecg_failure",
        "monitored",
        "conflict",
    }
    groups = state.rows["groups"]
    assert groups[0].cells == {"name": "Hall", "members": "1"}
    assert groups[7].cells == {"name": "Desk", "members": ""}
    assert bytes((7, 0, 237, 0)) not in fake.writes
    await device.run(bus, "dali", "assign", 0, {}, edits={"1": {"group": 16}})
    assert fake.groups[15] == {1}
    await device.run(bus, "dali", "identify_ecg", 0, {}, row="1")
    assert bytes((9, 173, 0, 0, 0, 133, 0, 1, 255)) in fake.writes
    report = await device.read(bus, "report", 0)
    assert {r.key: r.cells["device_type"] for r in report.rows["ecgs"]} == {
        "0": "DALI DT0",
        "1": "DALI DT0",
    }
    fake.properties[220] = b"\x01"
    with pytest.raises(IbusError, match="automatic DALI addressing"):
        await device.run(bus, "dali", "reset_all", 0, {})
    # Without the property the light controller does not tell.
    del fake.properties[220]
    general = await device.read(bus, "general", 0)
    assert general.values["gateway"] == {"automatic_addressing": None}
    with pytest.raises(IbusError, match="does not tell"):
        await device.run(bus, "dali", "start_addressing", 0, {})
    assert not [w for w in fake.writes if w[:2] in (bytes((8, 240)), bytes((8, 241)))]


def test_light_controller_groups() -> None:
    device = _dlrx("DLR/A 4.8.1.1", 8)
    (table, groups) = device.page("dali").blocks
    assert isinstance(table, Table) and isinstance(groups, Table)
    (column,) = [c for c in table.columns if c.key == "group"]
    assert column.edit is not None and len(column.edit.choices) == 9


def test_percent_conversions() -> None:
    assert [dali.to_percent(v) for v in (0, 1, 3, 128, 254, 255)] == [
        0,
        1,
        2,
        51,
        99,
        100,
    ]
    assert dali.to_percent(127, 254) == 50 and dali.to_percent(254, 254) == 100
    assert [dali.from_percent(p) for p in (0, 1, 40, 100)] == [0, 2, 102, 255]
    assert dali.battery_percent(255) is None and dali.battery_percent(254) == 100.0
