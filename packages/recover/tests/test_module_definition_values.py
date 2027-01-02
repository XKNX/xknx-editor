"""The values of a device with modules are those of its module instances alone.

A decode of the application's own settings also reads the settings of the module instances, under
the ids of their module definition: one value for all instances, the last one's. Kept, each
instance without a value of its own would take it for its default.
"""

from __future__ import annotations

from collections.abc import Iterable

import pytest

from packages.recover.tests.module_decode_rounds_support import (
    _EXTRA,
    _FIRST,
    _FIRST_2,
    _J,
    _MD,
    _SECOND,
    _SEGMENT,
    _SWITCH,
    _XML,
)
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import recover_parameters, with_calculated_values
from xknxeditor.recover.recover import seed_dynamic_ui

_SWITCH_2 = f"{_J}P-1_R-1"
_SECOND_2 = f"{_J}UP-3_R-3"


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _of_definitions(ids: Iterable[str]) -> list[str]:
    return [key for key in ids if "_MD-" in key and "_MI-" not in key]


def test_only_the_values_of_the_instances_are_recovered(
    application: Application,
) -> None:
    segments = {_SEGMENT: b"\x01\x05\x07\x01\x04\x09"}

    recovered = recover_parameters(application, segments, linked_objects={1})

    assert not _of_definitions(recovered.values)
    assert {key: value for key, value in recovered.values.items() if "_MI-" in key} == {
        _SWITCH: "1",
        _FIRST: "5",
        _SECOND: "7",
        _SWITCH_2: "1",
        _FIRST_2: "4",
        _SECOND_2: "9",
    }
    assert recovered.complete


def test_an_unreadable_setting_of_an_instance_is_unknown_once() -> None:
    # The first member takes no value above 9: the second instance holds 200 there.
    limited = _XML.replace(
        "<ParameterTypes>",
        "<ParameterTypes>"
        f'<ParameterType Id="{_MD.rsplit("_", 1)[0]}_PT-L" Name="L"><TypeNumber'
        ' SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" />'
        "</ParameterType>",
    ).replace(
        'Name="First" ParameterType="M-00FA_A-00F2-01-0000_PT-N"',
        'Name="First" ParameterType="M-00FA_A-00F2-01-0000_PT-L"',
    )
    assert limited.count("_PT-L") == 2
    application = parse_application_xml(limited.encode(), "M-00FA")[0]

    recovered = recover_parameters(
        application, {_SEGMENT: b"\x00\x05\x00\x00\xc8\x00"}, linked_objects={1}
    )

    assert recovered.values[_FIRST] == "5"
    assert recovered.unknown == [_FIRST_2]
    assert not _of_definitions(recovered.values)


def test_a_value_of_the_definition_is_the_default_of_its_instances(
    application: Application,
) -> None:
    # What a value kept for the definition does (a project recovered before has them): an
    # instance that has a value of its own keeps it, one without takes this one.
    ui = seed_dynamic_ui(application, {f"{_MD}_UP-2_R-2": "4", _FIRST: "5"})

    assert ui is not None
    assert (ui.get_value(_FIRST), ui.get_value(_FIRST_2)) == ("5", "4")
    assert ui.encode_to_memory()[_SEGMENT] == b"\x00\x05\x00\x00\x04\x00"


def test_the_values_of_the_definition_in_an_older_snapshot_are_left_out(
    application: Application,
) -> None:
    values = with_calculated_values(
        application, {_EXTRA: "1", f"{_MD}_UP-2_R-2": "4", _FIRST: "5"}
    )

    assert values == {_EXTRA: "1", _FIRST: "5"}


@pytest.mark.parametrize("checks", range(12))
def test_a_stopped_search_keeps_the_values_known(
    application: Application, checks: int
) -> None:
    """Object 1 is shown either way: nothing the device holds tells the known value, and a
    result without it would count as complete all the same. Stopped before the settings of the
    instances are decoded to the end, the result is not complete."""
    known = {_EXTRA: "1"}
    asked = 0

    def cancel() -> bool:
        nonlocal asked
        asked += 1
        return asked > checks

    recovered = recover_parameters(
        application,
        {_SEGMENT: b"\x01\x05\x07\x00\x04\x00"},
        linked_objects={1},
        cancel=cancel,
        known_values=known,
    )

    assert known.items() <= recovered.values.items()
    assert recovered.complete == (recovered.values.get(_SECOND) == "7")


def test_a_search_stopped_at_once_keeps_a_known_value_of_an_instance(
    application: Application,
) -> None:
    # The known value stays where the memory would give another one, as without Stop.
    segments = {_SEGMENT: b"\x01\x05\x07\x00\x04\x00"}
    known = {_FIRST_2: "6"}

    stopped = recover_parameters(
        application, segments, cancel=lambda: True, known_values=known
    )
    finished = recover_parameters(application, segments, known_values=known)

    assert stopped.values[_FIRST_2] == finished.values[_FIRST_2] == "6"
    assert stopped.differing_bytes == finished.differing_bytes == 1
    assert not stopped.complete
    assert stopped.limited
