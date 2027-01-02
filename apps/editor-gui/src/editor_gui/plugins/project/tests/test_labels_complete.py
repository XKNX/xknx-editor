"""Tools > Labels: devices without a name show what the list shows, one distribution board is found
by its place, and the legend has a heading of its own."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.device import Device

_CSV, _SHEET, _LEGEND = 0, 1, 2


class _Project:
    def __init__(self) -> None:
        self.name = "Haus Müller & Söhne"
        self.generation = 0
        self.devices = [
            Device(1, "Küchenlicht", None, "1.1.1", product_name="Schaltaktor"),
            Device(2, "", None, "1.1.2", product_name="Glastaster"),
            Device(3, "", None, "1.1.3"),
        ]
        self.products = {1: "Schaltaktor", 2: "Glastaster", 3: ""}
        self.places = {
            1: "Süd / EG / Flur / UV Übergabe",
            2: "Süd / OG / Bad",
            3: "Nord / EG / Flur / UV Übergabe",
        }

    def info(self, node_id: int) -> Any:
        return SimpleNamespace(
            product_name=self.products[node_id],
            order_number=f"ORD-{node_id}",
            manufacturer_name="MDT",
            description="",
            hardware_name="",
            serial_number="",
        )

    def panel(self) -> ToolsPanel:
        def unused(*_args: Any) -> Any:
            raise AssertionError("not called")

        return ToolsPanel(
            get_devices=lambda: self.devices,
            get_device_info=self.info,
            is_open=lambda: True,
            on_extended_copy=unused,
            on_shift_addresses=unused,
            on_navigate=unused,
            on_replace_device=unused,
            get_space_path=lambda node: self.places.get(node, ""),
            get_device_gas=lambda _d: [],
            get_group_addresses=list,
            get_group_address_style=unused,
            on_shift_group_addresses=unused,
            on_diff_projects=unused,
            get_project_generation=lambda: self.generation,
            get_project_name=lambda: self.name,
        )


@pytest.fixture
def project() -> _Project:
    return _Project()


@pytest.fixture(autouse=True)
def _no_dialog(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    chosen = SimpleNamespace(ready=lambda: True, result=lambda: "/labels")
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_a: chosen)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io_ = imgui.get_io()
    io_.display_size = imgui.ImVec2(1200, 900)
    io_.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _export(panel: ToolsPanel, project: _Project, mode: int, fields: set[str]) -> str:
    panel._label_mode = mode
    panel._label_fields = fields
    written: list[str] = []
    panel._write_label_table = lambda _path, table: written.append(table)
    panel._write_label_page = lambda _path, content, _sheet: written.append(content)
    panel._start_label_export(project.devices)
    panel._files.poll()
    return written[0]


def _csv_rows(content: str) -> list[list[str]]:
    text = content.removeprefix("\ufeff")
    dialect = csv.Sniffer().sniff(text, ";,\t")
    return list(csv.reader(io.StringIO(text), dialect))[1:]


@pytest.mark.parametrize("mode", [_SHEET, _LEGEND])
def test_a_device_without_a_name_is_printed_as_the_list_shows_it(
    project: _Project, mode: int
) -> None:
    page = _export(project.panel(), project, mode, {"ia", "name"})
    for text in ("Küchenlicht", "Glastaster", "?  ·  ORD-3"):
        assert f">{text}<" in page
    # One the user named shows only its name.
    assert "Schaltaktor" not in page


def test_a_device_without_a_name_is_in_the_csv_file_as_the_list_shows_it(
    project: _Project,
) -> None:
    content = _export(project.panel(), project, _CSV, {"ia", "name", "product"})
    assert _csv_rows(content) == [
        ["1.1.1", "Küchenlicht", "Schaltaktor"],
        ["1.1.2", "Glastaster", "Glastaster"],
        ["1.1.3", "?  ·  ORD-3", ""],
    ]


@pytest.mark.parametrize("mode", [_SHEET, _LEGEND])
def test_the_product_is_not_printed_beside_a_name_that_shows_it(
    project: _Project, mode: int
) -> None:
    page = _export(project.panel(), project, mode, {"ia", "name", "product"})
    assert page.count("Glastaster") == 1
    assert "Schaltaktor" in page
    # Without the name, the product is all there is.
    page = _export(project.panel(), project, mode, {"ia", "product"})
    assert page.count("Glastaster") == 1


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(
    ("typed", "found"),
    [
        ("", [1, 2, 3]),
        ("übergabe", [1, 3]),
        ("uv SÜD", [1]),  # each word anywhere
        ("nord 1.1.3", [3]),
        ("glastaster bad", [2]),
        ("süd nord", []),
    ],
)
def test_the_filter_finds_devices_by_their_place(
    project: _Project, monkeypatch: pytest.MonkeyPatch, typed: str, found: list[int]
) -> None:
    monkeypatch.setattr(tools, "filter_box", lambda *_a: typed)
    panel = project.panel()
    shown = panel._filtered_with_places(project.devices)
    assert [d.node_id for d in shown] == found


def _draw_labels(panel: ToolsPanel) -> None:
    imgui.new_frame()
    imgui.set_next_window_size(imgui.ImVec2(900, 800))
    imgui.begin("Tools")
    panel._render_labels_tab()
    imgui.end()
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_all_then_checks_the_devices_of_one_board(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools, "filter_box", lambda *_a: "nord übergabe")
    real = imgui.button
    monkeypatch.setattr(
        tools.imgui,
        "button",
        lambda text, *args: (
            text == f"{S.TOOLS_SELECT_ALL}##devices_all" or real(text, *args)
        ),
    )
    panel = project.panel()
    _draw_labels(panel)
    assert panel._selected_nodes == {3}


def test_the_legend_is_headed_with_the_name_of_the_project(project: _Project) -> None:
    page = _export(project.panel(), project, _LEGEND, {"ia"})
    heading = f"{S.TOOLS_LABELS_LEGEND_TITLE}: Haus Müller &amp; Söhne"
    assert f"<h1>{heading}</h1>" in page
    project.name = ""
    page = _export(project.panel(), project, _LEGEND, {"ia"})
    assert f"<h1>{S.TOOLS_LABELS_LEGEND_TITLE}</h1>" in page


def test_the_heading_is_in_the_language_of_the_window(project: _Project) -> None:
    before = get_locale()
    set_locale("de")
    try:
        page = _export(project.panel(), project, _LEGEND, {"ia"})
        labels = _export(project.panel(), project, _SHEET, {"ia"})
    finally:
        set_locale(before)
    assert "<h1>KNX-Legende: " in page
    assert "<title>KNX-Etiketten: " in labels
    assert "KNX Labels" not in labels


@pytest.mark.usefixtures("context")
def test_the_heading_can_be_changed_until_another_project_is_open(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    typed: list[str] = ["Verteiler <EG>"]

    def input_text(label: str, value: str, *_args: Any) -> tuple[bool, str]:
        assert label == "##legend_heading"
        shown.append(value)
        return (True, typed.pop()) if typed else (False, value)

    monkeypatch.setattr(tools.imgui, "input_text", input_text)
    panel = project.panel()
    panel._label_mode = _LEGEND
    _draw_labels(panel)
    _draw_labels(panel)
    usual = f"{S.TOOLS_LABELS_LEGEND_TITLE}: {project.name}"
    assert shown == [usual, "Verteiler <EG>"]
    page = _export(panel, project, _LEGEND, {"ia"})
    assert "<h1>Verteiler &lt;EG&gt;</h1>" in page

    # Emptied: a legend without a heading.
    typed.append("")
    _draw_labels(panel)
    assert "<h1>" not in _export(panel, project, _LEGEND, {"ia"})

    # The usual one typed again follows the name of the project.
    typed.append(usual)
    _draw_labels(panel)
    project.name = "Haus Meier"
    assert ": Haus Meier</h1>" in _export(panel, project, _LEGEND, {"ia"})

    panel._legend_heading = "Verteiler <EG>"
    project.generation += 1
    panel._follow_project()
    assert ": Haus Meier</h1>" in _export(panel, project, _LEGEND, {"ia"})


def test_the_place_of_a_device_names_every_level() -> None:
    def space(name: str, kind: str, devices: list[int], *children: Any) -> Any:
        return SimpleNamespace(
            name=name,
            space_type=kind,
            devices=[SimpleNamespace(id=i) for i in devices],
            children=list(children),
        )

    board = space("", "DistributionBoard", [3])
    tree = [
        space("Süd", "Building", [1], space("EG", "Floor", [2], board)),
        space("Nord", "Building", [2]),
    ]
    trees = [tree]
    plugin: Any = SimpleNamespace(
        _places=None,
        _api=SimpleNamespace(project=SimpleNamespace(get_space_tree=lambda: trees[0])),
    )
    before = get_locale()
    try:
        set_locale("en")
        places = ProjectPlugin._device_places(plugin)
        # An unnamed board is named by its type, and the first place of a device counts.
        assert places == {
            1: "Süd",
            2: "Süd / EG",
            3: "Süd / EG / Cabinet",
        }
        assert ProjectPlugin._device_places(plugin) is places  # not worked out again
        set_locale("de")
        assert ProjectPlugin._device_places(plugin)[3] != places[3]
        trees[0] = [space("Neu", "Building", [1])]
        assert ProjectPlugin._device_places(plugin) == {1: "Neu"}
    finally:
        set_locale(before)
