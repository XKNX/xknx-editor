"""A copy of a parameter state (a change's rollback point, a simulation) is independent of the
original, but shares the static defaults, which are replaced and never changed in place."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import copy
from typing import cast

from xknxeditor.namespaces.intermediate.com_object_instance_ref_t import (
    ComObjectInstanceRef,
)
from xknxeditor.namespaces.intermediate.module_t_numeric_arg import ModuleNumericArg
from xknxeditor.prod.parser_v2.state import GlobalState, ModuleState, ParameterState


def test_a_copy_shares_the_defaults_only() -> None:
    defaults = {"P-1_R-1": "0", "P-2_R-2": "5"}
    state = GlobalState(values={"P-1_R-1": "1"}, param_ref_defaults=defaults)
    child = state.module_child("M-1", param_ref_defaults={"P-3_R-3": "7"})
    child.set("P-3_R-3", "8")

    clone = copy.deepcopy(state)
    clone.set("P-1_R-1", "2")
    clone_child = clone.module_child("M-1")
    clone_child.set("P-3_R-3", "9")

    assert state.get("P-1_R-1") == "1"
    assert child.get("P-3_R-3") == "8"
    assert clone.get("P-1_R-1") == "2"
    assert clone_child is not child
    assert clone_child.get("P-3_R-3") == "9"
    assert clone.get("P-2_R-2") == "5"
    assert clone._param_ref_defaults is defaults


def _filled(state: ParameterState, module: ModuleState | None) -> None:
    """An entry in every container of ``state``, its scopes left out."""
    for name in _containers(state):
        value = getattr(state, name)
        if value is None:
            setattr(state, name, {"P-1_R-1"})
        elif isinstance(value, set):
            cast("set[object]", value).add("P-1_R-1")
        else:
            value["P-1_R-1"] = "1"
    state._com_obj_instance_refs = {"O-1_R-1": ComObjectInstanceRef(ref_id="O-1_R-1")}
    if module is not None:
        module.arguments = {"A-1": ModuleNumericArg(ref_id="A-1", value=3)}


def _containers(state: ParameterState) -> list[str]:
    """The fields of ``state`` that hold values in a container that is changed in place."""
    names = [n for c in type(state).__mro__ for n in vars(c).get("__slots__", ())]
    return [
        n
        for n in names
        if n not in state._SHARED_FIELDS | {"_children", "_dormant_children"}
        and (isinstance(getattr(state, n, None), dict | set) or n == "_gate_param_refs")
    ]


def test_a_copy_has_containers_of_its_own() -> None:
    state = GlobalState(values={"P-1_R-1": "1"})
    child = state.module_child("M-1")
    away = state.module_child("M-2")
    state._dormant_children["M-2"] = state._children.pop(away.module_instance_id)
    _filled(state, None)
    _filled(child, child)
    _filled(away, away)

    clone = copy.deepcopy(state)

    [clone_child] = clone._children.values()
    [clone_away] = clone._dormant_children.values()
    for original, copied in ((state, clone), (child, clone_child), (away, clone_away)):
        names = _containers(original)
        assert len(names) > 15
        for name in names:
            before = copy.copy(getattr(original, name))
            assert getattr(copied, name) == before, name
            getattr(copied, name).clear()
            assert getattr(original, name) == before, name
    assert clone_child._parent is clone and clone_away._parent is clone
    assert child._parent is state and away._parent is state


def test_a_copy_shares_the_values() -> None:
    """Group object settings and module arguments are replaced, never changed: copying each
    of them took most of the time a change of a device with many modules took."""
    state = GlobalState()
    child = state.module_child("M-1")
    _filled(state, None)
    _filled(child, child)

    clone = copy.deepcopy(state)

    [clone_child] = clone._children.values()
    refs, args = state._com_obj_instance_refs, child.arguments
    assert clone._com_obj_instance_refs["O-1_R-1"] is refs["O-1_R-1"]
    assert clone_child.arguments["A-1"] is args["A-1"]
