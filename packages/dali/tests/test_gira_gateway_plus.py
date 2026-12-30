"""Three-byte gateway commands and brightness-only storage."""

import asyncio
from dataclasses import replace

import pytest

from packages.dali.tests.gira_gateway_support import Programmer
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_gateway import GiraGateway, GiraGatewaySelectionTest
from xknxeditor.dali.gira_gateway_model import (
    GiraGatewayEcg,
    GiraGatewayEffectStep,
    GiraGatewayEffectValue,
    GiraGatewaySceneValue,
    read_effect,
    set_effect,
    set_scene_member,
)
from xknxeditor.dali.profiles import (
    GIRA_CLASSIC,
    GIRA_R3,
    GIRA_TW,
    GiraGatewayProfile,
    gira_gateway_profile,
)


def test_profiles_qualify_each_application_and_manufacturer() -> None:
    assert gira_gateway_profile("M-0008_A-C00D-12-1234-O000A") == GIRA_R3
    assert GIRA_R3.app_info == bytes.fromhex("0008c00d12")
    assert GIRA_TW.app_info == bytes.fromhex("0008c02012")
    for app, info in (
        ("M-0008_A-C00D-11-992D-O000A", "0008c00d11"),
        ("M-0008_A-C020-11-E5A9-O000A", "0008c02011"),
        ("M-0008_A-C00D-1A-2F84-O000A", "0008c00d1a"),
        ("M-0008_A-C00C-14-E537-O000A", "0008c00c14"),
        ("M-0009_A-C020-11-FB62-O000A", "0009c02011"),
        ("M-0009_A-C020-12-BAFD-O000A", "0009c02012"),
        ("M-0009_A-C020-13-D343-O000A", "0009c02013"),
        ("M-0009_A-C00C-11-BF3B-O000A", "0009c00c11"),
        ("M-0009_A-C00C-13-D9D1-O000A", "0009c00c13"),
        ("M-0004_A-C00D-16-2C5A-O000A", "0004c00d16"),
        ("M-0004_A-C020-16-C091-O000A", "0004c02016"),
        ("M-0006_A-C00C-13-0ACB-O000A", "0006c00c13"),
        ("M-0006_A-C020-13-3353-O000A", "0006c02013"),
        ("M-001E_A-C00D-11-47A2-O000A", "001ec00d11"),
        ("M-001E_A-C00D-21-5410-O000A", "001ec00d21"),
        ("M-001E_A-C00D-31-3E3A-O000A", "001ec00d31"),
        ("M-001E_A-C020-13-FFCB-O000A", "001ec02013"),
        ("M-006C_A-C00D-16-081A-O000A", "006cc00d16"),
        ("M-006C_A-C020-16-0D32-O000A", "006cc02016"),
        ("M-019C_A-C020-12-26DA-O000A", "019cc02012"),
    ):
        profile = gira_gateway_profile(app)
        assert profile is not None and profile.app_info == bytes.fromhex(info)
    for app in (
        "M-0006_A-C017-11-1234",
        "M-0009_A-C017-12-1234",
        "M-0009_A-C020-14-1234",
        "M-0009_A-C00D-12-1234",
        "M-0009_A-C00C-14-1234",
        "M-0008_A-C00D-21-1234",
        # Versions that were not compared.
        "M-0004_A-C020-17-1234",
        "M-0006_A-C00C-11-1234",
        "M-001E_A-C00C-11-C781-O000A",
        "M-001E_A-C00D-12-1234",
        "M-006C_A-C00D-11-1234",
        "M-006C_A-C020-13-1234",
        "M-019C_A-C020-13-1234",
        "M-0008_A-C00C-15-1234",
    ):
        assert gira_gateway_profile(app) is None


@pytest.mark.parametrize(
    ("app", "manufacturer", "gira"),
    [
        ("M-0009_A-C020-12-BAFD-O000A", 0x0009, GIRA_TW),
        ("M-0004_A-C00D-12-D927-O000A", 0x0004, GIRA_R3),
        ("M-0006_A-C00C-13-0ACB-O000A", 0x0006, GIRA_CLASSIC),
        ("M-019C_A-C020-12-26DA-O000A", 0x019C, GIRA_TW),
    ],
)
def test_a_sibling_differs_from_gira_only_in_the_manufacturer(
    app: str, manufacturer: int, gira: GiraGatewayProfile
) -> None:
    sibling = gira_gateway_profile(app)
    assert sibling is not None and sibling.manufacturer == manufacturer
    assert replace(sibling, manufacturer=8) == gira


@pytest.mark.asyncio
async def test_a_gateway_of_the_other_brand_is_refused_before_writes() -> None:
    hager = gira_gateway_profile("M-0009_A-C020-12-BAFD-O000A")
    assert hager is not None
    for device, project, expected in (
        (GIRA_TW, hager, r"C020-12 \(M-0009\)"),
        (hager, GIRA_TW, r"C020-12 \(M-0008\)"),
    ):
        programmer = Programmer(profile=device)
        with pytest.raises(DaliCommissioningError, match=expected):
            await GiraGateway(programmer, profile=project).switch(1, True)
        assert not programmer.writes
    programmer = Programmer(profile=hager)
    await GiraGateway(programmer, profile=hager, poll_interval=0).switch(1, True)
    assert len(programmer.writes) == 1 and len(programmer.writes[0][2]) == 5


@pytest.mark.asyncio
async def test_r3_identity_and_command_width_fail_before_writes() -> None:
    wrong = Programmer()
    with pytest.raises(DaliCommissioningError, match="does not match C00D-12"):
        await GiraGateway(wrong, profile=GIRA_R3).switch(1, True)
    assert not wrong.writes
    malformed = Programmer([bytes(5)], profile=GIRA_R3)
    with pytest.raises(DaliCommissioningError, match="expected 3 bytes"):
        await GiraGateway(malformed, profile=GIRA_R3).switch(1, True)
    assert not malformed.writes


@pytest.mark.asyncio
async def test_r3_commands_and_readback_use_three_bytes() -> None:
    p = Programmer(profile=GIRA_R3)
    gateway = GiraGateway(p, profile=GIRA_R3, poll_interval=0)
    await gateway.switch(64, True)
    await gateway.brightness(64, 173)
    await gateway.switch_group(32, False)
    await gateway.group_brightness(32, 81)
    await gateway.relative_dim(32, up=True, start=True)
    await gateway.effect(16, start=True)
    await gateway.effect_step(16, 16)
    await gateway.effect_speed(16, 10)
    await gateway.recall_scene(16)
    assert [w[2] for w in p.writes] == [
        bytes(v)
        for v in (
            (10, 64, 1),
            (12, 64, 173),
            (20, 32, 0),
            (22, 32, 81),
            (24, 32, 9),
            (40, 16, 1),
            (41, 16, 16),
            (42, 16, 10),
            (30, 16, 0),
        )
    ]
    p.states.extend(
        [
            bytes(3),
            bytes((14, 64, 5)),
            bytes(3),
            bytes(3),
            bytes((13, 64, 81)),
            bytes(3),
        ]
    )
    assert await gateway.read_status(64) == {"status": 5, "brightness": 81}
    p.states.extend(
        [bytes(3), bytes((43, 16, 0)), bytes(3), bytes(3), bytes((44, 1, 2)), bytes(3)]
    )
    assert await gateway.effect_status(16) == {"step": 16, "passes": 258}
    await gateway.close_test()
    assert [w[2] for w in p.writes[-2:]] == [bytes((40, 16, 0)), bytes((24, 32, 8))]


@pytest.mark.asyncio
async def test_r3_scene_transaction_and_learning_preserve_membership_flags() -> None:
    p = Programmer(profile=GIRA_R3)
    gateway = GiraGateway(p, profile=GIRA_R3, poll_interval=0)
    entries = (
        GiraGatewaySceneValue(1, 81, 2700, True, False),
        GiraGatewaySceneValue(96, 0, 2700, False, False),
    )
    await gateway.write_scene(16, entries)
    assert [w[2] for w in p.writes] == [
        bytes(v) for v in ((31, 16, 1), (32, 1, 81), (32, 96, 0), (31, 16, 0))
    ]
    p.states.extend(
        [
            bytes(3),
            bytes((23, 1, 110)),
            bytes(3),
            bytes(3),
            bytes((23, 96, 51)),
            bytes(3),
        ]
    )
    learned = await gateway.read_scene(entries)
    assert learned == (
        GiraGatewaySceneValue(1, 110, 2700, True, False),
        GiraGatewaySceneValue(96, 51, 2700, False, False),
    )


@pytest.mark.asyncio
async def test_r3_commissioning_tables_and_assignment_errors() -> None:
    p = Programmer(profile=GIRA_R3)
    gateway = GiraGateway(p, profile=GIRA_R3, poll_interval=0)
    state = await gateway.search(compatibility=True)
    assert p.writes[0][2] == bytes((1, 1, 0))
    assert state.ecgs[0].long_address == 0x123456
    assert state.ecgs[0].groups == (1, 32)
    ecg = GiraGatewayEcg(64, long_address=0xABCDEF, found_type=6, groups=(1, 32))
    p.states.extend([bytes(3), bytes(3), bytes((4, 64, 1))])
    await gateway.program([ecg], addresses=True, compatibility=True)
    assert [(w[1], w[2], w[4]) for w in p.writes[-4:]] == [
        (210, bytes.fromhex("abcdef"), 64),
        (214, b"\x06", 64),
        (209, bytes((4, 64, 1)), 1),
        (209, bytes((255, 0, 0)), 1),
    ]
    p.states.extend([bytes(3), bytes(3), bytes((3, 64, 2))])
    with pytest.raises(DaliCommissioningError, match="64"):
        await gateway.program([ecg], addresses=False)
    assert p.writes[-3][1:3] == (211, bytes.fromhex("01000080"))
    assert p.writes[-1][2] == bytes((255, 0, 0))
    await gateway.clear_groups()
    await gateway.reset()
    assert p.writes[-1][2] == bytes((5, 0, 0))


@pytest.mark.asyncio
async def test_r3_rejects_tw_features_without_bus_access() -> None:
    p = Programmer(profile=GIRA_R3)
    gateway = GiraGateway(p, profile=GIRA_R3)
    for operation in (
        gateway.colour_temperature(1, 3000),
        gateway.read_colour_temperature(1),
        gateway.group_colour_temperature(1, 3000),
        gateway.search(partial=True),
        gateway.program([], addresses=True, partial=True),
    ):
        with pytest.raises(ValueError, match="does not support"):
            await operation
    assert not p.reads and not p.writes


@pytest.mark.asyncio
async def test_r3_selection_watchdog_and_cancellation_cleanup() -> None:
    p = Programmer(profile=GIRA_R3)
    session = GiraGatewaySelectionTest()
    session.select([1, 64], function=2, data=0)
    task = asyncio.create_task(
        session.run(GiraGateway(p, profile=GIRA_R3), tick=0.001, watchdog=0.002)
    )
    async with asyncio.timeout(60):
        while not any(w[2] == bytes((60, 1, 0)) for w in p.writes):
            await asyncio.sleep(0.001)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert session.finished and not session.active
    assert p.writes[-1][1:3] == (213, b"\x01\x01" + bytes(6) + b"\x80\x00")


def test_r3_scene_and_effect_storage_never_adds_colour_fields() -> None:
    scene = set_scene_member(
        {}, 1, 96, included=True, brightness=110, save_brightness=True, profile=GIRA_R3
    )
    assert all(n < 65000 for n in scene)
    steps = (
        GiraGatewayEffectStep(
            (GiraGatewayEffectValue(1, 81), GiraGatewayEffectValue(96, 173)),
            scenes=(16,),
            seconds=1,
        ),
        GiraGatewayEffectStep((GiraGatewayEffectValue(34, 0),), milliseconds=7),
    )
    values = set_effect({}, 16, steps, profile=GIRA_R3)
    assert all(n < 65000 for n in values)
    assert read_effect(values, 16, profile=GIRA_R3) == steps
    with pytest.raises(ValueError, match="below one hour"):
        set_effect(values, 16, [GiraGatewayEffectStep(colour_delay=1)], profile=GIRA_R3)
