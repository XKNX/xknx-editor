"""The scene values a gateway still holds for an ECG of its own while the ECG belongs to a group:
programming refuses them, so new data leaves them out."""

from __future__ import annotations

import pytest

from xknxeditor.dali.configuration import Configuration, compile_configuration
from xknxeditor.dali.model import (
    GROUP_SINGLE,
    GROUP_UNASSIGNED,
    DaliBusState,
    EcgAssignment,
    EcgState,
    Scene,
    SceneValue,
)
from xknxeditor.dali.project_persistence import (
    build_backup_store_xml,
    merge_commissioning_blob,
)


def _state(group: int, ets_index: int = 9) -> DaliBusState:
    """ECG 10 in ``group`` and ECG 11 on its own."""
    return DaliBusState(
        channel=0,
        ecgs=[
            EcgState(5, True, 6, 0, group, ets_index),
            EcgState(6, True, 6, 0, GROUP_SINGLE, 10),
        ],
    )


def _scenes(*targets: int) -> list[Scene]:
    return [Scene(2, 5, 7, [SceneValue(2, target, 255) for target in targets])]


def _new(state: DaliBusState, *assignments: EcgAssignment) -> Configuration:
    """The new data after programming groups, as programming it reads it."""
    return compile_configuration(
        merge_commissioning_blob(
            existing=None,
            state=state,
            assignments=list(assignments),
            scenes=[],
            individual_address="1.1.5",
            gateway_scenes=_scenes(3, 16 + 9, 16 + 10),
        )
    )


@pytest.mark.parametrize("group", [0, 3, 15])
@pytest.mark.parametrize("scanned", [GROUP_SINGLE, GROUP_UNASSIGNED, 7])
def test_new_data_leaves_out_the_scene_values_of_an_ecg_put_in_a_group(
    scanned: int, group: int
) -> None:
    saved = _new(_state(scanned), EcgAssignment(5, 9, group))
    assert saved.scenes[2] == _scenes(3, 16 + 10)[0]
    assert EcgAssignment(5, 9, group) in saved.assignments


@pytest.mark.parametrize("group", [GROUP_SINGLE, GROUP_UNASSIGNED])
def test_new_data_keeps_the_scene_values_of_an_ecg_taken_out_of_a_group(
    group: int,
) -> None:
    saved = _new(_state(3), EcgAssignment(5, 9, group))
    assert saved.scenes[2] == _scenes(3, 16 + 9, 16 + 10)[0]


def test_new_data_goes_by_the_number_of_the_ecg_not_by_its_address() -> None:
    # The device at address 5 becomes ECG 11, whose address 6 is then free.
    saved = _new(_state(GROUP_SINGLE), EcgAssignment(5, 10, 3))
    assert saved.scenes[2] == _scenes(3, 16 + 9)[0]


@pytest.mark.parametrize(
    ("group", "scene"), [(3, _scenes(3, 16 + 10)), (16, _scenes(3, 16 + 9, 16 + 10))]
)
def test_data_made_from_a_scan_leaves_out_the_scene_values_of_a_grouped_ecg(
    group: int, scene: list[Scene]
) -> None:
    """As after replacing an ECG."""
    blob = build_backup_store_xml(
        state=_state(group),
        scenes=_scenes(3, 16 + 9, 16 + 10),
        individual_address="1.1.5",
    )
    assert compile_configuration(blob).scenes[2] == scene[0]
