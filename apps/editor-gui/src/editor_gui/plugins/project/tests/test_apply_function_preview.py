"""A previewed light is made exactly as shown, as one undo step, or not at all."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.functions import (
    FunctionPreviewOutdated,
)
from xknxeditor.app.plugins.project.tests._light import make_blind, make_dimming
from xknxeditor.proj.core.function_preview import (
    ChosenObject,
    FunctionPreview,
    FunctionRequest,
)

from ._light import DIMMING, STATE, SWITCHING, VALUE_STATE, LightProject


@pytest.fixture
def light(tmp_path: Path) -> Iterator[LightProject]:
    made = LightProject(tmp_path)
    yield made
    made.project.close()


def _preview(light: LightProject, request: FunctionRequest) -> FunctionPreview:
    preview = light.project.preview_function(request)
    assert preview is not None
    return preview


def _addresses(project: ProjectService) -> dict[str, tuple[str, str | None]]:
    return {g.address: (g.name, g.datapoint_type) for g in project.group_addresses}


def test_everything_is_made_as_one_undo_step(light: LightProject) -> None:
    project = light.project
    before, steps = _addresses(project), len(project.history())
    preview = _preview(light, light.request())
    assert preview.can_apply
    function_id = project.apply_function_preview(preview)

    assert project.find_function(function_id) is not None
    assert light.functions() == [
        ("Lamp", "FT-1", [("1/0/0", SWITCHING), ("1/0/3", STATE)])
    ]
    assert _addresses(project) == {
        **before,
        "1/0/0": ("Lamp", "DPST-1-1"),
        "1/0/3": ("Lamp Status", "DPST-1-1"),
    }
    assert light.links(light.command) == light.links(light.output) == {"1/0/0": True}
    assert light.links(light.state) == light.links(light.shown) == {"1/0/3": True}
    assert len(project.history()) == steps + 1
    assert project.history()[0].display_text == S.HISTORY_EV_CREATE_FUNCTION.format(
        name="'Lamp'"
    )

    assert project.undo()
    assert light.functions() == []
    assert _addresses(project) == before
    assert light.links(light.command) == {}
    assert project.redo()
    assert light.links(light.output) == {"1/0/0": True}
    assert len(light.functions()) == 1


def test_the_state_in_a_group_of_its_own(light: LightProject) -> None:
    project = light.project
    light.ga("1/1/0", "Other State")
    states = project.get_group_range_tree()[0].children[1].id
    before, steps = _addresses(project), len(project.history())
    request = replace(light.request(), group_range_ids=((STATE, states),))
    preview = _preview(light, request)
    # Only what is in the way there makes it outdated.
    light.ga("1/1/9", "Elsewhere")
    project.undo()
    project.apply_function_preview(preview)
    assert light.functions() == [
        ("Lamp", "FT-1", [("1/0/3", SWITCHING), ("1/1/3", STATE)])
    ]
    lights, other = project.get_group_range_tree()[0].children
    assert "1/0/3" in {ga.text for ga in lights.group_addresses}
    assert "1/1/3" in {ga.text for ga in other.group_addresses}
    assert light.links(light.state) == {"1/1/3": True}
    assert len(project.history()) == steps + 1
    assert project.undo()
    assert _addresses(project) == before

    light.ga("1/1/3", "Taken")
    with pytest.raises(FunctionPreviewOutdated):
        project.apply_function_preview(preview)
    preview = _preview(light, request)
    project.remove_group_range(states)
    with pytest.raises(FunctionPreviewOutdated):
        project.apply_function_preview(preview)


def test_reused_addresses_and_links_stay(light: LightProject) -> None:
    """Also a push button that sends on another address until now, which was chosen."""
    project = light.project
    first, second = light.gas
    light.link(light.command, first)
    light.link(light.output, second)
    request = light.request()
    assert not _preview(light, request).can_apply
    request = replace(request, addresses=((SWITCHING, first),))
    project.apply_function_preview(_preview(light, request))
    assert light.links(light.command) == {"1/0/1": True}
    assert light.links(light.output) == {"1/0/1": True, "1/0/2": False}
    assert light.functions()[0][2][0] == ("1/0/1", SWITCHING)


def test_an_address_listened_to_becomes_the_sending_one(light: LightProject) -> None:
    first, second = light.gas
    light.link(light.command, first)
    light.link(light.output, second)
    light.link(light.output, first)
    request = replace(light.request(), addresses=((SWITCHING, first),))
    preview = _preview(light, request)
    assert "make_sending" in {link.action for link in preview.links}
    light.project.apply_function_preview(preview)
    assert light.links(light.output) == {"1/0/1": True, "1/0/2": False}


def test_a_reused_address_gets_its_type(light: LightProject) -> None:
    first = light.gas[0]
    light.link(light.command, first)
    light.project.set_group_address_dpt(first, None)
    light.project.apply_function_preview(_preview(light, light.request()))
    assert _addresses(light.project)["1/0/1"] == ("First", "DPST-1-1")


def test_a_project_that_changed_is_not_touched(light: LightProject) -> None:
    project = light.project
    preview = _preview(light, light.request())
    # Something else changed: what was shown still holds.
    project.rename_group_address(light.gas[0], "Other")
    light.ga("1/0/0", "Taken")
    steps, before = len(project.history()), _addresses(project)
    with pytest.raises(FunctionPreviewOutdated):
        project.apply_function_preview(preview)
    assert (len(project.history()), _addresses(project)) == (steps, before)
    # The new preview shows other addresses, and can be applied.
    again = _preview(light, preview.request)
    assert again != preview
    project.apply_function_preview(again)

    # What it was made of is gone.
    preview = _preview(light, replace(preview.request, name="Second Lamp"))
    project.remove_space(light.kitchen)
    with pytest.raises(FunctionPreviewOutdated):
        project.apply_function_preview(preview)


def test_a_change_elsewhere_does_not_matter(light: LightProject) -> None:
    preview = _preview(light, light.request())
    light.project.rename_group_address(light.gas[0], "Other")
    light.project.apply_function_preview(preview)
    assert len(light.functions()) == 1


def test_what_is_not_settled_is_not_made(light: LightProject) -> None:
    project = light.project
    steps = len(project.history())
    preview = _preview(light, light.request(ChosenObject(light.output)))
    with pytest.raises(ValueError, match="unclear_role"):
        project.apply_function_preview(preview)
    assert len(project.history()) == steps


def test_nothing_is_left_when_a_link_is_refused(
    light: LightProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As for a device that has to be commissioned securely first, after the first links."""
    project = light.project
    preview = _preview(light, light.request())
    before, steps = _addresses(project), len(project.history())
    real = project.link_com_object_to_ga

    def link(com_object_id: int, *args: object, on_refused, **kwargs: object):  # type: ignore[no-untyped-def]
        if com_object_id == light.shown:
            on_refused("not secure")
            return None
        return real(com_object_id, *args, on_refused=on_refused, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(project, "link_com_object_to_ga", link)
    with pytest.raises(ValueError, match="not secure"):
        project.apply_function_preview(preview)
    assert _addresses(project) == before
    assert len(project.history()) == steps
    assert light.links(light.command) == {}
    assert light.functions() == []


def test_a_device_being_programmed_is_not_touched(
    light: LightProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = light.project
    preview = _preview(light, light.request())
    steps = len(project.history())
    monkeypatch.setattr(project, "programming_conflict", lambda _node: "programming")
    with pytest.raises(ValueError, match="programming"):
        project.apply_function_preview(preview)
    assert len(project.history()) == steps


def test_a_link_that_is_refused_is_not_told_on_its_own(light: LightProject) -> None:
    """The caller gets the reason, and nothing is made."""
    project = light.project
    preview = _preview(light, light.request())
    before, steps = _addresses(project), len(project.history())
    told: list[str] = []
    project.set_programming_guard(
        lambda node: "programming" if node in (None, light.button) else None,
        told.append,
    )
    with pytest.raises(ValueError, match="programming"):
        project.apply_function_preview(preview)
    assert told == []
    assert _addresses(project) == before
    assert len(project.history()) == steps
    assert light.functions() == []


def test_without_a_project(tmp_path: Path) -> None:
    light = LightProject(tmp_path)
    preview = _preview(light, light.request())
    light.project.close()
    assert light.project.preview_function(preview.request) is None
    with pytest.raises(FunctionPreviewOutdated):
        light.project.apply_function_preview(preview)


def test_a_dimmable_light_is_made_as_shown(light: LightProject) -> None:
    project = light.project
    switching, steps, shown = make_dimming(project, light.actuator, actuator=True)
    output, dims, _value = make_dimming(project, light.button)
    before, count = _addresses(project), len(project.history())
    request = replace(
        light.request(
            *(ChosenObject(number) for number in (switching, steps, output, dims)),
            ChosenObject(shown, VALUE_STATE),
        ),
        function_type="FT-6",
    )
    preview = _preview(light, request)
    assert preview.can_apply
    project.apply_function_preview(preview)
    assert light.functions() == [
        (
            "Lamp",
            "FT-6",
            [("1/0/0", SWITCHING), ("1/0/3", DIMMING), ("1/0/4", VALUE_STATE)],
        )
    ]
    assert _addresses(project) == {
        **before,
        "1/0/0": ("Lamp", "DPST-1-1"),
        "1/0/3": ("Lamp Dimming", "DPST-3-7"),
        "1/0/4": ("Lamp Brightness Status", "DPST-5-1"),
    }
    assert light.links(steps) == light.links(dims) == {"1/0/3": True}
    assert light.links(shown) == {"1/0/4": True}
    assert len(project.history()) == count + 1
    assert project.undo()
    assert light.functions() == []
    assert _addresses(project) == before
    # Its second address is taken now.
    light.ga("1/0/3", "Taken")
    with pytest.raises(FunctionPreviewOutdated):
        project.apply_function_preview(preview)
    assert light.functions() == []


def test_a_blind_with_a_position_to_move_to(light: LightProject) -> None:
    """That has no role in the function, but gets its group address and link."""
    project = light.project
    move, stop, position = make_blind(project, light.actuator, actuator=True)
    up_down, step, _value = make_blind(project, light.button)
    before, count = _addresses(project), len(project.history())
    request = replace(
        light.request(
            *(ChosenObject(number) for number in (move, stop, up_down, step)),
            ChosenObject(position, "TargetPositionBlindsPercentage"),
        ),
        function_type="FT-7",
        name="Blind",
    )
    preview = _preview(light, request)
    assert preview.can_apply
    project.apply_function_preview(preview)
    assert light.functions() == [
        ("Blind", "FT-7", [("1/0/0", "MoveUpDown"), ("1/0/3", "StopStepUpDown")])
    ]
    assert _addresses(project) == {
        **before,
        "1/0/0": ("Blind", "DPST-1-8"),
        "1/0/3": ("Blind Stop", "DPST-1-7"),
        "1/0/4": ("Blind Target Position", "DPST-5-1"),
    }
    assert light.links(move) == light.links(up_down) == {"1/0/0": True}
    assert light.links(stop) == light.links(step) == {"1/0/3": True}
    assert light.links(position) == {"1/0/4": True}
    assert len(project.history()) == count + 1
    assert project.undo()
    assert light.functions() == [] and light.links(position) == {}
    assert _addresses(project) == before


def test_a_socket(light: LightProject) -> None:
    request = replace(light.request(), function_type="FT-10")
    light.project.apply_function_preview(_preview(light, request))
    assert light.functions() == [
        ("Lamp", "FT-10", [("1/0/0", SWITCHING), ("1/0/3", STATE)])
    ]
