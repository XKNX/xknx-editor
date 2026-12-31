"""Tests for the plugin-parameter panel's display helpers and grouped (tree) rendering.

Points from issue #199: the "Vorgabe" (default) column must show an enum's label, not its raw
number; a long BLOB section must nest under a collapsible tree node per item instead of one flat
table.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import editor_gui.plugins.project.ui.plugin_params_panel as ppp
import pytest
from editor_gui.plugins.project.ui.plugin_params_panel import (
    PluginParamsPanel,
    _default_label,
    _display_type_index,
    _filter_rows,
    _SectionRow,
)
from imgui_bundle import imgui

from xknxeditor.app.plugin_params import (
    PluginParameter,
    PluginSectionView,
    mapping_for,
)

_FIXTURES = Path(__file__).parent / "fixtures"


def _row(**kw: object) -> _SectionRow:
    base: dict[str, object] = {
        "ref_id": "r",
        "label": "L",
        "value": "v",
        "default": "",
        "writable": True,
        "choices": (),
        "group": "",
    }
    base.update(kw)
    return _SectionRow(**base)  # type: ignore[arg-type]


def test_default_label_resolves_enum_token_to_label() -> None:
    row = _row(default="3", choices=(("0", "Off"), ("3", "RGBW Colour")))
    assert _default_label(row) == "RGBW Colour"


def test_default_label_falls_back_for_non_enum_and_empty() -> None:
    assert _default_label(_row(default="42", choices=())) == "42"
    assert _default_label(_row(default="", choices=())) == "-"
    # A default not present in the choice set is shown verbatim, not swallowed.
    assert _default_label(_row(default="9", choices=(("0", "Off"),))) == "9"


def test_filter_rows_carries_group_and_matches_on_it() -> None:
    section = PluginSectionView(
        section="DALI Scenes",
        parameters=[
            PluginParameter(
                ref_id="a",
                name="a",
                label="Value",
                value="20",
                default_value="",
                section="",
                display_order=0,
                writable=True,
                group="[2] Group 'Sauna'",
            ),
            PluginParameter(
                ref_id="b",
                name="b",
                label="Value",
                value="30",
                default_value="",
                section="",
                display_order=0,
                writable=True,
                group="[3] Group 'Voute'",
            ),
        ],
    )
    # The group survives into the render row.
    assert [r.group for r in _filter_rows(section, "")] == [
        "[2] Group 'Sauna'",
        "[3] Group 'Voute'",
    ]
    # Searching a group name keeps only that group's rows (the field label alone never matches).
    matched = _filter_rows(section, "sauna")
    assert [r.group for r in matched] == ["[2] Group 'Sauna'"]


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1024, 768)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _StubDevice:
    node_id = 5
    individual_address = "1.1.5"


def _render(
    panel: PluginParamsPanel,
    rows: list[_SectionRow],
    *,
    open_first: bool = False,
    filtering: bool = False,
) -> None:
    device = _StubDevice()
    for _ in range(2):  # two frames: tree-node open state settles across frames
        imgui.new_frame()
        if imgui.begin("w"):
            if open_first:
                # Force the first tree node open so the child-row render path (the editable
                # widgets nested inside a tree inside a table) is actually exercised.
                imgui.set_next_item_open(True)
            panel._render_standard_table(  # type: ignore[arg-type]
                device, "DALI Scenes", rows, filtering=filtering
            )
        imgui.end()
        imgui.end_frame()


def test_grouped_rows_render_without_error(context: None) -> None:
    # A grouped section (every row carries a group) must render through the tree path; a plain
    # section (no group) through the clipped flat table. Both must not raise against the real
    # imgui table / tree API. The rows include an editable combo and an editable scalar so the
    # widget branches of _render_row run too.
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    grouped = [
        _row(
            ref_id=f"dali_backup:b:scenes:0:leaf:{i}:value",
            label="Value",
            choices=(("0", "Off"), ("1", "On")),
            group="[0] Scene",
            group_key="scenes:0",
        )
        for i in range(3)
    ] + [
        _row(
            ref_id=f"dali_backup:b:scenes:1:leaf:{i}:color",
            label="Colour",
            group="[1] Scene",
            group_key="scenes:1",
        )
        for i in range(3)
    ]
    _render(panel, grouped, open_first=True)
    # While filtering, nodes are force-opened (set_next_item_open) so matches are visible; the
    # child rows must render through that path without error too.
    _render(panel, grouped, filtering=True)
    flat = [
        _row(
            ref_id="p0",
            label="P0",
            writable=False,
            default="3",
            choices=(("3", "RGBW"),),
        ),
        _row(ref_id="p1", label="P1", choices=(("0", "Off"), ("1", "On")), value="1"),
        _row(ref_id="p2", label="P2", value="x"),
    ]
    _render(panel, flat)


@pytest.mark.parametrize("count", [2, 8, 12, 13, 200])
@pytest.mark.parametrize("scale", [1.0, 2.0])
@pytest.mark.parametrize("mode", ["editable", "readonly", "mixed"])
def test_short_sections_expand_and_long_sections_scroll(
    context: None, monkeypatch: pytest.MonkeyPatch, count: int, scale: float, mode: str
) -> None:
    from imgui_bundle.imgui import internal

    style = imgui.get_style()
    style.scale_all_sizes(scale)
    style.font_scale_main = scale
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    rows = [
        _row(
            ref_id=f"p{i}",
            label=f"P{i}",
            choices=(("0", "Off"), ("1", "On")),
            writable=mode == "editable" or (mode == "mixed" and i % 2 == 1),
        )
        for i in range(count)
    ]
    tables: list[tuple[bool, float, float]] = []
    end_table = imgui.end_table

    def record_table() -> None:
        table = internal.get_current_table()
        scrolling = bool(table.flags & imgui.TableFlags_.scroll_y)
        scroll_max = imgui.get_scroll_max_y()
        end_table()
        tables.append((scrolling, table.outer_rect.get_height(), scroll_max))

    monkeypatch.setattr(imgui, "end_table", record_table)
    row_height = 0.0
    natural_height = 0.0
    for _ in range(3):
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Sizing")
        row_height = imgui.get_frame_height() + 2 * style.cell_padding.y
        natural_height = sum(
            (imgui.get_frame_height() if row.writable else imgui.get_text_line_height())
            + 2 * style.cell_padding.y
            for row in rows
        )
        panel._render_standard_table(_StubDevice(), "Section", rows)  # type: ignore[arg-type]
        imgui.end()
        imgui.end_frame()
    scrolling, height, scroll_max = tables[-1]
    assert scrolling is (count > 12)
    if scrolling:
        assert scroll_max > 0
        assert height < count * row_height
    else:
        assert height >= natural_height


def test_display_type_index_defaults_to_triton_6325() -> None:
    assert _display_type_index("6136UP") == 0
    assert _display_type_index("triton-6323") == 1
    assert _display_type_index("triton-6325") == 2
    # Unknown / None fall back to the triton 6325 (index 2).
    assert _display_type_index(None) == 2
    assert _display_type_index("something-else") == 2


def _render_setup(panel: PluginParamsPanel, device: object) -> None:
    for _ in range(2):
        imgui.new_frame()
        if imgui.begin("w"):
            panel._render_triton_setup(device)  # type: ignore[arg-type]
        imgui.end()
        imgui.end_frame()


def test_triton_setup_renders_and_seeds_from_detection(context: None) -> None:
    # The setup area must render without error and pre-select the detected display type.
    panel = PluginParamsPanel(
        _on_edit=lambda *_: None,
        _on_setup_display=lambda *_: None,
        _on_import_prj=lambda *_: None,
        _detect_display_type=lambda _device: "triton-6323",
    )
    device = _StubDevice()
    _render_setup(panel, device)
    assert panel._setup_type_idx[5] == 1


def _render_panel(panel: PluginParamsPanel, device: object) -> None:
    for _ in range(2):
        imgui.new_frame()
        if imgui.begin("w"):
            panel.render(device)  # type: ignore[arg-type]
        imgui.end()
        imgui.end_frame()


class _TritonStub:
    node_id = 5
    individual_address = "1.1.5"
    app = SimpleNamespace(id="app")
    parameter_instance_refs: ClassVar[list[object]] = []


def test_render_shows_setup_only_without_sections(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The setup area replaces the empty-state only for a blob-only triton mapping with no
    # sections; a device with a normal section list renders those instead.
    panel = PluginParamsPanel(
        _on_edit=lambda *_: None, _on_setup_display=lambda *_: None
    )
    calls: list[object] = []
    monkeypatch.setattr(
        panel, "_render_triton_setup", lambda device: calls.append(device)
    )
    mapping = SimpleNamespace(
        blob_reader="triton_lcd", title="LCD Display", provider=""
    )
    monkeypatch.setattr(ppp, "mapping_for_device", lambda _device: mapping)
    device = _TritonStub()

    monkeypatch.setattr(panel, "_sections", lambda _d, _m: [])
    _render_panel(panel, device)
    assert calls and all(c is device for c in calls)

    calls.clear()
    section = PluginSectionView(
        section="Section",
        parameters=[
            PluginParameter(
                ref_id="r",
                name="r",
                label="L",
                value="v",
                default_value="",
                section="",
                display_order=0,
                writable=True,
            )
        ],
    )
    monkeypatch.setattr(panel, "_sections", lambda _d, _m: [section])
    _render_panel(panel, device)
    assert calls == []


def test_native_panel_omits_standard_download_hint(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    mapping = ppp.PluginMapping((), "Native", (), provider="example")
    monkeypatch.setattr(ppp, "mapping_for_device", lambda _: mapping)
    monkeypatch.setattr(panel, "_sections", lambda *_: [PluginSectionView("Section")])
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    monkeypatch.setattr(imgui, "text_disabled", texts.append)
    _render_panel(panel, _TritonStub())
    assert ppp.S.PLUGIN_PARAMS_EDIT_NOTE not in texts
    assert ppp.S.PLUGIN_PARAMS_FILTER_EMPTY not in texts


def test_parameter_filter_has_a_hint_and_can_be_cleared(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import editor_gui.widgets.filter_box as filter_widget

    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    mapping = ppp.PluginMapping((), "PowerTool", (), provider="powertool")
    section = PluginSectionView(
        "Parameters",
        [
            PluginParameter(
                ref_id=name,
                name=name,
                label=name,
                value="",
                default_value="",
                section="Parameters",
                display_order=0,
                writable=True,
            )
            for name in ["LED colour", "Switching"]
        ],
    )
    monkeypatch.setattr(ppp, "mapping_for_device", lambda _: mapping)
    monkeypatch.setattr(panel, "_sections", lambda *_: [section])
    hints: list[str] = []
    rendered: list[list[str]] = []
    input_text = imgui.input_text_with_hint
    search = "LED"
    clear = False

    def type_search(
        widget_id: str, hint: str, text: str, *_flags: int
    ) -> tuple[bool, str]:
        hints.append(hint)
        input_text(widget_id, hint, text)
        return True, search

    monkeypatch.setattr(imgui, "input_text_with_hint", type_search)
    monkeypatch.setattr(filter_widget, "x_button", lambda *_: clear)
    monkeypatch.setattr(
        panel,
        "_render_section",
        lambda _device, _section, rows, **_kwargs: rendered.append(
            [r.label for r in rows]
        ),
    )
    _render_panel(panel, _TritonStub())
    assert hints and all(hint == ppp.S.CONFIGURE_PARAM_FILTER_HINT for hint in hints)
    assert panel._filter == "LED"
    assert rendered[-1] == ["LED colour"]
    clear = True
    _render_panel(panel, _TritonStub())
    assert panel._filter == ""
    assert rendered[-1] == ["LED colour", "Switching"]


def test_native_setup_omits_static_parameter_empty_hint(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    mapping = ppp.PluginMapping((), "Native", (), provider="example")
    monkeypatch.setattr(ppp, "mapping_for_device", lambda _: mapping)
    monkeypatch.setattr(panel, "_sections", lambda *_: [])
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_disabled", texts.append)
    _render_panel(panel, _TritonStub())
    assert ppp.S.PLUGIN_PARAMS_EMPTY not in texts


def test_missing_provider_shows_error_without_crashing(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    mapping = ppp.PluginMapping((), "Unavailable", (), provider="missing")
    monkeypatch.setattr(ppp, "mapping_for_device", lambda _: mapping)
    monkeypatch.setattr(
        panel,
        "_sections",
        lambda device, mapping: ppp.collect_from_device(device, mapping),
    )
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_colored", lambda _, text: texts.append(text))
    _render_panel(panel, _TritonStub())
    assert any("unavailable" in text for text in texts)


def test_triton_actions_row_renders_import_and_export(context: None) -> None:
    # Above a configured display the import/export ".prj" actions stay reachable (the setup area
    # is gone once a config exists), and they render without error.
    panel = PluginParamsPanel(
        _on_edit=lambda *_: None,
        _on_import_prj=lambda *_: None,
        _on_export_prj=lambda *_: None,
    )
    device = _StubDevice()
    for _ in range(2):
        imgui.new_frame()
        if imgui.begin("w"):
            panel._render_triton_actions(device)  # type: ignore[arg-type]
        imgui.end()
        imgui.end_frame()


def test_internal_sections_restore_collapse_after_search(context, monkeypatch):
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    opened = []
    monkeypatch.setattr(imgui, "set_next_item_open", lambda value: opened.append(value))
    monkeypatch.setattr(ppp, "collapsing_header", lambda *_: opened[-1])
    monkeypatch.setattr(panel, "_render_standard_table", lambda *args, **kwargs: None)
    device = _StubDevice()
    panel._render_section(device, "Internal", [_row()], collapsed=True)
    panel._render_section(device, "Internal", [_row()], collapsed=True, filtering=True)
    panel._render_section(device, "Internal", [_row()], collapsed=True)
    assert opened == [False, True, False]


def test_group_identity_and_page_scrolling(context, monkeypatch):
    panel = PluginParamsPanel(_on_edit=lambda *_: None)
    rows = [
        _row(ref_id=f"p{i}", group="Same Label", group_key="one" if i < 15 else "two")
        for i in range(17)
    ]
    nodes = []
    tables = []
    monkeypatch.setattr(
        imgui, "tree_node_ex", lambda label, flags: nodes.append(label) or True
    )
    monkeypatch.setattr(imgui, "tree_pop", lambda: None)
    original = panel._render_standard_table

    def record(device, label, page, **kwargs):
        if all(not row.group for row in page):
            tables.append(len(page))
        return original(device, label, page, **kwargs)

    monkeypatch.setattr(panel, "_render_standard_table", record)
    _render(panel, rows, filtering=True)
    assert set(tables) == {15, 2}
    assert len(set(nodes)) == 2


def test_device_ui_state_survives_readdress_and_resets_on_project_change(
    context, monkeypatch
):
    generation = [1]
    mapping = ppp.PluginMapping((), "Example", (), provider="example")
    panel = PluginParamsPanel(
        lambda *_: None,
        _generation=lambda: generation[0],
        _mapping_for=lambda _: mapping,
        _sections_for=lambda *_: [],
    )
    device = SimpleNamespace(node_id=1, individual_address="")
    other = SimpleNamespace(node_id=2, individual_address="")
    _render_panel(panel, device)
    panel._closed_sections[1] = {"Options"}
    panel._new_name[1, "Sensors"] = "Room"
    panel._setup_type_idx[1] = 2
    _render_panel(panel, other)
    assert 2 not in panel._setup_type_idx
    device.individual_address = "1.2.3"
    _render_panel(panel, device)
    assert panel._closed_sections[1] == {"Options"}
    assert panel._new_name[1, "Sensors"] == "Room"
    assert panel._setup_type_idx[1] == 2
    generation[0] += 1
    _render_panel(panel, device)
    assert (
        not panel._closed_sections and not panel._new_name and not panel._setup_type_idx
    )


def test_edit_buffers_are_device_local_and_external_changes_win(context, monkeypatch):
    panel = PluginParamsPanel(lambda *_: None)
    first = SimpleNamespace(node_id=1, individual_address="")
    second = SimpleNamespace(node_id=2, individual_address="")
    values = []
    panel._edit_buffers[1, "r"] = ("v", "draft")
    original = imgui.input_text_with_hint

    def input_text_with_hint(label, hint, value, flags):
        values.append(value)
        original(label, hint, value, flags)
        return False, value

    monkeypatch.setattr(imgui, "input_text_with_hint", input_text_with_hint)
    for device, value in ((first, "v"), (second, "v"), (first, "updated")):
        imgui.new_frame()
        imgui.begin("Buffers")
        panel._render_standard_table(device, "Options", [_row(value=value)])
        imgui.end()
        imgui.end_frame()
    assert values == ["draft", "v", "updated"]


@pytest.mark.parametrize(
    "app_id",
    [
        "M-00EF_A-DA11-22-A545",
        "M-0048_A-DA11-21-9400",
        "M-0083_A-0153-21-8829-O00EF",
    ],
)
@pytest.mark.parametrize("vendor_blob", [False, True])
def test_e64_panel_retains_header_note_and_program_gate(
    context, monkeypatch, app_id, vendor_blob
):
    from editor_gui.plugins.project.strings import S

    device = SimpleNamespace(
        node_id=5,
        app=SimpleNamespace(id=app_id),
        binary_data=[SimpleNamespace(name="BLOB_PARA", data=b"image")]
        if vendor_blob
        else [],
    )
    labels = []
    programmed = []
    rendered = []
    panel = PluginParamsPanel(
        _on_edit=lambda *_: None,
        _mapping_for=lambda _: SimpleNamespace(
            blob_reader="dali_backup", title="DALI", provider=""
        ),
        _on_program_dca=programmed.append,
    )
    monkeypatch.setattr(imgui, "text_colored", lambda _color, text: labels.append(text))
    monkeypatch.setattr(imgui, "text_wrapped", labels.append)
    monkeypatch.setattr(imgui, "button", lambda label: True)
    monkeypatch.setattr(
        PluginParamsPanel, "_render_e64", lambda self, current: rendered.append(current)
    )
    imgui.new_frame()
    imgui.begin("DCA")
    panel.render(device)
    imgui.end()
    imgui.end_frame()
    assert labels == ["DALI", S.PLUGIN_PARAMS_EDIT_NOTE]
    assert rendered == [device]
    assert programmed == []


_GC16 = ("DaliGC16-Backup-Store", "dali_gc16_backup.dat")
_E64 = ("Dalie64-Backup-Store", "dali_e64pro_backup.dat")
_DCA = ppp.S.PLUGIN_PARAMS_DCA_NOTE
_DALI = ppp.S.PLUGIN_PARAMS_DALI_NOTE.format(tab="DALI (Bus)")
_NORMAL = ppp.S.PLUGIN_PARAMS_EDIT_NOTE


@pytest.mark.parametrize(
    ("app_id", "saved", "note"),
    [
        pytest.param(
            "M-0007_A-6325-10-0000",
            ("TritonLcd-Config", None),
            ppp.S.PLUGIN_PARAMS_LVS_NOTE.format(button="Export LVS Project (.prj)…"),
            id="triton",
        ),
        pytest.param("M-0083_A-0154-40-0000", _GC16, _DALI, id="mdt"),
        pytest.param(
            "M-0083_A-0154-40-0000",
            ("DaliGC16-Backup-Store.1", _GC16[1]),
            _DALI,
            id="mdt-only-channel-2-saved",
        ),
        pytest.param("M-006C_A-C030-40-0000", _GC16, _DALI, id="eelectron"),
        pytest.param("M-0064_A-7313-40-0000", _GC16, _DALI, id="schneider"),
        *(
            pytest.param(
                app_id, _E64, _DCA.format(button="Program DCA State…"), id=name
            )
            for app_id, name in (
                ("M-0083_A-0153-21-8829-O00EF", "mdt-pro64"),
                ("M-0048_A-DA11-21-9400", "theben-p64"),
                ("M-00EF_A-DA11-22-A545", "ipas-e64"),
            )
        ),
        *(
            pytest.param(
                app_id,
                ("BLOB_PARA", None),
                _DCA.format(button="Program DCA State"),
                id=name,
            )
            for app_id, name in (
                ("M-0001_A-9837-10-0000", "siemens-n141-03"),
                ("M-0001_A-9834-10-0000", "siemens-n141-21"),
            )
        ),
        # Without saved DALI data.
        pytest.param("M-0083_A-0154-40-0000", None, _NORMAL, id="mdt-nothing-saved"),
        pytest.param("M-0048_A-DA11-21-9400", None, _NORMAL, id="theben-nothing-saved"),
        pytest.param(
            "M-0001_A-9837-10-0000", None, _NORMAL, id="siemens-nothing-saved"
        ),
        # Only read, so there are no buttons to program them.
        pytest.param("M-0048_A-DA22-21-0000", _GC16, _NORMAL, id="theben-s-read-only"),
        pytest.param(
            "M-0064_A-7313-11-0000", _GC16, _NORMAL, id="schneider-old-read-only"
        ),
        pytest.param("M-0064_A-7311-21-0000", _E64, _NORMAL, id="e64-read-only"),
        pytest.param("M-0083_A-0153-10-297A-O00EF", _E64, _NORMAL, id="pro64-v1"),
        # The others.
        pytest.param(
            "M-0001_A-9A1B-10-0000",
            ("Dali2DcaBinaryData", None),
            _NORMAL,
            id="siemens-dali-2",
        ),
    ],
)
def test_the_note_says_how_the_settings_get_to_the_device(
    context: None,
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    saved: tuple[str, str | None] | None,
    note: str,
) -> None:
    """With the real mapping of each application, in the panel as it is drawn."""
    entries: list[object] = []
    if saved is not None:
        name, file = saved
        data = (_FIXTURES / file).read_bytes() if file is not None else b"saved"
        entries.append(SimpleNamespace(name=name, data=data))
    device = SimpleNamespace(
        node_id=5,
        individual_address="1.1.5",
        app=SimpleNamespace(id=app_id),
        binary_data=entries,
        parameter_instance_refs=[],
    )
    panel = PluginParamsPanel(
        lambda *_: None,
        _mapping_for=lambda current: mapping_for(current.app.id),
        _sections_for=lambda *_: [PluginSectionView("Section")],
    )
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    _render_panel(panel, device)
    notes = {
        text
        for text in texts
        if "normal download" in text or "a download does not send" in text
    }
    assert notes == {note}


def test_version_1_of_the_mdt_pro64_does_not_open_the_e64_workspace(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    device: Any = SimpleNamespace(
        node_id=5,
        app=SimpleNamespace(id="M-0083_A-0153-10-297A-O00EF"),
        binary_data=[],
    )
    workspaces: list[Any] = []
    listed: list[Any] = []
    panel = PluginParamsPanel(
        lambda *_: None,
        _sections_for=lambda current, _mapping: listed.append(current) or [],
    )
    monkeypatch.setattr(
        PluginParamsPanel,
        "_render_e64",
        lambda _self, current: workspaces.append(current),
    )
    _render_panel(panel, device)
    assert listed and not workspaces


def test_a_refused_edit_shows_its_reason_until_an_edit_is_stored(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse = [True]

    def on_edit(_device: object, _ref_id: str, _value: str) -> None:
        if refuse[0]:
            raise ValueError("text longer than 30 characters")

    ref_id = "dali_backup:b:groups:1:description"
    section = PluginSectionView(
        section="DALI Groups",
        parameters=[
            PluginParameter(
                ref_id=ref_id,
                name="d",
                label="Name",
                value="",
                default_value="",
                section="",
                display_order=0,
                writable=True,
                group="[1] Group",
            )
        ],
    )
    panel = PluginParamsPanel(
        on_edit,
        _mapping_for=lambda _: ppp.PluginMapping((), "DALI", ()),
        _sections_for=lambda *_: [section],
    )
    shown: list[str] = []
    text_colored = imgui.text_colored
    monkeypatch.setattr(
        imgui,
        "text_colored",
        lambda color, text: (shown.append(text), text_colored(color, text)),
    )
    device = SimpleNamespace(node_id=1, individual_address="1.1.1")
    row = _row(ref_id=ref_id, label="Name", group="[1] Group")

    panel._edit(device, row, "x" * 31)  # type: ignore[arg-type]
    _render_panel(panel, device)
    assert "[1] Group Name: text longer than 30 characters" in shown

    refuse[0] = False
    shown.clear()
    panel._edit(device, row, "Hall")  # type: ignore[arg-type]
    _render_panel(panel, device)
    assert shown == ["DALI", "DALI"]  # the title of each frame, and no reason


def _type_and_leave(
    ref_id: str, leave: imgui.Key, errors: dict[int, str] | None = None
) -> list[str]:
    """Type into a text row, leave it with ``leave`` and return the values stored. With
    ``errors``, every value is refused and the reasons shown are put into it."""
    stored: list[str] = []
    value = ["v"]

    def on_edit(_device: object, _ref_id: str, new_value: str) -> None:
        if errors is not None:
            raise ValueError("text longer than 30 characters")
        stored.append(new_value)
        value[0] = new_value

    panel = PluginParamsPanel(_on_edit=on_edit)
    io = imgui.get_io()

    def frame(*, focus: bool = False) -> None:
        imgui.new_frame()
        imgui.begin("w")
        if imgui.begin_table("t", 3):
            imgui.table_next_row()
            imgui.table_next_column()
            if focus:
                imgui.set_keyboard_focus_here()
            panel._render_row(_StubDevice(), _row(ref_id=ref_id, value=value[0]))  # type: ignore[arg-type]
            imgui.end_table()
        imgui.input_text("##next", "", 0)  # somewhere for Tab to go
        imgui.end()
        imgui.end_frame()

    frame()
    frame(focus=True)
    frame()  # the field is active from the frame after the focus request
    io.add_input_character(ord("x"))
    frame()
    io.add_key_event(leave, True)
    frame()
    io.add_key_event(leave, False)
    frame()  # Tab reports the deactivation one frame after the key
    frame()
    if errors is not None:
        errors.update(panel._edit_errors)
    return stored


def test_a_text_row_is_stored_when_left_with_tab(context: None) -> None:
    # A row stores nothing while typing; leaving it with Tab stores what was typed once, as
    # Enter would. The same for a row of the plug-in's own data.
    assert _type_and_leave("p", imgui.Key.tab) == ["x"]
    assert _type_and_leave("siemens_blob:a", imgui.Key.tab) == ["x"]


def test_escape_gives_up_the_typing_in_a_text_row(context: None) -> None:
    # Escape puts the text back, and nothing is stored: neither what was typed nor the
    # original again.
    assert _type_and_leave("p", imgui.Key.escape) == []
    assert _type_and_leave("siemens_blob:a", imgui.Key.escape) == []


def test_a_refused_text_left_with_tab_shows_its_reason(context: None) -> None:
    # Left with Tab, the typing goes the same way as on Enter: a refused value is not stored
    # and its reason is shown.
    errors: dict[int, str] = {}
    assert _type_and_leave("p", imgui.Key.tab, errors) == []
    assert errors == {_StubDevice.node_id: "L: text longer than 30 characters"}
