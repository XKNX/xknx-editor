"""Plans that show a hidden parameter: the gates on its way, the parameters behind them, and a
check of every plan on a copy of the device's state."""

from __future__ import annotations

import html
import re
import time
from collections.abc import Sequence
from itertools import islice, permutations
from pathlib import Path
from types import SimpleNamespace

import pytest

from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2 import activation
from xknxeditor.prod.parser_v2.activation import (
    ActivationError,
    Goal,
    GoalsPlan,
    plan_goals,
    shown_parameters,
)
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

APP = "M-00FA_A-0003-01-0000"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "activation_application.xml"


def _with_more_behind_mode(xml: str) -> bytes:
    """The product with two more parameters behind "Mode" (P-5): "Expert" (P-12) at 2, and "Time"
    (P-13) under one ref (R-13) at 0 and 1 and another (R-14) at 2."""

    def ref(number: int, name: str) -> str:
        return f'<ParameterRefRef RefId="{APP}_P-{number}_R-{name}" />'

    additions = {
        "</Parameters>\n            <ParameterRefs>": "".join(
            f'<Parameter Id="{APP}_P-{n}" Name="{text}" ParameterType="{APP}_PT-N" '
            f'Text="{text}" Value="{value}" />'
            for n, text, value in ((12, "Expert", 0), (13, "Time", 7))
        ),
        "</ParameterRefs>\n            <ParameterCalculations>": "".join(
            f'<ParameterRef Id="{APP}_P-{n}_R-{r}" RefId="{APP}_P-{n}" />'
            for n, r in ((12, 12), (13, 13), (13, 14))
        ),
        ref(7, "7"): f'<choose ParamRefId="{APP}_P-5_R-5">'
        f'<when test="0 1">{ref(13, "13")}</when>'
        f'<when test="2">{ref(12, "12")}{ref(13, "14")}</when></choose>',
    }
    for place, added in additions.items():
        assert xml.count(place) == 1, place
        xml = xml.replace(place, added + place)
    return xml.encode()


XML = _with_more_behind_mode(FIXTURE.read_text("utf-8"))


def _ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


def _ui() -> DynamicUI:
    return DynamicUI(parse_application_xml(XML, "M-00FA")[0].program)


def plan_activation(ui: DynamicUI, target: str, value: str | None = None) -> GoalsPlan:
    """The plan for a single parameter."""
    return plan_goals(ui, [Goal((target,), value)])


def _steps(
    ui: DynamicUI, target: int | str, value: str | None = None
) -> list[tuple[str, str]]:
    ref = _ref(target) if isinstance(target, int) else target
    plan = plan_activation(ui, ref, value)
    return [(step.parameter.label, step.value) for step in plan.steps]


def _extra(ui: DynamicUI) -> str:
    """The module parameter ``Extra`` of the first repeat pass (instance-qualified)."""
    return next(
        p.parameter.ref_id
        for p in ui.explore_parameters()
        if p.parameter.label == "Extra"
    )


def test_every_place_of_a_parameter_with_its_gates_and_sections() -> None:
    placements = {p.parameter.ref_id: p for p in _ui().explore_parameters()}
    dimming = placements[_ref(4)]
    assert [(g.param, g.when) for g in dimming.gates] == [
        (_ref(1), "1"),
        (_ref(2), "1 2"),
        (_ref(3), "1"),
    ]
    # The channel-independent block is the "General" tab.
    assert dimming.sections == ("General", "Display", "Control")
    advanced = placements[_ref(6)].gates[0]
    assert (advanced.when, advanced.unless) == (None, ("0",))
    extra = next(p for p in placements.values() if p.parameter.label == "Extra")
    gate = extra.gates[0]
    assert (gate.param, gate.when, gate.needs_active) == (_ref(11), ">=1", False)
    assert extra.sections == ("General", "General", "Extra Channel")


def test_a_hidden_parameter_is_shown_switch_by_switch() -> None:
    """Slot 1, then Visualisation, then Function: each switch only appears once the one before
    it is set, and the plan keeps that order."""
    ui = _ui()
    assert _steps(ui, 4) == [
        ("Slot 1", "1"),
        ("Visualisation", "1"),
        ("Function", "1"),
    ]
    plan = plan_activation(ui, _ref(4))
    assert [step.value_label for step in plan.steps] == [
        "Active",
        "One Button",
        "Dimming",
    ]
    assert plan.steps[2].sections == ("General", "Display", "Control")


def test_the_device_keeps_its_values() -> None:
    ui = _ui()
    before = dict(shown_parameters(ui.ui()))
    plan_activation(ui, _ref(4), "20")
    assert shown_parameters(ui.ui()).keys() == before.keys()
    assert ui.get_value(_ref(1)) == "0"
    assert _ref(4) not in shown_parameters(ui.ui())


def test_a_simulation_is_undone_also_when_it_fails() -> None:
    ui = _ui()
    shown = shown_parameters(ui.ui())
    with pytest.raises(RuntimeError), ui.simulation():
        ui.edit_parameter(_ref(1), "1")
        assert _ref(2) in shown_parameters(ui.ui())
        raise RuntimeError
    assert shown_parameters(ui.ui()) is not None
    assert shown_parameters(ui.ui()).keys() == shown.keys()
    assert ui.get_value(_ref(1)) == "0"


def test_a_value_is_part_of_the_plan() -> None:
    ui = _ui()
    plan = plan_activation(ui, _ref(4), "20")
    assert (plan.steps[-1].ref_id, plan.steps[-1].value) == (_ref(4), "20")
    with pytest.raises(ActivationError, match="cannot be shown"):
        plan_activation(ui, _ref(4), "500")


def test_the_plan_reports_what_else_it_shows() -> None:
    plan = plan_activation(_ui(), _ref(4))
    assert plan.shown == ()
    plan = plan_activation(_ui(), _ref(3))
    assert [step.ref_id for step in plan.steps] == [_ref(1), _ref(2)]
    assert plan.shown == ()


def test_a_default_branch_takes_a_value_no_other_branch_tests() -> None:
    assert _steps(_ui(), 6) == [("Mode", "1")]


def test_switches_that_already_pass_are_kept() -> None:
    ui = _ui()
    ui.edit_parameter(_ref(1), "1")
    ui.edit_parameter(_ref(2), "2")
    assert _steps(ui, 4) == [("Function", "1")]


def test_a_shown_parameter_needs_no_steps() -> None:
    plan = plan_activation(_ui(), _ref(1))
    assert plan.steps == ()


def test_a_calculated_gate_is_reached_through_its_input() -> None:
    """``Many Channels`` (not set by users) is calculated from ``Channels``: values of the input
    are tried until the repeat that shows ``Extra`` runs."""
    ui = _ui()
    assert _steps(ui, _extra(ui)) == [("Channels", "3")]


def test_a_parameter_never_shown_to_users() -> None:
    with pytest.raises(
        ActivationError, match=r"'Internal' cannot be shown: .*never shown"
    ):
        plan_activation(_ui(), _ref(7))


def test_a_gate_the_user_cannot_set() -> None:
    with pytest.raises(ActivationError, match="'Locked' is set by the application"):
        plan_activation(_ui(), _ref(9))


def test_an_unknown_parameter() -> None:
    with pytest.raises(ActivationError, match="not a parameter of this device"):
        plan_activation(_ui(), f"{APP}_P-99_R-99")


def _together(ui: DynamicUI, *goals: tuple[int, str | None]) -> list[tuple[str, str]]:
    """The steps that reach all ``goals``, checked by making them."""
    plan = plan_goals(ui, [Goal((_ref(n),), value) for n, value in goals])
    assert plan.targets == tuple(_ref(n) for n, _ in goals)
    with ui.simulation():
        for step in plan.steps:
            ui.edit_parameter(step.ref_id, step.value)
        shown = shown_parameters(ui.ui())
        for n, value in goals:
            assert _ref(n) in shown
            assert value is None or ui.get_value(_ref(n)) == value
    return [(step.label, step.value) for step in plan.steps]


def test_goals_share_the_switches_on_their_way() -> None:
    assert _together(_ui(), (4, "20"), (6, "8"), (3, None)) == [
        ("Slot 1", "1"),
        ("Visualisation", "1"),
        ("Function", "1"),
        ("Minimum Dimming Value", "20"),
        ("Mode", "1"),
        ("Advanced", "8"),
    ]


@pytest.mark.parametrize("switch_first", [True, False])
def test_a_switch_takes_the_value_asked_for_it(switch_first: bool) -> None:
    # "Visualisation" = 1 would show the dimming value too.
    goals = [(4, "20"), (2, "2")]
    steps = _together(_ui(), *(reversed(goals) if switch_first else goals))
    assert dict(steps)["Visualisation"] == "2"
    assert len(steps) == 4


def test_a_switch_gets_a_value_that_shows_all() -> None:
    # "Advanced" alone takes "Mode" = 1, which does not show "Expert".
    assert _steps(_ui(), 6) == [("Mode", "1")]
    assert _together(_ui(), (6, None), (12, "3")) == [("Mode", "2"), ("Expert", "3")]


def test_a_goal_that_a_switch_would_hide() -> None:
    """The dimming value is shown already, and "Function" is to hide it."""
    ui = _ui()
    for n, value in ((1, "1"), (2, "1"), (3, "1")):
        ui.edit_parameter(_ref(n), value)
    with pytest.raises(
        ActivationError,
        match=r"together: 'Minimum Dimming Value' \(.*_R-4\): 'Function' = 'Shutter' hides",
    ):
        plan_goals(ui, [Goal((_ref(4),), "20"), Goal((_ref(3),), "2")])


def test_goals_that_need_different_values_of_a_switch() -> None:
    with pytest.raises(
        ActivationError,
        match=r"cannot be set together: 'Time' .*: 'Expert' \(.*_R-12\) is not shown with it",
    ):
        plan_goals(_ui(), [Goal((_ref(12),)), Goal((_ref(13),))])


def test_every_goal_that_cannot_be_reached_is_named() -> None:
    with pytest.raises(ActivationError) as raised:
        plan_goals(_ui(), [Goal((_ref(4),), "500"), Goal((_ref(6),)), Goal((_ref(9),))])
    message = str(raised.value)
    assert f"'Minimum Dimming Value' ({_ref(4)}) cannot be shown" in message
    assert f"'Behind the Lock' ({_ref(9)}) cannot be shown" in message
    assert "Advanced" not in message


def test_one_parameter_with_two_values() -> None:
    with pytest.raises(ActivationError, match="both '1' and '2'"):
        plan_goals(_ui(), [Goal((_ref(5),), "1"), Goal((_ref(5),), "2")])
    # The same value twice is set once.
    assert _together(_ui(), (5, "1"), (5, "1")) == [("Mode", "1")]


@pytest.mark.parametrize("input_first", [True, False])
def test_an_input_asked_for_reaches_a_calculated_gate(input_first: bool) -> None:
    ui = _ui()
    extra, channels = Goal((_extra(ui),), "9"), Goal((_ref(10),), "4")
    goals = [channels, extra] if input_first else [extra, channels]
    plan = plan_goals(ui, goals)
    assert [(s.label, s.value) for s in plan.steps] == [
        ("Channels", "4"),
        ("Extra", "9"),
    ]
    with pytest.raises(ActivationError, match="cannot be set together"):
        plan_goals(ui, [Goal((_ref(10),), "2"), extra])


def test_a_parameter_shown_under_another_ref() -> None:
    """ "Mode" decides which of the two refs of "Time" is shown."""
    refs = (_ref(13), f"{APP}_P-13_R-14")
    alone = plan_goals(_ui(), [Goal(refs, "9")])
    assert (alone.targets, len(alone.steps)) == ((refs[0],), 1)
    switched = plan_goals(_ui(), [Goal(refs, "9"), Goal((_ref(5),), "2")])
    assert switched.targets == (refs[1], _ref(5))
    assert [(s.ref_id, s.value) for s in switched.steps] == [
        (_ref(5), "2"),
        (refs[1], "9"),
    ]


def test_planning_several_goals_keeps_the_device() -> None:
    ui = _ui()
    before = shown_parameters(ui.ui()).keys()
    plan_goals(ui, [Goal((_ref(4),), "20"), Goal((_ref(12),), "3")])
    assert shown_parameters(ui.ui()).keys() == before
    assert (ui.get_value(_ref(1)), ui.get_value(_ref(5))) == ("0", "0")


def _made_ui(
    parameters: dict[int, tuple[int, int, int]],
    dynamic: str,
    calculations: str = "",
    script: str = "",
    hidden: Sequence[int] = (),
    more_refs: str = "",
) -> DynamicUI:
    """A product with number parameters (number: least, greatest and initial value).
    In ``dynamic``, ``[n]`` shows the parameter n and ``<n:test>...</>`` is what a choose on it
    shows; the parameters ``hidden`` are never shown to users."""
    types = "".join(
        f'<ParameterType Id="{APP}_PT-{n}" Name="T{n}"><TypeNumber SizeInBit="8" '
        f'Type="unsignedInt" minInclusive="{low}" maxInclusive="{high}" /></ParameterType>'
        for n, (low, high, _) in parameters.items()
    )
    declared = "".join(
        f'<Parameter Id="{APP}_P-{n}" Name="P{n}" ParameterType="{APP}_PT-{n}" '
        f'Text="P{n}" Value="{value}" />'
        for n, (_, _, value) in parameters.items()
    )
    refs = "".join(
        f'<ParameterRef Id="{_ref(n)}" RefId="{APP}_P-{n}"'
        f"{' Access="None"' if n in hidden else ''} />"
        for n in parameters
    )
    tree = re.sub(
        r"<(\d+):([^>]*)>",
        lambda m: (
            f'<choose ParamRefId="{_ref(int(m[1]))}"><when test="{html.escape(m[2])}">'
        ),
        dynamic.replace("&gt;", "\0"),
    ).replace("\0", "&gt;")
    tree = tree.replace("</>", "</when></choose>")
    tree = re.sub(
        r"\[(\d+)\]", lambda m: f'<ParameterRefRef RefId="{_ref(int(m[1]))}" />', tree
    )
    never = "".join(f'<ParameterRefRef RefId="{_ref(n)}" />' for n in hidden)
    head, rest = XML.decode().split("<ParameterTypes>")
    tail = rest[rest.index("</Manufacturer>") :]
    xml = (
        f"{head}<ParameterTypes>{types}</ParameterTypes>"
        f"<Parameters>{declared}</Parameters>"
        f"<ParameterRefs>{refs}{more_refs}</ParameterRefs>"
        f"<ParameterCalculations>{calculations}</ParameterCalculations>"
        f"<Script>{html.escape(script)}</Script></Static>"
        f'<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="All">'
        f"{never}{tree}</ParameterBlock></ChannelIndependentBlock></Dynamic>"
        f"</ApplicationProgram></ApplicationPrograms>{tail}"
    )
    return DynamicUI(parse_application_xml(xml.encode(), "M-00FA")[0].program)


def _calculation(number: int, sources: Sequence[int], result: int) -> str:
    """Parameter ``result`` is the function ``f<number>`` of ``sources``."""
    refs = "".join(
        f'<ParameterRefRef RefId="{_ref(n)}" AliasName="p{n}" />' for n in sources
    )
    return (
        f'<ParameterCalculation Id="{APP}_PC-{number}" Name="C{number}" '
        f'Language="JavaScript" LRTransformationFunc="f{number}" '
        f'RLTransformationFunc="nothing"><LParameters>{refs}</LParameters><RParameters>'
        f'<ParameterRefRef RefId="{_ref(result)}" AliasName="r" /></RParameters>'
        f"</ParameterCalculation>"
    )


def _in_any_order(
    ui: DynamicUI, *goals: tuple[int, str | None], orders: int = 24
) -> list[tuple[str, str]]:
    """The steps for ``goals`` in their order, after reaching them in others too."""
    for order in islice(permutations(goals), 1, orders):
        _together(ui, *order)
    return _together(ui, *goals)


NOTHING = "function nothing(input, output) {}\n"


def test_a_shown_goal_limits_the_switch_of_another() -> None:
    ui = _made_ui(
        {1: (0, 2, 0), 2: (0, 9, 0), 3: (0, 9, 0), 4: (0, 9, 0)},
        "[1]<1:0 2>[3]</><1:1 2>[2]<2:1 2 3 4 5 6 7 8 9>[4]</></>",
    )
    assert dict(_in_any_order(ui, (3, "5"), (4, "6")))["P1"] == "2"


def test_a_number_that_passes_the_tests_of_all() -> None:
    ui = _made_ui(
        {1: (0, 100, 0), 2: (0, 9, 0), 3: (0, 9, 0)}, "[1]<1:&gt;0>[2]</><1:47>[3]</>"
    )
    assert _in_any_order(ui, (2, None), (3, None)) == [("P1", "47")]


def test_many_goals_behind_switches_of_their_own() -> None:
    """Between the two that share a switch are 40 with one each: their values do not multiply."""
    others = range(10, 50)
    ui = _made_ui(
        {1: (0, 2, 0), 2: (0, 9, 0), 3: (0, 9, 0)}
        | {n: (0, 3, 0) for n in others}
        | {n + 100: (0, 9, 0) for n in others},
        "[1]<1:1 2>[2]</><1:2>[3]</>"
        + "".join(f"[{n}]<{n}:1 2 3>[{n + 100}]</>" for n in others),
    )
    goals = [(2, "5"), *((n + 100, "4") for n in others), (3, "6")]
    assert dict(_together(ui, *goals))["P1"] == "2"
    assert len(_together(ui, *reversed(goals))) == 1 + 2 + 2 * len(others)


def test_a_value_the_application_sets_with_another() -> None:
    """``P1`` = 2 sets ``P2`` to 7, so ``P2`` is set after it."""
    source = f'<Assign TargetParamRefRef="{_ref(2)}" Value="7" />'
    ui = _made_ui({1: (0, 2, 0), 2: (0, 9, 0)}, f"[1][2]<1:2>{source}</>")
    assert _in_any_order(ui, (2, "5"), (1, "2")) == [("P1", "2"), ("P2", "5")]


def test_a_value_calculated_anew_by_several_others() -> None:
    """Each of ``P1`` to ``P5`` sets ``P6``, which is set again once, after them."""
    inputs = range(1, 6)
    ui = _made_ui(
        {n: (0, 9, 0) for n in range(1, 7)},
        "".join(f"[{n}]" for n in range(1, 7)),
        "".join(_calculation(n, [n], 6) for n in inputs),
        NOTHING
        + "".join(
            f"function f{n}(input, output) {{ output.r = input.p{n}; }}\n"
            for n in inputs
        ),
    )
    steps = _together(ui, (6, "9"), *((n, str(n)) for n in inputs))
    assert steps[-1] == ("P6", "9")
    assert len(steps) == 6


@pytest.mark.parametrize("value", ["5", None])
@pytest.mark.parametrize(
    ("dynamic", "switches"),
    [
        # Alone in a branch each and together in another one.
        ("[1]<1:1>[3]</><1:2>[4]</><1:3>[3][4]</>", {"P1": "3"}),
        # The first one is shown now, and with the other one too.
        ("[1]<1:0>[3]</><1:1>[3][4]</>", {"P1": "1"}),
        ("[1][2]<1:0>[3]</><2:1>[3]</><1:1>[4]</>", {"P1": "1", "P2": "1"}),
    ],
)
def test_a_parameter_in_several_places(
    dynamic: str, switches: dict[str, str], value: str | None
) -> None:
    ui = _made_ui({1: (0, 3, 0), 2: (0, 1, 0), 3: (0, 9, 0), 4: (0, 9, 0)}, dynamic)
    steps = dict(_in_any_order(ui, (3, value), (4, "6")))
    assert steps == switches | {"P4": "6"} | ({"P3": value} if value else {})


@pytest.mark.parametrize("excluded", [True, False])
def test_the_search_ends_with_many_switches(excluded: bool) -> None:
    """Eight switches with nine passing values each are on the way, and after them one that never
    shows the parameter: by the value asked for it, or as the application sets it."""
    switches = range(1, 9)
    ui = _made_ui(
        {n: (0, 9, 0) for n in range(1, 11)},
        "".join(f"[{n}]" for n in switches)
        + ("[9]" if excluded else "")
        + "".join(f"<{n}:1 2 3 4 5 6 7 8 9>" for n in switches)
        + "<9:1>[10]</>"
        + "</>" * len(switches),
        hidden=[] if excluded else [9],
    )
    goals = [Goal((_ref(10),), "5"), Goal((_ref(9 if excluded else 1),), "2")]
    started = time.monotonic()
    with pytest.raises(
        ActivationError, match="hides it" if excluded else "'P9' is set by the"
    ):
        plan_goals(ui, goals)
    assert time.monotonic() - started < 10


def _stopped_at_every_point(
    ui: DynamicUI, goals: Sequence[Goal], monkeypatch: pytest.MonkeyPatch
) -> tuple[list[GoalsPlan | str], GoalsPlan | str]:
    """The plans or errors of searches stopped at their first look at the time, at their second,
    … and that of a search without a limit."""
    looks = 0

    def search(limit: float | None) -> GoalsPlan | str:
        nonlocal looks
        looks = 0

        def monotonic() -> int:
            nonlocal looks
            looks += 1
            return looks - 1

        monkeypatch.setattr(activation, "time", SimpleNamespace(monotonic=monotonic))
        try:
            return plan_goals(ui, goals, limit=limit)
        except ActivationError as exc:
            return str(exc)

    shown = {ref: ui.get_value(ref) for ref in shown_parameters(ui.ui())}
    stopped: list[GoalsPlan | str] = []
    for limit in range(2000):
        outcome = search(limit)
        assert {r: ui.get_value(r) for r in shown_parameters(ui.ui())} == shown
        if looks <= limit + 1:  # it was never told to stop
            assert outcome == search(None)
            return stopped, outcome
        stopped.append(outcome)
    raise AssertionError("the search never ended")


def test_a_search_that_takes_too_long(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stopped wherever it is, it says so and leaves the device as it was. A plan it has found by
    then is returned, only not made shorter."""
    ui = _ui()
    goals = [Goal((_ref(4),), "20"), Goal((_ref(1),))]
    stopped, plan = _stopped_at_every_point(ui, goals, monkeypatch)
    assert isinstance(plan, GoalsPlan) and plan.steps
    errors = [outcome for outcome in stopped if isinstance(outcome, str)]
    assert len(errors) > 5
    assert errors == [f"no plan was found within {n} s" for n in range(len(errors))]
    found = stopped[len(errors) :]
    assert found
    for early in found:
        assert isinstance(early, GoalsPlan) and early.targets == plan.targets
        with ui.simulation():
            for step in early.steps:
                ui.edit_parameter(step.ref_id, step.value)
            assert ui.get_value(_ref(4)) == "20"


def test_what_is_known_when_the_time_is_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """Once it is clear that there is no plan, the error says what was found out until then, and
    not that they exclude each other as long as that is not known."""
    ui = _made_ui(
        {n: (0, 9, 0) for n in (1, 2, 3, 4, 5, 8, 9)},
        "[1]<8:1>[2]</><9:1>[3]</><1:1>[4]</><1:2>[5]</>",
        hidden=[8, 9],
    )
    goals = [Goal((_ref(n),), "5") for n in (4, 5, 2, 3)]
    stopped, end = _stopped_at_every_point(ui, goals, monkeypatch)
    assert isinstance(end, str) and "'P2'" in end and "'P3'" in end
    errors = [str(outcome) for outcome in stopped]
    assert not any("cannot be set together" in error for error in errors)
    assert any("plan fewer at a time" in error for error in errors)
    partly = [e for e in errors if e.endswith("no time to check the others")]
    assert partly and all("cannot be shown" in error for error in partly)


def test_one_that_cannot_be_reached_when_the_time_is_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped, end = _stopped_at_every_point(
        _ui(), [Goal((_ref(4),), "500")], monkeypatch
    )
    assert isinstance(end, str) and "cannot be shown" in end
    assert stopped == [f"no plan was found within {n} s" for n in range(len(stopped))]


def test_many_goals_that_need_no_search_take_time_too() -> None:
    goals = [Goal((f"{APP}_P-9{n}_R-1",)) for n in range(20)]
    with pytest.raises(ActivationError, match="no plan was found within 0 s"):
        plan_goals(_ui(), goals, limit=0.0)


def test_a_channel_that_another_goal_makes() -> None:
    """The number of channels is asked for too: the third one is not there yet."""
    module = f"{APP}_MD-1"
    repeat = f'<Repeat Id="{APP}_X-1" Name="" ParameterRefId="{APP}_P-'
    xml = XML.decode().replace(f"{repeat}11_R-11", f"{repeat}10_R-10")
    xml = xml.replace(
        f'<ParameterRefRef RefId="{module}_P-1_R-1" />',
        f'<ParameterRefRef RefId="{module}_P-1_R-1" />'
        f'<choose ParamRefId="{module}_P-1_R-1"><when test="1">'
        f'<ParameterRefRef RefId="{module}_P-2_R-2" /></when></choose>',
    )
    xml = xml.replace(
        'Text="Extra" Value="0" />',
        f'Text="Extra" Value="0" /><Parameter Id="{module}_P-2" Name="Deep" '
        f'ParameterType="{APP}_PT-N" Text="Deep" Value="0" />',
    ).replace(
        f'RefId="{module}_P-1" />',
        f'RefId="{module}_P-1" /><ParameterRef Id="{module}_P-2_R-2" '
        f'RefId="{module}_P-2" />',
    )
    ui = DynamicUI(parse_application_xml(xml.encode(), "M-00FA")[0].program)
    third = f"{module}_M-1_MI-3"
    count = Goal((_ref(10),), "3")
    extra, deep = Goal((f"{third}_P-1_R-1",), "1"), Goal((f"{third}_P-2_R-2",), "5")
    for goals in permutations((count, extra, deep)):
        plan = plan_goals(ui, goals)
        assert [(s.label, s.value) for s in plan.steps] == [
            ("Channels", "3"),
            ("Extra", "1"),
            ("Deep", "5"),
        ]
        assert sorted(plan.labels) == ["Channels", "Deep", "Extra"]
    # The switch on the way is found in the new channel too.
    assert ("Extra", "1") in [
        (s.label, s.value) for s in plan_goals(ui, [deep, count]).steps
    ]
    with pytest.raises(ActivationError, match="not a parameter of this device"):
        plan_goals(ui, [Goal((_ref(10),), "2"), deep])


def test_a_ref_that_can_be_set() -> None:
    """While ``P1`` is 0, ``P2`` is shown with a ref that cannot be changed."""
    read_only = f"{APP}_P-2_R-20"
    ui = _made_ui(
        {1: (0, 1, 0), 2: (0, 9, 0)},
        f'[1]<1:0><ParameterRefRef RefId="{read_only}" /></><1:1>[2]</>',
        more_refs=f'<ParameterRef Id="{read_only}" RefId="{APP}_P-2" Access="Read" />',
    )
    time_goal, switch = Goal((read_only, _ref(2)), "5"), Goal((_ref(1),), "1")
    for goals in ([time_goal], [time_goal, switch], [switch, time_goal]):
        plan = plan_goals(ui, goals)
        assert [(s.ref_id, s.value) for s in plan.steps] == [
            (_ref(1), "1"),
            (_ref(2), "5"),
        ]
        assert plan.targets[goals.index(time_goal)] == _ref(2)
    with pytest.raises(ActivationError, match="read-only"):
        plan_goals(ui, [Goal((read_only,), "5")])


def test_a_value_the_application_does_not_keep() -> None:
    ui = _made_ui(
        {1: (0, 9, 0)},
        "[1]",
        _calculation(1, [1], 1),
        NOTHING
        + "function f1(input, output) { output.r = input.p1 > 5 ? 5 : input.p1; }",
    )
    assert _together(ui, (1, "4")) == [("P1", "4")]
    with pytest.raises(
        ActivationError, match="'P1' cannot be shown: its value becomes"
    ):
        plan_goals(ui, [Goal((_ref(1),), "8")])


def test_a_calculated_value_is_set_after_its_input() -> None:
    ui = _made_ui(
        {1: (0, 9, 0), 2: (0, 99, 0)},
        "[1][2]",
        _calculation(1, [1], 2),
        NOTHING + "function f1(input, output) { output.r = input.p1 * 2; }",
    )
    assert _in_any_order(ui, (2, "5"), (1, "3")) == [("P1", "3"), ("P2", "5")]


def _double_ui(first: int = 0, second: int = 0) -> DynamicUI:
    """Setting ``P1`` sets ``P2`` to twice its value."""
    return _made_ui(
        {1: (0, 9, first), 2: (0, 99, second), 3: (0, 9, 0)},
        "[1][2][3]",
        _calculation(1, [1], 2),
        NOTHING + "function f1(input, output) { output.r = input.p1 * 2; }",
    )


def test_a_value_that_is_there_already_needs_no_edit() -> None:
    ui = _ui()
    for n, value in ((1, "1"), (2, "1"), (3, "1"), (4, "20")):
        ui.edit_parameter(_ref(n), value)
    # Also a default nobody has set, and a number written in another way.
    assert ui.get_value(_ref(5)) == "0"
    there = [(1, "1"), (3, "1"), (4, "20"), (5, "0")]
    assert _in_any_order(ui, *there) == []
    assert plan_activation(ui, _ref(4), "020").steps == ()
    assert _in_any_order(ui, *there[:3], (6, "8")) == [("Mode", "1"), ("Advanced", "8")]


def test_a_value_that_another_edit_takes_back_is_set_again() -> None:
    """Both are right at the beginning, and the edit of ``P1`` changes them."""
    ui = _double_ui(second=5)
    assert _in_any_order(ui, (2, "5"), (3, "0")) == []
    assert _in_any_order(ui, (2, "5"), (1, "3")) == [("P1", "3"), ("P2", "5")]
    assert _in_any_order(ui, (2, "5"), (1, "0")) == []

    source = f'<Assign TargetParamRefRef="{_ref(2)}" Value="7" />'
    ui = _made_ui({1: (0, 2, 0), 2: (0, 9, 5)}, f"[1][2]<1:2>{source}</>")
    assert _in_any_order(ui, (2, "5"), (1, "2")) == [("P1", "2"), ("P2", "5")]


def test_a_value_another_edit_brings_needs_no_edit() -> None:
    assert _together(_double_ui(), (1, "3"), (2, "6")) == [("P1", "3")]


def test_a_value_set_again_for_what_is_calculated_from_it() -> None:
    """The hidden ``P2`` does not fit ``P1``, as a product or an import can bring it: ``P3`` is
    only shown once ``P1`` is set, also to the value it has."""
    ui = _made_ui(
        {1: (0, 9, 4), 2: (0, 1, 0), 3: (0, 9, 0)},
        "[1]<2:1>[3]</>",
        _calculation(1, [1], 2),
        NOTHING + "function f1(input, output) { output.r = input.p1 == 4 ? 1 : 0; }",
        hidden=[2],
    )
    assert _in_any_order(ui, (1, "4")) == []
    assert _in_any_order(ui, (1, "4"), (3, "5")) == [("P1", "4"), ("P3", "5")]


def test_a_value_that_is_there_but_not_allowed() -> None:
    """The product itself gives ``P1`` a value outside its range."""
    ui = _made_ui({1: (0, 9, 20), 2: (0, 9, 0)}, "[1][2]")
    assert ui.get_value(_ref(1)) == "20"
    assert _steps(ui, 1) == []
    with pytest.raises(ActivationError, match=r"'P1' cannot be shown: .*20"):
        plan_goals(ui, [Goal((_ref(1),), "20")])
    with pytest.raises(ActivationError, match=r"'P1' \(.*\) cannot be shown: .*20"):
        plan_goals(ui, [Goal((_ref(2),), "0"), Goal((_ref(1),), "20")])


def test_a_value_that_is_there_but_a_calculation_refuses() -> None:
    ui = _made_ui(
        {1: (0, 9, 5), 2: (0, 9, 0)},
        "[1]",
        _calculation(1, [1], 2),
        NOTHING + 'function f1(input, output) { throw "too much"; }',
        hidden=[2],
    )
    with pytest.raises(ActivationError, match="'P1' cannot be shown"):
        plan_goals(ui, [Goal((_ref(1),), "5")])


def test_a_value_that_is_there_but_cannot_be_changed() -> None:
    read_only = f"{APP}_P-1_R-10"
    ui = _made_ui(
        {1: (0, 9, 5), 2: (0, 9, 5)},
        f'<ParameterRefRef RefId="{read_only}" />',
        hidden=[2],
        more_refs=f'<ParameterRef Id="{read_only}" RefId="{APP}_P-1" Access="Read" />',
    )
    assert ui.get_value(read_only) == ui.get_value(_ref(2)) == "5"
    with pytest.raises(ActivationError, match="read-only"):
        plan_goals(ui, [Goal((read_only,), "5")])
    with pytest.raises(ActivationError, match="never shown"):
        plan_goals(ui, [Goal((_ref(2),), "5")])


def test_a_search_with_values_that_are_there_is_stopped_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ui = _double_ui(second=5)
    goals = [Goal((_ref(n),), value) for n, value in ((2, "5"), (3, "0"), (1, "3"))]
    stopped, plan = _stopped_at_every_point(ui, goals, monkeypatch)
    assert isinstance(plan, GoalsPlan)
    assert [(s.label, s.value) for s in plan.steps] == [("P1", "3"), ("P2", "5")]
    assert stopped[0] == "no plan was found within 0 s"
    there = [Goal((_ref(3),), "0")] * 3 + [Goal((_ref(2),), "5")]
    with pytest.raises(ActivationError, match="no plan was found within 0 s"):
        plan_goals(ui, there, limit=0.0)


def test_channels_behind_calculated_switches() -> None:
    """Each needs some 14 tries to find the input."""
    channels = range(1, 21)
    ui = _made_ui(
        {n: (0, 15, 0) for n in channels}
        | {n + 30: (0, 1, 0) for n in channels}
        | {n + 60: (0, 9, 0) for n in channels},
        "".join(f"[{n}]<{n + 30}:1>[{n + 60}]</>" for n in channels),
        "".join(_calculation(n, [n], n + 30) for n in channels),
        NOTHING
        + "".join(
            f"function f{n}(input, output) {{ output.r = input.p{n} == 14 ? 1 : 0; }}\n"
            for n in channels
        ),
        hidden=[n + 30 for n in channels],
    )
    steps = _together(ui, *((n + 60, "5") for n in channels))
    assert dict(steps) == {f"P{n}": "14" for n in channels} | {
        f"P{n + 60}": "5" for n in channels
    }


@pytest.fixture
def sum_ui() -> DynamicUI:
    """``P4`` is shown while ``P1`` + ``P2`` > 2, which the hidden ``P3`` tells."""
    return _made_ui(
        {1: (0, 3, 3), 2: (0, 3, 0), 3: (0, 1, 1), 4: (0, 9, 0), 5: (0, 9, 0)},
        "[1][2]<3:1>[4]</>[5]",
        _calculation(1, [1, 2], 3),
        NOTHING
        + "function f1(input, output) "
        + "{ output.r = Number(input.p1) + Number(input.p2) > 2 ? 1 : 0; }",
        hidden=[3],
    )


def test_an_input_makes_up_for_another(sum_ui: DynamicUI) -> None:
    assert ("P2", "3") in _in_any_order(sum_ui, (1, "0"), (4, "5"))
    # Only both inputs together show it.
    sum_ui.edit_parameter(_ref(1), "0")
    _in_any_order(sum_ui, (4, "5"), (1, "2"), (2, "1"))
    with pytest.raises(ActivationError, match="cannot be set together: 'P4'"):
        plan_goals(sum_ui, [Goal((_ref(n),), "1") for n in (4, 1, 2)])


def test_a_wrong_value_is_not_blamed_on_another(sum_ui: DynamicUI) -> None:
    sum_ui.edit_parameter(_ref(1), "0")
    for order in ((5, 4), (4, 5)):
        with pytest.raises(ActivationError) as raised:
            plan_goals(
                sum_ui, [Goal((_ref(n),), "99" if n == 5 else "5") for n in order]
            )
        assert f"'P5' ({_ref(5)}) cannot be shown" in str(raised.value)
        assert "P4" not in str(raised.value)


def test_a_switch_calculated_through_another() -> None:
    ui = _made_ui(
        {1: (0, 3, 0), 2: (0, 9, 0), 3: (0, 9, 0), 4: (0, 9, 0)},
        "[1]<3:4>[4]</>",
        _calculation(1, [1], 2) + _calculation(2, [2], 3),
        NOTHING
        + "function f1(input, output) { output.r = input.p1 * 1; }\n"
        + "function f2(input, output) { output.r = input.p2 * 2; }",
        hidden=[2, 3],
    )
    assert _in_any_order(ui, (4, "5"), (1, "2")) == [("P1", "2"), ("P4", "5")]


def test_many_goals_with_refs_shown_at_once() -> None:
    """Which of the two refs is meant is not tried in all combinations."""
    count = 30
    ui = _made_ui(
        {n: (0, 9, 0) for n in range(1, count + 2)},
        "".join(f"[{n}]" for n in range(1, count + 1))
        + "".join(
            f'<ParameterRefRef RefId="{APP}_P-{n}_R-{n + 500}" />'
            for n in range(1, count + 1)
        ),
        more_refs="".join(
            f'<ParameterRef Id="{APP}_P-{n}_R-{n + 500}" RefId="{APP}_P-{n}" />'
            for n in range(1, count + 1)
        ),
    )
    goals = [
        Goal((_ref(n), f"{APP}_P-{n}_R-{n + 500}"), "5") for n in range(1, count + 1)
    ]
    assert len(plan_goals(ui, goals).steps) == count
    with pytest.raises(
        ActivationError, match=rf"'P{count + 1}' \(.*\) cannot be shown"
    ):
        plan_goals(ui, [*goals, Goal((_ref(count + 1),))])
    # The same goal many times is one.
    assert len(plan_goals(ui, goals[:1] * 2000).steps) == 1


def _allocator_ui() -> DynamicUI:
    """Two channels fill allocator ``Channels``; either variant's channel fills ``Variants``."""
    xml = (
        Path(__file__).parents[1] / "fixtures" / "allocator_application.xml"
    ).read_bytes()
    return DynamicUI(parse_application_xml(xml, "M-00FA")[0].program)


def _channel_bases(ui: DynamicUI) -> dict[str, str]:
    return {
        p.parameter.ref_id.split("_MD-1_")[1].split("_P-")[0]: p.sections[-1]
        for p in ui.explore_parameters()
        if p.parameter.label == "Extra"
    }


def test_exploring_allocates_from_the_start_after_an_evaluation() -> None:
    ui = _allocator_ui()
    ui.ui()
    expected = {
        "M-2_MI-1": "Channel at 20",
        "M-3_MI-1": "Channel at 20",
        "M-1_MI-1": "Channel at 10",
        "M-1_MI-2": "Channel at 12",
    }
    assert _channel_bases(ui) == expected
    # Again: exploring leaves the allocators of the device as they were.
    assert _channel_bases(ui) == expected


def test_a_hidden_branch_with_an_allocated_module() -> None:
    ui = _allocator_ui()
    ui.ui()
    second = "M-00FA_A-0004-01-0000_MD-1_M-3_MI-1_P-1_R-1"
    assert _steps(ui, second) == [("Variant", "1")]
