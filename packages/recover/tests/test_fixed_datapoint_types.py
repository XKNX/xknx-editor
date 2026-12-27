"""Many datapoints whose types the device keeps no copy of, told by hidden markers.

Each datapoint's type (a setting the device keeps no copy of) picks one of the references of
a hidden marker the device stores, each with its own fixed value, and an object of its own
that no group address is linked to. The memory holds the marker of every datapoint: it names
each type at once, more of them than a search that tries one type after the other gets to.
The marker of each type can also be a member of a union of its own (one byte for all of a
datapoint's types). Two types with the same marker (one of them the choose's default branch) are told apart by the
size the device's table gives their object.
"""

from __future__ import annotations

import pytest

from packages.recover.tests.fixed_datapoint_types_support import (
    _COUNT,
    _SIZES,
    _application,
    _device,
    _type,
)
from xknxeditor.prod.application import Application
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters

# Per type: the value of its marker and the size of its object (none for type 0).


def _recovered_types(
    application: Application, types: dict[int, int], sizes: dict[int, str]
) -> tuple[bool, dict[int, str]]:
    recovered = recover_parameters(
        application,
        _device(application, types),
        object_sizes=sizes,
        effort=RecoveryEffort.FAST,
    )
    return recovered.complete, {
        channel: recovered.values.get(_type(channel), "0")
        for channel in range(1, _COUNT + 1)
    }


@pytest.mark.parametrize("union", [False, True])
def test_the_markers_name_the_type_of_every_datapoint(union: bool) -> None:
    application = _application(union=union)
    types = {channel: 1 for channel in range(1, _COUNT + 1)}
    complete, recovered = _recovered_types(
        application, types, dict.fromkeys(types, "1 Bit")
    )
    assert complete
    assert recovered == {channel: "1" for channel in types}


@pytest.mark.parametrize("union", [False, True])
def test_the_table_tells_apart_types_with_the_same_marker(union: bool) -> None:
    application = _application(union=union)
    types = {channel: 2 + channel % 2 for channel in range(1, _COUNT + 1)}
    sizes = {channel: _SIZES[kind] for channel, kind in types.items()}
    complete, recovered = _recovered_types(application, types, sizes)
    assert complete
    assert recovered == {channel: str(kind) for channel, kind in types.items()}


@pytest.mark.parametrize("union", [False, True])
def test_datapoints_whose_marker_fits_keep_their_type(union: bool) -> None:
    # Every other datapoint is off: its marker holds the value of the default type (or, with
    # a union, the initial value of the byte).
    application = _application(union=union)
    types = {channel: channel % 2 for channel in range(1, _COUNT + 1)}
    sizes = {channel: "1 Bit" for channel, kind in types.items() if kind}
    complete, recovered = _recovered_types(application, types, sizes)
    assert complete
    assert recovered == {channel: str(kind) for channel, kind in types.items()}
