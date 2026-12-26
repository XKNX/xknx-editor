"""The SmartTouch panel of the Plugin Config tab, drawn headless: its tree, the 4 x 4 grid of a
page, the clicks that change the panel through the project service, and the parameters of what
is selected."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.smarttouch import error_text, parameter_rows
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_smarttouch import (
    current,
    project_with,
    synthetic_app,
)
from editor_gui.plugins.project.ui import smarttouch as ui
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from editor_gui.strings import set_locale
from packages.vendor.tests.smarttouch_fixtures import product
from xknxeditor.namespaces.intermediate import Access
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameterBlock, UiTab
from xknxeditor.vendor.smarttouch import ROOT, SmartTouchError


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic_app())
    yield proj, node_id
    proj.close()


@pytest.fixture
def smarttouch7(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, product())
    yield proj, node_id
    proj.close()


@contextmanager
def imgui_context(width: float = 1100, height: float = 900) -> Iterator[None]:
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, height)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        yield
    finally:
        imgui.destroy_context(context)


def draw(panel: SmartTouchPanel, proj, node_id, frames: int = 1) -> None:
    size = imgui.get_io().display_size
    for _ in range(frames):
        imgui.new_frame()
        imgui.set_next_window_size(size)
        imgui.begin("Configuration")
        panel.render(current(proj, node_id), proj)
        imgui.end()
        imgui.end_frame()


class Clicks:
    """Makes the named items report a click in the next frame drawn, and records what was
    drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.pending: set[str] = set()
        self.drawn: list[str] = []
        self.why: list[tuple[str, str | None]] = []
        self.trees: list[list[UiNode]] = []
        self.on_change: Callable[[Any, str, str], None] | None = None

        def wrap(real: Callable[..., Any], result: Callable[[str, Any], Any]) -> Any:
            def fake(label: str, *args: Any, **kwargs: Any) -> Any:
                self.drawn.append(label)
                value = real(label, *args, **kwargs)
                disabled = imgui.get_item_flags() & imgui.ItemFlags_.disabled
                if label in self.pending and not disabled:
                    self.pending.discard(label)
                    return result(label, value)
                return value

            return fake

        monkeypatch.setattr(
            imgui, "button", wrap(imgui.button, lambda _label, _value: True)
        )
        monkeypatch.setattr(
            imgui,
            "invisible_button",
            wrap(imgui.invisible_button, lambda _label, _value: True),
        )
        monkeypatch.setattr(
            imgui, "arrow_button", wrap(imgui.arrow_button, lambda _l, _v: True)
        )
        monkeypatch.setattr(
            ui,
            "row_selectable",
            wrap(ui.row_selectable, lambda _label, value: (True, value[1])),
        )
        monkeypatch.setattr(ui, "tree_node", wrap(ui.tree_node, lambda _l, v: v))
        real_why = ui._why_disabled  # pyright: ignore[reportPrivateUsage]

        def why(reason: str | None) -> None:
            self.why.append((self.drawn[-1], reason))
            real_why(reason)

        monkeypatch.setattr(ui, "_why_disabled", why)

        def tree(device: Any, nodes: list[UiNode], on_change: Any, **_kw: Any) -> None:
            self.trees.append(nodes)
            self.on_change = on_change

        monkeypatch.setattr(ui, "render_ui_tree", tree)

    def click(self, *labels: str) -> None:
        self.pending.update(labels)


def blocks(nodes: list[UiNode] | tuple[UiNode, ...]) -> Iterator[UiParameterBlock]:
    for node in nodes:
        if isinstance(node, (UiParameterBlock, UiTab)):
            if isinstance(node, UiParameterBlock):
                yield node
            yield from blocks(node.children)


def test_not_set_up_offers_to_set_it_up(synthetic, monkeypatch):
    proj, node_id = synthetic
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        draw(panel, proj, node_id)
        assert S.SMARTTOUCH_SET_UP in clicks.drawn
        assert not any(label.startswith("##cell") for label in clicks.drawn)
        before = proj.cursor
        clicks.click(S.SMARTTOUCH_SET_UP)
        draw(panel, proj, node_id)
        assert proj.cursor == before + 1
        assert proj.smarttouch(node_id)["has_main_homepage"]
        clicks.drawn.clear()
        draw(panel, proj, node_id)
    # Set up: the tree and the main homepage's grid, all cells free.
    assert sum(label.startswith("##cell") for label in clicks.drawn) == 16
    assert any(label.endswith("###item1000") for label in clicks.drawn)


def test_tree_and_grid_with_controls_of_several_sizes(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    proj.smarttouch_add_control(node_id, ROOT, 4, 5)
    proj.smarttouch_add_control(node_id, ROOT, 9, 3)
    room = proj.smarttouch_add_room(node_id, name="Kitchen")
    floor = proj.smarttouch_add_floor(node_id, "Ground")
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    for width in (1100, 420):
        clicks.drawn.clear()
        with imgui_context(width):
            draw(panel, proj, node_id, frames=2)
        controls = {label for label in clicks.drawn if label.startswith("##control")}
        assert controls == {"##control1011", "##control1012", "##control1013"}
        # 1 x 1 at 0, 2 x 1 at 5 and 6, 1 x 2 at 3 and 7: 11 cells stay free.
        free = {int(label[6:]) for label in clicks.drawn if label.startswith("##cell")}
        assert free == set(range(16)) - {0, 3, 5, 6, 7}
        for row in (f"###room{room}", f"###floor{floor}", "###start_pages"):
            assert any(label.endswith(row) for label in clicks.drawn), row
        assert any(label.endswith("###settings4400") for label in clicks.drawn)
        # The main homepage is selected: its own parameters, not its controls'.
        assert clicks.trees[-1] is proj.smarttouch_item_parameters(node_id, ROOT)


def test_selecting_a_control_shows_its_parameters_and_tools(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        draw(panel, proj, node_id)
        clicks.click("##control1011")
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        assert state.control == 1011
        clicks.drawn.clear()
        draw(panel, proj, node_id)
        assert clicks.trees[-1] is proj.smarttouch_item_parameters(node_id, 1011)
        assert {"##move_left", "##move_right", "##move_up", "##move_down"} <= set(
            clicks.drawn
        )
        # Clicked again, the control is no longer selected.
        clicks.click("##control1011")
        draw(panel, proj, node_id)
        assert state.control is None


def test_add_move_resize_and_delete_by_clicks(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()

    def controls() -> list[dict[str, Any]]:
        return proj.smarttouch(node_id)["homepages"][0]["controls"]

    def step(*labels: str) -> None:
        before = proj.cursor
        clicks.click(*labels)
        draw(panel, proj, node_id)
        assert proj.cursor == before + 1, labels
        assert panel._states[node_id].error == ""  # pyright: ignore[reportPrivateUsage]

    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        state.add_type = 1
        step("##cell5")
        assert [(c["function_code"], c["position"]) for c in controls()] == [(1, 5)]
        clicks.click("##control1011")
        draw(panel, proj, node_id)
        step("##cell10")
        assert controls()[0]["position"] == 10
        step("##move_left")
        assert controls()[0]["position"] == 9
        step("##move_up")
        assert controls()[0]["position"] == 5

        # The width from the type's choices.
        def wide(label: str, current: int, items: list[str], *_a: Any) -> Any:
            if label == S.SMARTTOUCH_COLUMNS:
                return True, items.index("2")
            return False, current

        monkeypatch.setattr(ui, "combo", wide)
        step()
        monkeypatch.undo()
        assert controls()[0]["columns"] == 2
        # A refused move shows why and changes nothing.
        clicks = Clicks(monkeypatch)
        before = proj.cursor
        clicks.click("##cell7")
        draw(panel, proj, node_id)
        assert proj.cursor == before
        assert "does not fit" in state.error
        step(S.SMARTTOUCH_DELETE_BUTTON)
        assert controls() == []
        assert state.control is None or state.control not in state.entries


def test_tree_adds_select_the_new_item_and_limits_disable_the_rows(
    synthetic, monkeypatch
):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        before = proj.cursor
        clicks.click(f"{S.SMARTTOUCH_BTN_ADD_FLOOR}##add")
        draw(panel, proj, node_id)
        assert proj.cursor == before + 1
        assert state.selected == ("item", 3001)
        clicks.click(f"{S.SMARTTOUCH_BTN_ADD_FLOOR}##add")
        draw(panel, proj, node_id)
        assert state.selected == ("item", 3002)
        clicks.why.clear()
        draw(panel, proj, node_id)
        # The synthetic application has two floors: the row says why it is disabled.
        assert (f"{S.SMARTTOUCH_BTN_ADD_FLOOR}##add", M.SMARTTOUCH_LIMIT_REACHED) in (
            clicks.why
        )
        assert (f"{S.SMARTTOUCH_BTN_ADD_ROOM}##add", None) in clicks.why
        # The selected floor's buttons: one undo step each, reachable without a context menu.
        step_before = proj.cursor
        clicks.click(S.SMARTTOUCH_MOVE_UP)
        draw(panel, proj, node_id)
        assert proj.cursor == step_before + 1
        assert [f["id"] for f in proj.smarttouch(node_id)["floors"]] == [3002, 3001]
        clicks.click(S.SMARTTOUCH_BTN_ADD_ROOM)
        draw(panel, proj, node_id)
        (room,) = proj.smarttouch(node_id)["floors"][0]["rooms"]
        assert state.selected == ("item", room["id"])


def test_rename_dialog(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    answers: list[int | None] = []
    typed: list[str] = []
    monkeypatch.setattr(
        ui, "dialog_buttons", lambda *_a, **_k: answers.pop(0) if answers else None
    )
    real_input = imgui.input_text

    def type_in(label: str, value: str, *args: Any) -> tuple[bool, str]:
        changed, value = real_input(label, value, *args)
        return (True, typed.pop(0)) if typed else (changed, value)

    monkeypatch.setattr(imgui, "input_text", type_in)
    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        clicks.click(S.SMARTTOUCH_RENAME_BUTTON)
        draw(panel, proj, node_id, frames=2)
        assert state.rename == (ROOT, "Homepage")
        before = proj.cursor
        typed.append("x" * 40)
        answers.append(0)
        draw(panel, proj, node_id)
        assert "longer than" in state.rename_error
        assert state.rename == (ROOT, "x" * 40)
        assert proj.cursor == before
        typed.append("Start")
        answers.append(0)
        draw(panel, proj, node_id)
        assert proj.cursor == before + 1
        assert state.rename is None
    assert proj.smarttouch(node_id)["homepages"][0]["name"] == "Start"


def test_a_favourite_is_named_and_kept_in_one_step(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    answers: list[int | None] = []
    typed: list[str] = []
    monkeypatch.setattr(
        ui, "dialog_buttons", lambda *_a, **_k: answers.pop(0) if answers else None
    )
    real_input = imgui.input_text

    def type_in(label: str, value: str, *args: Any) -> tuple[bool, str]:
        changed, value = real_input(label, value, *args)
        return (True, typed.pop(0)) if typed else (changed, value)

    monkeypatch.setattr(imgui, "input_text", type_in)

    def names() -> list[str]:
        return [f["name"] for f in proj.smarttouch(node_id)["favourites"]]

    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        clicks.click("##control1011")
        draw(panel, proj, node_id)

        def add(name: str) -> None:
            clicks.click(S.SMARTTOUCH_BTN_ADD_FAVOURITE)
            draw(panel, proj, node_id, frames=2)
            assert state.rename is not None and state.new_favourite
            typed.append(name)
            answers.append(0)
            draw(panel, proj, node_id)

        before = len(proj.history())
        add("x" * 40)
        # Refused: the dialog stays open, nothing is kept.
        assert "longer than" in state.rename_error and state.rename is not None
        assert len(proj.history()) == before and names() == []
        # Cancelled then, it is kept with its default name.
        answers.append(1)
        draw(panel, proj, node_id)
        add("Lamp")
        assert state.rename is None
        # Left empty, it keeps its default name.
        add("")
        assert names() == ["Light Template 1", "Lamp", "Light Template 3"]
        assert len(proj.history()) == before + 3
        # One undo takes the favourite with its name.
        assert proj.undo() and names() == ["Light Template 1", "Lamp"]
        assert proj.undo() and names() == ["Light Template 1"]


def test_parameter_edits_go_through_the_panel_rules(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    proj.smarttouch_add_control(node_id, ROOT, 1, 1)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        clicks.click("##control1011")
        draw(panel, proj, node_id, frames=2)
        assert clicks.on_change is not None
        device = current(proj, node_id)
        instance = proj.smarttouch(node_id)["homepages"][0]["controls"][0]["instance"]
        before = proj.cursor
        # Two columns overlap the control beside it: refused, with the reason.
        clicks.on_change(device, f"{instance}_P-8_R-8", "1")
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        assert "overlaps" in state.error
        assert proj.cursor == before
        clicks.on_change(device, f"{instance}_P-5_R-5", "Lamp")
        assert state.error == ""
        assert proj.cursor == before + 1
    assert proj.smarttouch(node_id)["homepages"][0]["controls"][0]["name"] == "Lamp"


def test_item_parameters_are_shown_and_cached(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    room = proj.smarttouch_add_room(node_id)
    page = proj.smarttouch_item_parameters(node_id, ROOT)
    control = proj.smarttouch_item_parameters(node_id, 1011)
    assert proj.smarttouch_item_parameters(node_id, ROOT) is page
    instance = proj.smarttouch(node_id)["homepages"][0]["controls"][0]["instance"]
    page_refs = [p.ref_id for _path, p in parameter_rows(page)]
    control_refs = [p.ref_id for _path, p in parameter_rows(control)]
    assert page_refs and control_refs
    assert not any(r.startswith(instance) for r in page_refs)
    assert all(r.startswith(f"{instance}_") for r in control_refs)
    # The page's own FunctionCode is read-only, the others keep their access.
    rows = {p.label: p.access for _path, p in parameter_rows(page)}
    assert rows["Application"] == Access.READ
    assert all(not b.hidden for b in blocks(control))
    assert parameter_rows(proj.smarttouch_item_parameters(node_id, room))
    assert parameter_rows(proj.smarttouch_channel_parameters(node_id, 4400))
    with pytest.raises(ValueError, match="no settings 3000"):
        proj.smarttouch_channel_parameters(node_id, 3000)
    with pytest.raises(ValueError, match="No page, room"):
        proj.smarttouch_item_parameters(node_id, 4711)
    proj.smarttouch_rename(node_id, 1011, "Lamp")
    assert proj.smarttouch_item_parameters(node_id, ROOT) is not page


def test_real_panel_parameters_unhide_the_hidden_blocks(smarttouch7, monkeypatch):
    proj, node_id = smarttouch7
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 4, 0)
    room = proj.smarttouch_add_room(node_id)
    proj.smarttouch_add_logic_function(node_id)
    device = current(proj, node_id)
    tab = next(
        n for n in device.get_ui() if isinstance(n, UiTab) and n.number == str(ROOT)
    )
    assert all(b.hidden for b in blocks(tab.children))
    for item in (ROOT, 1011, room, 3000 + 1, 5100):
        if item == 3001:
            proj.smarttouch_add_floor(node_id)
        nodes = proj.smarttouch_item_parameters(node_id, item)
        assert nodes and all(not b.hidden for b in blocks(nodes)), item
        rows = parameter_rows(nodes)
        assert rows, item
        functions = [p for _path, p in rows if p.label == "Application"]
        # The control type of a page, room, floor or control stays as it is; a logic
        # function's type is chosen there.
        expected = Access.READ_WRITE if item == 5100 else Access.READ
        assert [p.access for p in functions] == [expected], item
    for channel in (4400, 4300, 4200, 5010, 5020, 5200):
        nodes = proj.smarttouch_channel_parameters(node_id, channel)
        assert parameter_rows(nodes) and all(not b.hidden for b in blocks(nodes))
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        clicks.click("##control1011")
        draw(panel, proj, node_id, frames=2)
    assert clicks.trees[-1] is proj.smarttouch_item_parameters(node_id, 1011)
    assert {"##control1011", "##cell2"} <= set(clicks.drawn)


@pytest.fixture
def english_afterwards() -> Iterator[None]:
    yield
    set_locale("en")


_SAMPLES: dict[str, dict[str, str | int]] = {
    "name_too_long": {"name": "Küche", "limit": 36},
    "off_grid": {"position": 16},
    "does_not_fit": {"columns": 2, "rows": 1, "position": 3},
    "overlaps": {"name": "Licht"},
    "too_wide": {"name": "Licht", "columns": 4},
    "no_link_target": {"page": "10200"},
    "minimum_above_maximum": {"parameter": "Minimum"},
    "no_size": {"name": "Licht", "columns": 3, "rows": 2},
    "page_columns": {"limit": 2},
    "layout_locked": {},
    "prerequisite": {"name": "RTC 1"},
    "controls": {"limit": 30},
    "homepages": {"limit": 10},
    "room_pages": {"limit": 3},
    "floor_rooms": {"limit": 15},
    "page_controls": {"limit": 16},
    "page_channels": {},
    "modules": {"channel": 5200},
}


@pytest.mark.usefixtures("english_afterwards")
def test_refusals_are_worded_in_the_language_of_the_interface():
    assert set(_SAMPLES) == set(SmartTouchError.MESSAGES)
    set_locale("de")
    for key, values in _SAMPLES.items():
        refused = SmartTouchError(key, **values)
        text = error_text(refused)
        assert text != str(refused) and "{" not in text, key
    assert error_text(SmartTouchError("name_too_long", name="Küche", limit=36)) == (
        "Der Name „Küche“ ist länger als 36 Bytes."
    )
    assert error_text(SmartTouchError("modules", channel=5200)) == (
        M.SMARTTOUCH_LIMIT_REACHED
    )
    assert error_text(ValueError("plain")) == "plain"
    set_locale("en")
    assert error_text(SmartTouchError("too_wide", name="Licht", columns=1)) == (
        "The control “Licht” cannot be 1 column wide."
    )


@pytest.mark.usefixtures("english_afterwards")
def test_panel_shows_refusals_in_the_language_of_the_interface(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    proj.smarttouch_add_control(node_id, ROOT, 1, 1)
    set_locale("de")
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        clicks.click("##control1011")
        draw(panel, proj, node_id, frames=2)
        assert clicks.on_change is not None
        instance = proj.smarttouch(node_id)["homepages"][0]["controls"][0]["instance"]
        clicks.on_change(current(proj, node_id), f"{instance}_P-8_R-8", "1")
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        assert (
            state.error
            == "Der Platz überschneidet sich mit dem Bedienelement „Switch“."
        )


@pytest.mark.usefixtures("english_afterwards")
def test_panel_shows_a_failed_change_as_a_refusal(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)

    def fail(error: Exception) -> Callable[..., object]:
        def run(*_args: object) -> object:
            raise error

        return run

    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        monkeypatch.setattr(proj, "smarttouch_repair", fail(RuntimeError("broken")))
        clicks.click(S.SMARTTOUCH_BTN_REPAIR)
        draw(panel, proj, node_id)
        assert state.error == "The change could not be made: broken"
        set_locale("de")
        monkeypatch.setattr(proj, "smarttouch_repair", fail(StopIteration()))
        clicks.click(S.SMARTTOUCH_BTN_REPAIR)
        draw(panel, proj, node_id)
        assert state.error == (
            "Die Änderung konnte nicht vorgenommen werden: StopIteration"
        )


# -- the toolbar -------------------------------------------------------------------------------


class FileDialog:
    """A file dialog answered at once with ``result``; records how it was opened."""

    def __init__(self, result: Any, opened: list[tuple[Any, ...]]) -> None:
        self._result = result
        self._opened = opened

    def __call__(self, title: str, **kwargs: Any) -> FileDialog:
        self._opened.append((title, kwargs.get("default_path"), kwargs.get("filters")))
        return self

    def ready(self, timeout: int = 0) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> Any:
        return self._result


TOOLBAR = (
    S.SMARTTOUCH_BTN_IMPORT_PROJECT,
    S.SMARTTOUCH_BTN_EXPORT_PROJECT,
    S.SMARTTOUCH_BTN_EXPORT_PID,
    S.SMARTTOUCH_BTN_IMPORT_BUILDING,
    S.SMARTTOUCH_BTN_REPAIR,
    S.SMARTTOUCH_BTN_CLEAR_ALL,
    S.CONTEXT_COPY,
    S.CONTEXT_CUT,
    S.CONTEXT_PASTE,
    S.SMARTTOUCH_DELETE_BUTTON,
    S.SMARTTOUCH_BTN_ADD_FAVOURITE,
)


def test_toolbar_says_why_a_button_is_off(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    with imgui_context(width=420):
        draw(panel, proj, node_id)
    assert [label for label in clicks.drawn if label in TOOLBAR][
        : len(TOOLBAR)
    ] == list(TOOLBAR)
    why = dict(clicks.why)
    assert why[S.SMARTTOUCH_BTN_IMPORT_BUILDING] == S.SMARTTOUCH_NO_BUILDING
    assert why[S.CONTEXT_PASTE] == S.SMARTTOUCH_NOTHING_TO_PASTE
    # The main homepage is selected: it is neither copied, cut nor deleted.
    assert why[S.CONTEXT_COPY] == why[S.CONTEXT_CUT] == ""
    assert why[S.SMARTTOUCH_BTN_ADD_FAVOURITE] == ""
    assert why[S.SMARTTOUCH_BTN_REPAIR] is None


def test_copy_paste_and_cut_through_the_toolbar_and_the_grid(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    page = proj.smarttouch_add_page(node_id)
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()

    def controls(page_index: int) -> list[tuple[str, int]]:
        return [
            (c["name"], c["position"])
            for c in proj.smarttouch(node_id)["homepages"][page_index]["controls"]
        ]

    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        clicks.click("##control1011")
        draw(panel, proj, node_id)
        clicks.click(S.CONTEXT_COPY)
        draw(panel, proj, node_id)
        assert state.clipboard == (1011, False)
        assert state.place == ("paste", 1011) and state.control is None
        clicks.click("##cell8")
        draw(panel, proj, node_id)
        assert controls(0) == [("Light", 0), ("Light", 8)]
        # Copied, it can be pasted again; on another page too.
        state.selected = ("item", page)
        draw(panel, proj, node_id)
        clicks.click("##cell1")
        draw(panel, proj, node_id)
        assert controls(1) == [("Light", 1)]
        # Cut: pasted once, then the clipboard is empty.
        state.selected = ("item", ROOT)
        draw(panel, proj, node_id)
        clicks.click("##control1012")
        draw(panel, proj, node_id)
        clicks.click(S.CONTEXT_CUT)
        draw(panel, proj, node_id)
        state.selected = ("item", page)
        draw(panel, proj, node_id)
        clicks.click("##cell3")
        draw(panel, proj, node_id)
        assert controls(0) == [("Light", 0)]
        assert controls(1) == [("Light", 1), ("Light", 3)]
        assert state.clipboard is None and state.place is None
        # A page is pasted into the selected room or the start pages.
        clicks.why.clear()
        clicks.click(S.CONTEXT_COPY)
        draw(panel, proj, node_id)
        assert state.clipboard == (page, False)
        clicks.click(S.CONTEXT_PASTE)
        draw(panel, proj, node_id, frames=2)
        homepages = proj.smarttouch(node_id)["homepages"]
        assert [p["name"] for p in homepages] == [
            "Homepage",
            "Homepage 1",
            "Homepage 1",
        ]
        assert state.selected == ("item", homepages[2]["id"])
        assert controls(2) == [("Light", 1), ("Light", 3)]


def test_files_through_the_file_dialogs(synthetic, monkeypatch, tmp_path):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_room(node_id, name="Bath")
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    opened: list[tuple[Any, ...]] = []
    project_file = tmp_path / "panel.stpl"
    image_file = tmp_path / "panel.pid"
    monkeypatch.setattr(
        ui.file_dialogs, "save_file", FileDialog(str(project_file), opened)
    )
    monkeypatch.setattr(
        ui.file_dialogs, "open_file", FileDialog([str(project_file)], opened)
    )
    answers: list[int | None] = []
    monkeypatch.setattr(
        ui, "dialog_buttons", lambda *_a, **_k: answers.pop(0) if answers else None
    )
    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        clicks.click(S.SMARTTOUCH_BTN_EXPORT_PROJECT)
        draw(panel, proj, node_id, frames=2)
        assert opened[-1] == (
            S.SMARTTOUCH_BTN_EXPORT_PROJECT,
            "project.stpl",
            [S.SMARTTOUCH_PROJECT_FILTER, "*.stpl"],
        )
        assert project_file.read_bytes() == proj.smarttouch_export_project(node_id)
        monkeypatch.setattr(
            ui.file_dialogs, "save_file", FileDialog(str(image_file), opened)
        )
        clicks.click(S.SMARTTOUCH_BTN_EXPORT_PID)
        draw(panel, proj, node_id, frames=2)
        name, data = proj.smarttouch_pid(node_id)
        assert opened[-1][1] == name == "010101.pid"
        assert image_file.read_bytes() == data
        # The import replaces the panel: the room deleted since comes back.
        proj.smarttouch_delete(node_id, 10000)
        clicks.click(S.SMARTTOUCH_BTN_IMPORT_PROJECT)
        draw(panel, proj, node_id, frames=2)
        assert state.import_data == project_file.read_bytes()
        answers.append(0)
        draw(panel, proj, node_id, frames=2)
        assert state.error == S.SMARTTOUCH_IMPORTED
        assert [r["name"] for r in proj.smarttouch(node_id)["rooms"]] == ["Bath"]


def test_clear_all_asks_first(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_room(node_id, name="Bath")
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    answers: list[int | None] = []
    monkeypatch.setattr(
        ui, "dialog_buttons", lambda *_a, **_k: answers.pop(0) if answers else None
    )
    with imgui_context():
        draw(panel, proj, node_id)
        clicks.click(S.SMARTTOUCH_BTN_CLEAR_ALL)
        draw(panel, proj, node_id, frames=2)
        answers.append(1)
        draw(panel, proj, node_id, frames=2)
        assert proj.smarttouch(node_id)["rooms"] != []
        clicks.click(S.SMARTTOUCH_BTN_CLEAR_ALL)
        draw(panel, proj, node_id, frames=2)
        answers.append(0)
        draw(panel, proj, node_id, frames=2)
        assert proj.smarttouch(node_id)["rooms"] == []
        clicks.click(S.SMARTTOUCH_BTN_REPAIR)
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        assert state.error == S.SMARTTOUCH_NOTHING_TO_REPAIR


def test_favourites_and_the_building_structure(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    building = proj.create_space(None, "Building", "House")
    floor = proj.create_space(building, "Floor", "Ground")
    proj.create_space(floor, "Room", "Kitchen")
    clicks = Clicks(monkeypatch)
    panel = SmartTouchPanel()
    answers: list[int | None] = []
    monkeypatch.setattr(
        ui, "dialog_buttons", lambda *_a, **_k: answers.pop(0) if answers else None
    )
    with imgui_context():
        draw(panel, proj, node_id)
        state = panel._states[node_id]  # pyright: ignore[reportPrivateUsage]
        clicks.click("##control1011")
        draw(panel, proj, node_id)
        clicks.click(S.SMARTTOUCH_BTN_ADD_FAVOURITE)
        draw(panel, proj, node_id, frames=2)
        assert state.rename == (1011, "Light Template 1") and state.new_favourite
        assert state.rename_title == S.SMARTTOUCH_FAVOURITE_TITLE
        assert proj.smarttouch(node_id)["favourites"] == []
        # Cancelled, it is kept with its default name, in one step.
        before = len(proj.history())
        answers.append(1)
        draw(panel, proj, node_id)
        assert len(proj.history()) == before + 1
        favourites = proj.smarttouch(node_id)["favourites"]
        assert [f["name"] for f in favourites] == ["Light Template 1"]
        draw(panel, proj, node_id)
        assert "Light Template 1###favourite1" in clicks.drawn
        # Placed from the drop-down of the page.
        state.control = None

        def favourite(label: str, current: int, items: list[str], *_a: Any) -> Any:
            entry = S.SMARTTOUCH_FAVOURITE_ENTRY.format(name="Light Template 1")
            if label == S.SMARTTOUCH_CONTROL_TYPE and entry in items:
                return True, items.index(entry)
            return False, current

        monkeypatch.setattr(ui, "combo", favourite)
        draw(panel, proj, node_id)
        assert state.place == ("favourite", 1)
        clicks.click("##cell10")
        draw(panel, proj, node_id)
        controls = proj.smarttouch(node_id)["homepages"][0]["controls"]
        assert [(c["name"], c["position"]) for c in controls] == [
            ("Light", 0),
            ("Light Template 1", 10),
        ]
        state.selected = ("favourite", 1)
        draw(panel, proj, node_id)
        clicks.click(S.SMARTTOUCH_DELETE_BUTTON)
        draw(panel, proj, node_id, frames=2)
        assert proj.smarttouch(node_id)["favourites"] == []
        assert state.selected == ("item", ROOT)
        # The building structure: every floor and room is chosen at first.
        clicks.click(S.SMARTTOUCH_BTN_IMPORT_BUILDING)
        draw(panel, proj, node_id, frames=2)
        assert len(state.chosen) == 2
        answers.append(0)
        draw(panel, proj, node_id, frames=2)
        assert state.error == S.SMARTTOUCH_BUILDING_COUNTS.format(floors=1, rooms=1)
        (built,) = proj.smarttouch(node_id)["floors"]
        assert built["name"] == "Ground"
        assert [r["name"] for r in built["rooms"]] == ["Kitchen"]
