"""Tunable White parameter mappings and calculated storage values."""

import pytest

from xknxeditor.dali.gira_gateway_model import (
    GiraGatewayEcg,
    calculated_parameters,
    channel_parameter,
    colour_parameter,
    dimming_time,
    read_ecgs,
    scene_parameter,
    set_scene_member,
)
from xknxeditor.dali.gira_model import line_count
from xknxeditor.dali.profiles import is_gira_gateway


@pytest.mark.parametrize("channel", [1, 32, 33, 96])
def test_staircase_changes_update_stored_flags_and_bus_return(channel: int) -> None:
    from xknxeditor.dali.gira_gateway_model import (
        CHANNEL_BUS_RETURN,
        STAIRCASE_ENABLED,
        STAIRCASE_END,
        STAIRCASE_EXTRA,
        STAIRCASE_INFINITE,
        STAIRCASE_PREWARNING,
        STAIRCASE_RETRIGGER,
        reconstructed_parameters,
    )

    def parameter(offset: int) -> int:
        return channel_parameter(channel, offset)

    values = {
        parameter(STAIRCASE_ENABLED): "0",
        parameter(CHANNEL_BUS_RETURN): "7",
        parameter(STAIRCASE_END): "2",
        parameter(STAIRCASE_EXTRA): "2",
        parameter(STAIRCASE_RETRIGGER): "1",
    }
    after = values | calculated_parameters(values, set(values))
    assert after[parameter(CHANNEL_BUS_RETURN)] == "3"
    assert after[parameter(STAIRCASE_RETRIGGER)] == "0"
    assert after[parameter(STAIRCASE_PREWARNING)] == "1"
    assert after[parameter(STAIRCASE_INFINITE)] == "1"
    restored = reconstructed_parameters(
        {
            n: after[n]
            for n in (parameter(STAIRCASE_PREWARNING), parameter(STAIRCASE_INFINITE))
        }
    )
    assert restored[parameter(STAIRCASE_END)] == "2"


@pytest.mark.parametrize("delay", [65022, 65023])
def test_standby_delay_requires_active_feedback_without_extra_delays(
    delay: int,
) -> None:
    values = {65018: "1", 65019: "1", 65020: "1", 65021: "0", delay: "1"}
    after = values | calculated_parameters(values, {delay})
    assert {n: after[n] for n in range(65018, 65022)} == {
        65018: "0",
        65019: "0",
        65020: "0",
        65021: "1",
    }


def test_emergency_and_manual_dependencies_do_not_rewrite_unrelated_values() -> None:
    values = {
        65024: "1",
        65017: "1",
        65022: "1",
        65023: "1",
        65018: "1",
        727: "0",
        739: "1",
        740: "1",
    }
    after = values | calculated_parameters(values, {65024, 727})
    assert after[65022] == after[65023] == after[739] == after[740] == "0"
    assert after[65018] == "1"


@pytest.mark.parametrize(
    "mode,internal,external", [("0", "1", "0"), ("1", "0", "1"), ("2", "1", "1")]
)
def test_emergency_detection_mode_drives_internal_and_external_flags(
    mode: str, internal: str, external: str
) -> None:
    values = {65031: mode, 65030: "7"}
    after = values | calculated_parameters(values, {65031})
    assert after[65028] == internal
    assert after[65029] == external
    assert after[65030] == ("64" if mode == "1" else "7")


def test_disabling_effect_clock_clears_schedule_blocking_for_every_effect() -> None:
    values = {65223: "0", 501025: "1", 516025: "1", 501001: "1"}
    after = values | calculated_parameters(values, {65223})
    assert all(after[500025 + n * 1000] == "0" for n in range(1, 17))
    assert after[501001] == "1"


def test_effect_reset_restores_metadata_and_clears_steps_without_changing_others() -> (
    None
):
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        reset_effect,
        set_effect,
    )

    defaults = {10701: "1", 11701: "0", 12701: "1", 13701: "1", 15701: "Effect"}
    values = defaults | {10701: "8", 11701: "2", 13701: "7", 15701: "Evening"}
    values.update(
        set_effect(
            values,
            1,
            [
                GiraGatewayEffectStep(
                    (GiraGatewayEffectValue(1, 80, 4000),), minutes=5
                ),
                GiraGatewayEffectStep(),
            ],
        )
    )
    other = (GiraGatewayEffectStep((GiraGatewayEffectValue(2, 150, 5000),)),)
    values.update(set_effect(values, 2, other))
    after = values | reset_effect(values, defaults, 1)
    assert all(after[n] == value for n, value in defaults.items())
    assert after[14701] == "0"
    assert after[716] == "0"
    assert after[16701] == "0"
    assert after[22701] == "0"
    assert read_effect(after, 1) == (GiraGatewayEffectStep(),)
    assert read_effect(after, 2) == other


def test_renumber_swaps_logical_configuration_but_keeps_physical_inventory() -> None:
    from xknxeditor.dali.gira_gateway_model import renumber_ecg

    values = GiraGatewayEcg(1, "Desk", 123, 8, 8, True, (1,)).parameters()
    values.update(GiraGatewayEcg(64, "Window", 456, 0, 0, True, (2,)).parameters())
    after = values | renumber_ecg(values, 1, 64)
    first, last = read_ecgs(after)[0], read_ecgs(after)[63]
    assert (first.name, first.device_type, first.groups) == ("Window", 0, (2,))
    assert (last.name, last.device_type, last.groups) == ("Desk", 8, (1,))
    assert (first.long_address, first.found_type) == (123, 8)
    assert (last.long_address, last.found_type) == (456, 0)
    assert not first.assigned and not last.assigned


def test_renumber_singles_across_bitmap_banks_keeps_scene_and_effect_values() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        read_scene,
        renumber_ecg,
        set_effect,
    )

    values = GiraGatewayEcg(1, "Desk", 123, 8, 8, True).parameters()
    values.update(GiraGatewayEcg(64, "Window", 456, 8, 8, True).parameters())
    values.update(
        {
            1163: "1",
            64163: "1",
            1602: "1",
            1141: "Desk",
            64141: "Window",
            201001: "6000",
            264001: "4000",
        }
    )
    values.update(
        set_scene_member(
            values,
            1,
            33,
            included=True,
            brightness=50,
            kelvin=3200,
            save_brightness=True,
        )
    )
    values.update(
        set_scene_member(
            values, 1, 96, included=True, brightness=99, kelvin=900, save_colour=True
        )
    )
    values.update(
        set_effect(
            values,
            1,
            [
                GiraGatewayEffectStep(
                    (
                        GiraGatewayEffectValue(33, 81, 3700),
                        GiraGatewayEffectValue(96, 99, 900),
                    )
                )
            ],
        )
    )
    after = values | renumber_ecg(values, 1, 64)
    scene = {v.channel: v for v in read_scene(after, 1)}
    assert (scene[96].brightness, scene[96].kelvin, scene[96].save_brightness) == (
        50,
        3200,
        True,
    )
    assert (scene[33].brightness, scene[33].kelvin, scene[33].save_colour) == (
        99,
        900,
        True,
    )
    assert read_effect(after, 1)[0].values == (
        GiraGatewayEffectValue(33, 99, 900),
        GiraGatewayEffectValue(96, 81, 3700),
    )
    assert after[1141] == "Window" and after[64141] == "Desk"
    assert after[201001] == "4000" and after[264001] == "6000"


@pytest.mark.parametrize(
    "app_id, expected",
    [
        ("M-0008_A-C020-12-ABCD-O000A", True),
        ("m-0008_a-c020-12-abcd", True),
        ("M-0008_A-C020-11-ABCD", True),
        ("M-0008_A-C020-13-ABCD", True),
        ("M-0008_A-C020-1A-ABCD", True),
        ("M-0008_A-C020-1B-ABCD", False),
        ("M-0008_A-C00D-12-ABCD", True),
        ("M-0008_A-C00D-11-ABCD", True),
        ("M-0008_A-C00C-11-ABCD", False),
        ("M-0008_A-C00C-13-ABCD", True),
        ("M-0008_A-C00C-12-ABCD", False),
        ("M-0008_A-C00C-14-ABCD", True),
        ("M-0008_A-C00C-15-ABCD", False),
        ("M-0008_A-C030-21-ABCD", False),
        (None, False),
    ],
)
def test_recognition_keeps_wire_dialects_separate(
    app_id: str | None, expected: bool
) -> None:
    assert is_gira_gateway(app_id) is expected
    if expected:
        assert line_count(app_id) == 0


@pytest.mark.parametrize(
    "channel, offset, parameter",
    [
        (1, 123, 1123),
        (32, 123, 32123),
        (33, 123, 1163),
        (96, 313, 64363),
        (33, 238, 1268),
        (33, 423, 1493),
        (33, 427, 1472),
        (33, 435, 1485),
        (96, 585, 64591),
    ],
)
def test_channel_map(channel: int, offset: int, parameter: int) -> None:
    assert channel_parameter(channel, offset) == parameter


@pytest.mark.parametrize(
    "duration, expected",
    [
        ((0, 0, 0), (0, 0, 0)),
        ((0, 0, 5), (256, 3, 135)),
        ((0, 0, 1), (256, 17, 185)),
        ((0, 0, 20), (256, 1, 7)),
        ((0, 0, 30), (512, 1, 135)),
        ((0, 2, 53), (2560, 1, 0)),
    ],
)
def test_fade_encoding(
    duration: tuple[int, int, int], expected: tuple[int, int, int]
) -> None:
    assert dimming_time(*duration) == expected


def test_ecg_storage_round_trip_and_bitmap_byte_order() -> None:
    ecg = GiraGatewayEcg(64, "Desk", 0x123456, 8, 8, True, (1, 9, 32))
    values = ecg.parameters()
    assert values[664] == str(0x01010080)
    assert values[64597] == "8"
    assert values[564] == str(0x123456)
    assert read_ecgs(values)[63] == ecg
    assert not read_ecgs(values)[0].assigned


def test_scene_changes_preserve_other_channels_and_banks() -> None:
    values = {1609: str(0x01000000), 21602: str(0x00000080)}
    result = set_scene_member(
        values,
        1,
        34,
        included=True,
        brightness=42,
        kelvin=3300,
        save_brightness=True,
        save_colour=True,
    )
    assert result[21601] == str(0x02000000)
    assert result[21667] == str(0x02000000)
    assert result[401065] == str(0x02000000)
    assert result[21604] == "42"
    assert result[401002] == "3300"
    assert 1609 not in result and 21602 not in result
    assert scene_parameter(16, 96) == 36666
    assert scene_parameter(16, 96, colour=True) == 416064


def test_calculations_update_brightness_and_colour_differently() -> None:
    values = {1351: "0", 1352: "0", 1353: "30", 201037: "1", 201038: "2", 201039: "3"}
    assert calculated_parameters(values, set(values)) == {
        1363: "512",
        1364: "1",
        1365: "135",
        201006: "3723",
    }


def test_tw_availability_follows_mode_types_membership_and_enable() -> None:
    values = {65221: "1", 65212: "1", 65014: "4", 1123: "1", 1163: "1"}
    values.update(GiraGatewayEcg(1, device_type=8, groups=(1,)).parameters())
    result = calculated_parameters(values, {1597})
    assert result[65301] == result[65333] == "1"
    assert result[65302] == "0"
    values[65221] = "0"
    assert not any(int(v) for v in calculated_parameters(values, {65221}).values())
    assert colour_parameter(96, 6) == 264006


def test_invalid_address_rejected_before_producing_parameters() -> None:
    with pytest.raises(ValueError):
        GiraGatewayEcg(0)
    with pytest.raises(ValueError):
        GiraGatewayEcg(1, long_address=0x1000000)
    with pytest.raises(ValueError):
        GiraGatewayEcg(1, groups=(33,))


def test_effect_repacking_preserves_disabled_effects_and_last_step() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        set_effect,
    )

    first = (
        GiraGatewayEffectStep((GiraGatewayEffectValue(1, 42, 2700),)),
        GiraGatewayEffectStep((GiraGatewayEffectValue(96, 173, 6500),)),
    )
    values = set_effect({}, 1, first)
    assert values[25700] == str(0x2AAD0000)
    assert values[700000] == str(0x8C0A6419)
    assert values[20701] == "1"
    assert values[20716] == "2"
    values[14701] = "0"
    second = (GiraGatewayEffectStep((GiraGatewayEffectValue(2, 80, 900),), (1, 16)),)
    values.update(set_effect(values, 2, second))
    assert read_effect(values, 1) == first
    assert read_effect(values, 2) == second
    assert values[14701] == "0"


def test_effect_capacity_failure_leaves_input_unchanged() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        set_effect,
    )

    values = {14701: "0"}
    step = GiraGatewayEffectStep(tuple(GiraGatewayEffectValue(n) for n in range(1, 97)))
    with pytest.raises(ValueError, match="1000"):
        set_effect(values, 1, [step] * 11)
    assert values == {14701: "0"}


def test_scene_readback_keeps_values_and_save_flags() -> None:
    from xknxeditor.dali.gira_gateway_model import read_scene

    values = set_scene_member(
        {}, 16, 96, included=True, brightness=40, kelvin=900, save_colour=True
    )
    (entry,) = read_scene(values, 16)
    assert (entry.channel, entry.brightness, entry.kelvin) == (96, 40, 900)
    assert entry.save_colour and not entry.save_brightness


def test_mode_reconciliation_clears_removed_members_and_keeps_one_channel() -> None:
    from xknxeditor.dali.gira_gateway_model import reconcile_channels

    values = {65014: "5", 1123: "1", 1163: "0"} | GiraGatewayEcg(
        1, groups=(1,), assigned=True
    ).parameters()
    changes = reconcile_channels(values, {65014})
    assert changes[1123] == "0"
    assert changes[1163] == "1"
    assert changes[601] == "0"


def test_individual_and_group_assignment_cannot_overlap() -> None:
    from xknxeditor.dali.gira_gateway_model import configure_ecg, reconcile_channels

    values = {65014: "4", 1123: "1", 1163: "1"} | GiraGatewayEcg(
        1, groups=(1,)
    ).parameters()
    with pytest.raises(ValueError, match="group assignments"):
        reconcile_channels(values, {1163})
    with pytest.raises(ValueError, match="conflicts"):
        configure_ecg(
            values, GiraGatewayEcg(1, groups=(1,), assigned=True), single=True
        )


def test_deleted_scene_and_channel_are_removed_from_disabled_effects() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        calculated_parameters,
        read_effect,
        set_effect,
    )

    values = {65014: "4", 1123: "1", 2123: "1", 1602: "1"}
    values.update(
        set_effect(
            values, 1, [GiraGatewayEffectStep((GiraGatewayEffectValue(2),), (1,))]
        )
    )
    values[14701] = "0"
    values[1602] = "0"
    values.update(calculated_parameters(values, {1602}))
    assert read_effect(values, 1)[0].scenes == ()
    values[2123] = "0"
    values.update(calculated_parameters(values, {2123}))
    assert read_effect(values, 1)[0].values == ()
    assert values[14701] == "0"


def test_unassign_clears_groups_and_single_gate_without_clearing_discovery() -> None:
    from xknxeditor.dali.gira_gateway_model import configure_ecg

    changes = configure_ecg(
        {65014: "4"}, GiraGatewayEcg(2, groups=(1,), long_address=123, assigned=False)
    )
    assert changes[602] == "0"
    assert changes[2163] == "0"
    assert changes[27702] == "0"
    assert changes[502] == "123"


def test_scene_copy_preserves_target_number_and_transfers_all_value_banks() -> None:
    from xknxeditor.dali.gira_gateway_model import copy_scene, read_scene

    source = {1601: "Meeting", 1602: "1", 21600: "12", 23600: "28"}
    source.update(
        set_scene_member(
            source, 1, 96, included=True, brightness=50, kelvin=900, save_colour=True
        )
    )
    after = source | copy_scene(source, 1, 3)
    assert after[3601] == "Meeting"
    assert after[23600] == "28"
    assert read_scene(after, 3) == read_scene(source, 1)


def test_colour_limits_propagate_to_scenes_effects_and_keep_sentinel() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        colour_limit_edits,
        read_effect,
        set_effect,
    )

    values = {
        101001: "5000",
        101002: "3000",
        101003: "2700",
        301001: "6500",
        302001: "900",
    }
    values.update(
        set_effect(
            values, 1, [GiraGatewayEffectStep((GiraGatewayEffectValue(1, 100, 6000),))]
        )
    )
    values.update(
        set_effect(
            values, 2, [GiraGatewayEffectStep((GiraGatewayEffectValue(1, 100, 900),))]
        )
    )
    values[14702] = "0"
    after = values | colour_limit_edits(values, {101001, 101002})
    assert after[101003] == "3000"
    assert after[301001] == "5000"
    assert after[302001] == "900"
    assert read_effect(after, 1)[0].values[0].kelvin == 5000
    assert read_effect(after, 2)[0].values[0].kelvin == 900
    assert after[14702] == "0"


def test_brightness_limits_update_channels_scenes_and_effects_with_sentinels() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        set_effect,
        validate_parameters,
    )

    values = {
        1102: "40",
        1103: "120",
        1104: "173",
        1335: "10",
        1230: "130",
        1610: "254",
        2610: "20",
        3610: "160",
        2104: "173",
    }
    values.update(
        set_effect(
            values,
            1,
            [
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 170, 3500),)),
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 254, 900),)),
            ],
        )
    )
    values[14701] = "0"
    after = values | calculated_parameters(values, {1102, 1103})
    assert (after[1104], after[1335], after[1230]) == ("120", "40", "120")
    assert (after[1610], after[2610], after[3610]) == ("254", "40", "120")
    assert after[2104] == "173"
    assert [s.values[0].brightness for s in read_effect(after, 1)] == [120, 254]
    assert after[14701] == "0"
    with pytest.raises(ValueError, match="Minimum brightness"):
        validate_parameters(values | {1102: "121"}, {1102})


def test_clear_names_keeps_configuration_and_discovery() -> None:
    from xknxeditor.dali.gira_gateway_model import clear_ecg_names

    values = {401: "Desk", 710001: "Detected desk", 501: "123", 601: "16777216"}
    assert clear_ecg_names(values, {401: "Lamp", 710001: "Lamp"}) == {
        401: "Lamp",
        710001: "Lamp",
    }
    assert values[501] == "123"


def test_assignment_edits_invalidate_completion_but_other_edits_do_not() -> None:
    values = {1123: "1", 742: "1", 601: "0"}
    assert calculated_parameters(values, {601})[742] == "0"
    assert 742 not in calculated_parameters(values, {401})


def test_reset_channel_does_not_reset_global_central_function() -> None:
    from xknxeditor.dali.gira_gateway_model import reset_channel

    current = {738: "1", 1123: "1", 2123: "1", 1104: "99", 2104: "44"}
    updates = reset_channel(current, {738: "0", 1123: "1", 1104: "80"}, 1)
    assert updates == {1123: "0", 1104: "80"}


@pytest.mark.parametrize(
    ("system", "scope", "channel", "assignment", "expected"),
    [
        (0, 2, 1, 234, False),
        (0, 0, 1, 235, False),
        (0, 2, 1, 235, True),
        (0, 0, 33, 235, False),
        (1, 2, 1, 234, True),
        (1, 0, 33, 235, False),
        (2, 0, 33, 234, False),
        (2, 2, 1, 234, False),
    ],
)
def test_emergency_channel_selection(
    system: int, scope: int, channel: int, assignment: int, expected: bool
) -> None:
    from xknxeditor.dali.gira_gateway_model import scene_channel_allowed

    values = {
        65024: "1",
        65026: str(system),
        65027: str(scope),
        65057: "0",
        1597: "1",
        channel_parameter(channel, 123): "1",
        channel_parameter(channel, assignment): "1",
    }
    assert scene_channel_allowed(values, channel) is expected
    assert scene_channel_allowed(values | {65057: "1"}, channel)
    assert scene_channel_allowed(values | {65024: "0"}, channel)


def test_emergency_configuration_removes_scene_and_effect_memberships() -> None:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        read_scene,
        set_effect,
    )

    values = {1123: "1", 2123: "1", 65024: "0", 65026: "0", 65027: "2", 1234: "1"}
    for channel in (1, 2):
        values.update(
            set_scene_member(
                values,
                1,
                channel,
                included=True,
                save_brightness=True,
                save_colour=True,
            )
        )
    values.update(
        set_effect(
            values,
            1,
            [
                GiraGatewayEffectStep(
                    (
                        GiraGatewayEffectValue(1, 80, 4000),
                        GiraGatewayEffectValue(2, 100, 5000),
                    )
                )
            ],
        )
    )
    values[65024] = "1"
    after = values | calculated_parameters(values, {65024})
    assert [v.channel for v in read_scene(after, 1)] == [2]
    assert [v.channel for v in read_effect(after, 1)[0].values] == [2]
    assert read_effect(after, 1)[0].values[0].kelvin == 5000
    with pytest.raises(ValueError, match="Emergency lighting"):
        set_scene_member(after, 1, 1, included=True)
    with pytest.raises(ValueError, match="Emergency lighting"):
        set_effect(
            after, 1, [GiraGatewayEffectStep((GiraGatewayEffectValue(1, 80, 4000),))]
        )
