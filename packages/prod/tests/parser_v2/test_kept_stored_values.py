"""Calculations over the settings of a device read back that keep the values read: a switch
the device keeps no copy of, whose RL transformation sets the settings it keeps, after one of
them was changed again (issue #511)."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2 import calculation
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

APP = "M-00FA_A-0003-01-0000"
RESET, UNLOCK, DIMMING = f"{APP}_P-1_R-1", f"{APP}_P-2_R-2", f"{APP}_P-3_R-3"
SEGMENT = f"{APP}_AS-0000"

XML = (
    Path(__file__).parents[1] / "fixtures" / "kept_stored_values_application.xml"
).read_bytes()


def _ui() -> DynamicUI:
    dui = DynamicUI(parse_application_xml(XML, "M-00FA")[0].program)
    dui.ui()
    return dui


@pytest.fixture
def ui(monkeypatch: pytest.MonkeyPatch) -> DynamicUI:
    monkeypatch.setattr(calculation, "_failures_logged", set())
    return _ui()


def _configured(ui: DynamicUI) -> dict[str, str]:
    """Time dependent dimming switched on, then the behaviour after reset set back."""
    ui.edit_parameter(DIMMING, "1")
    ui.edit_parameter(RESET, "4")
    return {ref: str(ui.get_value(ref)) for ref in (RESET, UNLOCK, DIMMING)}


def test_a_configuration_can_hold_values_its_rl_transformation_does_not_give(
    ui: DynamicUI,
) -> None:
    assert _configured(ui) == {RESET: "4", UNLOCK: "16", DIMMING: "1"}
    assert ui.encode_to_memory()[SEGMENT] == bytes([4, 16])


def test_kept_values_read_stay_as_read(ui: DynamicUI) -> None:
    values = _configured(_ui())
    ui.apply_parameter_values(values)
    # The switch first: its calculation runs from it (RL), as from a device read back.
    changes = ui.recalculate([DIMMING, RESET, UNLOCK], stored=True, keep=True)
    assert changes == {}
    assert {ref: ui.get_value(ref) for ref in values} == values
    assert ui.encode_to_memory()[SEGMENT] == bytes([4, 16])


def test_a_setting_not_read_takes_what_the_values_read_give(ui: DynamicUI) -> None:
    ui.apply_parameter_values({RESET: "4", UNLOCK: "16"})
    ui.recalculate([RESET, UNLOCK], stored=True, keep=True)
    assert ui.get_value(DIMMING) == "1"
    assert ui.get_value(RESET) == "4"


def test_without_keep_the_rl_transformation_writes_the_values_read(
    ui: DynamicUI,
) -> None:
    # As an edit of the switch does: the device would then be given other values.
    ui.apply_parameter_values({RESET: "4", UNLOCK: "16", DIMMING: "1"})
    ui.recalculate([DIMMING, RESET, UNLOCK], stored=True)
    assert ui.get_value(RESET) == "13"
