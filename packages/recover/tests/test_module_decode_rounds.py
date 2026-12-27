"""Reading a device back: a module instance's union member shown behind another setting of the
instance is decoded once that setting is, and a read-only setting the device keeps no copy of
keeps the value the product gives it."""

from __future__ import annotations

import pytest

import xknxeditor.recover.parameters as parameters
from packages.recover.tests.module_decode_rounds_support import (
    _BUTTONS,
    _EXTRA,
    _FIRST,
    _FIRST_2,
    _J,
    _SECOND,
    _SEGMENT,
    _SWITCH,
    _XML,
)
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import recover_parameters

# The instance's refs.
_SWITCH_2 = f"{_J}P-1_R-1"
_SECOND_2 = f"{_J}UP-3_R-3"


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _device(application: Application, **values: str) -> dict[str, bytes]:
    """The memory of a device configured with ``values`` (ref id -> value)."""
    ui = application.dynamic_ui()
    assert ui is not None
    for ref_id, value in values.items():
        ui.set_parameter_ref(ref_id, value)
    return ui.encode_to_memory()


def test_a_member_shown_behind_a_setting_of_its_instance_is_decoded(
    application: Application,
) -> None:
    # The switch of the first channel shows its second member, that of the second channel
    # does not: a decode seeded with one value for both switches misses the member.
    segments = _device(
        application, **{_SWITCH: "1", _FIRST: "5", _SECOND: "7", _FIRST_2: "4"}
    )
    assert segments[_SEGMENT] == b"\x01\x05\x07\x00\x04\x00"

    values, unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, {}
    )

    assert (values[_SWITCH], values[_FIRST], values[_SECOND]) == ("1", "5", "7")
    assert (values[_SWITCH_2], values[_FIRST_2]) == ("0", "4")
    assert _SECOND_2 not in values
    assert not unknown


def test_a_member_shown_behind_a_setting_of_its_instance_is_recovered(
    application: Application,
) -> None:
    segments = _device(
        application, **{_SWITCH: "1", _FIRST: "5", _SECOND: "7", _FIRST_2: "4"}
    )

    recovered = recover_parameters(application, segments, linked_objects={1})

    assert recovered.values[_SECOND] == "7"
    assert recovered.values[_FIRST_2] == "4"
    assert recovered.complete


def test_the_member_stays_hidden_while_its_setting_is_off(
    application: Application,
) -> None:
    segments = _device(application, **{_FIRST: "5"})

    values, _unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, {}
    )

    assert (values[_SWITCH], values[_FIRST]) == ("0", "5")
    assert _SECOND not in values


def test_a_read_only_setting_without_a_copy_keeps_its_value(
    application: Application,
) -> None:
    # Object 2 is linked. Switching the read-only "Buttons" off would show it and hide the
    # unlinked object 1, but nobody can switch it off: "Extra" shows it.
    segments = _device(application, **{_EXTRA: "1"})

    recovered = recover_parameters(application, segments, linked_objects={2})

    assert recovered.values.get(_BUTTONS, "1") == "1"
    assert recovered.values[_EXTRA] == "1"
