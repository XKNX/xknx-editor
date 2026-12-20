"""The ABB Universal Dimming Actuators UD/S against an actuator that answers its function
property requests."""

from __future__ import annotations

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import IbusError, ParamValue
from xknxeditor.vendor.ibus.uds import (
    ACTIVE,
    DISABLED_NOTE,
    ERROR,
    FAULTS,
    INACTIVE,
    LOAD_TYPES,
    NO_SEVERITY,
    OFF,
    ON,
    UNKNOWN,
    UNKNOWN_FAULT,
    WARNING,
    DimmingActuator,
    device,
    examples,
    fault,
    load_type,
    percent,
    percent_rounded_up,
    severity,
)

CONTROL4 = 0x01D6


class FakeDimmer:
    """Answers as the demo actuator of the vendor tool with six channels: outputs A to D on
    channels A to D, outputs E and F bundled on channel F, channel D disabled."""

    def __init__(self) -> None:
        self.configuration = bytes((1, 6, 6, 1, 2, 4, 8, 32, 32))
        self.channels = {
            ch: bytes((2, ch, 0 if ch == 3 else 128, 0, 0, 0)) for ch in range(6)
        }
        self.statuses = {
            0: bytes((5, 0, 4, 123, 6)),
            1: bytes((5, 1, 10, 27, 0)),
            2: bytes((5, 2, 0, 82, 9)),
            3: bytes((5, 3, 4, 33, 4)),
            4: bytes((5, 4, 3, 44, 1)),
            5: bytes((5, 5, 1, 0, 3)),
        }
        self.outputs = bytes((8, 6, 6, 1, 2, 3, 4, 5))
        self.requests: list[bytes] = []
        # The requests and the pauses after them, in their order.
        self.log: list[bytes | float] = []

    @property
    def services(self) -> list[bytes]:
        return [r for r in self.requests if r[1] == 3]

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        assert (object_index, property_id) == (7, 201) and data[0] == 0
        self.requests.append(data)
        self.log.append(data)
        command = data[1]
        if command == 1:
            return self.configuration
        if command == 2:
            return self.channels[data[2]]
        if command == 5:
            return self.statuses[data[2]]
        if command == 8:
            return self.outputs
        assert command == 3 and len(data) == 5
        return b""

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        raise AssertionError("no property read")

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
        raise AssertionError("no property write")


class RecordingBus(Bus):
    """A bus that notes its pauses instead of waiting."""

    def __init__(self, fake: FakeDimmer) -> None:
        super().__init__(fake, interval=0)
        self.fake = fake

    async def sleep(self, seconds: float) -> None:
        self.fake.log.append(seconds)


def _dimmer(number: int = 0x4A16) -> DimmingActuator:
    found = device(ABB, number, 0x13)
    assert isinstance(found, DimmingActuator)
    return found


async def _run(
    fake: FakeDimmer,
    action: str,
    channel: int,
    args: dict[str, ParamValue] | None = None,
) -> None:
    result = await _dimmer().run(
        RecordingBus(fake), "detail", action, 0, args or {}, item=channel
    )
    assert result is None


@pytest.mark.parametrize(
    ("manufacturer", "number", "name", "channels"),
    [
        (ABB, 0x4A11, "UD/S1.1260.2.1", 1),
        (ABB, 0x4A14, "UD/S4.210.2.1", 4),
        (BUSCH_JAEGER, 0x4A14, "UD/S4.210.2.11", 4),
        (VIMAR, 0x4A14, "52-4.210.2.1", 4),
        (CONTROL4, 0x4A14, "UD/S4.210.2.41", 4),
        (ABB, 0x4A16, "UD/S6.210.2.1", 6),
        (BUSCH_JAEGER, 0x4A22, "UD/S2.315.2.11", 2),
        (ABB, 0x4A24, "UD/S4.315.2.1", 4),
        (BUSCH_JAEGER, 0x4A26, "UD/S6.315.2.11", 6),
    ],
)
def test_applications(manufacturer: int, number: int, name: str, channels: int) -> None:
    assert isinstance(device(manufacturer, number, 0x1F), DimmingActuator)
    found = device(manufacturer, number, 0x11)
    assert isinstance(found, DimmingActuator)
    assert found.product.name == name and found.channels == ()
    assert found.channel_count == channels
    item = found.page("detail").item
    assert item is not None and [c.label for c in item.choices][-1] == (
        f"Channel {'ABCDEF'[channels - 1]}"
    )


@pytest.mark.parametrize(
    ("manufacturer", "number", "version"),
    [
        (VIMAR, 0x4A22, 0x11),  # Vimar and Control4 sell the UD/S4.210.2.1 only
        (VIMAR, 0x4A16, 0x11),
        (CONTROL4, 0x4A11, 0x13),
        (CONTROL4, 0x4A16, 0x13),
        (CONTROL4, 0x4A22, 0x13),
        (CONTROL4, 0x4A24, 0x13),
        (CONTROL4, 0x4A26, 0x13),
        # The PEI programs of the same numbers.
        (ABB, 0x4A14, 0x23),
        (BUSCH_JAEGER, 0x4A14, 0x20),
        (ABB, 0x4A16, 0x23),
        (BUSCH_JAEGER, 0x4A16, 0x20),
        (ABB, 0x4A22, 0x23),
        (ABB, 0x4A24, 0x23),
        (ABB, 0x4A26, 0x23),
        (CONTROL4, 0x4A14, 0x23),
        (0x0071, 0x4A61, 0x24),  # another manufacturer's 4A61
        (ABB, 0x4A21, 0x11),  # not offered by the tool
        (ABB, 0x4A61, 0x11),
        (ABB, 0x4A62, 0x11),
        (ABB, 0x4A64, 0x11),
        (ABB, 0x4A66, 0x11),
        (ABB, 0x4A14, 0x0F),
        (0x0048, 0x4A14, 0x11),
    ],
)
def test_other_applications(manufacturer: int, number: int, version: int) -> None:
    assert device(manufacturer, number, version) is None


def test_texts() -> None:
    assert fault(0) is FAULTS[0] and fault(11) is FAULTS[11]
    assert fault(12) is UNKNOWN_FAULT
    assert [severity(v) for v in (0, 1, 3, 7, 8, 10, 11, 12)] == [
        NO_SEVERITY,
        ERROR,
        WARNING,
        WARNING,
        WARNING,
        WARNING,
        ERROR,
        UNKNOWN,
    ]
    assert load_type(5) is LOAD_TYPES[5] and load_type(7) == 7
    levels = (0, 1, 123, 254, 255)
    assert [percent(v) for v in levels] == [0, 0, 48, 100, 100]
    assert [percent_rounded_up(v) for v in levels] == [0, 1, 49, 99, 100]


async def test_overview_lists_the_enabled_channels() -> None:
    fake = FakeDimmer()
    state = await _dimmer().read(Bus(fake), "overview", 0)
    rows = state.rows["channels"]
    assert [(r.key, r.label) for r in rows] == [
        ("0", "A"),
        ("1", "B"),
        ("2", "C"),
        ("4", "E"),
        ("5", "F"),
    ]
    assert rows[0].cells == {
        "parameterized_load": LOAD_TYPES[0],
        "detected_load": LOAD_TYPES[4],
        "brightness": 49,
        "level": 123,
        "forced_operation": INACTIVE,
        "fault": FAULTS[6],
        "severity": ERROR,
        "outputs": "A",
    }
    assert rows[1].cells["forced_operation"] is ACTIVE
    assert rows[1].cells["detected_load"] is LOAD_TYPES[2]
    assert rows[3].cells["outputs"] == ""
    assert rows[4].cells["outputs"] == "E, F"
    assert fake.requests[:7] == [
        b"\x00\x01",
        b"\x00\x02\x00",
        b"\x00\x05\x00",
        b"\x00\x02\x01",
        b"\x00\x05\x01",
        b"\x00\x02\x02",
        b"\x00\x05\x02",
    ]
    # The disabled channel is not asked for its status.
    assert b"\x00\x05\x03" not in fake.requests


async def test_overview_follows_the_reported_channels() -> None:
    fake = FakeDimmer()
    fake.configuration = bytes((1, 2, 4, 1, 3))
    state = await _dimmer().read(Bus(fake), "overview", 0)
    rows = state.rows["channels"]
    assert [r.label for r in rows] == ["A", "B"]
    # Output B carries both channel bits: the lowest wins; C and D are missing.
    assert rows[0].cells["outputs"] == "A, B" and rows[1].cells["outputs"] == ""


async def test_output_statuses() -> None:
    fake = FakeDimmer()
    state = await _dimmer().read(Bus(fake), "outputs", 0)
    rows = state.rows["outputs"]
    assert [(r.label, r.cells["channel"]) for r in rows] == [
        ("A", "A"),
        ("B", "B"),
        ("C", "C"),
        ("D", "D"),
        ("E", "F"),
        ("F", "F"),
    ]
    assert rows[0].cells["fault"] is FAULTS[6] and rows[0].cells["severity"] is ERROR
    assert rows[3].cells["severity"] is WARNING
    assert fake.requests == [b"\x00\x01", b"\x00\x08"]


async def test_an_output_without_a_channel() -> None:
    fake = FakeDimmer()
    fake.configuration = bytes((1, 1, 2, 1))
    fake.outputs = bytes((8, 3, 0, 0, 0))
    state = await _dimmer().read(Bus(fake), "outputs", 0)
    rows = state.rows["outputs"]
    # One row per physical output; the extra state in the answer is left out.
    assert [(r.label, r.cells["channel"]) for r in rows] == [("A", "A"), ("B", None)]
    assert rows[1].cells["fault"] is FAULTS[0]


async def test_outputs_left_out_of_the_answer_have_no_state() -> None:
    fake = FakeDimmer()
    fake.outputs = bytes((8, 2, 6, 1))
    rows = (await _dimmer().read(Bus(fake), "outputs", 0)).rows["outputs"]
    assert [r.label for r in rows] == ["A", "B", "C", "D", "E", "F"]
    assert rows[1].cells["fault"] is FAULTS[1]
    assert all(
        r.cells["fault"] is None and r.cells["severity"] is None for r in rows[2:]
    )
    assert rows[2].cells["channel"] == "C"


async def test_detail_of_a_channel() -> None:
    fake = FakeDimmer()
    state = await _dimmer().read(Bus(fake), "detail", 0, item=2)
    # The detail rounds the level to the nearest percent, the overview up.
    assert state.values == {
        "status": {
            "state": ON,
            "parameterized_load": LOAD_TYPES[0],
            "detected_load": LOAD_TYPES[0],
            "brightness": 32,
            "level": 82,
            "forced_operation": INACTIVE,
            "fault": FAULTS[9],
            "severity": ERROR,
        }
    }
    assert fake.requests == [b"\x00\x01", b"\x00\x02\x02", b"\x00\x05\x02"]
    state = await _dimmer().read(Bus(fake), "detail", 0, item=5)
    assert state.values["status"]["state"] is OFF


async def test_detail_of_a_disabled_channel() -> None:
    fake = FakeDimmer()
    state = await _dimmer().read(Bus(fake), "detail", 0, item=3)
    assert state.notes == [DISABLED_NOTE] and not state.values
    assert fake.requests == [b"\x00\x01", b"\x00\x02\x03"]


@pytest.mark.parametrize(
    ("action", "args", "sent"),
    [
        ("switch_on", {}, (0, 3, 1, 1, 1)),
        ("switch_off", {}, (0, 3, 1, 1, 0)),
        ("set_level", {"level": 200}, (0, 3, 1, 2, 200)),
        ("load_test", {}, (0, 3, 1, 6, 1)),
    ],
)
async def test_services(
    action: str, args: dict[str, ParamValue], sent: tuple[int, ...]
) -> None:
    fake = FakeDimmer()
    await _run(fake, action, 1, args)
    # A pause after each query, none after the service.
    assert fake.log == [b"\x00\x01", 0.001, b"\x00\x02\x01", 0.001, bytes(sent)]


@pytest.mark.parametrize(
    ("level", "overview", "detail"),
    [(1, 1, 0), (123, 49, 48), (254, 99, 100), (255, 100, 100)],
)
async def test_brightness_in_percent(level: int, overview: int, detail: int) -> None:
    fake = FakeDimmer()
    fake.statuses[0] = bytes((5, 0, 0, level, 0))
    state = await _dimmer().read(Bus(fake), "overview", 0)
    assert state.rows["channels"][0].cells["brightness"] == overview
    state = await _dimmer().read(Bus(fake), "detail", 0, item=0)
    assert state.values["status"]["brightness"] == detail


async def test_every_query_is_followed_by_a_pause() -> None:
    fake = FakeDimmer()
    await _dimmer().read(RecordingBus(fake), "overview", 0)
    assert len(fake.log) == 2 * len(fake.requests)
    assert fake.log[1::2] == [0.001] * len(fake.requests)
    assert fake.log[::2] == fake.requests


async def test_the_reported_channels_bound_detail_and_actions() -> None:
    fake = FakeDimmer()
    fake.configuration = bytes((1, 2, 6, 1, 2, 0, 0, 0, 0))
    with pytest.raises(IbusError, match="no channel C: it reports 2 channels"):
        await _dimmer().read(Bus(fake), "detail", 0, item=2)
    with pytest.raises(IbusError, match="no channel E"):
        await _run(fake, "switch_on", 4)
    assert fake.requests == [b"\x00\x01", b"\x00\x01"]
    await _run(fake, "switch_on", 1)
    assert fake.services == [bytes((0, 3, 1, 1, 1))]


@pytest.mark.parametrize("answer", [(1, 7, 6), (1, 6, 7), (1, 5, 255)])
async def test_more_than_the_product_has_is_an_error(answer: tuple[int, ...]) -> None:
    fake = FakeDimmer()
    fake.configuration = bytes(answer) + bytes(8)
    for page in ("overview", "detail", "outputs"):
        with pytest.raises(IbusError, match="the product has 6"):
            await _dimmer().read(Bus(fake), page, 0, item=0)
    with pytest.raises(IbusError, match="the product has 6"):
        await _run(fake, "switch_on", 0)
    assert not fake.services


async def test_only_an_error_is_acknowledged() -> None:
    fake = FakeDimmer()
    await _run(fake, "acknowledge_fault", 0)
    assert fake.services == [bytes((0, 3, 0, 7, 1))]
    for channel in (1, 5):  # no error, and a warning (no load)
        with pytest.raises(IbusError, match="no error to acknowledge"):
            await _run(fake, "acknowledge_fault", channel)
    assert len(fake.services) == 1


async def test_a_disabled_channel_takes_no_service() -> None:
    fake = FakeDimmer()
    with pytest.raises(IbusError, match="Channel D is not enabled"):
        await _run(fake, "switch_on", 3)
    assert not fake.services


@pytest.mark.parametrize("item", [6, -1, None, True, 1.0])
async def test_the_channel_is_checked(item: ParamValue | None) -> None:
    fake = FakeDimmer()
    with pytest.raises(ValueError, match="Unknown channel"):
        await _dimmer().read(Bus(fake), "detail", 0, item=item)
    with pytest.raises(ValueError, match="Unknown channel"):
        await _dimmer().run(Bus(fake), "detail", "switch_on", 0, {}, item=item)
    assert not fake.requests


async def test_a_four_channel_dimmer_has_no_channel_e() -> None:
    with pytest.raises(ValueError, match="Unknown channel"):
        await _dimmer(0x4A14).read(Bus(FakeDimmer()), "detail", 0, item=4)


async def test_arguments_and_pages_are_checked() -> None:
    fake = FakeDimmer()
    with pytest.raises(ValueError, match="level"):
        await _run(fake, "set_level", 0, {"level": 256})
    with pytest.raises(ValueError, match="Unknown action"):
        await _dimmer().run(Bus(fake), "overview", "switch_on", 0, {}, item=0)
    with pytest.raises(ValueError, match="channel"):
        await _dimmer().read(Bus(fake), "overview", 1)
    assert not fake.requests


@pytest.mark.parametrize(
    ("change", "page"),
    [
        ("configuration", "overview"),
        ("short_configuration", "overview"),
        ("channel", "detail"),
        ("status", "detail"),
        ("outputs", "outputs"),
    ],
)
async def test_a_wrong_answer_is_an_error(change: str, page: str) -> None:
    fake = FakeDimmer()
    if change == "configuration":
        fake.configuration = bytes((2, 6, 6))
    elif change == "short_configuration":
        fake.configuration = bytes((1, 6))
    elif change == "channel":
        fake.channels[0] = bytes((2, 1, 128, 0, 0, 0))
    elif change == "status":
        fake.statuses[0] = bytes((5, 0, 0, 0))
    else:
        fake.outputs = bytes((5,))
    with pytest.raises(IbusError, match="no valid answer"):
        await _dimmer().read(Bus(fake), page, 0, item=0)


def test_examples_are_consistent() -> None:
    found = examples()
    assert len(found) == 6
    for example in found:
        assert [p.key for p in example.pages()] == ["overview", "detail", "outputs"]
        for page in example.pages():
            for action in page.actions:
                assert page.action(action.key) == (action, None)
            if page.item is not None:
                page.item.check(page.item.default)
