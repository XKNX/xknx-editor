"""Settings shown behind a switch a calculation computes from a stored value.

A channel switch the device keeps no copy of is computed from a setting read from the memory;
the channel shows a hidden value a calculation without RL transformation computes from a
setting of the channel the device keeps no copy of either, which is found from it. That
setting shows further stored settings, directly or through another switch the same calculation
computes. The values read behind the computed switch are inputs of the calculations too, and
what the calculation computes from the setting found follows it.
"""

from __future__ import annotations

from typing import Any

import pytest

import xknxeditor.recover.parameters as parameters
from packages.recover.tests.calculated_switches_support import (
    _CODE,
    _CONDITION,
    _DELAY,
    _ENABLE,
    _EXTRA,
    _FUNCTION,
    _SWITCH,
    _XML,
)
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters


@pytest.fixture
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _device(application: Application, *values: tuple[str, str]) -> dict[str, bytes]:
    ui = application.dynamic_ui()
    assert ui is not None
    for ref_id, value in values:
        ui.edit_parameter(ref_id, value)
    return ui.encode_to_memory()


@pytest.fixture
def segments(application: Application) -> dict[str, bytes]:
    segments = _device(
        application, (_ENABLE, "1"), (_FUNCTION, "1"), (_DELAY, "42"), (_EXTRA, "9")
    )
    assert next(iter(segments.values())) == bytes([1, 77, 42, 9])
    return segments


@pytest.mark.parametrize("effort", [RecoveryEffort.FAST, RecoveryEffort.MEDIUM])
def test_the_settings_behind_a_calculated_switch_are_read(
    application: Application, segments: dict[str, bytes], effort: RecoveryEffort
) -> None:
    recovered = recover_parameters(application, segments, effort=effort)
    assert recovered.complete
    assert recovered.values[_FUNCTION] == "1"
    # Shown by the setting found from the code behind the computed switch.
    assert recovered.values[_DELAY] == "42"
    # Shown by the switch the calculation computes from the setting found.
    assert recovered.values[_CONDITION] == "1"
    assert recovered.values[_EXTRA] == "9"


def test_a_value_read_behind_a_computed_switch_is_an_input_of_the_calculations(
    application: Application, segments: dict[str, bytes]
) -> None:
    calculated = parameters._with_calculated(  # pyright: ignore[reportPrivateUsage]
        application, {_ENABLE: "1", _CODE: "77"}, None
    )
    assert calculated[_SWITCH] == "1"
    assert calculated[_FUNCTION] == "1"
    assert calculated[_CONDITION] == "1"
    # The values read are kept.
    assert calculated[_CODE] == "77"


def test_a_value_read_behind_no_computed_switch_does_not_run_them_again(
    application: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The channel stays hidden: its code is not read, nothing is computed from it.
    calls: list[int] = []
    recalculate = DynamicUI.recalculate

    def counted(self: DynamicUI, *args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return recalculate(self, *args, **kwargs)

    monkeypatch.setattr(DynamicUI, "recalculate", counted)
    calculated = parameters._with_calculated(  # pyright: ignore[reportPrivateUsage]
        application, {_ENABLE: "0", _CODE: "77"}, None
    )
    assert calls == [1]
    assert _FUNCTION not in calculated
