"""The couplers between the interface and a device, and the APDU length they pass."""

from __future__ import annotations

import pytest
from xknx.exceptions import (
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    DeviceDescriptorRead,
    PropertyExtValueRead,
    PropertyExtValueResponse,
    PropertyValueRead,
    PropertyValueResponse,
)

from xknxeditor.download.data_secure import KeysNotAccepted
from xknxeditor.download.errors import (
    ConnectionDisturbed,
    ConnectionNotTaken,
    FrameNotSent,
    ManagementAckTimeout,
)
from xknxeditor.download.programmer import DeviceProgrammer, negotiated_apdu_length
from xknxeditor.download.route import (
    CouplerAnswer,
    KeptAnswers,
    RouteLimits,
    _read_routing_resource,  # pyright: ignore[reportPrivateUsage]
    ask_coupler,
    read_max_routing_apdu_length,
    route_couplers,
    route_max_apdu_length,
    route_steps,
)
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_location_t import ResourceLocation

from .conftest import FakeDevice


def _addresses(*texts: str) -> list[IndividualAddress]:
    return [IndividualAddress(text) for text in texts]


@pytest.mark.parametrize(
    ("interface", "device", "couplers"),
    [
        # Same line: no coupler.
        ("1.3.5", "1.3.39", []),
        # Main line to a line (issue #242/#245: interface 1.0.58, device 1.3.39).
        ("1.0.58", "1.3.39", ["1.3.0"]),
        # Line to line in one area: both line couplers.
        ("1.2.7", "1.3.39", ["1.2.0", "1.3.0"]),
        # Line to main line.
        ("1.3.39", "1.0.58", ["1.3.0"]),
        # Line in one area to a line in another: line, area, area, line coupler.
        ("1.2.7", "2.4.1", ["1.2.0", "1.0.0", "2.0.0", "2.4.0"]),
        # Backbone to a line.
        ("0.0.5", "2.4.1", ["2.0.0", "2.4.0"]),
        # A coupler as target is reached on its primary side: it is no coupler on the route.
        ("1.0.58", "1.3.0", []),
        ("0.0.5", "2.4.0", ["2.0.0"]),
    ],
)
def test_couplers_on_the_route(
    interface: str, device: str, couplers: list[str]
) -> None:
    assert route_couplers(IndividualAddress(interface), IndividualAddress(device)) == (
        _addresses(*couplers)
    )


class _Manager:
    def __init__(self, device: FakeDevice | None) -> None:
        self.device = device
        self.closed = False

    async def open(self) -> FakeDevice:
        if self.device is None:
            raise ManagementConnectionTimeout("no answer")
        return self.device

    async def close(self) -> None:
        self.closed = True


def _coupler(
    max_apdu_length: int | None,
    *,
    descriptor: int = 0x0705,
    routing: int | None = None,
    routers: int = 1,
    manufacturer: int = 0x0083,
) -> FakeDevice:
    """A coupler reporting ``max_apdu_length`` in its device object and ``routing`` in the
    last of its ``routers`` router objects (none when ``None``)."""
    object_types = {0: 0}
    if routing is not None:
        object_types.update({index: 6 for index in range(1, routers + 1)})
    coupler = FakeDevice(object_types=object_types, descriptor=descriptor)
    coupler.properties[(0, 12)] = manufacturer.to_bytes(2, "big")
    if max_apdu_length is not None:
        coupler.properties[(0, 56)] = max_apdu_length.to_bytes(2, "big")
    if routing is not None:
        coupler.properties[(routers, 58)] = routing.to_bytes(2, "big")
    return coupler


async def _route_limit(
    couplers: dict[str, FakeDevice | None],
) -> tuple[int | None, dict[str, _Manager]]:
    managers = {address: _Manager(device) for address, device in couplers.items()}
    limit = await route_max_apdu_length(
        _addresses(*couplers), lambda address: managers[str(address)]
    )
    return limit, managers


async def test_the_coupler_limits_the_route() -> None:
    limit, managers = await _route_limit({"1.3.0": _coupler(55)})
    assert limit == 55
    assert managers["1.3.0"].closed


async def test_the_narrowest_coupler_limits_the_route() -> None:
    limit, _ = await _route_limit(
        {"1.2.0": _coupler(210), "1.0.0": _coupler(55), "2.0.0": _coupler(248)}
    )
    assert limit == 55


async def test_a_coupler_without_an_answer_does_not_limit_the_route() -> None:
    # The memory-service fallback still finds the block size such a line takes.
    limit, managers = await _route_limit({"1.0.0": None, "1.3.0": _coupler(55)})
    assert limit == 55
    assert managers["1.0.0"].closed
    assert (await _route_limit({"1.0.0": None}))[0] is None


class _Silent(FakeDevice):
    """A coupler that answers its device descriptor and nothing after it."""

    async def request(self, payload: object, expected: object) -> object:
        if isinstance(payload, PropertyValueRead):
            raise ManagementConnectionTimeout("no answer")
        return await super().request(payload, expected)  # type: ignore[arg-type]


class _Unreachable(FakeDevice):
    """A coupler connected to that does not answer its device descriptor."""

    async def request(self, payload: object, expected: object) -> object:
        raise ManagementConnectionTimeout("no answer")


async def test_a_coupler_failing_to_tell_what_it_passes_passes_standard_frames() -> (
    None
):
    limit, managers = await _route_limit(
        {"1.2.0": _Silent(object_types={0: 0}), "1.3.0": _coupler(55)}
    )
    assert limit == 15
    assert managers["1.2.0"].closed


async def test_a_coupler_without_a_device_descriptor_does_not_limit_the_route() -> None:
    limit, managers = await _route_limit(
        {"1.2.0": _Unreachable(object_types={0: 0}), "1.3.0": _coupler(55)}
    )
    assert limit == 55
    assert managers["1.2.0"].closed


class _Failing(_Manager):
    """The session of a coupler does not open."""

    def __init__(self, error: Exception) -> None:
        super().__init__(None)
        self.error = error

    async def open(self) -> FakeDevice:
        raise self.error


@pytest.mark.parametrize(
    "error",
    [
        KeysNotAccepted("no S-A_Sync response received"),
        # The secured question needs a long frame, which this coupler may not take.
        ManagementAckTimeout("no ACK received"),
        FrameNotSent("not confirmed"),
        ConnectionDisturbed("repeated NAK"),
    ],
)
async def test_a_coupler_the_secured_question_fails_with_is_asked_in_the_clear(
    error: Exception,
) -> None:
    secured, plain = _Failing(error), _Manager(_coupler(55))
    limit = await route_max_apdu_length(
        _addresses("1.3.0"), lambda _: secured, lambda _: plain
    )
    assert limit == 55
    assert secured.closed
    assert plain.closed


async def test_a_coupler_reached_with_its_key_is_not_asked_in_the_clear() -> None:
    def connect_plain(address: IndividualAddress) -> _Manager:
        raise AssertionError(f"{address} asked in the clear")

    # Nor is one that is not there, or that does not tell with its key either.
    for manager, expected in (
        (_Manager(_coupler(55)), 55),
        (_Failing(ConnectionNotTaken("no device took the connection")), None),
        (_Manager(_Silent(object_types={0: 0})), 15),
    ):
        limit = await route_max_apdu_length(
            _addresses("1.3.0"), lambda _, m=manager: m, connect_plain
        )
        assert limit == expected


async def test_a_coupler_asked_in_the_clear_is_not_asked_twice() -> None:
    lost = ManagementAckTimeout("no ACK received")
    # The first question went in the clear already.
    assert (
        await route_max_apdu_length(
            _addresses("1.3.0"), lambda _: _Failing(lost), lambda _: None
        )
        is None
    )
    # The coupler answers neither.
    assert (
        await route_max_apdu_length(
            _addresses("1.3.0"), lambda _: _Failing(lost), lambda _: _Failing(lost)
        )
        is None
    )


class _SecuredCoupler(FakeDevice):
    """A coupler in security mode, asked in the clear. Anyone may read the lengths (AccessPolicy
    3FF/1FF in the KNX master data), but not the types of its objects (3FF/0CC): it leaves such
    a question unanswered and ends the connection, or ``refuses`` it. ``extended`` tells whether
    it answers the extended property services."""

    def __init__(
        self,
        device: int | None = 248,
        routing: int | None = 55,
        *,
        extended: bool = True,
        refuses: bool = False,
    ) -> None:
        super().__init__(object_types={0: 0, 1: 6}, descriptor=0x0912)
        self.lengths = {(0, 56): device, (6, 58): routing}
        self.extended = extended
        self.refuses = refuses
        self.opened = 0
        self.connected = False

    async def open(self) -> FakeDevice:
        assert not self.connected
        self.opened += 1
        self.connected = True
        return self

    async def close(self) -> None:
        self.connected = False

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if not self.connected:
            raise ManagementConnectionRefused("disconnected by the peer")
        if isinstance(payload, DeviceDescriptorRead):
            return await super().request(payload, expected)
        self.sent.append(payload)
        if isinstance(payload, PropertyValueRead):
            kind = self.object_types.get(payload.object_index, -1)
            length = self.lengths.get((kind, payload.property_id))
            if length is not None or self.refuses:
                data = b"" if length is None else length.to_bytes(2, "big")
                return self._telegram(
                    PropertyValueResponse(
                        object_index=payload.object_index,
                        property_id=payload.property_id,
                        count=1 if data else 0,
                        start_index=payload.start_index,
                        data=data,
                    )
                )
        elif isinstance(payload, PropertyExtValueRead) and self.extended:
            assert payload.object_instance == 1
            length = self.lengths.get(
                (payload.interface_object_type, payload.property_id)
            )
            data = b"" if length is None else length.to_bytes(2, "big")
            return self._telegram(
                PropertyExtValueResponse(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    nr_of_elem=1 if data else 0,
                    start_index=payload.start_index,
                    data=data,
                )
            )
        self.connected = False
        raise ManagementConnectionTimeout("no answer")


@pytest.mark.parametrize("refuses", [False, True])
@pytest.mark.parametrize(
    ("device", "routing", "extended", "length"),
    [
        # What it passes counts, not what it takes itself.
        (248, 55, True, 55),
        (55, None, True, 55),
        # Asked by its type the router object does not answer: the device object does.
        (55, 55, False, 55),
        # It tells nothing at all.
        (None, None, True, 15),
        (None, None, False, 15),
    ],
)
async def test_a_secured_coupler_without_a_key_tells_what_it_passes(
    device: int | None, routing: int | None, extended: bool, length: int, refuses: bool
) -> None:
    coupler = _SecuredCoupler(device, routing, extended=extended, refuses=refuses)
    limit = await route_max_apdu_length(_addresses("1.3.0"), lambda _: coupler)
    assert limit == length
    assert not coupler.connected


async def test_a_secured_coupler_with_another_key_tells_what_it_passes() -> None:
    coupler = _SecuredCoupler()
    limit = await route_max_apdu_length(
        _addresses("1.3.0"),
        lambda _: _Failing(KeysNotAccepted("no S-A_Sync response received")),
        lambda _: coupler,
    )
    assert limit == 55


async def test_a_coupler_gone_after_its_first_answer_passes_standard_frames() -> None:
    class Gone(_SecuredCoupler):
        async def open(self) -> FakeDevice:
            if self.opened:
                raise ManagementConnectionTimeout("no answer")
            return await super().open()

    coupler = Gone()
    limit = await route_max_apdu_length(_addresses("1.3.0"), lambda _: coupler)
    assert limit == 15


async def test_a_coupler_that_tells_its_objects_is_not_asked_by_type() -> None:
    for coupler in (
        _coupler(248, descriptor=0x0912, routing=55),
        _coupler(55, descriptor=0x0912),
    ):
        assert (await _route_limit({"1.3.0": coupler}))[0] == 55
        assert not [p for p in coupler.sent if isinstance(p, PropertyExtValueRead)]


@pytest.mark.parametrize(
    ("manager", "answer"),
    [
        (_Manager(_coupler(55)), CouplerAnswer(55, reached=True)),
        # It passes standard frames, as it says by having no length ...
        (_Manager(_coupler(None)), CouplerAnswer(15, reached=True)),
        # ... which is not the same as leaving the question unanswered.
        (_Manager(_Silent(object_types={0: 0})), CouplerAnswer(None, reached=True)),
        (_Manager(None), CouplerAnswer(None, reached=False)),
        (
            _Manager(_Unreachable(object_types={0: 0})),
            CouplerAnswer(None, reached=False),
        ),
    ],
    ids=["tells", "standard frames", "silent", "nobody", "no descriptor"],
)
async def test_what_a_coupler_told_is_kept_apart_from_a_failed_question(
    manager: _Manager, answer: CouplerAnswer
) -> None:
    (address,) = _addresses("1.3.0")
    assert await ask_coupler(address, lambda _: manager) == answer
    assert manager.closed


async def test_the_limits_of_a_run_ask_each_coupler_once() -> None:
    lengths = {"1.0.0": 128, "1.2.0": None, "1.3.0": 55, "1.4.0": 15, "1.5.0": 254}
    asked: list[str] = []

    async def ask(coupler: IndividualAddress) -> CouplerAnswer:
        asked.append(str(coupler))
        return CouplerAnswer(lengths[str(coupler)], reached=True)

    limits = RouteLimits(ask)
    assert await limits.limit([]) is None
    # One that does not tell sets no limit, and is not asked again either.
    assert await limits.limit(_addresses("1.2.0")) is None
    assert await limits.limit(_addresses("1.2.0", "1.0.0")) == 128
    assert await limits.limit(_addresses("1.2.0", "1.0.0", "1.3.0")) == 55
    assert await limits.limit(_addresses("1.3.0", "1.0.0")) == 55
    assert asked == ["1.2.0", "1.0.0", "1.3.0"]
    # Nothing after one that passes standard frames only is asked.
    assert await limits.limit(_addresses("1.4.0", "1.5.0")) == 15
    assert asked[3:] == ["1.4.0"]
    # That did not count as an answer of the one left out.
    assert await limits.limit(_addresses("1.5.0")) == 254


async def test_no_coupler_is_asked_after_a_cancellation() -> None:
    asked: list[str] = []

    async def ask(coupler: IndividualAddress) -> CouplerAnswer:
        asked.append(str(coupler))
        return CouplerAnswer(55, reached=True)

    limits = RouteLimits(ask)
    way = _addresses("1.2.0", "1.0.0")
    assert await limits.limit(way, lambda: bool(asked)) == 55
    assert asked == ["1.2.0"]
    # The one left out is still asked when it is needed later.
    await limits.limit(way)
    assert asked == ["1.2.0", "1.0.0"]


async def test_a_told_length_is_kept_until_it_is_forgotten() -> None:
    first, second = _addresses("1.2.0", "1.3.0")
    asked: list[str] = []

    async def ask(coupler: IndividualAddress) -> CouplerAnswer:
        asked.append(str(coupler))
        return CouplerAnswer(55, reached=True)

    kept = KeptAnswers()
    for _ in range(2):
        for coupler in (first, second):
            assert (await kept.answer(coupler, None, ask)).length == 55
    assert asked == ["1.2.0", "1.3.0"]
    # One that told a length did not fail.
    kept.forget_failed()
    kept.forget(first)
    for coupler in (first, second):
        await kept.answer(coupler, None, ask)
    assert asked[2:] == ["1.2.0"]
    kept.forget_all()
    for coupler in (first, second):
        await kept.answer(coupler, None, ask)
    assert asked[3:] == ["1.2.0", "1.3.0"]


async def test_a_failed_question_is_kept_only_while_others_wait() -> None:
    (coupler,) = _addresses("1.2.0")
    asked = 0

    async def ask(_: IndividualAddress) -> CouplerAnswer:
        nonlocal asked
        asked += 1
        return CouplerAnswer(None, reached=True)

    kept = KeptAnswers()
    for _ in range(2):
        await kept.answer(coupler, None, ask)
    assert asked == 2
    kept.keep_failed = lambda: True
    for _ in range(2):
        assert await kept.answer(coupler, None, ask) == CouplerAnswer(
            None, reached=True
        )
    assert asked == 3
    kept.forget_failed()
    await kept.answer(coupler, None, ask)
    assert asked == 4


async def test_a_question_with_new_keys_that_fails_leaves_no_old_answer() -> None:
    (coupler,) = _addresses("1.2.0")
    lengths = iter([55, None, 128])

    async def ask(_: IndividualAddress) -> CouplerAnswer:
        return CouplerAnswer(next(lengths), reached=True)

    kept = KeptAnswers()
    assert (await kept.answer(coupler, "old", ask)).length == 55
    assert (await kept.answer(coupler, "new", ask)).length is None
    assert (await kept.answer(coupler, "old", ask)).length == 128


async def test_couplers_after_a_standard_frame_one_are_not_asked() -> None:
    limit, managers = await _route_limit(
        {"1.2.0": _coupler(None), "1.0.0": _coupler(55)}
    )
    assert limit == 15
    assert managers["1.2.0"].closed
    assert not managers["1.0.0"].closed  # never connected


async def test_a_coupler_without_the_properties_passes_standard_frames() -> None:
    limit, managers = await _route_limit(
        {"1.2.0": _coupler(None), "1.3.0": _coupler(55)}
    )
    assert limit == 15
    assert managers["1.2.0"].closed


@pytest.mark.parametrize("mask", [0x0900, 0x0910, 0x0911, 0x1900])
async def test_a_coupler_without_interface_objects_passes_standard_frames(
    mask: int,
) -> None:
    coupler = _coupler(55, descriptor=mask, routing=55)
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 15
    assert not [p for p in coupler.sent if isinstance(p, PropertyValueRead)]


async def test_the_router_object_tells_what_a_coupler_passes() -> None:
    # MV-0912 and MV-091A name the router object's PID_MAX_APDU_LENGTH_ROUTER (58); it
    # wins over the device object's PID_MAX_APDU_LENGTH.
    for mask in (0x0912, 0x091A):
        coupler = _coupler(248, descriptor=mask, routing=55)
        assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 55


async def test_an_unknown_mask_is_asked_in_its_router_object() -> None:
    coupler = _coupler(248, descriptor=0x5ABC, routing=55)
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 55


async def test_the_mask_names_the_occurrence_of_the_router_object() -> None:
    # MV-2920 reports it in its second router object.
    coupler = _coupler(248, descriptor=0x2920, routing=55, routers=2)
    coupler.properties[(1, 58)] = (128).to_bytes(2, "big")
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 55


async def test_without_the_router_property_the_device_object_counts() -> None:
    coupler = _coupler(55, descriptor=0x0912)
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 55
    # a mask whose resources do not name it: straight to the device object
    coupler = _coupler(55, routing=128)
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 55


@pytest.mark.parametrize(
    ("reported", "manufacturer", "mask", "length"),
    [
        (255, 0x0002, 0x0912, 56),
        (255, 0x0083, 0x0912, 15),
        (255, 0x0002, 0x091A, 15),
        (256, 0x0002, 0x0912, 15),
        (14, 0x0002, 0x0912, 15),
        (0, 0x0002, 0x0912, 15),
        (254, 0x0002, 0x0912, 254),
    ],
)
async def test_a_length_outside_15_to_254_counts_as_15(
    reported: int, manufacturer: int, mask: int, length: int
) -> None:
    # except the 255 of the line couplers of manufacturer 0002 with mask 0912: 56
    coupler = _coupler(
        None, descriptor=mask, routing=reported, manufacturer=manufacturer
    )
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == length


async def test_no_coupler_no_limit() -> None:
    assert (await _route_limit({}))[0] is None


def test_the_direction_on_the_route() -> None:
    # up from the interface's line, down to the device's
    assert route_steps(IndividualAddress("1.2.7"), IndividualAddress("2.4.1")) == [
        (IndividualAddress("1.2.0"), False),
        (IndividualAddress("1.0.0"), False),
        (IndividualAddress("2.0.0"), True),
        (IndividualAddress("2.4.0"), True),
    ]
    assert route_steps(IndividualAddress("1.3.5"), IndividualAddress("1.3.39")) == []


@pytest.mark.parametrize(
    ("interface", "device", "passed", "asked", "length"),
    [
        # no coupler: the device's 254 octets, up to the 239 the editor uses
        ("1.3.5", "1.3.39", {}, [], 239),
        # one, two and three couplers that pass long frames
        ("1.0.58", "1.3.39", {"1.3.0": 254}, ["1.3.0"], 239),
        (
            "1.2.7",
            "1.3.39",
            {"1.2.0": 254, "1.3.0": 220},
            ["1.2.0", "1.3.0"],
            220,
        ),
        (
            "1.2.7",
            "2.0.5",
            {"1.2.0": 254, "1.0.0": 128, "2.0.0": 254},
            ["1.2.0", "1.0.0", "2.0.0"],
            128,
        ),
        # one of them passes standard frames only: 15 octets, and the rest is not asked
        ("1.0.58", "1.3.39", {"1.3.0": 15}, ["1.3.0"], 15),
        ("1.2.7", "1.3.39", {"1.2.0": 15, "1.3.0": 254}, ["1.2.0"], 15),
        (
            "1.2.7",
            "2.0.5",
            {"1.2.0": 254, "1.0.0": 15, "2.0.0": 254},
            ["1.2.0", "1.0.0"],
            15,
        ),
        # one that does not answer tells nothing: the others count, wherever it is
        (
            "1.2.7",
            "2.0.5",
            {"1.2.0": 254, "1.0.0": None, "2.0.0": 55},
            ["1.2.0", "1.0.0", "2.0.0"],
            55,
        ),
        ("1.0.58", "1.3.39", {"1.3.0": None}, ["1.3.0"], 239),
    ],
)
async def test_the_length_of_the_frames_over_the_couplers_on_the_way(
    interface: str,
    device: str,
    passed: dict[str, int | None],
    asked: list[str],
    length: int,
) -> None:
    connected: list[str] = []

    def connect(address: IndividualAddress) -> _Manager:
        connected.append(str(address))
        value = passed[str(address)]
        return _Manager(None if value is None else _coupler(value))

    limit = await route_max_apdu_length(
        route_couplers(IndividualAddress(interface), IndividualAddress(device)), connect
    )
    assert connected == asked
    assert negotiated_apdu_length(254, limit) == length


@pytest.mark.parametrize(
    ("location", "value"),
    [
        # a system property names the object by its index
        (
            ResourceLocation(
                address_space=ResourceAddrSpace.SYSTEM_PROPERTY,
                interface_object_ref=1,
                property_id=58,
            ),
            b"\x00\x37",
        ),
        # no property at all, and a place in the memory
        (None, b""),
        (ResourceLocation(address_space=ResourceAddrSpace.SYSTEM_PROPERTY), b""),
        (
            ResourceLocation(
                address_space=ResourceAddrSpace.STANDARD_MEMORY,
                interface_object_ref=1,
                property_id=58,
            ),
            b"",
        ),
    ],
)
async def test_where_a_mask_says_the_length_is(
    location: ResourceLocation | None, value: bytes
) -> None:
    programmer = DeviceProgrammer(_coupler(None, routing=55))
    assert await _read_routing_resource(programmer, location) == value


class _RefusesItsRouterProperty(FakeDevice):
    async def request(self, payload: object, expected: object) -> object:
        if isinstance(payload, PropertyValueRead) and payload.property_id == 58:
            # no element: the coupler refuses the read
            return self._telegram(
                PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=58,
                    count=0,
                    start_index=payload.start_index,
                    data=b"",
                )
            )
        return await super().request(payload, expected)  # type: ignore[arg-type]


async def test_a_property_the_coupler_refuses_tells_nothing() -> None:
    coupler = _RefusesItsRouterProperty(object_types={0: 0, 1: 6}, descriptor=0x0912)
    coupler.properties[(0, 56)] = (55).to_bytes(2, "big")
    # so the device object's length counts
    assert await read_max_routing_apdu_length(DeviceProgrammer(coupler)) == 55
