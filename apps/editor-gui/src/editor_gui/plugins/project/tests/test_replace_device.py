"""Replace Device: a device is never replaced by itself, nothing is chosen until the user chooses
it, and a replacement that was taken back says so, with the group object, the group address and
the reason."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.medium_text import medium_error_text
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.tools import ToolsPanel
from xknxeditor.proj import AdditionalAddressError
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.medium import MediumError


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


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log)  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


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
        [S.TOOLS_REPLACE_ITSELF],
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
    assert tab.hints == [S.TOOLS_REPLACE_ITSELF]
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
    assert tab.status == S.TOOLS_REPLACE_DONE(1).format(count=1)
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
    assert tab.status.endswith(f", 1/1/1: {S.GA_SECURE_LINK_REFUSED}")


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
    assert tab.status.startswith(S.TOOLS_REPLACE_DONE(0).format(count=0))


@pytest.mark.usefixtures("context")
def test_a_line_of_another_medium_is_a_reason_too(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template, _ga = _linked_pair(proj)
    # The line of the target does not suit the replacement.
    before = proj.history()
    error = MediumError("ip_router_backbone")
    check = proj._check_line_medium  # pyright: ignore[reportPrivateUsage]

    def refuse(node_id: int, address: str) -> None:
        if node_id not in (target, template) and address == "1.1.1":
            raise error
        check(node_id, address)

    monkeypatch.setattr(proj, "_check_line_medium", refuse)
    tab = _Frames(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw(press=True)
    assert tab.replaced == [(target, template)]
    assert tab.status == S.TOOLS_NOTHING_CHANGED.format(reason=medium_error_text(error))
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}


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
        assert error.endswith(f", 1/1/1: {S.OPERATION_FAILED}")
    with monkeypatch.context() as patch:
        patch.setattr(proj, "set_device_individual_address", lambda *_a, **_k: False)
        assert plugin.tools_replace_device(target, template) == (
            0,
            [f"1.1.10: {S.OPERATION_FAILED}"],
        )
    with monkeypatch.context() as patch:
        full = AdditionalAddressError(AdditionalAddressError.NOT_ENOUGH, "full")
        patch.setattr(proj._svc, "set_individual_address", Mock(side_effect=full))  # pyright: ignore[reportPrivateUsage]
        assert plugin.tools_replace_device(target, template) == (
            0,
            [f"1.1.10: {S.ADDITIONAL_ADDRESSES_NOT_ENOUGH}"],
        )
    with monkeypatch.context() as patch:
        patch.setattr(proj, "clone_device", lambda *_a: [])
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.endswith(S.DEVICE_PRODUCT_DATA_MISSING)
    with monkeypatch.context() as patch:
        find = proj.find_device_by_node_id
        patch.setattr(
            proj,
            "find_device_by_node_id",
            lambda node: find(node) if node in (target, template) else None,
        )
        _, (error,) = plugin.tools_replace_device(target, template)
        assert error.endswith(S.OPERATION_FAILED)
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}
