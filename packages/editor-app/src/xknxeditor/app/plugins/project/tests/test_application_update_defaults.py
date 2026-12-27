"""An application update carries the old defaults of the parameters the device holds no value for.

The new version changes defaults: a setting the user left unchanged keeps the old version's
default (also one with no access), a setting with the same default in both versions is not
touched, and a stored value wins over every default. Old defaults of parameters in a
calculation are set one after another with the stored values, in the order the old
application lists its ParameterRefs, each running its calculations when it changes a value.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.project.application_update import (
    carry_parameters,
    carry_values,
    in_application_order,
    unstored_defaults,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    _DEFAULTS,
    _LISTED,
    NEW,
    OLD,
    STORED,
    application,
    project_with_device,
    ref,
)
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.script.errors import ParameterValidationError

# ParameterRef number -> (default of the old version, default of the new version).
_SWITCH_FIRST = (7, 1, 2, 3, 4, 5, 6, 8)
# What the old device holds: the stored setting and the first calculation input.


def _carried(order: tuple[int, ...]) -> dict[str, str]:
    """The values stored for the updated device, from the old application listing its refs in
    ``order``."""
    old = ApplicationIndexer(application(OLD, 1, order).program)
    new_app = application(NEW, 2, order)
    indexer = ApplicationIndexer(new_app.program)
    stored = in_application_order([(ref(OLD, n), v) for n, v in STORED.items()], old)
    values = carry_parameters(stored, OLD, NEW, indexer).values
    defaults = unstored_defaults(
        list(old.parameter_refs), [r for r, _ in stored], OLD, old
    )
    everything = carry_parameters(
        in_application_order([*stored, *defaults], old), OLD, NEW, indexer
    ).values
    ui = DynamicUI(new_app.program)
    return dict(carry_values(ui, everything, {r for r, _ in values}).values)


def test_the_defaults_of_the_refs_without_a_value_are_listed_in_order() -> None:
    old = ApplicationIndexer(application(OLD, 1, _SWITCH_FIRST).program)
    defaults = unstored_defaults(list(old.parameter_refs), [ref(OLD, 4)], OLD, old)
    assert defaults == [(ref(OLD, n), _DEFAULTS[n][0]) for n in _SWITCH_FIRST if n != 4]


def test_an_unchanged_setting_keeps_the_old_default() -> None:
    values = _carried(_LISTED)
    assert values[ref(NEW, 1)] == "0"
    assert values[ref(NEW, 8)] == "1.5"


def test_a_setting_with_no_access_keeps_the_old_default() -> None:
    assert _carried(_LISTED)[ref(NEW, 2)] == "3"


def test_a_setting_with_the_same_default_is_not_touched() -> None:
    assert ref(NEW, 3) not in _carried(_LISTED)
    assert ref(NEW, 3) not in _carried(_SWITCH_FIRST)


def test_a_stored_value_wins_over_the_defaults() -> None:
    assert _carried(_LISTED)[ref(NEW, 4)] == "2"


def test_an_old_default_listed_last_runs_its_calculation_over_the_values_before() -> (
    None
):
    # The first input is set (1: the switch stays as it is), then the switch gets its old
    # default 1 back, whose calculation sets both inputs to 2.
    values = _carried(_LISTED)
    assert values[ref(NEW, 7)] == "1"
    assert values[ref(NEW, 5)] == "2"
    assert values[ref(NEW, 6)] == "2"


def test_an_old_default_listed_first_lets_the_values_after_it_back() -> None:
    # The switch's old default 1 sets both inputs to 2 first; the stored first input then
    # gets its value back and the second its old default.
    values = _carried(_SWITCH_FIRST)
    assert values[ref(NEW, 7)] == "1"
    assert values[ref(NEW, 5)] == "1"
    assert values[ref(NEW, 6)] == "0"


def test_an_old_default_the_new_device_cannot_take_is_left_out() -> None:
    ui = DynamicUI(application(NEW, 2).program)
    # Not a value of the new type, no such parameter (as in a module instance the new device
    # does not have), the value it has already, and one it takes as its type writes it.
    with pytest.raises(ParameterValidationError):
        ui.carry_value(ref(NEW, 1), "9")
    assert not ui.has_parameter(f"{NEW}_MD-1_M-1_MI-1_P-1_R-1")
    assert ui.has_parameter(ref(NEW, 1))
    assert ui.carry_value(ref(NEW, 8), "2.50") is None
    assert ui.carry_value(ref(NEW, 1), "02") == {ref(NEW, 1): ("1", "2")}
    assert ui.get_value(ref(NEW, 1)) == "2"
    # An unchanged setting the new type refuses keeps the new default.
    refused: list[tuple[str, str]] = []
    carried = carry_values(
        DynamicUI(application(NEW, 2).program),
        [(ref(NEW, 1), "9")],
        (),
        refused=lambda r, value, _message: refused.append((r, value)),
    )
    assert carried.values == []
    assert carried.not_taken == {ref(NEW, 1)}
    assert refused == [(ref(NEW, 1), "9")]


def _stored(project: ProjectService) -> dict[str, str]:
    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    (row,) = project._svc.devices(pid)  # pyright: ignore[reportPrivateUsage]
    return {p.ref_id: p.value for p in row.parameters}


def test_the_update_stores_the_old_defaults_in_one_undo_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = project_with_device(tmp_path, monkeypatch)
    (device,) = project.devices
    result = project.update_application(device)
    assert result is not None and result.new_version == 2
    # The counts are those of the values the device held.
    assert result.kept == len(STORED)
    stored = _stored(project)
    assert {
        r: stored.get(ref(NEW, n)) for n, r in ((n, ref(NEW, n)) for n in _LISTED)
    } == {
        ref(NEW, 1): "0",
        ref(NEW, 2): "3",
        ref(NEW, 3): None,
        ref(NEW, 4): "2",
        ref(NEW, 5): "2",
        ref(NEW, 6): "2",
        ref(NEW, 7): "1",
        ref(NEW, 8): "1.5",
    }
    (updated,) = project.devices
    assert updated.get_param_value(ref(NEW, 3)) == "2"
    assert project.undo()
    (device,) = project.devices
    assert device.app is not None and device.app.id == OLD
    assert _stored(project) == {ref(OLD, n): v for n, v in STORED.items()}
    project.close()
