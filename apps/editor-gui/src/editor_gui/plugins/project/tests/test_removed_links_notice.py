"""A parameter change that hides linked group objects removes their links: the editor tells which
in one notice, and one undo brings them back."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.device_reuse_support import _APP_ID, _fixture
from editor_gui.tests.mcp.server_support import _build_project_plugin
from editor_gui.web import frames
from editor_gui.web.server import WebHub
from editor_gui.widgets.toasts import Toasts
from xknxeditor.app.device import ComObject, Device, device_label
from xknxeditor.app.native_pages import NativeConfirmationRequired
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.param_edits import _REMOVED_LINKS_SHOWN
from xknxeditor.app.plugins.project.service import (
    ParamMode,
    ProjectService,
    RemovesLinks,
)
from xknxeditor.prod.parser_v2.calculation import ChangeSet
from xknxeditor.proj.core import ga_security

# "Combine K1/K2": "1" replaces the two single-key channels and their group objects.
_COMBINE = f"{_APP_ID}_P-106_R-153"
# The function of a button (channels M-100 and M-200); "2" takes a group object away.
_FUNCTION = f"{_APP_ID}_MD-1_M-100_MI-1_UP-3_R-6"
# "Debounce time" of a button: a number.
_DEBOUNCE = f"{_APP_ID}_MD-1_M-100_MI-1_UP-35_R-137"


class _Editor:
    """The project plugin on a real project with two equal devices, and the notices it shows."""

    def __init__(self, ctx: McpContext) -> None:
        self.ctx = ctx
        self.project: ProjectService = ctx.api.project
        self.warned: list[str] = []
        self.notified: list[str] = []
        ctx.api.warn = self.warned.append
        ctx.api.notify = self.notified.append
        self.plugin: ProjectPlugin = _build_project_plugin(ctx.api)
        self._next = 1

    @property
    def nodes(self) -> list[int]:
        return sorted(d.node_id for d in self.project.devices)

    def device(self, index: int = 0) -> Device:
        device = self.project.find_device_by_node_id(self.nodes[index])
        assert device is not None
        return device

    def link_all(self, index: int = 0) -> None:
        """Link every group object of a device to a group address of its own."""
        for obj in self.device(index).get_visible_com_objects():
            assert obj.db_id is not None
            group = self.project.create_group_address(f"0/0/{self._next}", "Light")
            assert group is not None
            assert self.project.link_com_object_to_ga(obj.db_id, group, is_sending=True)
            self._next += 1

    def links(self) -> set[tuple[int, str, int]]:
        """(device, group object, group address) of every link in the project."""
        return {
            (node, obj.id, link.group_address_id)
            for index, node in enumerate(self.nodes)
            for obj in self.device(index).com_objects
            if obj.db_id is not None
            for link in self.project.get_links_for_com_object(obj.db_id)
        }

    def lines(self) -> dict[tuple[int, str, int], str]:
        """The line of the notice for each link in the project."""
        result: dict[tuple[int, str, int], str] = {}
        for index, node in enumerate(self.nodes):
            device = self.device(index)
            objects: dict[str, ComObject] = {o.id: o for o in device.com_objects}
            for link in self.links():
                if link[0] == node:
                    obj = objects[link[1]]
                    group = self.project.get_group_address(link[2])
                    assert group is not None
                    result[link] = (
                        f"{device.individual_address} #{obj.number} {obj.name}: "
                        f"{group.address} Light"
                    )
        return result

    def edit(self, ref_id: str, value: str) -> None:
        """An edit in the parameter view."""
        self.plugin._configure_panel._dispatch_param(self.device(), ref_id, value)

    def logged(self) -> list[str]:
        return [
            str(record.payload["links"])
            for record in self.ctx.api.log.get_records()
            if record.event == "parameter change removed links"
        ]


@pytest.fixture
def editor(tmp_path: Path) -> Iterator[_Editor]:
    ctx = _build_ctx(tmp_path)
    catalog = ctx.api.catalog
    catalog.import_knxprod(_fixture())
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None
    ctx.api.project.new(tmp_path / "p.xknx")
    for name in ("A", "B"):
        ctx.api.project.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
    yield _Editor(ctx)
    ctx.api.project.close()


def _check_one_notice(
    editor: _Editor, before: dict[tuple[int, str, int], str]
) -> set[tuple[int, str, int]]:
    """One notice names the links removed since ``before``; one undo brings them back."""
    removed = before.keys() - editor.links()
    count = len(removed)
    assert count > 0
    assert editor.notified == []
    (notice,) = editor.warned
    first, *listed = notice.split("\n")
    assert first == S.PARAMETER_REMOVED_LINKS(count).format(count=count)
    assert "Undo" in first
    if count > _REMOVED_LINKS_SHOWN:
        assert listed.pop() == f"+ {count - _REMOVED_LINKS_SHOWN} more"
        assert len(listed) == _REMOVED_LINKS_SHOWN
        assert set(listed) <= {before[link] for link in removed}
    else:
        assert sorted(listed) == sorted(before[link] for link in removed)
    logged = "\n".join(editor.logged())
    assert all(before[link] in logged for link in removed)

    assert editor.project.undo()
    assert editor.links() == before.keys()
    return removed


def test_a_change_names_the_links_it_removed(editor: _Editor) -> None:
    editor.link_all()
    before = editor.lines()
    editor.edit(_FUNCTION, "2")
    assert len(_check_one_notice(editor, before)) == 1


@pytest.mark.parametrize("browser", [False, True])
def test_the_notice_fits_on_the_screen(
    editor: _Editor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser: bool
) -> None:
    """The longest notice, in a window and in the browser UI on a phone: drawn whole, and sent to
    the browser as a frame."""
    if browser:
        monkeypatch.setattr(web, "active_hub", WebHub(tmp_path))
    editor.link_all(0)
    editor.link_all(1)
    editor.plugin._configure_panel._apply_all = True
    editor.edit(_COMBINE, "1")
    (notice,) = editor.warned
    toasts, mirror = Toasts(), frames.TextureMirror()
    toasts.add(notice, "warning", 8.0)
    screen = imgui.ImVec2(375, 812) if browser else imgui.ImVec2(1500, 900)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = screen
        for _ in range(3):
            imgui.new_frame()
            toasts.render()
            imgui.begin("##toasts")
            pos, size = imgui.get_window_pos(), imgui.get_window_size()
            imgui.end()
            imgui.render()
            mirror.process(imgui.get_platform_io().textures)
        assert pos.x >= 0 and pos.y >= 0
        assert pos.x + size.x <= screen.x and pos.y + size.y <= screen.y
        assert size.y >= len(notice.split("\n")) * imgui.get_font_size()
        if browser:
            assert frames.encode_frame(imgui.get_draw_data(), 0).body()
    finally:
        imgui.destroy_context(context)


def test_a_long_list_is_shortened(editor: _Editor) -> None:
    editor.link_all(0)
    editor.link_all(1)
    before = editor.lines()
    editor.plugin._configure_panel._apply_all = True
    editor.edit(_COMBINE, "1")
    assert len(_check_one_notice(editor, before)) > _REMOVED_LINKS_SHOWN


def test_the_links_are_named_without_the_security_of_the_project(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether a group address is secured depends on every link in the project."""
    for index in range(2):
        editor.link_all(index)
    before, lines = editor.links(), editor.lines()
    project = editor.project
    for link in before:
        if link[0] == editor.nodes[0]:
            project.rename_group_address(link[2], "")
            lines[link] = lines[link].removesuffix(" Light")
    evaluated: list[None] = []
    evaluate = ga_security.ProjectSecurity.__init__

    def counted(self: ga_security.ProjectSecurity, *args: Any, **options: Any) -> None:
        evaluated.append(None)
        evaluate(self, *args, **options)

    monkeypatch.setattr(ga_security.ProjectSecurity, "__init__", counted)
    with project.refuse_removed_links(), pytest.raises(RemovesLinks) as refused:
        project.set_param(editor.device(), _COMBINE, "1")
    assert editor.links() == before
    with project.collect_removed_links() as collected:
        project.set_param_on_matching(editor.device(), _COMBINE, "1")
    assert not evaluated
    monkeypatch.undo()

    removed = before - editor.links()
    assert {node for node, _, _ in removed} == set(editor.nodes)
    named = [f"{link.group_object}: {link.group_address}" for link in collected]
    assert sorted(named) == sorted(lines[link] for link in removed)
    of_first = sum(node == editor.nodes[0] for node, _, _ in removed)
    assert refused.value.links == collected[:of_first]


def test_all_channels_make_one_notice(editor: _Editor) -> None:
    editor.link_all()
    before = editor.lines()
    editor.plugin._configure_panel._apply_all_channels = True
    editor.edit(_FUNCTION, "2")
    # Besides the notice, the user is told in how many channels the value was set.
    assert editor.notified == [S.CHANNEL_EDIT_RESULT(1, [])]
    editor.notified.clear()
    assert len(_check_one_notice(editor, before)) == 2


@pytest.mark.parametrize("way", ["selected", "all"])
def test_several_devices_make_one_notice(editor: _Editor, way: str) -> None:
    editor.link_all(0)
    editor.link_all(1)
    before = editor.lines()
    panel = editor.plugin._configure_panel
    if way == "selected":
        panel._multi_targets = editor.nodes
    else:
        panel._apply_all = True
    editor.edit(_FUNCTION, "2")
    removed = _check_one_notice(editor, before)
    assert {node for node, _object, _group in removed} == set(editor.nodes)


def test_all_channels_of_several_devices_make_one_notice(editor: _Editor) -> None:
    editor.link_all(0)
    editor.link_all(1)
    before = editor.lines()
    _use(editor, "both")
    editor.edit(_FUNCTION, "2")
    assert editor.notified == ["Changed: 2 devices, 4 channels"]
    editor.notified.clear()
    removed = _check_one_notice(editor, before)
    assert len(removed) == 4
    assert {node for node, _object, _group in removed} == set(editor.nodes)


def test_a_channel_with_another_function_is_named_with_its_device(
    editor: _Editor,
) -> None:
    """The edited channel of the second device has no such parameter: its other one gets the
    value, and the message names the one left out."""
    function = f"{_APP_ID}_MD-1_M-100_MI-1_P-2_R-2"
    second = _FUNCTION.replace("M-100", "M-200")
    editor.project.set_param(editor.device(1), function, "7")  # "Forced position"
    before = [editor.device(1).get_param_value(ref) for ref in (_FUNCTION, second)]
    _use(editor, "both")
    editor.edit(_FUNCTION, "2")
    assert editor.device(0).get_param_value(_FUNCTION) == "2"
    assert editor.device(0).get_param_value(second) == "2"
    assert editor.device(1).get_param_value(_FUNCTION) == before[0]
    assert editor.device(1).get_param_value(second) == "2"
    (message,) = editor.warned
    name = device_label(editor.device(1))
    assert message.split("\n") == [
        "Changed: 2 devices, 3 channels",
        f"Not changed in 1 channel: {name}: Channel 1 (...)",
    ]
    assert editor.project.undo()
    assert [
        editor.device(1).get_param_value(ref) for ref in (_FUNCTION, second)
    ] == before


def test_a_device_with_the_parameter_only_in_other_channels_is_changed_there(
    editor: _Editor,
) -> None:
    """The edited device has it in its first channel only, the second device in its second."""
    function = f"{_APP_ID}_MD-1_M-100_MI-1_P-2_R-2"
    second = _FUNCTION.replace("M-100", "M-200")
    # "Forced position"
    editor.project.set_param(editor.device(0), function.replace("M-100", "M-200"), "7")
    editor.project.set_param(editor.device(1), function, "7")

    def values() -> list[list[str | None]]:
        refs = (_FUNCTION, second)
        return [[editor.device(n).get_param_value(ref) for ref in refs] for n in (0, 1)]

    before = values()
    _use(editor, "both")
    editor.edit(_FUNCTION, "2")
    assert values() == [["2", before[0][1]], [before[1][0], "2"]]
    (message,) = editor.warned
    a, b = (device_label(editor.device(index)) for index in (0, 1))
    assert message.split("\n") == [
        "Changed: 2 devices, 2 channels",
        f"Not changed in 2 channels: {a}: Channel 2 (...), {b}: Channel 1 (...)",
    ]
    assert editor.project.undo()
    assert values() == before


def _use(editor: _Editor, way: str) -> None:
    panel = editor.plugin._configure_panel
    panel._multi_targets = editor.nodes if way == "selected" else []
    panel._apply_all = way in ("all", "both")
    panel._apply_all_channels = way in ("channels", "both")


@pytest.mark.parametrize("way", ["one", "channels", "selected", "all", "both"])
def test_no_notice_without_a_removed_link(editor: _Editor, way: str) -> None:
    _use(editor, way)
    # Hides group objects, but none has a link.
    editor.edit(_FUNCTION, "2")
    assert editor.device().get_param_value(_FUNCTION) == "2"
    assert editor.project.undo()
    editor.link_all()
    links = editor.links()
    # Hides nothing.
    editor.edit(_DEBOUNCE, "20")
    assert editor.links() == links
    # Refused.
    editor.edit(_DEBOUNCE, "not a number")
    assert editor.links() == links
    # Of several devices, those that refused the value are named.
    names = [device_label(editor.device(index)) for index in (0, 1)]
    refused = [S.DEVICES_LEFT_OUT(names)] if way in ("selected", "all", "both") else []
    assert (editor.warned, editor.logged()) == (refused, [])
    # Only the result of the two accepted edits, where there is one.
    result = {
        "channels": S.CHANNEL_EDIT_RESULT(1, []),
        "both": "Changed: 2 devices, 4 channels",
    }.get(way)
    assert editor.notified == ([] if result is None else [result] * 2)


@pytest.mark.parametrize("way", ["channels", "selected", "all", "both"])
def test_no_notice_for_a_change_taken_back(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """The first channel or device loses links, the next one needs a confirmation: everything is
    taken back until the user confirms."""
    editor.link_all(0)
    editor.link_all(1)
    before = editor.links()
    original = editor.project.edit_params
    calls: list[int] = []

    def ask_second(
        device: Device, edits: list[tuple[str, str]], *, mode: ParamMode
    ) -> ChangeSet:
        calls.append(device.node_id)
        if len(calls) == 2:
            raise NativeConfirmationRequired("Sure?")
        return original(device, edits, mode=mode)

    monkeypatch.setattr(editor.project, "edit_params", ask_second)
    _use(editor, way)
    editor.edit(_FUNCTION, "2")
    assert len(calls) == 2
    assert editor.plugin._configure_panel._native_confirmation is not None
    assert editor.links() == before
    assert editor.warned == []


def test_one_undo_also_takes_back_an_input_accepted_afterwards(
    editor: _Editor,
) -> None:
    """An input refused before is submitted again after the edit: the notice promises that one
    undo brings the links back, so both are one step."""
    editor.link_all()
    before = editor.lines()
    debounce = editor.device().get_param_value(_DEBOUNCE)
    editor.device().param_inputs[_DEBOUNCE] = "20"
    editor.edit(_FUNCTION, "2")
    assert editor.device().get_param_value(_DEBOUNCE) == "20"
    _check_one_notice(editor, before)
    assert editor.device().get_param_value(_DEBOUNCE) == debounce


def _paste(
    editor: _Editor, targets: list[int], *, links: bool, objects: bool = True
) -> None:
    """Paste the configuration of the first device to the devices with these indexes."""
    clip = editor.project.copy_device_config(editor.nodes[0])
    editor.plugin._device_config_clipboard = clip
    nodes = [editor.nodes[index] for index in targets]
    editor.plugin._paste_config_into(nodes, True, links, objects)


@pytest.mark.parametrize("targets", [[1], [1, 2]])
def test_pasting_parameters_names_the_links_it_removed(
    editor: _Editor, targets: list[int]
) -> None:
    editor.project.clone_device(editor.nodes[1])
    editor.edit(_FUNCTION, "2")
    for index in targets:
        editor.link_all(index)
    before = editor.lines()
    _paste(editor, targets, links=False)
    removed = _check_one_notice(editor, before)
    assert sorted(node for node, _object, _group in removed) == [
        editor.nodes[index] for index in targets
    ]


def test_pasting_shortens_a_long_list(editor: _Editor) -> None:
    editor.project.clone_device(editor.nodes[1])
    editor.edit(_COMBINE, "1")
    editor.link_all(1)
    editor.link_all(2)
    before = editor.lines()
    _paste(editor, [1, 2], links=False)
    assert len(_check_one_notice(editor, before)) > _REMOVED_LINKS_SHOWN


def test_pasted_links_replace_the_others_without_a_notice(editor: _Editor) -> None:
    """Only the link of the group object the parameters hide is named."""
    editor.edit(_FUNCTION, "2")
    editor.link_all(0)
    editor.link_all(1)
    before = editor.lines()
    shown = {obj.id for obj in editor.device().get_visible_com_objects()}
    gone = [
        line
        for (node, obj, _group), line in before.items()
        if node == editor.nodes[1] and obj not in shown
    ]
    assert len(gone) == 1
    _paste(editor, [1], links=True)
    assert len(before.keys() - editor.links()) > 1
    (notice,) = editor.warned
    assert notice.split("\n") == [S.PARAMETER_REMOVED_LINKS(1).format(count=1), *gone]


@pytest.mark.parametrize("links", [False, True])
def test_no_notice_when_pasting_removes_no_link(editor: _Editor, links: bool) -> None:
    editor.link_all(0)
    editor.link_all(1)
    editor.edit(_DEBOUNCE, "20")
    _paste(editor, [1], links=links)
    assert editor.device(1).get_param_value(_DEBOUNCE) == "20"
    assert editor.warned == []


async def test_an_mcp_paste_names_the_links_per_device(editor: _Editor) -> None:
    editor.project.clone_device(editor.nodes[1])
    editor.edit(_FUNCTION, "2")
    editor.link_all(1)
    before = editor.lines()
    async with Client(build_server(editor.ctx)) as client:
        result = (
            await client.call_tool(
                "project_copy_device_configuration",
                {
                    "source_node_id": editor.nodes[0],
                    "target_node_ids": editor.nodes[1:],
                    "include_links": False,
                },
            )
        ).data
    (gone,) = before.keys() - editor.links()
    linked, unlinked = result["items"]
    assert [
        f"{link['group_object']}: {link['group_address']}"
        for link in linked["removed_links"]
    ] == [before[gone]]
    assert unlinked["removed_links"] == []
    assert editor.warned == []


def test_a_notice_without_the_warning_toast(editor: _Editor) -> None:
    editor.ctx.api.warn = None
    editor.link_all()
    editor.edit(_FUNCTION, "2")
    assert len(editor.notified) == 1


async def test_an_mcp_edit_shows_no_notice(editor: _Editor) -> None:
    editor.link_all()
    links = editor.links()
    edit: dict[str, Any] = {
        "node_id": editor.nodes[0],
        "parameter_ref_id": _FUNCTION,
        "value": "2",
    }
    async with Client(build_server(editor.ctx)) as client:
        result = (await client.call_tool("project_set_parameter", edit)).data
        (gone,) = links - editor.links()
        group = editor.project.get_group_address(gone[2])
        assert group is not None
        assert result["lost_links"] == [
            {
                "com_object_ref_id": gone[1],
                "group_address_id": gone[2],
                "address": group.address,
            }
        ]
        await client.call_tool("project_undo", {})
        await client.call_tool(
            "project_batch", {"operations": [{"op": "set_parameter", "params": edit}]}
        )
        assert links - editor.links() == {gone}
    # An edit through the plugin, as the tool for plugin parameters makes it.
    editor.project.undo()
    editor.plugin.handle_param_change(editor.device(), _FUNCTION, "2")
    assert links - editor.links() == {gone}
    assert (editor.warned, editor.notified) == ([], [])
    assert len(editor.logged()) == 3
