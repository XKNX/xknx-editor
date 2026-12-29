"""Replace Device points out links that go to a group object that means something else: in the
preview, below it and in the result."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.theme import status_color
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.object_meaning import (
    Difference,
    MovedLinks,
    ObjectMeaning,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.object_meaning_support import (
    BLINDS,
    CHANNEL_F,
    MODE,
    SENDS_F,
    SWITCH,
    WORDING,
    add_in_mode,
    device_of,
    link,
    modes_project,
    object_of,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = modes_project(tmp_path)
    yield service
    service.close()


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    # High enough to draw the preview.
    io.display_size = imgui.ImVec2(1200, 2000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Tab:
    """The Replace Device tab; the wrapped texts of the last frame, and those in the warning
    color."""

    def __init__(self, proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> None:
        def unused(*_args: Any) -> Any:
            raise AssertionError("not called")

        self.plugin = _plugin(proj)
        self.evaluated: list[int] = []
        self.ready = True

        def meanings(device: Device) -> dict[str, ObjectMeaning]:
            self.evaluated.append(device.node_id)
            return proj.object_meanings(device)

        self.panel = ToolsPanel(
            get_devices=lambda: proj.devices,
            get_device_info=proj.get_device_info,
            is_open=lambda: True,
            on_extended_copy=unused,
            on_shift_addresses=unused,
            on_navigate=unused,
            on_replace_device=self.plugin.tools_replace_device,
            get_space_path=lambda _n: "",
            get_device_gas=lambda _d: [],
            get_group_addresses=list,
            get_group_address_style=lambda: GroupAddressStyle.THREE_LEVEL,
            on_shift_group_addresses=unused,
            on_diff_projects=unused,
            get_object_meanings=meanings,
            get_differing_links=lambda: self.plugin.replaced_differing,
            get_revision=lambda: proj.revision,
            application_ready=lambda _device: self.ready,
        )
        self.texts: list[str] = []
        self.warned: list[str] = []
        self.loading: list[str] = []
        self.press = False
        wrapped, button = imgui.text_wrapped, imgui.button

        def spy_text(text: str) -> None:
            self.texts.append(text)
            color = imgui.get_style_color_vec4(imgui.Col_.text)
            if color == status_color("warning"):
                self.warned.append(text)
            wrapped(text)

        def pressed(text: str, *args: Any) -> bool:
            drawn = button(text, *args)
            return drawn or (text == S.TOOLS_REPLACE_RUN and self.press)

        monkeypatch.setattr(tools.imgui, "text_wrapped", spy_text)
        monkeypatch.setattr(tools.imgui, "button", pressed)
        monkeypatch.setattr(
            tools, "loading", lambda _id, text: self.loading.append(text)
        )

    @property
    def status(self) -> str:
        return self.panel._status  # pyright: ignore[reportPrivateUsage]

    def choose(self, target: int, template: int) -> None:
        self.panel._repl_target_node = target  # pyright: ignore[reportPrivateUsage]
        self.panel._repl_template_node = template  # pyright: ignore[reportPrivateUsage]
        self.draw()

    def draw(self, *, press: bool = False) -> None:
        self.press = press
        for seen in (self.texts, self.warned, self.loading):
            seen.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(1100, 1900))
        imgui.begin("Tools")
        self.panel._render_replace_tab()  # pyright: ignore[reportPrivateUsage]
        imgui.end()
        imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_the_preview_marks_an_object_that_differs_and_says_why(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, blinds = add_in_mode(proj, SWITCH), add_in_mode(proj, BLINDS)
    tab = _Tab(proj, monkeypatch)
    tab.choose(target, blinds)
    assert tab.warned == [
        f"#1  Channel A  Switch  ->  #1  Channel A  Up/Down  ({S.TOOLS_REPLACE_OTHER_TYPE})",
        S.TOOLS_REPLACE_DIFFERING(1).format(count=1),
    ]

    everything = add_in_mode(proj, SENDS_F)
    tab.choose(target, everything)
    row, _count = tab.warned
    for reason in (
        S.TOOLS_REPLACE_OTHER_TYPE,
        S.TOOLS_REPLACE_OTHER_DIRECTION,
        S.TOOLS_REPLACE_OTHER_CHANNEL,
    ):
        assert reason in row


@pytest.mark.usefixtures("context")
def test_a_good_match_is_not_marked(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template = add_in_mode(proj, SWITCH), add_in_mode(proj, WORDING)
    tab = _Tab(proj, monkeypatch)
    tab.choose(target, template)
    assert tab.warned == []
    assert "#1  Channel A  Switch  ->  #1  Output 1  On/Off" in tab.texts


@pytest.mark.usefixtures("context")
def test_the_marks_are_worked_out_once_for_a_pair_and_again_after_an_edit(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template = add_in_mode(proj, SWITCH), add_in_mode(proj, CHANNEL_F)
    tab = _Tab(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw()
    tab.draw()
    assert tab.evaluated == [target, template]
    assert len(tab.warned) == 2

    proj.set_param(device_of(proj, template), MODE, str(WORDING))
    tab.draw()
    assert tab.warned == []


@pytest.mark.usefixtures("context")
def test_while_the_applications_load_nothing_is_evaluated(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template = add_in_mode(proj, SWITCH), add_in_mode(proj, BLINDS)
    tab = _Tab(proj, monkeypatch)
    tab.ready = False
    tab.choose(target, template)
    assert tab.evaluated == [] and tab.warned == []
    assert tab.loading == [S.COMPARE_LOADING.format(done=0, total=2)]
    tab.ready = True
    tab.draw()
    assert tab.loading == [] and len(tab.warned) == 2


@pytest.mark.usefixtures("context")
def test_the_result_lists_the_links_apart_from_what_was_not_taken_over(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, template = add_in_mode(proj, SWITCH), add_in_mode(proj, BLINDS)
    link(proj, target, "1/1/1")
    tab = _Tab(proj, monkeypatch)
    tab.choose(target, template)
    tab.draw(press=True)
    assert tab.status.splitlines() == [
        M.TOOLS_REPLACE_DONE(1).format(count=1),
        S.TOOLS_REPLACE_DIFFERING_LINKS,
        "- #1 Channel A  ·  Switch  ->  #1 Channel A  ·  Up/Down, 1/1/1  "
        f"({S.TOOLS_REPLACE_OTHER_TYPE})",
    ]


def test_the_links_that_went_to_an_object_that_differs(proj: ProjectService) -> None:
    target, template = add_in_mode(proj, SWITCH), add_in_mode(proj, SENDS_F)
    link(proj, target, "1/1/1")
    link(proj, target, "1/1/2")
    db_id = object_of(proj, target).db_id
    assert proj._pid is not None and db_id is not None
    # Taken over by the new object: it is named as it was before.
    texts = {"text_override": "Hall"}
    proj._svc.set_fields(proj._pid, [["com_object", db_id, texts]])
    proj._bump()
    plugin = _plugin(proj)
    steps = len(proj.history())
    assert plugin.tools_replace_device(target, template) == (1, [])
    assert plugin.replaced_differing == (
        MovedLinks(
            "#1 Hall  ·  Switch",
            "#1 Channel F  ·  Status",
            ("1/1/1", "1/1/2"),
            tuple(Difference),
        ),
    )
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    assert object_of(proj, new).name == "Hall"
    # The object with the same number has the links, in one step, as before.
    db_id = object_of(proj, new).db_id
    assert db_id is not None and len(proj.get_links_for_com_object(db_id)) == 2
    assert len(proj.history()) == steps + 1


def test_only_moved_links_are_listed(proj: ProjectService) -> None:
    switch, blinds = add_in_mode(proj, SWITCH), add_in_mode(proj, BLINDS)
    plugin = _plugin(proj)
    # Nothing linked, so nothing can act on the wrong function.
    assert plugin.tools_replace_device(switch, blinds) == (0, [])
    assert plugin.replaced_differing == ()

    switch, wording = add_in_mode(proj, SWITCH), add_in_mode(proj, WORDING)
    link(proj, switch, "1/1/1")
    assert plugin.tools_replace_device(switch, wording) == (1, [])
    assert plugin.replaced_differing == ()


def test_a_refused_replacement_lists_nothing_of_the_one_before(
    proj: ProjectService,
) -> None:
    switch, blinds = add_in_mode(proj, SWITCH), add_in_mode(proj, BLINDS)
    link(proj, switch, "1/1/1")
    plugin = _plugin(proj)
    plugin.tools_replace_device(switch, blinds)
    assert plugin.replaced_differing
    assert plugin.tools_replace_device(blinds, blinds) == (0, [M.TOOLS_REPLACE_ITSELF])
    assert plugin.replaced_differing == ()
