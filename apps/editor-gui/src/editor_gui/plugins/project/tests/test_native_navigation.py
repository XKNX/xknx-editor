"""Provider sections retain selection identities across edits and narrow layouts."""

from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel
from xknxeditor.app.plugin_params import PluginParameter, PluginSectionView


@pytest.mark.parametrize("width", [380, 1000])
def test_tree_and_properties_render_with_stable_selection(width):
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(width + 20, 620)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    edits = []
    panel = PluginParamsPanel(lambda *args: edits.append(args))
    device = SimpleNamespace(node_id=1)
    row = PluginParameter("value", "value", "Value", "7", "7", "Page", 0, True)
    sections = [
        PluginSectionView("Pages", key="root"),
        PluginSectionView("Page", [row], key="page", parent_key="root"),
        PluginSectionView("Control", key="control", parent_key="page"),
    ]
    panel._selected_section[1] = "page"
    try:
        for frame in range(3):
            if frame == 1:
                sections[1].section = "Renamed"
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(width, 600))
            imgui.begin("Configuration")
            panel._render_navigation(device, sections, "")
            imgui.end()
            imgui.end_frame()
            assert panel._selected_section[1] == "page"
        assert not edits
    finally:
        imgui.destroy_context(context)


def test_properties_show_every_row_of_a_long_section():
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1020, 620)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    panel = PluginParamsPanel(lambda *args: None)
    rows = [
        PluginParameter(
            f"r{n}", f"r{n}", f"Row {n}", "", "", "Page", n, True, hint="1/2/3"
        )
        for n in range(20)
    ]
    sections = [
        PluginSectionView("Pages", key="root"),
        PluginSectionView("Page", rows, key="page", parent_key="root"),
    ]
    panel._selected_section[1] = "page"
    drawn: list[str] = []
    render_row = panel._render_row
    panel._render_row = lambda device, row, **kwargs: (  # type: ignore[method-assign]
        drawn.append(row.label),
        render_row(device, row, **kwargs),
    )
    try:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 600))
        imgui.begin("Configuration")
        panel._render_navigation(SimpleNamespace(node_id=1), sections, "")
        imgui.end()
        imgui.end_frame()
        assert drawn == [f"Row {n}" for n in range(20)]
    finally:
        imgui.destroy_context(context)


def test_two_line_values_keep_their_lines_and_titles_show_one(monkeypatch):
    from editor_gui.plugins.project.ui import plugin_params_panel as module

    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1020, 620)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    headers: list[str] = []
    header = module.collapsing_header
    monkeypatch.setattr(
        module,
        "collapsing_header",
        lambda label, *args: headers.append(label) or header(label, *args),
    )
    texts: list[str] = []
    multiline = imgui.input_text_multiline
    monkeypatch.setattr(
        imgui,
        "input_text_multiline",
        lambda label, text, *args: texts.append(text) or multiline(label, text, *args),
    )
    name = "Button 2\n(Control page)"
    row = PluginParameter("@name", "@name", "Name", name, name, "Page", 0, True)
    sections = [
        PluginSectionView("Pages", key="root"),
        PluginSectionView(name, [row], key="page", parent_key="root"),
    ]
    panel = PluginParamsPanel(lambda *args: None)
    panel._selected_section[1] = "page"
    try:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 600))
        imgui.begin("Configuration")
        panel._render_navigation(SimpleNamespace(node_id=1), sections, "")
        imgui.end()
        imgui.end_frame()
        assert headers == ["Button 2 (Control page)  (1)"]
        assert texts == [name]
    finally:
        imgui.destroy_context(context)


def test_selection_is_scoped_to_project_generation():
    generation = [1]
    panel = PluginParamsPanel(lambda *args: None, _generation=lambda: generation[0])
    panel._sync_project()
    panel._selected_section[1] = "page"
    generation[0] += 1
    panel._sync_project()
    assert not panel._selected_section


def test_section_action_asks_and_runs_once_confirmed(monkeypatch):
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugin_params import PluginAction
    from xknxeditor.app.plugin_providers import PluginConfirmation

    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1020, 620)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    actions = []

    def run(device, edit):
        actions.append(dict(edit))
        if not edit.get("confirm"):
            raise PluginConfirmation("Delete the room?", {**edit, "confirm": True})

    revision = [3]
    panel = PluginParamsPanel(
        lambda *args: None, _on_action=run, _revision=lambda: revision[0]
    )
    device = SimpleNamespace(node_id=1)
    delete = {"action": "delete", "element": 7}
    sections = [
        PluginSectionView("Rooms", key="root"),
        PluginSectionView(
            "Room",
            key="room",
            parent_key="root",
            actions=[PluginAction("Delete", delete)],
        ),
    ]
    panel._selected_section[1] = "room"
    pressed: set[str] = set()
    button = imgui.button

    def press(label, *args):
        return button(label, *args) or label in pressed

    monkeypatch.setattr(imgui, "button", press)

    def frame(*labels):
        pressed.clear()
        pressed.update(labels)
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 600))
        imgui.begin("Configuration")
        panel._render_confirmation(device)
        panel._render_navigation(device, sections, "")
        imgui.end()
        imgui.end_frame()

    try:
        frame("Delete##0")
        assert actions == [delete]
        assert panel._confirmations[1][0].question == "Delete the room?"
        frame(f"{S.BTN_NO}##plugin_confirm_no")
        assert 1 not in panel._confirmations
        assert actions == [delete]
        frame("Delete##0")
        frame(f"{S.BTN_YES}##plugin_confirm_yes")
        assert actions == [delete, delete, {**delete, "confirm": True}]
        assert 1 not in panel._confirmations
        assert 1 not in panel._edit_errors
        # A question of a configuration changed since is not answered any more.
        frame("Delete##0")
        revision[0] += 1
        frame(f"{S.BTN_YES}##plugin_confirm_yes")
        assert actions == [delete, delete, {**delete, "confirm": True}, delete]
        assert 1 not in panel._confirmations
    finally:
        imgui.destroy_context(context)


def test_expand_all_and_collapse_all_open_and_close_every_node(monkeypatch):
    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui import plugin_params_panel

    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1020, 620)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    panel = PluginParamsPanel(lambda *args: None)
    device = SimpleNamespace(node_id=1)
    sections = [
        PluginSectionView("Pages", key="root"),
        PluginSectionView("Page", key="page", parent_key="root"),
        PluginSectionView("Control", key="control", parent_key="page"),
        PluginSectionView("Item", key="item", parent_key="control"),
    ]
    opened: dict[str, bool] = {}
    tree_node = plugin_params_panel.tree_node

    def record(label, flags=0):
        result = tree_node(label, flags)
        opened[label.split("##")[1].split(":")[0]] = result
        return result

    monkeypatch.setattr(plugin_params_panel, "tree_node", record)
    pressed: set[str] = set()
    button = imgui.button
    monkeypatch.setattr(
        imgui, "button", lambda label, *a: button(label, *a) or label in pressed
    )

    def frame(*labels):
        pressed.clear()
        pressed.update(labels)
        opened.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 600))
        imgui.begin("Configuration")
        panel._render_navigation(device, sections, "")
        imgui.end()
        imgui.end_frame()

    try:
        frame()
        assert opened == {"root": True, "page": False}
        frame(S.PLUGIN_PARAMS_EXPAND_ALL)
        frame()
        assert opened == {"root": True, "page": True, "control": True, "item": True}
        frame(S.PLUGIN_PARAMS_COLLAPSE_ALL)
        frame()
        assert opened == {"root": False}
        frame()
        assert opened == {"root": False}
    finally:
        imgui.destroy_context(context)


class _Dialog:
    def __init__(self, result):
        self._result = result

    def ready(self, timeout=0):
        return True

    def kill(self):
        return True

    def result(self):
        return self._result


def test_file_actions_open_a_file_for_the_edit_and_save_theirs(monkeypatch, tmp_path):
    from editor_gui import file_dialogs
    from xknxeditor.app.plugin_params import PluginAction

    actions = []
    panel = PluginParamsPanel(
        lambda *args: None, _on_action=lambda device, edit: actions.append(dict(edit))
    )
    device = SimpleNamespace(node_id=1)
    source = tmp_path / "Logo.bmp"
    source.write_bytes(b"BM picture")
    asked = []

    def open_file(title, default_path="", filters=None, options=None):
        asked.append((title, filters))
        return _Dialog([str(source)])

    monkeypatch.setattr(file_dialogs, "open_file", open_file)
    add = PluginAction("Add…", {"action": "add"}, open_filters=("Pictures", "*.bmp"))
    panel._press(device, add)
    assert asked == [("Add…", ["Pictures", "*.bmp"])] and not actions
    panel._poll_files()
    assert actions == [{"action": "add", "file": "Logo.bmp", "data": b"BM picture"}]

    # A file that cannot be read is reported, nothing runs.
    source.unlink()
    panel._press(device, add)
    panel._poll_files()
    assert len(actions) == 1 and panel._edit_errors[1].startswith("Add…: ")

    target = tmp_path / "out.bmp"
    monkeypatch.setattr(
        file_dialogs, "save_file", lambda *args, **kwargs: _Dialog(str(target))
    )
    panel._press(device, PluginAction("Export…", {}, save=("logo.bmp", b"BM data")))
    panel._poll_files()
    assert target.read_bytes() == b"BM data" and len(actions) == 1

    # A file chosen while another project opens is not imported into it.
    source.write_bytes(b"BM picture")
    generation = [1]
    panel._generation = lambda: generation[0]
    panel._sync_project()
    panel._press(device, add)
    generation[0] = 2
    panel._sync_project()
    panel._poll_files()
    assert len(actions) == 1
