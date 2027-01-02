"""The scene values a gateway still holds for an ECG of its own while the ECG belongs to a group:
programming refuses them, so new data leaves them out."""

from __future__ import annotations

import xml.etree.ElementTree as ET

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
    Template,
    TemplateCommand,
)
from xknxeditor.dali.project_persistence import (
    build_backup_store_xml,
    merge_commissioning_blob,
    patch_assignments_in_blob,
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


def _saved() -> bytes:
    """Saved data in which ECG 10 and ECG 11, each on its own, are in a scene and a template."""
    command = TemplateCommand(1, 7, 0, bytes((255, 0, 0, 0)), 0, 127)
    return build_backup_store_xml(
        state=_state(GROUP_SINGLE),
        scenes=_scenes(3, 16 + 9, 16 + 10),
        templates=[Template(0, 1, groups=(1,), ecgs=(9, 10), commands=[command])],
        individual_address="1.1.5",
    )


def _merged(existing: bytes, *assignments: EcgAssignment) -> bytes:
    return merge_commissioning_blob(
        existing=existing,
        state=_state(GROUP_SINGLE),
        assignments=list(assignments),
        scenes=[],
        individual_address="1.1.5",
    )


@pytest.mark.parametrize("patched", [False, True])
def test_an_ecg_put_in_a_group_leaves_the_scenes_and_templates_of_saved_data(
    patched: bool,
) -> None:
    """Programming refuses it there, so the saved data could not be programmed any more."""
    grouped = EcgAssignment(5, 9, 3)
    saved = compile_configuration(
        patch_assignments_in_blob(_saved(), [grouped])
        if patched
        else _merged(_saved(), grouped)
    )
    assert saved.scenes[2] == _scenes(3, 16 + 10)[0]
    assert saved.templates[0].ecgs == (10,)
    assert saved.templates[0].groups == (1,)


def test_saved_data_keeps_the_scene_values_of_an_ecg_that_stays_on_its_own() -> None:
    saved = compile_configuration(_merged(_saved(), EcgAssignment(5, 9, GROUP_SINGLE)))
    assert saved.scenes[2] == _scenes(3, 16 + 9, 16 + 10)[0]
    assert saved.templates[0].ecgs == (9, 10)


@pytest.mark.parametrize("patched", [False, True])
def test_an_ecg_whose_lamp_goes_to_another_one_leaves_its_group(patched: bool) -> None:
    grouped = _merged(_saved(), EcgAssignment(5, 9, 3))
    again = [EcgAssignment(5, 11, GROUP_SINGLE)]
    data = (
        patch_assignments_in_blob(grouped, again)
        if patched
        else _merged(grouped, *again)
    )
    ecg = ET.fromstring(data.decode("utf-16-le")).find("ecgs/ECG[@index='9']")
    assert ecg is not None
    assert (ecg.get("groupindex"), ecg.get("short-address")) == (
        str(GROUP_UNASSIGNED),
        "255",
    )
