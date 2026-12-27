"""What a device is compared by: the same in an editor's project and in an imported one."""

from __future__ import annotations

from typing import Any

import pytest

from xknxeditor.app.plugins.project.project_snapshot import stored_settings
from xknxeditor.proj.models import ComObject, Device, ModuleInstance, Parameter

APP = "M-0001_A-0001-01-0001"
ONE, TWO = "MD-1_M-1_MI-1", "MD-1_M-2_MI-1"
_FLAGS = ("read", "write", "communication", "transmit", "update", "read_on_init")
_RESOLVED = {f"{flag}_flag": flag == "write" for flag in _FLAGS}


def _device(
    *objects: ComObject,
    parameters: dict[str, str] | None = None,
    instances: tuple[ModuleInstance, ...] = (),
) -> Device:
    for number, co in enumerate(objects):
        co.id = number
    return Device(
        com_objects=list(objects),
        parameters=[
            Parameter(ref_id=k, value=v) for k, v in (parameters or {}).items()
        ],
        module_instances=list(instances),
    )


def _added(instance: str = ONE, **values: Any) -> ComObject:
    """A group object as the editor adds it."""
    return ComObject(ref_id=f"{APP}_{instance}_O-1_R-1", **values)


def _imported(instance: str = ONE, **values: Any) -> ComObject:
    """The same group object as an import stores it."""
    return ComObject(
        ref_id=f"{APP}_MD-1_O-1_R-1",
        instance_ref_id=f"{instance}_O-1_R-1",
        **{"channel_id": "CH-1", **values},
    )


def _differ(
    a: Device, b: Device, *links: dict[int, list[tuple[str, bool, bool]]]
) -> bool:
    mine, theirs = links or ({}, {})
    return stored_settings(a, mine).differs(stored_settings(b, theirs))


def test_an_added_device_equals_the_imported_one() -> None:
    added = _device(
        _added(),
        instances=(ModuleInstance(instance_id=f"{APP}_{ONE}", ref_id=f"{APP}_MD-1"),),
    )
    imported = _device(
        _imported(**_RESOLVED),
        instances=(
            ModuleInstance(
                instance_id=ONE,
                ref_id="MD-1",
                repeat_index="1x1",
                arguments=[{"ref_id": "MD-1_A-1", "value": "5"}],
            ),
        ),
    )
    assert not _differ(added, imported)


def test_the_objects_of_two_instances_of_a_module_stay_apart() -> None:
    link = [("1/1/1", True, False)]
    for make in (_added, _imported):
        device = _device(make(ONE), make(TWO))
        assert _differ(device, device, {0: link}, {1: link})
        assert _differ(_device(make(ONE)), _device(make(TWO)))
    # Each is the same object in both forms.
    assert not _differ(
        _device(_added(ONE), _added(TWO)),
        _device(_imported(TWO), _imported(ONE)),
        {0: link},
        {1: link},
    )


def test_an_object_that_is_in_several_channels_stays_apart() -> None:
    link = [("1/1/1", True, False)]
    device = _device(_imported(channel_id="CH-1"), _imported(channel_id="CH-2"))
    assert _differ(device, device, {0: link}, {1: link})


@pytest.mark.parametrize(
    "values",
    [
        {"text_override": "Door"},
        {"function_text_override": "Door"},
        {"description_override": "Door"},
        {"priority": "High"},
        {"datapoint_type_override": "DPST-1-1"},
        *({f"{flag}_flag_override": False} for flag in _FLAGS),
    ],
)
def test_what_was_set_on_an_object_counts(values: dict[str, Any]) -> None:
    assert _differ(_device(_added(**values)), _device(_imported(**_RESOLVED)))
    assert not _differ(
        _device(_added(**values)), _device(_imported(**{**_RESOLVED, **values}))
    )


def test_a_flag_set_before_the_project_told_it_from_a_default_counts() -> None:
    """Older projects only have the flag itself, not that it was set."""
    old = _device(_added(write_flag=False))
    assert _differ(old, _device(_added()))
    assert _differ(old, _device(_imported(**_RESOLVED)))
    assert not _differ(old, _device(_added(write_flag=False)))
    assert _differ(
        _device(_imported(**_RESOLVED)),
        _device(_imported(**{**_RESOLVED, "write_flag": False})),
    )


def test_a_flag_an_older_project_set_on_an_imported_object_counts() -> None:
    """All six flags are stored there; its history tells which one was set."""
    row = _device(_imported(**{**_RESOLVED, "write_flag": False}))
    added = stored_settings(_device(_added()), {})
    assert not stored_settings(row, {}).differs(added)
    assert stored_settings(row, {}, {0: {"write_flag"}}).differs(added)
    assert not stored_settings(row, {}, {0: {"write_flag"}}).differs(
        stored_settings(row, {})
    )


def test_links_count_with_their_sender_and_acknowledgement() -> None:
    device = _device(_added())
    one, two = ("1/1/1", True, False), ("1/1/2", False, False)
    assert not _differ(device, device, {0: [one, two]}, {0: [two, one]})
    assert _differ(device, device, {0: [one, two]}, {0: [one]})
    assert _differ(
        device,
        device,
        {0: [one, two]},
        {0: [("1/1/1", False, False), ("1/1/2", True, False)]},
    )
    assert _differ(device, device, {0: [one]}, {0: [("1/1/1", True, True)]})
    # Without a sender the first link is the one the object sends on, as it is exported.
    assert not _differ(
        device, device, {0: [("1/1/1", False, False), two]}, {0: [one, two]}
    )


def test_parameters_count_unless_their_module_instance_ended() -> None:
    ref = f"{APP}_{TWO}_P-1_R-1"
    instances = (ModuleInstance(instance_id=ONE, ref_id="MD-1"),)
    left = _device(_added(ONE), parameters={ref: "1"}, instances=instances)
    without = _device(_added(ONE), instances=instances)
    assert not _differ(left, without)
    assert _differ(
        left, _device(_added(ONE), parameters={ref: "2"}, instances=instances)
    )
    # A project saved without its module instances still has them in its group objects.
    assert _differ(_device(_added(TWO), parameters={ref: "1"}), _device(_added(TWO)))
    assert _differ(_device(parameters={f"{APP}_P-1_R-1": "1"}), _device())


def test_a_submodule_shows_that_the_instance_it_is_in_is_there() -> None:
    inner = f"{TWO}_SM-1_M-1_MI-1-1-1"
    set_outside = _device(_added(inner), parameters={f"{APP}_{TWO}_P-1_R-1": "5"})
    assert _differ(set_outside, _device(_added(inner)))


def test_a_custom_label_and_the_customer_release_of_a_parameter_count() -> None:
    def device(**values: Any) -> Device:
        parameter = Parameter(ref_id=f"{APP}_P-1_R-1", value="1", **values)
        return Device(parameters=[parameter], com_objects=[], module_instances=[])

    assert _differ(device(customized_text="Door"), device())
    assert _differ(device(grant_use_by_customer="true"), device())


def test_an_id_with_leading_zeros_is_the_same() -> None:
    assert not _differ(
        _device(parameters={f"{APP}_P-007_R-0701": "1"}),
        _device(parameters={f"{APP}_P-7_R-701": "1"}),
    )


def test_module_arguments_both_projects_have_count() -> None:
    def device(value: str) -> Device:
        arguments = [{"ref_id": "MD-1_A-1", "value": value}]
        return _device(
            instances=(
                ModuleInstance(instance_id=ONE, ref_id="MD-1", arguments=arguments),
            )
        )

    assert _differ(device("1"), device("2"))
