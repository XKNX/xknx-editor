"""The Extended Copy tab of the Tools window, headless: it offers every page and option the group
address style has, previews, asks before a copy that loses something and remembers the options
once a copy is made."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import extended_copy as tab_module
from editor_gui.plugins.project.ui.extended_copy import OnCopied
from editor_gui.plugins.project.ui.tools import ToolsPanel
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    ExtendedCopyOptions,
    Extension,
    General,
    PageOptions,
    RenameOptions,
    SourceKind,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle

_DEVICE = SimpleNamespace(
    node_id=1, name="Dimmer", display_name="Dimmer", individual_address="1.1.1"
)


def _summary(*, lost: bool = False) -> dict[str, Any]:
    return {
        "devices": [
            {
                "copy": 1,
                "source_node_id": 1,
                "individual_address": "1.1.2",
                "name": "Dimmer",
                "description": "",
                "fallback": True,
                "created": True,
            }
        ],
        "group_ranges": [],
        "group_addresses": [
            {
                "copy": 1,
                "source_group_address": "1/1/10",
                "address": None if lost else "1/1/0",
                "name": "Switch",
                "fallback": not lost,
                "created": not lost,
            }
        ],
        "kept_group_addresses": ["0/0/1"],
    }


class _Calls:
    def __init__(self, style: GroupAddressStyle, *, lost: bool = False) -> None:
        self.style = style
        self.lost = lost
        self.copies: list[tuple[list[int], ExtendedCopyOptions, bool]] = []
        self.previews = 0
        self.saved: list[ExtendedCopyOptions] = []
        self.loaded = ExtendedCopyOptions()

    def copy(
        self,
        node_ids: list[int],
        options: ExtendedCopyOptions,
        accept: bool,
        on_copied: OnCopied,
    ) -> None:
        self.copies.append((node_ids, options, accept))
        on_copied((options.count, []))

    def preview(
        self, _node_ids: list[int], _options: ExtendedCopyOptions
    ) -> tuple[dict[str, Any] | None, list[str]]:
        self.previews += 1
        return _summary(lost=self.lost), []


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _panel(calls: _Calls) -> ToolsPanel:
    def unused(*_args: Any) -> Any:
        raise AssertionError("not called")

    return ToolsPanel(
        get_devices=lambda: [_DEVICE],  # type: ignore[list-item, return-value]
        get_device_info=lambda _n: None,
        is_open=lambda: True,
        on_extended_copy=calls.copy,
        on_shift_addresses=unused,
        on_navigate=unused,
        on_replace_device=unused,
        get_space_path=lambda _n: "",
        get_device_gas=lambda _d: [],
        get_group_addresses=list,
        get_group_address_style=lambda: calls.style,
        on_shift_group_addresses=unused,
        on_diff_projects=unused,
        on_extended_copy_preview=calls.preview,
        get_segment_choices=lambda: [(5, "1.2 Target")],
        load_copy_options=lambda _kind: calls.loaded,
        save_copy_options=calls.saved.append,
    )


def _frame(panel: ToolsPanel) -> None:
    imgui.new_frame()
    imgui.begin("Tools")
    panel.render()
    imgui.end()
    imgui.end_frame()


class _Recorded:
    """What the tab draws: its headers (all open), drop-downs and checkboxes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.headers: list[str] = []
        self.combos: dict[str, list[str]] = {}
        self.checkboxes: list[str] = []
        real_combo = tab_module.combo
        real_checkbox = tab_module.checkbox

        def header(label: str, flags: int = 0) -> bool:
            self.headers.append(label)
            return True

        def combo(label: str, current: int, items: list[str]) -> tuple[bool, int]:
            self.combos.setdefault(label, items)
            return real_combo(label, current, items)

        def checkbox(label: str, value: bool, **kwargs: Any) -> tuple[bool, bool]:
            self.checkboxes.append(label)
            return real_checkbox(label, value, **kwargs)

        monkeypatch.setattr(tab_module, "collapsing_header", header)
        monkeypatch.setattr(tab_module, "combo", combo)
        monkeypatch.setattr(tab_module, "checkbox", checkbox)


_ALL_OPEN = ExtendedCopyOptions(
    associations=General.CREATE,
    main_groups=PageOptions(General.CREATE),
    middle_groups=PageOptions(
        General.CREATE, rename=RenameOptions(extension=Extension.SUFFIX)
    ),
    group_addresses=PageOptions(
        General.CREATE,
        rename=RenameOptions(extension=Extension.PREFIX, automatic=True),
    ),
)


@pytest.mark.usefixtures("context")
def test_three_level_offers_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL)
    calls.loaded = _ALL_OPEN
    recorded = _Recorded(monkeypatch)
    _frame(_panel(calls))

    assert recorded.headers == [
        "Areas",
        "Lines",
        "Segments",
        "Devices",
        "Associations",
        "Main Groups",
        "Middle Groups",
        "Group Addresses",
        "Building Parts",
        "Trades",
    ]
    assert recorded.combos["##associations"] == ["Keep", "Create", "Lose"]
    assert recorded.combos["##general"] == ["Keep", "Create"]
    assert recorded.combos["##copy_target"] == [
        "Line of each source device",
        "1.2 Target",
    ]
    assert recorded.combos["##renaming"] == [
        "None",
        "Replace text",
        "Regular expression",
    ]
    assert recorded.combos["##extension"] == ["None", "Prefix", "Suffix"]
    assert recorded.combos["##numbering"] == [
        "A, B, C, …",
        "1, 2, 3, …",
        "1., 2., 3., …",
    ]
    # Fixed only for groups (the first address drop-down shown is the devices').
    assert "Fixed" not in recorded.combos["##address"]
    assert recorded.combos["##copy_kind"][:3] == ["Devices", "Building parts", "Trades"]
    assert {
        "Keep central",
        "Reuse existing main groups",
        "Reuse existing middle groups",
        "Start over in every main group",
        "Start over in every middle group",
    } <= set(recorded.checkboxes)


@pytest.mark.usefixtures("context")
def test_free_style_has_no_main_or_middle_group_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _Calls(GroupAddressStyle.FREE)
    calls.loaded = _ALL_OPEN
    recorded = _Recorded(monkeypatch)
    _frame(_panel(calls))

    assert recorded.headers == [
        "Areas",
        "Lines",
        "Segments",
        "Devices",
        "Associations",
        "Group Addresses",
        "Building Parts",
        "Trades",
    ]
    assert "Start over in every group range" in recorded.checkboxes


@pytest.mark.usefixtures("context")
def test_keep_shows_no_group_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded = _Recorded(monkeypatch)
    _frame(_panel(_Calls(GroupAddressStyle.TWO_LEVEL)))

    assert recorded.headers == [
        "Areas",
        "Lines",
        "Segments",
        "Devices",
        "Associations",
        "Building Parts",
        "Trades",
    ]


@pytest.mark.usefixtures("context")
def test_the_preview_shows_until_the_options_change() -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL)
    panel = _panel(calls)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    _frame(panel)
    tab.selected.add(1)
    tab.make_preview([1])
    _frame(panel)
    assert tab.preview is not None

    tab.options = ExtendedCopyOptions(count=3)
    _frame(panel)
    assert tab.preview is None


@pytest.mark.usefixtures("context")
def test_a_copy_that_loses_something_asks_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL, lost=True)
    panel = _panel(calls)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    _frame(panel)
    tab.selected.add(1)
    tab.options = ExtendedCopyOptions(associations=General.CREATE)

    tab.copy([1])
    assert calls.copies == []
    asked: list[str] = []
    monkeypatch.setattr(
        tab_module,
        "dialog_buttons",
        lambda *labels, **_kwargs: asked.extend(labels) or 0,
    )
    for _ in range(3):
        _frame(panel)

    assert asked[:2] == ["Yes", "No"]
    assert calls.copies == [([1], tab.options, True)]
    assert calls.saved == [tab.options]


@pytest.mark.usefixtures("context")
def test_a_copy_that_creates_everything_runs_at_once() -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL)
    panel = _panel(calls)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    _frame(panel)
    tab.options = ExtendedCopyOptions(count=2, target_id=5)

    tab.copy([1])
    assert panel._status == "Created 2 copies"  # pyright: ignore[reportPrivateUsage]
    assert calls.copies == [([1], tab.options, False)]
    assert calls.saved == [tab.options]


@pytest.mark.usefixtures("context")
def test_the_remembered_options_are_loaded() -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL)
    calls.loaded = ExtendedCopyOptions(
        associations=General.CREATE,
        group_addresses=PageOptions(General.CREATE, AddressOption.APPEND),
    )
    panel = _panel(calls)
    _frame(panel)
    assert panel._copy_tab.options == calls.loaded  # pyright: ignore[reportPrivateUsage]


def _panel_with_sources(calls: _Calls) -> ToolsPanel:
    panel = _panel(calls)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    tab.get_sources = lambda _kind: [(7, "House"), (8, "  Kitchen")]
    tab._get_targets = lambda _kind, _ids: [(7, "House")]  # pyright: ignore[reportPrivateUsage]
    tab._get_level = lambda _kind, _ids: "middle"  # pyright: ignore[reportPrivateUsage]
    return panel


@pytest.mark.usefixtures("context")
def test_building_parts_get_their_pages_and_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL)
    calls.loaded = ExtendedCopyOptions(
        building_parts=PageOptions(rename=RenameOptions(extension=Extension.SUFFIX)),
        function_group_addresses=PageOptions(
            General.CREATE, rename=RenameOptions(extension=Extension.SUFFIX)
        ),
    )
    panel = _panel_with_sources(calls)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    _frame(panel)
    tab.set_kind(SourceKind.BUILDING_PARTS)
    tab.selected.add(8)
    recorded = _Recorded(monkeypatch)
    _frame(panel)

    assert tab.kind is SourceKind.BUILDING_PARTS
    assert recorded.headers == [
        "Areas",
        "Lines",
        "Segments",
        "Devices",
        "Associations",
        "Building Parts",
        "Functions",
        "Group Addresses of Functions",
        "Trades",
    ]
    assert recorded.combos["##copy_target"] == ["Buildings", "House"]
    assert {
        "Start over in every building part",
        "Start over in every function",
        "Keep central",
    } <= set(recorded.checkboxes)
    assert tab.source_ids([]) == [8]
    tab.copy([8])
    assert panel._status == "Created 1 copy"  # pyright: ignore[reportPrivateUsage]
    assert calls.copies[0][1].source is SourceKind.BUILDING_PARTS


@pytest.mark.usefixtures("context")
def test_middle_groups_go_to_a_main_group(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _Calls(GroupAddressStyle.THREE_LEVEL)
    panel = _panel_with_sources(calls)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    _frame(panel)
    tab.set_kind(SourceKind.GROUP_RANGES)
    recorded = _Recorded(monkeypatch)
    _frame(panel)

    assert recorded.headers == ["Middle Groups", "Group Addresses"]
    assert recorded.combos["##copy_target"] == [
        "Main group of each source middle group",
        "House",
    ]
    assert "##general" not in recorded.combos  # created only: no choice
    assert recorded.combos["##copy_kind"][6] == "Main or middle groups"


@pytest.mark.usefixtures("context")
def test_a_new_area_makes_new_lines_and_segments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _Calls(GroupAddressStyle.TWO_LEVEL)
    calls.loaded = ExtendedCopyOptions(areas=PageOptions(General.CREATE))
    panel = _panel(calls)
    _Recorded(monkeypatch)
    _frame(panel)
    tab = panel._copy_tab  # pyright: ignore[reportPrivateUsage]
    assert tab.options.areas.general is General.CREATE
    assert tab.options.effective().lines.general is General.CREATE
