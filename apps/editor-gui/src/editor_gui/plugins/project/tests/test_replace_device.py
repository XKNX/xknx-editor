"""Replace Device: a device is never replaced by itself, nothing is chosen until the user chooses
it, and a replacement that was taken back says so, with the group object, the group address and
the reason."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.tools import ToolsPanel
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import AdditionalAddressError
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.medium import MEDIUM_RF, MEDIUM_TP, MediumError


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _linked_pair(proj: ProjectService) -> tuple[int, int, int]:
    """The project's device with a linked group object, a copy of it to replace it with, and the
    group address."""
    target = proj.devices[0]
    proj.set_device_description(target.node_id, target.description, "In the hall")
    obj = next(co for co in target.get_visible_com_objects() if co.db_id is not None)
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None and obj.db_id is not None
    assert proj.link_com_object_to_ga(obj.db_id, ga, is_sending=True)
    (template,) = proj.clone_device(target.node_id)
    return target.node_id, template, ga


def _refuse_by_security(proj: ProjectService, target: int, ga: int) -> None:
    """Secure the group address, which the replacement (commissioned in the clear) cannot join."""
    proj.set_project_password("test")
    device = proj.find_device_by_node_id(target)
    assert device is not None
    proj.set_secure_commissioning(device, True)
    proj.set_group_address_security(ga, "On")


class _Frames:
    """The Replace Device tab on a real project; what it drew in the last frame."""

    def __init__(self, proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> None:
        def unused(*_args: Any) -> Any:
            raise AssertionError("not called")

        plugin = _plugin(proj)
        self.replaced: list[tuple[int, int]] = []

        def replace(target: int, template: int) -> tuple[int, list[str]]:
            self.replaced.append((target, template))
            return plugin.tools_replace_device(target, template)

        self.panel = ToolsPanel(
            get_devices=lambda: proj.devices,
            get_device_info=proj.get_device_info,
            is_open=lambda: True,
            on_extended_copy=unused,
            on_shift_addresses=unused,
            on_navigate=unused,
            on_replace_device=replace,
            get_space_path=lambda _n: "",
            get_device_gas=lambda _d: [],
            get_group_addresses=list,
            get_group_address_style=lambda: GroupAddressStyle.THREE_LEVEL,
            on_shift_group_addresses=unused,
            on_diff_projects=unused,
        )
        self.hints: list[str] = []
        self.disabled: list[bool] = []
        self.press = False
        # Clicked in the next frame: the id of a list row.
        self.click = ""
        begin_disabled, button = imgui.begin_disabled, imgui.button
        text_disabled, selectable = imgui.text_disabled, imgui.selectable

        def spy_disabled(disabled: bool = True) -> None:
            self.disabled.append(disabled)
            begin_disabled(disabled)

        def spy_hint(text: str) -> None:
            if text != S.TOOLS_REPLACE_DESC:
                self.hints.append(text)
            text_disabled(text)

        def pressed(text: str, *args: Any) -> bool:
            drawn = button(text, *args)
            return drawn or (text == S.TOOLS_REPLACE_RUN and self.press)

        def picked(text: str, *args: Any) -> tuple[bool, bool]:
            drawn = selectable(text, *args)
            return (True, True) if text.endswith(self.click or "\0") else drawn

        monkeypatch.setattr(tools.imgui, "begin_disabled", spy_disabled)
        monkeypatch.setattr(tools.imgui, "text_disabled", spy_hint)
        monkeypatch.setattr(tools.imgui, "button", pressed)
        monkeypatch.setattr(tools.imgui, "selectable", picked)

    @property
    def status(self) -> str:
        return self.panel._status  # pyright: ignore[reportPrivateUsage]

    def draw(self, *, click: str = "", press: bool = False) -> None:
        self.click, self.press = click, press
        self.hints.clear()
        self.disabled.clear()
        imgui.new_frame()
        imgui.begin("Tools")
        self.panel._render_replace_tab()  # pyright: ignore[reportPrivateUsage]
        imgui.end()
        imgui.end_frame()

    def choose(self, target: int, template: int) -> None:
        self.draw(click=f"##target{target}")
        self.draw(click=f"##template{template}")
        self.draw()


def test_a_device_is_not_replaced_by_itself(proj: ProjectService) -> None:
    target, _template, ga = _linked_pair(proj)
    before = proj.history()
    assert _plugin(proj).tools_replace_device(target, target) == (
        0,
        [M.TOOLS_REPLACE_ITSELF],
    )
    assert proj.history() == before
    device = proj.find_device_by_node_id(target)
    assert device is not None and device.description == "In the hall"
    assert len(proj.get_assignments_for_ga(ga)) == 1


@pytest.mark.usefixtures("context")
def test_nothing_is_chosen_at_first_and_the_button_says_what_is_missing(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, _ga = _linked_pair(proj)
    tab = _Frames(proj, monkeypatch)

    tab.draw(press=True)
    assert tab.hints == [f"{S.TOOLS_REPLACE_TARGET}: {S.COMPARE_SELECT_DEVICE}"]
    assert tab.disabled[-1]

    tab.draw(click=f"##target{target}")
    tab.draw(press=True)
    assert tab.hints == [f"{S.TOOLS_REPLACE_WITH}: {S.COMPARE_SELECT_DEVICE}"]
    assert tab.disabled[-1]

    tab.choose(target, target)
    tab.draw(press=True)
    assert tab.hints == [M.TOOLS_REPLACE_ITSELF]
    assert tab.disabled[-1]
    assert tab.replaced == []

    tab.choose(target, template)
    assert not tab.disabled[-1]


@pytest.mark.usefixtures("context")
def test_a_replacement_is_one_undo_step_and_clears_the_replaced_device(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, ga = _linked_pair(proj)
    steps = len(proj.history())
    tab = _Frames(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw(press=True)
    assert tab.replaced == [(target, template)]
    assert tab.status == M.TOOLS_REPLACE_DONE(1).format(count=1)
    assert proj.find_device_by_node_id(target) is None

    # The replaced device is gone: no other one takes its place in the choice.
    tab.draw(press=True)
    assert tab.hints == [f"{S.TOOLS_REPLACE_TARGET}: {S.COMPARE_SELECT_DEVICE}"]
    assert tab.replaced == [(target, template)]

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    device = proj.find_device_by_node_id(target)
    assert device is not None and device.description == "In the hall"
    assert {d.node_id for d in proj.devices} == {target, template}
    assert len(proj.get_assignments_for_ga(ga)) == 1


@pytest.mark.usefixtures("context")
def test_the_newest_device_can_be_replaced(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The replacement must not get the id of the replaced device, the highest one: it would
    # count as not replaced, and have data of the replaced device after a redo.
    template, target, ga = _linked_pair(proj)
    device = proj.find_device_by_node_id(target)
    assert device is not None
    proj.set_device_description(target, device.description, "In the attic")
    obj = next(co for co in device.get_visible_com_objects() if co.db_id is not None)
    assert obj.db_id is not None and proj.link_com_object_to_ga(obj.db_id, ga)
    tab = _Frames(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw(press=True)
    assert tab.replaced == [(target, template)]
    assert tab.status == M.TOOLS_REPLACE_DONE(1).format(count=1)

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    replaced = proj.get_device_info(new)
    assert new != target
    assert replaced is not None and replaced.description == "In the attic"
    assert proj.undo()
    assert {d.node_id for d in proj.devices} == {target, template}
    restored = proj.get_device_info(target)
    assert restored is not None and restored.description == "In the attic"
    assert proj.redo()
    assert {d.node_id for d in proj.devices} == {new, template}
    redone = proj.get_device_info(new)
    assert redone is not None
    assert replace(redone, last_modified=replaced.last_modified) == replaced


@pytest.mark.usefixtures("context")
def test_a_replacement_taken_back_says_that_nothing_changed_and_why(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, ga = _linked_pair(proj)
    _refuse_by_security(proj, target, ga)
    before = proj.history()
    tab = _Frames(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw(press=True)
    assert tab.replaced == [(target, template)]
    assert proj.history() == before

    device = proj.find_device_by_node_id(target)
    assert device is not None
    obj = next(co for co in device.get_visible_com_objects() if co.db_id is not None)
    prefix = S.TOOLS_NOTHING_CHANGED.format(reason=f"#{obj.number} {obj.name}")
    assert tab.status.startswith(prefix)
    assert tab.status.endswith(f", 1/1/1: {M.GA_SECURE_LINK_REFUSED}")


@pytest.mark.usefixtures("context")
def test_a_replacement_without_any_matching_link_still_counts_as_replaced(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No link moved and an error is listed, as after a refusal, but the device was replaced.
    target, template, _ga = _linked_pair(proj)
    tab = _Frames(proj, monkeypatch)
    tab.choose(target, template)
    monkeypatch.setattr(
        tab.panel,
        "_on_replace_device",
        lambda node, _t: (proj.remove_device(node), (0, ["object #1: no match"]))[1],
    )
    tab.draw(press=True)
    assert tab.status.splitlines() == [
        M.TOOLS_REPLACE_DONE(0).format(count=0),
        S.TOOLS_REPLACE_LOST,
        "- object #1: no match",
    ]


@pytest.mark.usefixtures("context")
def test_a_line_of_another_medium_is_a_reason_too(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, _ga = _linked_pair(proj)
    # The hardware of the replacement does not suit the line of the target.
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    before = proj.history()
    tab = _Frames(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw(press=True)
    assert tab.replaced == [(target, template)]
    error = MediumError("device_line_medium", device="Button (copy)")
    assert tab.status == S.TOOLS_NOTHING_CHANGED.format(reason=medium_error_text(error))
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}


def _only_medium(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, medium: str
) -> None:
    """The hardware of the project's devices supports ``medium`` only."""
    monkeypatch.setattr(
        proj._catalog,  # pyright: ignore[reportPrivateUsage]
        "program_media",
        lambda _program: ({medium}, False),
    )


def _rf_segment(proj: ProjectService, *, sub_segment: bool) -> int:
    """An RF line next to the TP line of the project, or an RF sub-segment of that line."""
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    if sub_segment:
        tp_line = next(ln for ln in proj.get_lines(area) if ln.line_number == 1)
        segment = proj.add_segment(tp_line.id, medium_type=MEDIUM_RF)
    else:
        line_id = proj.create_line(area, 2, medium_type=MEDIUM_RF)
        assert line_id is not None
        line = proj.find_line(line_id)
        segment = line.main_segment_id if line is not None else None
    assert segment is not None
    return segment


@pytest.mark.parametrize("sub_segment", [False, True])
def test_an_rf_device_is_replaced_in_a_project_with_a_tp_line(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, sub_segment: bool
) -> None:
    target, template, ga = _linked_pair(proj)
    segment = _rf_segment(proj, sub_segment=sub_segment)
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    for node_id in (target, template):
        proj.move_device_to_segment(node_id, segment)
    old = proj.find_device_by_node_id(target)
    assert old is not None
    address, name = old.individual_address, old.name
    steps = len(proj.history())

    assert _plugin(proj).tools_replace_device(target, template) == (1, [])

    (new,) = (d for d in proj.devices if d.node_id != template)
    assert new.node_id != target
    assert (new.individual_address, new.name) == (address, name)
    assert proj.device_segments()[new.node_id] == segment
    assert len(proj.get_assignments_for_ga(ga)) == 1

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert {d.node_id for d in proj.devices} == {target, template}
    restored = proj.find_device_by_node_id(target)
    assert restored is not None and restored.individual_address == address
    assert proj.device_segments()[target] == segment


@pytest.mark.parametrize("on_a_line", [True, False])
def test_a_replacement_has_no_address_when_the_device_had_none(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, on_a_line: bool
) -> None:
    target, template, _ga = _linked_pair(proj)
    segment = _rf_segment(proj, sub_segment=False)
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    for node_id in (target, template):
        proj.move_device_to_segment(node_id, segment)
    if on_a_line:
        proj.park_device(target)
    else:
        proj.unlink_device(target)

    assert _plugin(proj).tools_replace_device(target, template) == (1, [])

    (new,) = (d for d in proj.devices if d.node_id != template)
    assert not new.individual_address
    assert proj.device_segments().get(new.node_id) == (segment if on_a_line else None)


def test_a_wired_device_replaces_one_on_an_rf_sub_segment(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # It does not suit the sub-segment, but the main segment of the same line.
    target, template, _ga = _linked_pair(proj)
    main = proj.device_segments()[target]
    segment = _rf_segment(proj, sub_segment=True)
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    proj.move_device_to_segment(target, segment)
    old = proj.find_device_by_node_id(target)
    assert old is not None
    address = old.individual_address
    _only_medium(proj, monkeypatch, MEDIUM_TP)
    assert _plugin(proj).tools_replace_device(target, template) == (1, [])
    (new,) = (d for d in proj.devices if d.node_id != template)
    assert new.individual_address == address
    assert proj.device_segments()[new.node_id] == main


def test_an_ip_router_is_replaced_where_a_new_one_could_not_be_added(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # E.g. a router that is only a tunnelling interface: an address may put it there.
    target, template, _ga = _linked_pair(proj)
    refused = MediumError("ip_router_backbone")
    monkeypatch.setattr(
        proj._svc,  # pyright: ignore[reportPrivateUsage]
        "check_coupler",
        Mock(side_effect=refused),
    )
    router = SimpleNamespace(is_coupler=True)
    monkeypatch.setattr(proj, "_coupler_device", lambda _program: router)
    with pytest.raises(MediumError):
        proj.clone_device(template)
    assert _plugin(proj).tools_replace_device(target, template) == (1, [])


def test_a_device_on_no_line_is_replaced_by_one_that_suits_no_line(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The template is on a TP line its hardware does not suit; the replacement goes on none.
    target, template, _ga = _linked_pair(proj)
    proj.unlink_device(target)
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    assert _plugin(proj).tools_replace_device(target, template) == (1, [])
    (new,) = (d for d in proj.devices if d.node_id != template)
    assert proj.device_segments().get(new.node_id) is None


def test_an_address_used_twice_is_a_reason_too(proj: ProjectService) -> None:
    # Imported projects can have it, see the Health check.
    target, template, _ga = _linked_pair(proj)
    old = proj.find_device_by_node_id(target)
    assert old is not None
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    state = proj._svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    rows = {row.id: row for row in proj._svc.devices(pid)}  # pyright: ignore[reportPrivateUsage]
    rows[template].address = rows[target].address
    state.session.commit()
    before = proj.history()
    reason = M.TOPOLOGY_ADDRESS_IN_USE.format(address=old.individual_address)
    assert _plugin(proj).tools_replace_device(target, template) == (0, [reason])
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}


@pytest.mark.parametrize("on_a_line", [True, False])
def test_a_copy_of_an_rf_device_goes_beside_it(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, on_a_line: bool
) -> None:
    source = proj.devices[0].node_id
    segment = _rf_segment(proj, sub_segment=False)
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    proj.move_device_to_segment(source, segment)
    if not on_a_line:
        proj.unlink_device(source)

    _plugin(proj)._on_duplicate_config(source, True, False)  # pyright: ignore[reportPrivateUsage]

    (copy,) = (d for d in proj.devices if d.node_id != source)
    assert proj.device_segments().get(copy.node_id) == (segment if on_a_line else None)
    assert copy.individual_address == ("1.2.2" if on_a_line else "")


def test_a_copy_goes_on_the_first_tp_line_when_it_may(proj: ProjectService) -> None:
    source = proj.devices[0].node_id
    first = proj.device_segments()[source]
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    line_id = proj.create_line(area, 2, medium_type=MEDIUM_TP)
    assert line_id is not None
    line = proj.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    proj.move_device_to_segment(source, line.main_segment_id)
    (copy,) = proj.clone_device(source)
    assert proj.device_segments()[copy] == first


def test_a_copy_goes_below_a_tp_main_line(proj: ProjectService) -> None:
    source = proj.devices[0].node_id
    proj.unlink_device(source)
    for area in reversed(proj.get_areas()):
        for line in proj.get_lines(area.id):
            proj.set_line_medium(line.id, MEDIUM_TP)
    (main,) = (s for s, text in proj.segment_choices() if text.startswith("1.0"))
    proj.move_device_to_segment(source, main)
    before = {device.node_id for device in proj.devices}
    _plugin(proj)._on_duplicate_config(source, True, False)  # pyright: ignore[reportPrivateUsage]
    (copy,) = (d for d in proj.devices if d.node_id not in before)
    assert copy.individual_address == "1.1.1"


def test_a_copy_that_may_go_nowhere_is_refused_with_the_reason(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The device is on a TP line its hardware does not suit, e.g. in an imported project.
    source = proj.devices[0].node_id
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    before = proj.history()
    plugin = _plugin(proj)
    told: list[str] = []
    plugin._api.tell_refused = told.append  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    plugin._on_duplicate_config(source, True, False)  # pyright: ignore[reportPrivateUsage]
    error = MediumError("device_line_medium", device="Button")
    assert told == [medium_error_text(error)]
    assert proj.history() == before


def test_other_refusals_name_their_reason(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, _ga = _linked_pair(proj)
    device = proj.find_device_by_node_id(target)
    assert device is not None
    proj.set_device_individual_address(
        target, device.individual_address or "", "1.1.10"
    )
    plugin = _plugin(proj)
    before = proj.history()

    with monkeypatch.context() as patch:
        patch.setattr(proj, "link_com_object_to_ga", lambda *_a, **_k: None)
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.endswith(f", 1/1/1: {M.OPERATION_FAILED}")
    with monkeypatch.context() as patch:
        patch.setattr(proj, "remove_device", lambda _node: None)
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.startswith("1.1.10") and error.endswith(M.OPERATION_FAILED)
    with monkeypatch.context() as patch:
        # Not "Address 1.1.10 is already in use", it is the one of the device itself.
        patch.setattr(proj, "unlink_device", lambda _node: None)
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.startswith("1.1.10") and error.endswith(M.OPERATION_FAILED)
    with monkeypatch.context() as patch:
        full = AdditionalAddressError(AdditionalAddressError.NOT_ENOUGH, "full")
        patch.setattr(proj._svc, "add_device", Mock(side_effect=full))  # pyright: ignore[reportPrivateUsage]
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.startswith("1.1.10")
        assert error.endswith(M.ADDITIONAL_ADDRESSES_NOT_ENOUGH)
    with monkeypatch.context() as patch:
        patch.setattr(proj, "clone_device", lambda *_a, **_k: [])
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.endswith(M.DEVICE_PRODUCT_DATA_MISSING)
    with monkeypatch.context() as patch:
        find = proj.find_device_by_node_id
        patch.setattr(
            proj,
            "find_device_by_node_id",
            lambda node: find(node) if node in (target, template) else None,
        )
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.endswith(M.OPERATION_FAILED)
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}


def test_a_wired_device_is_no_rf_retransmitter(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, _ga = _linked_pair(proj)
    segment = _rf_segment(proj, sub_segment=True)
    _only_medium(proj, monkeypatch, MEDIUM_RF)
    proj.move_device_to_segment(target, segment)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    rows = {row.id: row for row in proj._svc.devices(pid)}  # pyright: ignore[reportPrivateUsage]
    rows[target].extra_attributes = {"IsRFRetransmitter": "true"}
    proj._svc._state(pid).session.commit()  # pyright: ignore[reportPrivateUsage]
    _only_medium(proj, monkeypatch, MEDIUM_TP)
    assert _plugin(proj).tools_replace_device(target, template) == (1, [])
    (new,) = (r for r in proj._svc.devices(pid) if r.id != template)  # pyright: ignore[reportPrivateUsage]
    assert new.extra_attributes is None
