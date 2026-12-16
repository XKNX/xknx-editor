"""Configuration rules for the C00C single-line gateway."""

from __future__ import annotations

from collections.abc import Mapping

from .gira_gateway_model import (
    CHANNEL_ENABLED,
    COMMISSIONING_COMPLETE,
    ECG_ADDRESS_BASE,
    ECG_GROUPS_BASE,
    ECG_NAME_BASE,
    FADE_PARAMETERS,
    MANUAL_CONTROL,
    MANUAL_CONTROL_LOCK,
    MANUAL_CONTROL_STATUS,
    RECOVER_GROUPS,
    SCENE_ENABLED,
    SCENE_OBJECT_DISABLED,
    GiraGatewayEcg,
    bitmap,
    bounded,
    brightness_limit_edits,
    decoded_dimming_time,
    dimming_time,
    members,
    reset_channel,
    set_scene_member,
    swap_word,
)
from .profiles import GIRA_CLASSIC


def read_ecgs(values: Mapping[int, str]) -> tuple[GiraGatewayEcg, ...]:
    return tuple(
        GiraGatewayEcg(
            n,
            name=values.get(ECG_NAME_BASE + n, ""),
            long_address=int(values.get(ECG_ADDRESS_BASE + n, "0")),
            groups=members(swap_word(int(values.get(ECG_GROUPS_BASE + n, "0")))),
            assigned=bool(int(values.get(ECG_GROUPS_BASE + n, "0"))),
            device_type=255,
            found_type=255,
        )
        for n in range(1, 65)
    )


def configure_ecg(values: Mapping[int, str], ecg: GiraGatewayEcg) -> dict[int, str]:
    groups = ecg.groups if ecg.assigned else ()
    if any(values.get(g * 1000 + CHANNEL_ENABLED) != "1" for g in groups):
        raise ValueError("Create the assigned groups first")
    return {
        ECG_NAME_BASE + ecg.number: ecg.name,
        ECG_ADDRESS_BASE + ecg.number: str(ecg.long_address),
        ECG_GROUPS_BASE + ecg.number: str(swap_word(bitmap(groups))),
    }


def calculated_parameters(
    values: Mapping[int, str],
    changed: set[int],
    defaults: Mapping[int, str] | None = None,
) -> dict[int, str]:
    result: dict[int, str] = {}
    if MANUAL_CONTROL in changed and values.get(MANUAL_CONTROL) == "0":
        result.update({MANUAL_CONTROL_LOCK: "0", MANUAL_CONTROL_STATUS: "0"})
    gates = {n * 1000 + CHANNEL_ENABLED for n in range(1, 33)}
    if gates & changed:
        result[RECOVER_GROUPS] = str(
            swap_word(
                bitmap(
                    [
                        n
                        for n in range(1, 33)
                        if values.get(n * 1000 + CHANNEL_ENABLED) == "1"
                    ]
                )
            )
        )
        for n in range(1, 33):
            if (
                n * 1000 + CHANNEL_ENABLED not in changed
                or values.get(n * 1000 + CHANNEL_ENABLED) != "0"
            ):
                continue
            if defaults is not None:
                result.update(reset_channel(values, defaults, n))
            for ecg in read_ecgs(dict(values) | result):
                if n in ecg.groups:
                    result[ECG_GROUPS_BASE + ecg.number] = str(
                        swap_word(bitmap([g for g in ecg.groups if g != n]))
                    )
            for scene in range(1, 17):
                result.update(
                    set_scene_member(
                        dict(values) | result,
                        scene,
                        n,
                        included=False,
                        profile=GIRA_CLASSIC,
                    )
                )
    if (
        changed & (gates | set(range(501, 565)) | set(range(601, 665)))
        and COMMISSIONING_COMPLETE not in changed
    ):
        result[COMMISSIONING_COMPLETE] = "0"
    if any(n * 1000 + SCENE_ENABLED in changed for n in range(1, 17)):
        result[SCENE_OBJECT_DISABLED] = str(
            int(
                not any(
                    values.get(n * 1000 + SCENE_ENABLED) == "1" for n in range(1, 17)
                )
            )
        )
    for group in range(1, 33):
        for first, output in FADE_PARAMETERS:
            inputs = {group * 1000 + first + i for i in range(3)}
            if inputs & changed:
                encoded = dimming_time(
                    *(int(values.get(group * 1000 + first + i, "0")) for i in range(3))
                )
                result.update(
                    (group * 1000 + output + i, str(v)) for i, v in enumerate(encoded)
                )
        if (
            group <= 16
            and group * 1000 + 408 in changed
            and values.get(group * 1000 + 408) == "0"
            and values.get(group * 1000 + 115) == "7"
        ):
            result[group * 1000 + 115] = "3"
    result.update(
        brightness_limit_edits(dict(values) | result, changed, profile=GIRA_CLASSIC)
    )
    return {n: v for n, v in result.items() if n in values and values[n] != v}


def validate_parameters(values: Mapping[int, str], changed: set[int]) -> None:
    if any(n % 1000 == CHANNEL_ENABLED for n in changed) and not any(
        values.get(n * 1000 + CHANNEL_ENABLED) == "1" for n in range(1, 33)
    ):
        raise ValueError("At least one group must remain enabled")
    for n in changed:
        if n % 1000 == CHANNEL_ENABLED:
            bounded(n // 1000, 1, 32, "Group")
        if n % 1000 in (102, 103) and 1000 < n < 33000:
            low, high = (
                int(values.get(n // 1000 * 1000 + offset, default))
                for offset, default in ((102, "1"), (103, "173"))
            )
            if low > high:
                raise ValueError("Minimum brightness exceeds maximum brightness")


def reconstructed_parameters(stored: Mapping[int, str]) -> dict[int, str]:
    result: dict[int, str] = {}
    gates = {n * 1000 + SCENE_ENABLED for n in range(1, 17)}
    if gates <= stored.keys():
        result[SCENE_OBJECT_DISABLED] = str(
            int(not any(stored[n] == "1" for n in gates))
        )
    for group in range(1, 33):
        for first, output in FADE_PARAMETERS:
            inputs = [group * 1000 + output + i for i in range(3)]
            if all(n in stored for n in inputs):
                try:
                    duration = decoded_dimming_time(*(int(stored[n]) for n in inputs))
                except ValueError:
                    continue
                result.update(
                    (group * 1000 + first + i, str(v)) for i, v in enumerate(duration)
                )
    return {n: v for n, v in result.items() if n not in stored}
