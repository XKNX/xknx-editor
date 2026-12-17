"""Property telegrams for the Tunable White Plus gateway, without a bus."""

from __future__ import annotations

import asyncio
from collections import deque

import pytest

from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_gateway import OBJECT_TYPE, GiraGateway
from xknxeditor.dali.gira_gateway_model import GiraGatewayEcg, GiraGatewaySceneValue
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile, gira_gateway_profile


class Programmer:
    def __init__(
        self,
        states: list[bytes] | None = None,
        *,
        profile: GiraGatewayProfile = GIRA_TW,
    ) -> None:
        self.profile = profile
        self.states = deque(states or [])
        self.reads: list[tuple[int, int, int, int]] = []
        self.writes: list[tuple[int, int, bytes, int, int, bool]] = []
        self.tables = {
            210: b"\x12\x34\x56" + b"\x00" * 189,
            211: b"\x01\x00\x00\x80" + b"\x00" * 252,
            212: b"ABCDEF",
            214: b"\x08" + b"\x00" * 63,
        }
        self.types: list[int] = []
        self.application = profile.app_info
        self.run_state = b"\x01"
        self.mask = 0x07B0

    async def read_device_descriptor(self) -> int:
        return self.mask

    def property_chunk_size(self, element_size: int) -> int:
        return 10 // element_size

    async def locate_object(self, object_type: int, occurrence: int = 0) -> int:
        assert occurrence == 0
        self.types.append(object_type)
        return 6 if object_type == 3 else 7

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        self.reads.append((object_index, property_id, count, start_index))
        if property_id in (6, 13):
            assert object_index == 6
            return self.run_state if property_id == 6 else self.application
        if property_id == 209:
            return (
                self.states.popleft()
                if self.states
                else bytes(self.profile.command_size)
            )
        size = {210: 3, 211: 4, 212: 6, 214: 1}[property_id]
        return self.tables[property_id][
            (start_index - 1) * size : (start_index + count - 1) * size
        ]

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
        self.writes.append(
            (object_index, property_id, data, count, start_index, verify)
        )
        return data


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["mask", "application", "run_state", "project"])
async def test_connection_checks_use_product_messages_before_commands(
    failure: str,
) -> None:
    programmer = Programmer()
    messages = {
        904: "Configuration differs.",
        905: "Download required.",
        943: "Wrong device.",
    }
    if failure == "mask":
        programmer.mask = 0x0705
    elif failure == "application":
        programmer.application = bytes.fromhex("0008c00d12")
    elif failure == "run_state":
        programmer.run_state = b"\x00"
    gateway = GiraGateway(programmer, messages=messages)
    expected = (
        "Configuration differs.\nDownload required."
        if failure == "project"
        else "Download required."
        if failure == "run_state"
        else "Wrong device."
    )
    with pytest.raises(DaliCommissioningError) as error:
        await gateway.check_project(b"123456")
    assert str(error.value) == expected
    assert not programmer.writes


@pytest.mark.asyncio
async def test_cleanup_attempts_all_started_controls_after_a_stop_failure() -> None:
    class FailingProgrammer(Programmer):
        async def write_property(
            self, object_index: int, property_id: int, data: bytes, **kwargs: object
        ) -> bytes:
            self.writes.append((object_index, property_id, data, 1, 1, False))
            if data == bytes((40, 1, 0, 0, 0)):
                raise TimeoutError("Stop failed")
            return data

    programmer = FailingProgrammer()
    gateway = GiraGateway(programmer)
    await gateway.effect(1, start=True)
    await gateway.effect(2, start=True)
    await gateway.relative_dim(1, up=True, start=True)
    await gateway.relative_dim(2, up=False, start=True)
    with pytest.raises(ExceptionGroup, match="Could not stop"):
        await gateway.close_test()
    assert [w[2] for w in programmer.writes[-4:]] == [
        bytes((40, 1, 0, 0, 0)),
        bytes((40, 2, 0, 0, 0)),
        bytes((24, 1, 8, 0, 0)),
        bytes((24, 2, 0, 0, 0)),
    ]


@pytest.mark.asyncio
async def test_indefinite_selection_changes_watchdog_and_explicit_stop() -> None:
    from xknxeditor.dali.gira_gateway import GiraGatewaySelectionTest

    programmer = Programmer()
    session = GiraGatewaySelectionTest()
    session.select([1, 64], function=2, data=0)
    task = asyncio.create_task(
        session.run(GiraGateway(programmer), tick=0.001, watchdog=0.002)
    )
    async with asyncio.timeout(1):
        while not any(w[2] == bytes((60, 1, 0, 0, 0)) for w in programmer.writes):
            await asyncio.sleep(0.001)
        session.select([2], function=3, data=1)
        while session.numbers != (2,):
            await asyncio.sleep(0.001)
        assert not task.done()
        session.stop()
        await task
    selected = [w[2] for w in programmer.writes if w[1] == 213]
    assert selected == [
        b"\x02\x01\x00\x00\x00\x00\x00\x00\x80\x00",
        b"\x03\x02\x00\x00\x00\x00\x00\x00\x00\x01",
        b"\x03\x02\x00\x00\x00\x00\x00\x00\x00\x00",
        b"\x01\x03\x00\x00\x00\x00\x00\x00\x80\x00",
    ]
    assert session.finished and not session.active
    with pytest.raises(ValueError, match="ended"):
        session.select([1], function=1, data=1)


@pytest.mark.asyncio
async def test_selection_cancellation_releases_affected_gear() -> None:
    from xknxeditor.dali.gira_gateway import GiraGatewaySelectionTest

    programmer = Programmer()
    session = GiraGatewaySelectionTest()
    session.select([3], function=1, data=1)
    task = asyncio.create_task(session.run(GiraGateway(programmer), tick=0.001))
    async with asyncio.timeout(1):
        while not programmer.writes:
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert programmer.writes[-1][2] == b"\x01\x04\x00\x00\x00\x00\x00\x00\x00\x00"
    assert session.finished and session.error == "CancelledError"


@pytest.mark.asyncio
async def test_selection_stopped_before_start_never_touches_device() -> None:
    from xknxeditor.dali.gira_gateway import GiraGatewaySelectionTest

    programmer = Programmer()
    session = GiraGatewaySelectionTest()
    session.select([1], function=1, data=1)
    session.stop()
    await session.run(GiraGateway(programmer))
    assert not programmer.writes and not programmer.reads


@pytest.mark.asyncio
async def test_relative_dimming_start_and_stop_both_directions() -> None:
    programmer = Programmer()
    gateway = GiraGateway(programmer)
    for up, start in ((True, True), (True, False), (False, True), (False, False)):
        await gateway.relative_dim(32, up=up, start=start)
    assert [w[2] for w in programmer.writes] == [
        bytes((24, 32, value, 0, 0)) for value in (9, 8, 1, 0)
    ]


@pytest.mark.asyncio
async def test_effect_controls_and_polled_step_and_pass_count() -> None:
    programmer = Programmer(
        [
            bytes(5),
            bytes((43, 16, 0, 0, 0)),
            bytes(5),
            bytes(5),
            bytes((44, 1, 2, 0, 0)),
            bytes(5),
        ]
    )
    gateway = GiraGateway(programmer, poll_interval=0)
    await gateway.effect(2, start=True)
    await gateway.effect_step(2, 16)
    await gateway.effect_speed(2, 10)
    assert await gateway.effect_status(2) == {"step": 16, "passes": 258}
    await gateway.effect(2, start=False)
    assert [w[2] for w in programmer.writes] == [
        bytes((function, 2, value, 0, 0))
        for function, value in ((40, 1), (41, 16), (42, 10), (43, 0), (44, 0), (40, 0))
    ]


@pytest.mark.asyncio
async def test_effect_status_without_reply_does_not_fabricate_a_step() -> None:
    with pytest.raises(DaliCommissioningError, match="no result"):
        await GiraGateway(Programmer(), poll_interval=0).effect_status(1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation", ["status", "colour", "group_colour", "brightness", "scene"]
)
async def test_read_without_payload_does_not_return_request_as_measurement(
    operation: str,
) -> None:
    gateway = GiraGateway(Programmer(), poll_interval=0)
    with pytest.raises(DaliCommissioningError, match="no result"):
        match operation:
            case "status":
                await gateway.read_status(1)
            case "colour" | "group_colour":
                await gateway.read_colour_temperature(
                    1, group=operation == "group_colour"
                )
            case "brightness":
                await gateway.group_brightness(1)
            case "scene":
                await gateway.read_scene(
                    [GiraGatewaySceneValue(1, 80, 2700, True, True)]
                )


@pytest.mark.asyncio
async def test_scan_uses_discovered_object_and_legacy_payload_limits() -> None:
    programmer = Programmer()
    result = await GiraGateway(programmer).scan()
    assert programmer.types == [3, OBJECT_TYPE]
    assert result.object_index == 7
    assert result.project_id == b"ABCDEF"
    assert result.ecgs[0].long_address == 0x123456
    assert result.ecgs[0].groups == (1, 32)
    assert result.ecgs[0].device_type == 8
    assert result.ecgs[1].long_address == 0
    assert (7, 210, 3, 1) in programmer.reads
    assert (7, 210, 1, 64) in programmer.reads
    assert (7, 214, 8, 57) in programmer.reads
    assert (7, 211, 2, 63) in programmer.reads
    assert not programmer.writes


@pytest.mark.asyncio
async def test_search_flags_progress_and_result() -> None:
    programmer = Programmer([bytes(5), b"\x01\x02\x01\x00\x00", bytes(5)])
    progress: list[tuple[int, int]] = []
    result = await GiraGateway(programmer, poll_interval=0).search(
        compatibility=True,
        partial=True,
        progress=lambda total, new: progress.append((total, new)),
    )
    assert programmer.writes == [(7, 209, b"\x01\x03\x00\x00\x00", 1, 1, False)]
    assert progress[0] == (2, 1)
    assert len(result.ecgs) == 64


@pytest.mark.asyncio
async def test_search_cancellation_aborts_gateway() -> None:
    programmer = Programmer([bytes(5), b"\x01\x02\x01\x00\x00"])
    reached = asyncio.Event()
    task = asyncio.create_task(
        GiraGateway(programmer).search(progress=lambda *_: reached.set())
    )
    await reached.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert programmer.writes[-1][2] == b"\xff\x00\x00\x00\x00"


@pytest.mark.asyncio
async def test_selected_identification_bitmap_and_verification() -> None:
    programmer = Programmer()
    await GiraGateway(programmer).selected([1, 8, 9, 64], function=2, data=3)
    assert programmer.writes == [
        (7, 213, b"\x02\x81\x01\x00\x00\x00\x00\x00\x80\x03", 1, 1, True)
    ]


@pytest.mark.asyncio
async def test_colour_temperature_uses_five_byte_property_command() -> None:
    programmer = Programmer()
    await GiraGateway(programmer).colour_temperature(4, 2700, 80)
    assert programmer.writes == [(7, 209, b"\x65\x04\x0a\x8c\x50", 1, 1, False)]


@pytest.mark.asyncio
async def test_query_keeps_data_before_idle_clears_result() -> None:
    programmer = Programmer(
        [
            bytes(5),
            b"\x0e\x03\x05\x00\x00",
            bytes(5),
            bytes(5),
            b"\x0d\x03\x2a\x00\x00",
            bytes(5),
        ]
    )
    assert await GiraGateway(programmer, poll_interval=0).read_status(3) == {
        "status": 5,
        "brightness": 42,
    }


@pytest.mark.asyncio
async def test_program_addresses_writes_tables_before_individual_command() -> None:
    programmer = Programmer(
        [bytes(5), bytes(5), b"\x04\x09\x00\x00\x00", b"\x04\x09\x01\x00\x00"]
    )
    ecg = GiraGatewayEcg(9, long_address=0x123456, found_type=8)
    await GiraGateway(programmer, poll_interval=0).program(
        [ecg], addresses=True, partial=True
    )
    assert programmer.writes == [
        (7, 210, b"\x12\x34\x56", 1, 9, False),
        (7, 214, b"\x08", 1, 9, False),
        (7, 209, b"\x04\x09\x02\x00\x00", 1, 1, False),
        (7, 209, b"\xff\x00\x00\x00\x00", 1, 1, False),
    ]


@pytest.mark.asyncio
async def test_program_groups_rejects_wrong_ecg_acknowledgement_and_aborts() -> None:
    programmer = Programmer([bytes(5), bytes(5), b"\x03\x02\x01\x00\x00"])
    with pytest.raises(DaliCommissioningError, match="Unexpected assignment"):
        await GiraGateway(programmer).program(
            [GiraGatewayEcg(1, groups=(2, 17))], addresses=False
        )
    assert programmer.writes[0] == (7, 211, b"\x02\x00\x01\x00", 1, 1, False)
    assert programmer.writes[-1][2] == b"\xff\x00\x00\x00\x00"


@pytest.mark.asyncio
@pytest.mark.parametrize("addresses", [False, True])
async def test_assignment_collects_gear_errors_and_reports_after_all_results(
    addresses: bool,
) -> None:
    function = 4 if addresses else 3
    programmer = Programmer(
        [
            bytes(5),
            bytes(5),
            *(
                bytes((function, number, code, 0, 0))
                for number, code in ((1, 2), (2, 1), (3, 4))
            ),
        ]
    )
    gateway = GiraGateway(
        programmer,
        poll_interval=0,
        messages={971: "Rejected gear", 972: "Assignment failed"},
    )
    with pytest.raises(DaliCommissioningError) as failure:
        await gateway.program(
            [
                GiraGatewayEcg(n, name=f"Lamp {n}", long_address=n, groups=(1,))
                for n in (1, 2, 3)
            ],
            addresses=addresses,
        )
    assert (
        str(failure.value)
        == "Rejected gear\nAssignment failed\n1: Lamp 1 (2)\n3: Lamp 3 (4)"
    )
    assert [w[2] for w in programmer.writes if w[1] == 209] == [
        *(bytes((function, n, 0, 0, 0)) for n in (1, 2, 3)),
        bytes((255, 0, 0, 0, 0)),
    ]


@pytest.mark.asyncio
async def test_short_reply_rejected_without_followup_writes() -> None:
    programmer = Programmer([b"\x00"])
    with pytest.raises(DaliCommissioningError, match="expected 5 bytes"):
        await GiraGateway(programmer).switch(1, True)
    assert not programmer.writes


@pytest.mark.asyncio
async def test_busy_device_is_not_overwritten() -> None:
    programmer = Programmer([b"\x01\x00\x00\x00\x00"] * 5)
    with pytest.raises(DaliCommissioningError, match="busy"):
        await GiraGateway(programmer, poll_interval=0).switch(1, True)
    assert not programmer.writes


@pytest.mark.asyncio
async def test_invalid_assignment_rejected_before_any_bus_access() -> None:
    programmer = Programmer()
    with pytest.raises(ValueError, match="long addresses"):
        await GiraGateway(programmer).program([GiraGatewayEcg(1)], addresses=True)
    assert not programmer.types and not programmer.reads and not programmer.writes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation, arguments, frame",
    [
        ("switch", (255, True), "0aff010000"),
        ("brightness", (64, 173), "0c40ad0000"),
        ("switch_group", (32, False), "1420000000"),
        ("group_brightness", (17, 42), "16112a0000"),
        ("group_colour_temperature", (32, 6500), "6720196400"),
        ("recall_scene", (16,), "1e10000000"),
    ],
)
async def test_control_frames(operation: str, arguments: tuple, frame: str) -> None:
    programmer = Programmer()
    await getattr(GiraGateway(programmer), operation)(*arguments)
    assert programmer.writes == [(7, 209, bytes.fromhex(frame), 1, 1, False)]


@pytest.mark.asyncio
async def test_identification_cancellation_releases_the_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    programmer = Programmer()
    entered = asyncio.Event()

    async def hold(_delay: float) -> None:
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("xknxeditor.dali.gira_gateway.asyncio.sleep", hold)
    task = asyncio.create_task(GiraGateway(programmer).identify([1, 64], seconds=60))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert programmer.writes[0][2] == bytes.fromhex("02010000000000008000")
    assert programmer.writes[-1][2] == bytes.fromhex("01010000000000008000")


@pytest.mark.asyncio
async def test_property_read_retries_once_without_replaying_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    programmer = Programmer()
    read = programmer.read_property
    calls = 0

    async def unreliable(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise TimeoutError
        return await read(*args, **kwargs)

    monkeypatch.setattr(programmer, "read_property", unreliable)
    await GiraGateway(programmer).switch(1, True)
    assert calls == 5
    assert len(programmer.writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("mask", 0x0701),
        ("run_state", b"\x00"),
        ("application", bytes.fromhex("0008c00d12")),
        ("application", bytes.fromhex("0008c02013")),
    ],
)
async def test_connection_rejects_incompatible_device_before_writing(
    field: str, value: object
) -> None:
    programmer = Programmer()
    setattr(programmer, field, value)
    with pytest.raises(DaliCommissioningError):
        await GiraGateway(programmer).switch(1, True)
    assert not programmer.writes


@pytest.mark.asyncio
async def test_a_german_gateway_checks_its_own_application_version() -> None:
    profile = gira_gateway_profile("M-0008_A-C020-11-E5A9-O000A")
    assert profile is not None
    programmer = Programmer(profile=profile)
    await GiraGateway(programmer, profile=profile).switch(1, True)
    assert programmer.writes
    programmer = Programmer(profile=profile)
    programmer.application = GIRA_TW.app_info
    with pytest.raises(DaliCommissioningError):
        await GiraGateway(programmer, profile=profile).switch(1, True)
    assert not programmer.writes


@pytest.mark.asyncio
async def test_project_identity_checked_before_scene_test() -> None:
    programmer = Programmer()
    with pytest.raises(DaliCommissioningError, match="configuration differs"):
        await GiraGateway(programmer, project_id=b"123456").recall_scene(1)
    assert not programmer.writes
    await GiraGateway(programmer, project_id=b"ABCDEF").recall_scene(1)
    assert programmer.writes[0][2] == bytes.fromhex("1e01000000")


@pytest.mark.asyncio
@pytest.mark.parametrize("reset", [False, True])
async def test_reset_clears_all_property_tables_before_command(reset: bool) -> None:
    programmer = Programmer()
    gateway = GiraGateway(programmer)
    await (gateway.reset() if reset else gateway.clear_groups())
    expected = [(210, 3, 3), (211, 4, 2), (214, 1, 8)] if reset else [(211, 4, 2)]
    writes = []
    for pid, size, batch in expected:
        for start in range(1, 65, batch):
            count = min(batch, 65 - start)
            writes.append((7, pid, bytes(size * count), count, start, False))
    writes.append((7, 209, bytes((5 if reset else 2, 0, 0, 0, 0)), 1, 1, False))
    assert programmer.writes == writes


@pytest.mark.asyncio
async def test_scene_write_transaction_includes_single_channel_and_temperature() -> (
    None
):
    programmer = Programmer()
    await GiraGateway(programmer, poll_interval=0).write_scene(
        16,
        [
            GiraGatewaySceneValue(1, 80, 2700, False, True),
            GiraGatewaySceneValue(96, 0, 900, True, False),
        ],
    )
    assert [w[2].hex() for w in programmer.writes] == [
        "1f10010000",
        "2001500a8c",
        "2060000384",
        "1f10000000",
    ]


@pytest.mark.asyncio
async def test_scene_write_failure_closes_transaction() -> None:
    programmer = Programmer([bytes(5), bytes((100, 0, 0, 0, 0))])
    with pytest.raises(DaliCommissioningError, match="Scene write failed"):
        await GiraGateway(programmer).write_scene(
            1, [GiraGatewaySceneValue(1, 80, 2700, False, False)]
        )
    assert programmer.writes[-1][2] == bytes.fromhex("1f01000000")


@pytest.mark.asyncio
async def test_scene_read_uses_live_brightness_and_temperature_from_one_response() -> (
    None
):
    programmer = Programmer([bytes(5), bytes.fromhex("1760640dac"), bytes(5)])
    result = await GiraGateway(programmer, poll_interval=0).read_scene(
        [GiraGatewaySceneValue(96, 20, 2700, True, False)]
    )
    assert result == (GiraGatewaySceneValue(96, 100, 3500, True, False),)
    assert programmer.writes[0][2] == bytes.fromhex("1760000000")


@pytest.mark.asyncio
async def test_test_session_serializes_commands_and_stops_effects_and_dimming() -> None:
    from xknxeditor.dali.gira_gateway import GiraGatewaySelectionTest

    programmer = Programmer()
    session = GiraGatewaySelectionTest()
    task = asyncio.create_task(session.run(GiraGateway(programmer), tick=0.001))
    first = session.submit(lambda gateway: gateway.effect(2, start=True))
    second = session.submit(
        lambda gateway: gateway.relative_dim(7, up=True, start=True)
    )
    await asyncio.wrap_future(first)
    await asyncio.wrap_future(second)
    session.stop()
    await task
    assert [w[2] for w in programmer.writes] == [
        bytes((40, 2, 1, 0, 0)),
        bytes((24, 7, 9, 0, 0)),
        bytes((40, 2, 0, 0, 0)),
        bytes((24, 7, 8, 0, 0)),
    ]
    assert session.finished


@pytest.mark.asyncio
async def test_test_session_failure_cancels_unsent_commands_and_cleans_up() -> None:
    from xknxeditor.dali.gira_gateway import GiraGatewaySelectionTest

    programmer = Programmer()
    session = GiraGatewaySelectionTest()

    async def fail(gateway: GiraGateway) -> object:
        await gateway.effect(3, start=True)
        raise ValueError("Failed operation")

    failed = session.submit(fail)
    pending = session.submit(lambda gateway: gateway.switch(7, True))
    with pytest.raises(ValueError, match="Failed operation"):
        await session.run(GiraGateway(programmer), tick=0.001)
    assert isinstance(failed.exception(), ValueError)
    assert pending.cancelled()
    assert programmer.writes[-1][2] == bytes((40, 3, 0, 0, 0))
    assert not any(w[2][0] == 10 for w in programmer.writes)
