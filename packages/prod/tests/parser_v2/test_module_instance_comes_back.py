"""A module instance that a parameter change ends and a later one creates again comes back with
the values it had, as a device built from its stored values has them: the group objects and
branches a value selects do not depend on whether the device was rebuilt in between."""

from __future__ import annotations

from packages.prod.tests.parser_v2.module_instance_comes_back_support import _APP, _XML
from xknxeditor.namespaces.intermediate import ParameterInstanceRef
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder, DynamicUI

_ON = f"{_APP}_P-1_R-1"
_MODE = f"{_APP}_MD-1_M-1_MI-1_P-1_R-1"
_SUB_MODE = f"{_APP}_MD-1_M-1_MI-1_SM-1_M-1_MI-1_SM-1_P-2_R-2"


def _ui(**stored: str) -> DynamicUI:
    app = parse_application_xml(_XML.encode(), "M-00FA")[0]
    ui = DynamicUI(
        app.program,
        parameter_instance_refs=[
            ParameterInstanceRef(ref_id=k, value=v) for k, v in stored.items()
        ],
        tree_builder=DynamicTreeBuilder(app.program),
    )
    ui.ui()
    return ui


def test_the_module_instance_and_its_submodule_instance_come_back_with_their_values() -> (
    None
):
    ui = _ui()
    assert f"{_APP}_MD-1_M-1_MI-1" in [i for i, _ in ui.get_module_instances()]
    ui.set_parameter_ref(_MODE, "4")
    ui.set_parameter_ref(_SUB_MODE, "7")
    ui.ui()
    ui.set_parameter_ref(_ON, "0")
    ui.ui()
    assert ui.get_module_instances() == []
    ui.set_parameter_ref(_ON, "1")
    ui.ui()
    assert ui.get_value(_MODE) == "4"
    assert ui.get_value(_SUB_MODE) == "7"
    assert f"{_APP}_MD-1_M-1_MI-1_P-3_R-3" in ui.active_parameter_ref_ids()
    # The same as a device built from the values stored for it.
    rebuilt = _ui(**{_ON: "1", _MODE: "4", _SUB_MODE: "7"})
    assert rebuilt.active_parameter_ref_ids() == ui.active_parameter_ref_ids()
    assert rebuilt.get_value(_MODE) == "4"
    assert rebuilt.get_value(_SUB_MODE) == "7"


def test_an_ended_module_instance_writes_nothing() -> None:
    ui = _ui()
    ui.set_parameter_ref(_MODE, "4")
    ui.set_parameter_ref(_ON, "0")
    ui.ui()
    assert _MODE not in ui.active_parameter_ref_ids()
    ((data, mask),) = ui.encode_to_memory_masked().values()
    assert data[1] == 0
    assert mask[1] == 0


def test_a_stored_instance_set_aside_on_opening_comes_back_with_its_values() -> None:
    """A project opened with the channel off stores the instance and its submodule instance;
    turned on, both come back with the values the project holds, not with defaults."""
    ui = _ui(**{_ON: "0", _MODE: "4", _SUB_MODE: "7"})
    assert ui.get_module_instances() == []
    ui.set_parameter_ref(_ON, "1")
    ui.ui()
    assert ui.get_value(_MODE) == "4"
    assert ui.get_value(_SUB_MODE) == "7"


def test_the_kept_values_of_an_ended_module_instance_can_be_read() -> None:
    stored = {_ON: "1", _MODE: "4", _SUB_MODE: "7"}
    defaults = _ui()
    ended = _ui(**stored)
    assert [ended.kept_value(ref) for ref in stored] == ["1", "4", "7"]
    ended.set_parameter_ref(_ON, "0")
    ended.ui()
    # Ended by an edit, and never there since the project was opened.
    for ui in (ended, _ui(**{**stored, _ON: "0"})):
        assert ui.get_value(_MODE) is None
        assert [ui.kept_value(ref) for ref in stored] == ["0", "4", "7"]
        assert ui.get_module_instances() == []
    # One that was never set has its default.
    mode, sub_mode = defaults.get_value(_MODE), defaults.get_value(_SUB_MODE)
    assert mode is not None and sub_mode is not None
    defaults.set_parameter_ref(_ON, "0")
    defaults.ui()
    assert defaults.kept_value(_MODE) == mode
    assert defaults.kept_value(_SUB_MODE) == sub_mode
    assert defaults.kept_value(f"{_APP}_MD-9_M-9_MI-1_P-1_R-1") is None
