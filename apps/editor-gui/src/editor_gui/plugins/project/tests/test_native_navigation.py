"""Provider sections retain selection identities across edits and narrow layouts."""

from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugin_params import PluginParameter, PluginSectionView
from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel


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
