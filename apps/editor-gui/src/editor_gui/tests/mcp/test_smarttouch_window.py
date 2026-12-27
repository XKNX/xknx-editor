"""Each change of a SmartTouch panel made in the window and, on an equal panel, with its MCP tool:
the same parameters, navigation data, group objects and links, one undo step each that brings
everything back."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data  # pyright: ignore[reportPrivateUsage]
from fastmcp import Client, FastMCP
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.smarttouch_window import Window, window_open
from editor_gui.plugins.project.ui import smarttouch as ui
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.smarttouch import parameter_rows
from xknxeditor.app.plugins.project.tests.smarttouch_panel_support import FileDialog
from xknxeditor.app.plugins.project.tests.smarttouch_window import (
    GATE,
    GROUND,
    KITCHEN,
    KITCHEN_PAGE,
    LIGHT,
    PAGE,
    SCENE,
    clock_ref,
    furnish,
    link_all,
    outcome,
    window_app,
)
from xknxeditor.vendor.smarttouch import ROOT


@dataclass
class _Panels:
    """Two equal panels of one project: ``mine`` is changed in the window, ``other`` over MCP."""

    server: FastMCP
    project: ProjectService
    mine: int
    other: int


@pytest.fixture
def panels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Panels]:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = window_app()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(project, "_application_source", lambda *_args: None)
    nodes: list[int] = []
    for middle in (0, 1):
        node = project.add_device("P-1", "HP-1", "SmartTouch", app)
        assert node is not None
        furnish(project, node)
        assert link_all(project, node, middle) == 3
        nodes.append(node)
    building = project.create_space(None, "Building", "House")
    floor = project.create_space(building, "Floor", "Upper")
    project.create_space(floor, "Room", "Bath")
    yield _Panels(build_server(ctx), project, *nodes)
    project.close()


@dataclass
class _Change:
    """One change: what the user does (after ``before``, which changes nothing), and the tool
    with its arguments. ``removes``: how many links go, asked for first."""

    user: Callable[[Window], None]
    tool: str
    args: dict[str, Any] = field(default_factory=dict[str, Any])
    removes: int = 0
    before: Callable[[Window], None] = lambda _window: None


def _copy(item: str) -> Callable[[Window], None]:
    return lambda w: w.menu(item, S.CONTEXT_COPY)


def _cut(item: str) -> Callable[[Window], None]:
    return lambda w: w.menu(item, S.CONTEXT_CUT)


def _cut_light(window: Window) -> None:
    window.select(f"item{ROOT}")
    window.click(f"##control{LIGHT}", S.CONTEXT_CUT)
    window.select(f"item{PAGE}")


def _light(window: Window) -> None:
    window.click(f"##control{LIGHT}")


def _empty_name(window: Window) -> None:
    window.key(imgui.Key.backspace)
    window.key(imgui.Key.enter)


CHANGES: dict[str, _Change] = {
    "add a start page": _Change(
        lambda w: w.add(S.SMARTTOUCH_BTN_ADD_HOMEPAGE),
        "add",
        {"kind": "page"},
    ),
    "add a page to a room": _Change(
        lambda w: w.menu(f"room{KITCHEN}", S.SMARTTOUCH_BTN_ADD_PAGE),
        "add",
        {"kind": "page", "parent_id": KITCHEN},
    ),
    "add a room": _Change(
        lambda w: w.add(S.SMARTTOUCH_BTN_ADD_ROOM), "add", {"kind": "room"}
    ),
    "add a room to a floor": _Change(
        lambda w: w.add(S.SMARTTOUCH_BTN_ADD_ROOM, f"floor{GROUND}"),
        "add",
        {"kind": "room", "parent_id": GROUND},
    ),
    "add a floor": _Change(
        lambda w: w.add(S.SMARTTOUCH_BTN_ADD_FLOOR), "add", {"kind": "floor"}
    ),
    "add a control": _Change(
        lambda w: w.click("##cell5"),
        "add",
        {"kind": "control", "parent_id": ROOT, "function_code": 4, "position": 5},
        before=lambda w: w.choose(S.SMARTTOUCH_CONTROL_TYPE, "Dimmer slider"),
    ),
    "add a function": _Change(
        lambda w: w.add(S.SMARTTOUCH_BTN_ADD_FUNCTION["logic_functions"]),
        "add",
        {"kind": "logic_function"},
    ),
    "switch the messages on": _Change(
        lambda w: w.click(S.SMARTTOUCH_USE_ALARMS),
        "set_alarms_enabled",
        {"enabled": True},
    ),
    "rename a room": _Change(
        lambda w: w.rename("Küche"),
        "rename",
        {"item_id": KITCHEN, "name": "Küche"},
        before=lambda w: w.menu(f"room{KITCHEN}", S.SMARTTOUCH_RENAME_BUTTON),
    ),
    "rename a page to nothing": _Change(
        _empty_name,
        "rename",
        {"item_id": PAGE, "name": ""},
        before=lambda w: w.menu(f"item{PAGE}", S.SMARTTOUCH_RENAME_BUTTON),
    ),
    "move a control by a cell": _Change(
        lambda w: w.click("##cell9"),
        "move_control",
        {"control_id": LIGHT, "position": 9},
        before=_light,
    ),
    "move a control by an arrow": _Change(
        lambda w: w.click("##move_down"),
        "move_control",
        {"control_id": LIGHT, "position": 4},
        before=_light,
    ),
    "resize a control": _Change(
        lambda w: w.choose(S.SMARTTOUCH_COLUMNS, "2"),
        "resize_control",
        {"control_id": LIGHT, "columns": 2},
        before=_light,
    ),
    "copy a control": _Change(
        lambda w: w.click("##cell8"),
        "copy",
        {"item_id": LIGHT, "target_id": ROOT, "position": 8},
        before=lambda w: w.click(f"##control{LIGHT}", S.CONTEXT_COPY),
    ),
    "cut a control on its page": _Change(
        lambda w: w.click("##cell8"),
        "cut",
        {"item_id": LIGHT, "target_id": ROOT, "position": 8},
        before=lambda w: w.click(f"##control{LIGHT}", S.CONTEXT_CUT),
    ),
    "cut a control onto another page": _Change(
        lambda w: w.click("##cell8"),
        "cut",
        {"item_id": LIGHT, "target_id": PAGE, "position": 8},
        removes=1,
        before=_cut_light,
    ),
    "copy a page into a room": _Change(
        lambda w: w.menu(f"room{KITCHEN}", S.CONTEXT_PASTE),
        "copy",
        {"item_id": PAGE, "target_id": KITCHEN},
        before=_copy(f"item{PAGE}"),
    ),
    "cut a page out of a room": _Change(
        lambda w: w.menu(f"item{PAGE}", S.CONTEXT_PASTE),
        "cut",
        {"item_id": KITCHEN_PAGE, "target_id": ROOT},
        before=_cut(f"item{KITCHEN_PAGE}"),
    ),
    "copy a room": _Change(
        lambda w: w.menu(f"floor{GROUND}", S.CONTEXT_PASTE),
        "copy",
        {"item_id": KITCHEN, "target_id": GROUND},
        before=_copy(f"room{KITCHEN}"),
    ),
    "cut a room": _Change(
        # Pasted on a start page, it goes to the top level.
        lambda w: w.menu(f"item{PAGE}", S.CONTEXT_PASTE),
        "cut",
        {"item_id": KITCHEN, "target_id": ROOT},
        before=_cut(f"room{KITCHEN}"),
    ),
    "copy a floor": _Change(
        lambda w: w.menu(f"floor{GROUND}", S.CONTEXT_PASTE),
        "copy",
        {"item_id": GROUND, "target_id": ROOT},
        before=_copy(f"floor{GROUND}"),
    ),
    "copy a function": _Change(
        lambda w: w.menu(f"item{GATE}", S.CONTEXT_PASTE),
        "copy",
        {"item_id": GATE, "target_id": 5100},
        before=_copy(f"item{GATE}"),
    ),
    "delete a control": _Change(
        lambda w: w.click(S.SMARTTOUCH_DELETE_BUTTON),
        "delete",
        {"item_id": LIGHT},
        removes=1,
        before=_light,
    ),
    "delete a control without links": _Change(
        lambda w: w.click(S.SMARTTOUCH_DELETE_BUTTON),
        "delete",
        {"item_id": SCENE},
        before=lambda w: w.click(f"##control{SCENE}"),
    ),
    "delete a page": _Change(
        lambda w: w.menu(f"item{KITCHEN_PAGE}", S.SMARTTOUCH_DELETE_BUTTON),
        "delete",
        {"item_id": KITCHEN_PAGE},
        removes=1,
    ),
    "delete a room": _Change(
        lambda w: w.menu(f"room{KITCHEN}", S.SMARTTOUCH_DELETE_BUTTON),
        "delete",
        {"item_id": KITCHEN},
        removes=1,
    ),
    "delete a floor": _Change(
        lambda w: w.menu(f"floor{GROUND}", S.SMARTTOUCH_DELETE_BUTTON),
        "delete",
        {"item_id": GROUND},
        removes=1,
    ),
    "delete a function": _Change(
        lambda w: w.menu(f"item{GATE}", S.SMARTTOUCH_DELETE_BUTTON),
        "delete",
        {"item_id": GATE},
    ),
    "keep a favourite": _Change(
        lambda w: w.rename("Ours"),
        "add_favourite",
        {"control_id": LIGHT, "name": "Ours"},
        before=lambda w: w.click(f"##control{LIGHT}", S.SMARTTOUCH_BTN_ADD_FAVOURITE),
    ),
    "rename a favourite": _Change(
        lambda w: w.rename("Ours"),
        "rename_favourite",
        {"index": 1, "name": "Ours"},
        before=lambda w: w.menu("favourite1", S.SMARTTOUCH_RENAME_BUTTON),
    ),
    "delete a favourite": _Change(
        lambda w: w.menu("favourite1", S.SMARTTOUCH_DELETE_BUTTON),
        "delete_favourite",
        {"index": 1},
    ),
    "place a favourite": _Change(
        lambda w: w.click("##cell10"),
        "place_favourite",
        {"index": 1, "page_id": ROOT, "position": 10},
        before=lambda w: w.choose(
            S.SMARTTOUCH_CONTROL_TYPE,
            S.SMARTTOUCH_FAVOURITE_ENTRY.format(name="Mine"),
        ),
    ),
    "import the building": _Change(
        lambda w: w.click(S.GA_IMPORT_BUTTON),
        "import_building",
        before=lambda w: w.click(S.SMARTTOUCH_BTN_IMPORT_BUILDING),
    ),
    "clear all": _Change(
        lambda w: w.click(S.SMARTTOUCH_CLEAR_ALL_TITLE),
        "clear_all",
        before=lambda w: w.click(S.SMARTTOUCH_BTN_CLEAR_ALL),
    ),
}


def _without_middle(state: dict[str, Any]) -> dict[str, Any]:
    """The links without the middle group, in which the two panels differ."""
    return {
        **state,
        "links": [(o, a.split("/")[2], sending) for o, a, sending in state["links"]],
    }


@pytest.mark.parametrize("name", CHANGES)
async def test_the_window_and_the_tool_make_the_same_change(
    panels: _Panels, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    change, project = CHANGES[name], panels.project
    before, untouched = outcome(project, panels.mine), outcome(project, panels.other)
    assert _without_middle(before) == _without_middle(untouched)
    steps = len(project.history())
    with window_open(monkeypatch, project, panels.mine) as window:
        change.before(window)
        assert len(project.history()) == steps
        change.user(window)
        if change.removes:
            # Asked first, with nothing changed yet.
            assert window.dialogs and len(window.state.question.links) == change.removes
            assert outcome(project, panels.mine) == before
            window.accept_links()
        assert window.dialogs == 0
    assert len(project.history()) == steps + 1
    after = outcome(project, panels.mine)
    assert after != before
    assert outcome(project, panels.other) == untouched

    async with Client(panels.server) as client:
        result = await _data(
            client,
            f"project_smarttouch_{change.tool}",
            node_id=panels.other,
            **change.args,
        )
    assert len(project.history()) == steps + 2
    assert _without_middle(outcome(project, panels.other)) == _without_middle(after)
    assert result["panel"] == after["panel"]
    if "removed_links" in result:
        assert len(result["removed_links"]) == change.removes

    assert project.undo() and outcome(project, panels.other) == untouched
    assert project.undo() and outcome(project, panels.mine) == before
    assert project.redo() and outcome(project, panels.mine) == after


async def test_the_tools_name_the_links_a_change_removes(panels: _Panels) -> None:
    project, node = panels.project, panels.other
    async with Client(panels.server) as client:
        deleted = await _data(
            client, "project_smarttouch_delete", node_id=node, item_id=LIGHT
        )
        off = await _data(
            client,
            "project_smarttouch_set_parameter",
            node_id=node,
            ref_id=clock_ref(),
            value="0",
        )
    named = [*deleted["removed_links"], *off["removed_links"]]
    assert {link["group_address"].split()[0] for link in named} == {"1/1/1", "1/1/3"}
    address = project.find_device_by_node_id(node)
    assert address is not None
    assert all(
        link["group_object"].startswith(address.individual_address) for link in named
    )


@pytest.mark.parametrize(
    ("tool", "args", "message"),
    [
        (
            "add",
            {"kind": "control", "function_code": 1, "position": 16},
            "not on the page",
        ),
        (
            "add",
            {"kind": "control", "function_code": 1, "position": -1},
            "not on the page",
        ),
        ("add", {"kind": "control", "function_code": 1, "position": 0}, "overlaps"),
        ("add", {"kind": "control", "function_code": 77, "position": 1}, "Unknown"),
        ("add", {"kind": "page", "parent_id": 4711}, "4711"),
        ("add", {"kind": "page", "name": "ü" * 19}, "longer than"),
        ("add", {"kind": "alarm"}, "not enabled"),
        ("rename", {"item_id": LIGHT, "name": "x" * 37}, "longer than"),
        ("move", {"item_id": PAGE, "index": 0}, "out of range"),
        ("move", {"item_id": PAGE, "index": 5}, "out of range"),
        ("move", {"item_id": GROUND, "index": 0, "parent_id": KITCHEN}, "top level"),
        ("move_control", {"control_id": LIGHT, "position": 3}, "overlaps"),
        ("resize_control", {"control_id": LIGHT, "columns": 3}, "3"),
        ("resize_control", {"control_id": SCENE, "columns": 2}, "fixed size"),
        ("copy", {"item_id": ROOT, "target_id": ROOT}, "main homepage"),
        ("cut", {"item_id": GATE, "target_id": 5100}, "cannot be cut"),
        ("delete", {"item_id": 4711}, "4711"),
        ("add_favourite", {"control_id": PAGE}, "not a control"),
        ("add_favourite", {"control_id": LIGHT, "name": "x" * 37}, "longer than"),
        ("rename_favourite", {"index": 7, "name": "x"}, "no favourite"),
        ("place_favourite", {"index": 1, "page_id": ROOT, "position": 0}, "overlaps"),
    ],
)
async def test_a_refused_tool_changes_nothing(
    panels: _Panels, tool: str, args: dict[str, Any], message: str
) -> None:
    project = panels.project
    before, steps = outcome(project, panels.other), len(project.history())
    async with Client(panels.server) as client:
        with pytest.raises(Exception, match=message):
            await client.call_tool(
                f"project_smarttouch_{tool}", {"node_id": panels.other, **args}
            )
    assert outcome(project, panels.other) == before
    assert len(project.history()) == steps


@pytest.mark.parametrize(
    ("action", "args", "tool"),
    [
        ("move", {"item_id": KITCHEN, "index": 0, "parent_id": ROOT}, "move"),
        ("move_control", {"control_id": LIGHT, "position": 9}, "move_control"),
        ("resize_control", {"control_id": LIGHT, "columns": 2}, "resize_control"),
        ("set_alarms_enabled", {"enabled": True}, "set_alarms_enabled"),
        ("set_parameter", {"ref_id": clock_ref(), "value": "0"}, "set_parameter"),
        ("delete", {"item_id": KITCHEN}, "delete"),
    ],
)
async def test_a_batch_action_is_its_tool(
    panels: _Panels, action: str, args: dict[str, Any], tool: str
) -> None:
    project = panels.project
    async with Client(panels.server) as client:
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {"node_id": panels.mine, "action": action, **args},
                }
            ],
        )
        assert result["applied"]
        await _data(client, f"project_smarttouch_{tool}", node_id=panels.other, **args)
    assert _without_middle(outcome(project, panels.mine)) == _without_middle(
        outcome(project, panels.other)
    )


@pytest.mark.parametrize("value", ["65536", "-1", "21", "many", ""])
async def test_a_parameter_out_of_its_range_is_refused_by_both(
    panels: _Panels, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """The minimum of a control takes 0 to 65535, and at most its maximum, 20."""
    project = panels.project
    edits: list[Callable[[Any, str, str], None]] = []
    monkeypatch.setattr(
        ui, "render_ui_tree", lambda _device, _nodes, change: edits.append(change)
    )
    minimum = next(
        p.ref_id
        for _page, p in parameter_rows(
            project.smarttouch_item_parameters(panels.mine, LIGHT)
        )
        if p.value == "10"
    )
    before = outcome(project, panels.mine), outcome(project, panels.other)
    steps = len(project.history())
    with window_open(monkeypatch, project, panels.mine) as window:
        window.click(f"##control{LIGHT}")
        edits[-1](project.find_device_by_node_id(panels.mine), minimum, value)
        assert window.message
    async with Client(panels.server) as client:
        with pytest.raises(Exception, match=r"."):
            await client.call_tool(
                "project_smarttouch_set_parameter",
                {"node_id": panels.other, "ref_id": minimum, "value": value},
            )
    assert (outcome(project, panels.mine), outcome(project, panels.other)) == before
    assert len(project.history()) == steps


async def test_the_files_of_the_tools_are_those_of_the_window(
    panels: _Panels, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, node = panels.project, panels.mine
    mine, tool = tmp_path / "window.stpl", tmp_path / "tool.stpl"
    monkeypatch.setattr(ui.file_dialogs, "save_file", FileDialog(str(mine), []))
    monkeypatch.setattr(ui.file_dialogs, "open_file", FileDialog([str(mine)], []))
    async with Client(panels.server) as client:
        with window_open(monkeypatch, project, node) as window:
            for button, name in (
                (S.SMARTTOUCH_BTN_EXPORT_PID, "pid"),
                (S.SMARTTOUCH_BTN_EXPORT_PROJECT, "project"),
            ):
                window.click(button)
                await _data(
                    client,
                    f"project_smarttouch_export_{name}",
                    node_id=node,
                    path=str(tool),
                )
                assert mine.read_bytes() == tool.read_bytes() != b""
            # Another panel takes the file: with its links in the window as over MCP.
            window.node_id = panels.other
            window.click(
                S.SMARTTOUCH_BTN_IMPORT_PROJECT,
                S.SMARTTOUCH_WITH_ASSIGNMENTS,
                S.GA_IMPORT_BUTTON,
            )
        imported = outcome(project, panels.other)
        assert project.undo() and outcome(project, panels.other) != imported
        await _data(
            client,
            "project_smarttouch_import_project",
            node_id=panels.other,
            path=str(tool),
            assignments=True,
        )
        assert outcome(project, panels.other) == imported
        assert imported["links"] == outcome(project, node)["links"]
        steps = len(project.history())
        tool.write_bytes(tool.read_bytes()[:-20])
        for path in (tool, tmp_path / "missing.stpl"):
            with pytest.raises(Exception, match=r"."):
                await client.call_tool(
                    "project_smarttouch_import_project",
                    {"node_id": panels.other, "path": str(path)},
                )
        assert outcome(project, panels.other) == imported
        assert len(project.history()) == steps
