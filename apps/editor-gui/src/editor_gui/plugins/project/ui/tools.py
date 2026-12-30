"""Minimal project tools in one panel (functional, UX kept simple).

Four tabs, each a thin wrapper over existing project services:

- **Extended Copy**: copy devices, building parts, trades, areas, lines, segments, groups or
  group addresses N times with what is in them, their group addresses kept, dropped or created
  anew, numbered and renamed as its options say (:mod:`.extended_copy`), with a preview.
- **Shift Addresses**: shift many addresses by an offset to open gaps or renumber. Two modes:
  device individual addresses (the device octet), or group addresses (the raw value, with
  com-object links preserved via the project's change-address command).
- **Labels**: pick fields and export the devices as CSV, printable Avery label sheets, or a
  full-page legend (HTML). Rendering lives in :mod:`label_render` (pure, unit-tested).
- **Topology Check**: what Project Health finds about missing, duplicate and invalid individual
  addresses, also when these checks are hidden there.

The pure helpers (:func:`shifted_ia`, :func:`shifted_ga`) are unit-tested without imgui.
"""

from __future__ import annotations

import weakref
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.os_open import open_path
from editor_gui.plugins.health.ui import SEVERITY_KIND, row_keys
from editor_gui.plugins.project.loaded_key_text import loaded_key_text
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import label_render
from editor_gui.plugins.project.ui.diff_filter import (
    SIDES,
    DiffFilter,
    Sides,
    change_text,
    entry_name,
)
from editor_gui.plugins.project.ui.extended_copy import ExtendedCopyTab, OnCopy, Preview
from editor_gui.plugins.project.ui.label_settings import OUTPUTS, LabelSettings
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height, radio_button
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.dpi import px, px_vec2
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, checkbox_width, same_line_if_fits
from editor_gui.widgets.spinner import busy_bar, loading
from editor_gui.widgets.tab_request import Tab, TabRequest
from editor_gui.widgets.tables import headers_row
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.text_util import fit_text
from editor_gui.widgets.tree import tree_node
from xknxeditor.app.csv_file import csv_text, write_csv
from xknxeditor.app.device import device_label
from xknxeditor.app.device_info import serial_from_project, serial_text
from xknxeditor.app.plugins.project.bulk_edits import (
    LinkResult,
    address_used_twice,
    shifted_ia,
)
from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyOptions, SourceKind
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.object_meaning import (
    Difference,
    MovedLinks,
    ObjectMeaning,
    differences,
)
from xknxeditor.app.plugins.project.project_diff import (
    DiffEntry,
    DiffJob,
    DiffOutcome,
    DiffResult,
)
from xknxeditor.app.plugins.project.space_text import with_role_name
from xknxeditor.app.word_search import has_words, search_text, search_words
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga
from xknxeditor.proj.core.whole_file import write_whole_text

if TYPE_CHECKING:
    from editor_gui.plugins.project.ui.device_compare import DeviceComparePanel
    from xknxeditor.app.device import ComObject, Device, UnloadedDevice
    from xknxeditor.app.plugins.health.service import Finding
    from xknxeditor.proj.core.service import DeviceInfo


class GroupAddressRow(Protocol):
    """The subset of a project group address the Shift tab needs (id, formatted text, name, raw)."""

    id: int
    address: str  # style-formatted, e.g. "1/2/3"
    name: str
    raw: int  # raw 16-bit value, style-independent


# Labels output modes (index into the radio group and into OUTPUTS).
_MODE_CSV, _MODE_SHEET, _MODE_LEGEND = 0, 1, 2
# The most of the line's width the name of the other project takes in an entry of Project Diff
# (in a narrow window more: it stays readable there).
_DIFF_NAME_SHARE = 0.3


def _help_marker(text: str) -> None:
    """A dimmed ``(?)`` that shows ``text`` as a tooltip on hover."""
    imgui.same_line()
    imgui.text_disabled("(?)")
    if imgui.is_item_hovered():
        imgui.set_tooltip(text)


def _as_typed(value: float) -> float:
    """``value`` as it was typed: a field holds numbers with single precision, 33.9 as
    33.900001525878906."""
    return float(f"{value:.6g}")


def _desc(text: str) -> None:
    """A dimmed, wrapping one-liner describing what a tab is for."""
    imgui.push_text_wrap_pos(0.0)
    imgui.text_disabled(text)
    imgui.pop_text_wrap_pos()
    imgui.spacing()


def _select_all_none(
    list_id: str, shown: set[int], selected: set[int], checked: int | None = None
) -> None:
    """The All and None buttons of a checked list: they check or uncheck the ``shown`` entries
    in ``selected``, each only while that would change something (none shown: both off).
    ``checked``: how many of the shown ones are selected, where the caller knows it."""
    if checked is None:
        checked = len(shown & selected)
    imgui.begin_disabled(checked == len(shown))
    if imgui.button(f"{S.TOOLS_SELECT_ALL}##{list_id}_all"):
        selected |= shown
    imgui.end_disabled()
    imgui.same_line()
    imgui.begin_disabled(not checked)
    if imgui.button(f"{S.TOOLS_SELECT_NONE}##{list_id}_none"):
        selected -= shown
    imgui.end_disabled()


@dataclass
class _ShownAddresses:
    """The group addresses the filter of Shift Addresses leaves, worked out once for each list of
    them (the service returns the same one until something changes) and filter."""

    source: Sequence[GroupAddressRow]
    needle: str
    rows: Sequence[GroupAddressRow]
    ids: set[int]


# How many reasons the summary of a bulk edit lists.
_ERRORS_SHOWN = 5


@dataclass
class _ShiftCounts:
    """What Shift Addresses counts, for one offset and style, until a check mark changes."""

    shown: _ShownAddresses
    offset: int
    style: GroupAddressStyle
    # The selected ones of all, the selected ones shown, and those that can be moved: of all, and
    # of those the filter hides.
    selected: int
    checked: int
    valid: int
    hidden: int
    # The new address another one has or would get, if any: none is moved then.
    taken: str | None


def shifted_ga(raw: int, offset: int, style: GroupAddressStyle) -> str | None:
    """Shift a raw 16-bit group-address value by ``offset``, formatted for ``style``.

    Returns the new address string, or ``None`` when the result leaves the valid 1..65535
    range (0 is reserved). The operation is on the raw value, so it is independent of how the
    address splits into main/middle/sub."""
    new = raw + offset
    if not 1 <= new <= 0xFFFF:
        return None
    return format_ga(new, style)


def match_by_number(
    old_cos: list[ComObject], new_cos: list[ComObject]
) -> list[tuple[ComObject, ComObject | None]]:
    """Pair each old com-object with the new one of the same ``number`` and object size.

    Returns ``(old_co, new_co | None)`` for every old object; ``None`` means no compatible match
    (Replace Device then reports it as unmapped)."""
    by_number: dict[int, ComObject] = {}
    for co in new_cos:
        # The first of a number, as the replacement takes it.
        by_number.setdefault(co.number, co)
    result: list[tuple[ComObject, ComObject | None]] = []
    for co in old_cos:
        candidate = by_number.get(co.number)
        if candidate is not None and (
            not co.object_size
            or not candidate.object_size
            or co.object_size == candidate.object_size
        ):
            result.append((co, candidate))
        else:
            result.append((co, None))
    return result


def _co_label(co: ComObject) -> str:
    """A com-object label that distinguishes channel-siblings: number + name + object function.
    Many devices name every object in a channel the same (e.g. 'G: Schlafzimmer'); the function
    text ('Heizen', 'Status', ...) is what tells them apart."""
    label = f"#{co.number}  {co.name}"
    function = getattr(co, "function_text", "")
    if function and function != co.name:
        label = f"{label}  {function}"
    return label


def _why_not_replace(target: Device | None, template: Device | None) -> str:
    """Why ``target`` cannot be replaced by ``template`` ("" when it can)."""
    if target is None:
        return f"{S.TOOLS_REPLACE_TARGET}: {S.COMPARE_SELECT_DEVICE}"
    if template is None:
        return f"{S.TOOLS_REPLACE_WITH}: {S.COMPARE_SELECT_DEVICE}"
    if target.node_id == template.node_id:
        return M.TOOLS_REPLACE_ITSELF
    return ""


def _moved_text(moved: MovedLinks) -> str:
    """Links that went to a group object that differs, as a line of the result."""
    addresses = ", ".join(moved.group_addresses)
    reason = _differences_text(moved.differences)
    return f"- {moved.old_object}  ->  {moved.new_object}, {addresses}  ({reason})"


def _differences_text(found: Sequence[Difference]) -> str:
    """In what a group object differs from the one it replaces."""
    texts = {
        Difference.DATAPOINT_TYPE: S.TOOLS_REPLACE_OTHER_TYPE,
        Difference.DIRECTION: S.TOOLS_REPLACE_OTHER_DIRECTION,
        Difference.CHANNEL: S.TOOLS_REPLACE_OTHER_CHANNEL,
    }
    return "; ".join(texts[difference] for difference in found)


class ToolsPanel:
    # Shows the element of an entry of Project Diff (None: entries cannot be opened).
    _on_show_compared: Callable[[DiffResult, DiffEntry], None] | None = None
    # The comparison shown, and its filter.
    _diff_result: DiffResult | None = None
    _diff_filter: DiffFilter | None = None

    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        get_device_info: Callable[[int], DeviceInfo | None],
        is_open: Callable[[], bool],
        on_extended_copy: OnCopy,
        on_shift_addresses: Callable[[list[int], int], LinkResult],
        on_navigate: Callable[[int], None],
        on_replace_device: Callable[[int, int], LinkResult],
        get_space_path: Callable[[int], str],
        get_device_gas: Callable[[Device], list[str]],
        get_group_addresses: Callable[[], Sequence[GroupAddressRow]],
        get_group_address_style: Callable[[], GroupAddressStyle],
        on_shift_group_addresses: Callable[[list[int], int], LinkResult],
        on_diff_projects: Callable[[str, str | None], DiffJob],
        compare: DeviceComparePanel | None = None,
        get_project_generation: Callable[[], int] = lambda: 0,
        on_extended_copy_preview: Callable[
            [list[int], ExtendedCopyOptions], tuple[Preview | None, list[str]]
        ] = lambda _ids, _options: (None, []),
        keeps_group_addresses: Callable[
            [list[int], ExtendedCopyOptions], bool
        ] = lambda _ids, _options: False,
        get_segment_choices: Callable[[], list[tuple[int, str]]] = list,
        load_copy_options: Callable[[SourceKind], ExtendedCopyOptions] = lambda kind: (
            ExtendedCopyOptions(source=kind)
        ),
        save_copy_options: Callable[[ExtendedCopyOptions], None] = lambda _o: None,
        get_copy_sources: Callable[[SourceKind], list[tuple[int, str]]] = lambda _k: [],
        get_copy_targets: Callable[
            [SourceKind, list[int]], list[tuple[int, str]]
        ] = lambda _k, _i: [],
        get_copy_level: Callable[[SourceKind, list[int]], str | None] = lambda _k, _i: (
            None
        ),
        get_loaded_key_ids: Callable[[], Collection[int]] = tuple,
        get_unloaded_devices: Callable[[], Sequence[UnloadedDevice]] = tuple,
        get_address_findings: Callable[[], list[Finding] | None] = lambda: None,
        get_project_name: Callable[[], str] = lambda: "",
        get_object_meanings: Callable[[Device], Mapping[str, ObjectMeaning]] = (
            lambda _device: {}
        ),
        get_differing_links: Callable[[], Sequence[MovedLinks]] = tuple,
        get_revision: Callable[[], int] = lambda: 0,
        application_ready: Callable[[Device], bool] = lambda _device: True,
        on_show_compared: Callable[[DiffResult, DiffEntry], None] | None = None,
        load_label_settings: Callable[[], LabelSettings] = LabelSettings,
        save_label_settings: Callable[[LabelSettings], None] = lambda _settings: None,
    ) -> None:
        """``compare`` is the "Compare Devices" tab, after "Replace Device";
        ``get_project_generation`` changes whenever another project is opened or the project
        is closed. The Extended Copy tab previews with ``on_extended_copy_preview``, tells
        beforehand that the copies share group addresses when ``keeps_group_addresses``, offers
        the target lines of ``get_segment_choices`` for devices, the other sources of
        ``get_copy_sources`` with their targets of ``get_copy_targets`` (group ranges by their
        level, ``get_copy_level``) and starts with ``load_copy_options`` of the kind of source,
        keeping them with ``save_copy_options`` once used. ``get_loaded_key_ids`` gives the
        devices (ids) that hold a KNX Secure key of the project, which Replace Device warns
        of, ``get_unloaded_devices`` those without product data, whose addresses Shift Addresses
        counts as in use. ``get_address_findings`` gives what Topology Check shows (see
        ``HealthService.individual_address_findings``), None while that is not known yet.
        ``get_project_name`` gives the name the labels and the legend show in their heading.
        The preview of Replace Device marks the group objects that differ by what
        ``get_object_meanings`` tells, once the applications are loaded (``application_ready``)
        and anew when ``get_revision`` changes; ``get_differing_links`` gives the links the last
        replacement moved to such objects. ``on_show_compared`` shows the element of an entry of
        Project Diff that is in the open project, if it is still there. The Labels tab starts
        with ``load_label_settings`` and keeps every change with ``save_label_settings``."""
        self._copy_tab = ExtendedCopyTab(
            get_style=get_group_address_style,
            get_segments=get_segment_choices,
            on_copy=on_extended_copy,
            show_status=self._show_status,
            on_preview=on_extended_copy_preview,
            keeps_group_addresses=keeps_group_addresses,
            load_options=load_copy_options,
            save_options=save_copy_options,
            get_sources=get_copy_sources,
            get_targets=get_copy_targets,
            get_level=get_copy_level,
        )
        self._compare = compare
        self._get_project_generation = get_project_generation
        self._project_generation = get_project_generation()
        # Show the compare tab on the next frame (asked from a device's context menu).
        # The tab to bring to the front.
        self._tab_request = TabRequest()
        self._get_devices = get_devices
        self._get_device_info = get_device_info
        self._is_open = is_open
        self._on_shift_addresses = on_shift_addresses
        self._on_navigate = on_navigate
        self._on_replace_device = on_replace_device
        self._get_object_meanings = get_object_meanings
        self._get_differing_links = get_differing_links
        self._get_revision = get_revision
        self._application_ready = application_ready
        self._get_loaded_key_ids = get_loaded_key_ids
        self._get_unloaded_devices = get_unloaded_devices
        self._get_address_findings = get_address_findings
        self._get_space_path = get_space_path
        self._get_project_name = get_project_name
        self._get_device_gas = get_device_gas
        self._get_group_addresses = get_group_addresses
        self._get_group_address_style = get_group_address_style
        self._on_shift_group_addresses = on_shift_group_addresses
        self._on_diff_projects = on_diff_projects
        self._on_show_compared = on_show_compared
        # Shows the backups of the project, where Project Diff with one of them starts.
        self.show_backups: Callable[[], None] | None = None

        # Shift sub-mode: individual addresses (devices) or group addresses.
        self._shift_mode = "ia"
        # Labels: field selection + output mode + export dialog handle/content.
        kept = load_label_settings()
        self._save_label_settings = save_label_settings
        self._label_fields: set[str] = set(kept.fields)
        self._label_mode = OUTPUTS.index(kept.output)
        self._label_use_custom = kept.own_sheet
        self._label_grid = label_render.CustomGrid(
            cols=kept.cols,
            rows=kept.rows,
            label_w_mm=kept.label_w_mm,
            label_h_mm=kept.label_h_mm,
            margin_top_mm=kept.margin_top_mm,
            margin_left_mm=kept.margin_left_mm,
            gap_x_mm=kept.gap_x_mm,
            gap_y_mm=kept.gap_y_mm,
        )
        self._label_kept = self._label_settings()
        # The label the first sheet begins at, for one sheet that was started before.
        self._label_first = 1
        self._label_dialog: file_dialogs.SaveFileDialog | None = None
        self._label_content = ""  # pending file body (CSV or HTML)
        self._label_open_after = (
            False  # open the file in the browser after saving (HTML)
        )
        self._label_prints_sheet = False  # the pending file is a label sheet
        # Project Diff: the file picker handle.
        self._diff_dialog: file_dialogs.OpenFileDialog | None = None
        # The comparison running on a worker thread, and the project it compares with.
        self._diff_job: DiffJob | None = None
        self._diff_job_path = ""
        # Show the Project Diff tab on the next frame (asked from a backup).
        self._reset_project_state()

    def _reset_project_state(self) -> None:
        """Forget everything that belongs to the open project: chosen devices and group
        addresses, the values typed for them, results and the cached device details.
        Node ids are only unique within a project, so none of it fits another one."""
        # Replace Device state (selection by node id, with per-list filters).
        self._repl_target_node: int | None = None
        self._repl_template_node: int | None = None
        self._repl_filters: dict[str, str] = {}
        # What differs in the preview, by the reference of the old object, and what it is for:
        # it evaluates both devices, so never in every frame.
        self._repl_differences: dict[str, tuple[Difference, ...]] = {}
        self._repl_differences_key: tuple[int, int, int] | None = None
        # Extended Copy state: the device list's filter, the rest is the tab's own.
        self._copy_filter = ""
        self._copy_tab.reset()
        # Shift state.
        self._shift_offset = 1
        # Group-address multi-selection (ga ids) + its own filter.
        self._selected_gas: set[int] = set()
        self._ga_filter = ""
        self._shown_gas: _ShownAddresses | None = None
        self._ga_counts: _ShiftCounts | None = None
        # Shared device multi-selection (node ids) used by Shift + Labels.
        self._selected_nodes: set[int] = set()
        self._device_filter = ""
        # The heading typed for the legend; None: the usual one, with the name of the project.
        self._legend_heading: str | None = None
        # Cache of immutable device metadata (product/order/manufacturer) for the list rows, with
        # the device it is of: a new device can get the node id of one that is gone.
        self._info_cache: dict[int, tuple[weakref.ref[Device], DeviceInfo | None]] = {}
        # Last result line (shown under the active tab).
        self._status = ""
        # A comparison still running compares the project that was open; it is stopped.
        if self._diff_job is not None:
            self._diff_job.cancel()
            self._diff_job = None
        # Project Diff state: last result, the other project's name, error.
        self._diff_result = None
        self._diff_filter = None
        self._diff_other_name = ""
        self._diff_error = ""
        # The other project when it needs a password, and the password entered for it.
        self._diff_password_path: str | None = None
        self._diff_password = ""
        # The password field takes the keyboard focus when it is asked for.
        self._diff_password_focus = False
        if self._compare is not None:
            self._compare.reset()

    def _follow_project(self) -> None:
        """Start afresh once another project is open or the project is closed."""
        generation = self._get_project_generation()
        if generation != self._project_generation:
            self._project_generation = generation
            self._reset_project_state()

    def render(self) -> None:
        self._follow_project()
        if not self._is_open():
            imgui.text_disabled(S.TOOLS_NO_PROJECT)
            return
        self._poll_label_dialog()
        self._poll_diff_dialog()
        if begin_tab_bar("##tools_tabs"):
            for tab, render in self._tabs():
                flags = self._tab_request.flags(tab.key)
                label = f"{tab.label}###tools_{tab.key}"
                if imgui.begin_tab_item(label, None, flags)[0]:
                    render()
                    imgui.end_tab_item()
            imgui.end_tab_bar()

    def _tabs(self) -> list[tuple[Tab, Callable[[], None]]]:
        """The tabs in their order, with what draws them."""
        compare = self._compare
        return [
            (Tab("copy", S.TOOLS_TAB_COPY), self._render_copy_tab),
            (Tab("replace", S.TOOLS_TAB_REPLACE), self._render_replace_tab),
            *(
                [(Tab("compare", S.COMPARE_TITLE), compare.render)]
                if compare is not None
                else []
            ),
            (Tab("shift", S.TOOLS_TAB_SHIFT), self._render_shift_tab),
            (Tab("labels", S.TOOLS_TAB_LABELS), self._render_labels_tab),
            (Tab("diff", S.TOOLS_TAB_DIFF), self._render_diff_tab),
            (Tab("topology", S.TOOLS_TAB_TOPOLOGY), self._render_topology_tab),
        ]

    def tabs(self) -> list[Tab]:
        """The tabs there are; none without a project."""
        return [tab for tab, _render in self._tabs()] if self._is_open() else []

    def open_tab(self, key: str) -> None:
        """Bring a tab to the front once the panel is shown."""
        self._tab_request.ask(key)

    def open_diff(self, path: str, name: str, password: str | None = None) -> None:
        """Show the Project Diff tab comparing with the project file ``path``, named ``name``
        there; ``password`` opens a protected one (else it is asked for). A comparison still
        running goes on."""
        self._follow_project()
        self._tab_request.ask("diff")
        if self._diff_job is not None:
            return
        self._diff_other_name = name
        self._diff_password = ""
        self._run_diff(path, password)

    def open_compare(self, node_id: int) -> None:
        """Show the "Compare Devices" tab with ``node_id`` as the first device."""
        self._follow_project()
        if self._compare is not None:
            self._compare.set_primary(node_id)
            self._tab_request.ask("compare")

    # -- Extended Copy -----------------------------------------------------

    def _render_copy_tab(self) -> None:
        devices = self._get_devices()
        _desc(S.TOOLS_COPY_DESC)
        tab = self._copy_tab
        tab.render_kind()
        imgui.separator_text(S.COPY_SOURCES)
        self._copy_filter = filter_box(
            "##flt_copy", S.TOOLS_FILTER_HINT, self._copy_filter
        )
        needle = self._copy_filter.strip().lower()
        if tab.kind is SourceKind.DEVICES:
            rows: Sequence[tuple[int, Device | str]] = [
                (d.node_id, d) for d in devices if self._matches(d, needle)
            ]
            total = len(devices)
        else:
            choices = tab.get_sources(tab.kind)
            rows = (
                [(i, text) for i, text in choices if needle in text.lower()]
                if needle
                else choices
            )
            total = len(choices)
        if not total:
            imgui.text_disabled(
                S.TOOLS_NO_DEVICES
                if tab.kind is SourceKind.DEVICES
                else S.COPY_NO_SOURCES
            )
            return
        _select_all_none("copy", {i for i, _row in rows}, tab.selected)
        imgui.same_line()
        chosen = len(tab.source_ids(devices))
        imgui.text_disabled(S.TOOLS_SELECTED_COUNT.format(sel=chosen, total=total))
        if imgui.begin_child("##copy_list", px_vec2(0.0, 150.0), True):
            # Only the rows in view: a project can have many thousand group addresses.
            clipper = imgui.ListClipper()
            clipper.begin(len(rows), checkbox_row_height())
            if rows:
                clipper.include_item_by_index(0)  # where Tab goes from the last one
            while clipper.step():
                for index in range(clipper.display_start, clipper.display_end):
                    self._render_copy_source(*rows[index])
        imgui.end_child()
        tab.render(devices)
        self._render_status()

    def _render_copy_source(self, ident: int, row: Device | str) -> None:
        """One row of the list, one line high like all of them."""
        chosen = self._copy_tab.selected
        text = row.replace("\n", " ") if isinstance(row, str) else ""
        changed, now = checkbox(f"{text}##cp{ident}", ident in chosen)
        if not isinstance(row, str):
            self._device_row_label(row)
        if changed and now:
            chosen.add(ident)
        elif changed:
            chosen.discard(ident)

    # -- Replace Device ----------------------------------------------------

    def _device_label(self, device: Device) -> str:
        """'<ia>  <name>' for combos; an unnamed device (often so on import) also shows its
        product, else its order number or manufacturer."""
        label = device_label(device)
        desc = self._unnamed_description(device)
        return f"{label}  ·  {desc}" if desc else label

    def _device_single_select(
        self, key: str, current: int | None, devices: list[Device]
    ) -> int | None:
        """Filter box + scrollable single-select device list; returns the chosen node id, None
        until one is chosen."""
        self._repl_filters[key] = filter_box(
            f"##rf_{key}", S.TOOLS_FILTER_HINT, self._repl_filters.get(key, "")
        )
        needle = self._repl_filters[key].strip().lower()
        shown = [d for d in devices if self._matches(d, needle)]
        chosen = current
        if imgui.begin_child(f"##rl_{key}", px_vec2(0.0, 150.0), True):
            for d in shown:
                if imgui.selectable(
                    f"{self._device_label(d)}##{key}{d.node_id}", d.node_id == chosen
                )[0]:
                    chosen = d.node_id
        imgui.end_child()
        return chosen

    def _replace_differences(
        self,
        target: Device,
        template: Device,
        pairs: Sequence[tuple[ComObject, ComObject | None]],
    ) -> Mapping[str, tuple[Difference, ...]] | None:
        """In what the matched group objects differ, by the reference of the old one (none: not
        in it); None while an application still loads in the background."""
        key = (target.node_id, template.node_id, self._get_revision())
        if key != self._repl_differences_key:
            # Both asked for, so both load at the same time.
            if not all([self._application_ready(d) for d in (target, template)]):
                return None
            old = self._get_object_meanings(target)
            new = self._get_object_meanings(template)
            self._repl_differences = {
                old_co.id: found
                for old_co, new_co in pairs
                if new_co is not None
                and old_co.id in old
                and new_co.id in new
                and (found := differences(old[old_co.id], new[new_co.id]))
            }
            self._repl_differences_key = key
        return self._repl_differences

    def _render_replace_tab(self) -> None:
        devices = self._get_devices()
        if not devices:
            imgui.text_disabled(S.TOOLS_NO_DEVICES)
            return
        _desc(S.TOOLS_REPLACE_DESC)
        by_id = {d.node_id: d for d in devices}
        imgui.separator_text(S.TOOLS_REPLACE_TARGET)
        self._repl_target_node = self._device_single_select(
            "target", self._repl_target_node, devices
        )
        imgui.separator_text(S.TOOLS_REPLACE_WITH)
        self._repl_template_node = self._device_single_select(
            "template", self._repl_template_node, devices
        )
        # None before the first click, and once the chosen device is gone (replaced, deleted).
        target = by_id.get(self._repl_target_node or -1)
        template = by_id.get(self._repl_template_node or -1)
        why_not = _why_not_replace(target, template)
        imgui.separator_text(S.TOOLS_REPLACE_PREVIEW)
        pairs = (
            match_by_number(
                target.get_visible_com_objects(), template.get_visible_com_objects()
            )
            if target is not None and template is not None and not why_not
            else []
        )
        # Counted here: the preview draws nothing while it is scrolled out of view.
        mapped = sum(new_co is not None for _, new_co in pairs)
        differing: Mapping[str, tuple[Difference, ...]] | None = {}
        if target is not None and template is not None and mapped:
            differing = self._replace_differences(target, template, pairs)
        if imgui.begin_child("##repl_prev", px_vec2(0.0, 220.0), True):
            for old_co, new_co in pairs:
                if new_co is None:
                    imgui.text_colored(
                        status_color("error"), f"{_co_label(old_co)}  ->  —"
                    )
                    continue
                row = f"{_co_label(old_co)}  ->  {_co_label(new_co)}"
                if differing and (found := differing.get(old_co.id)):
                    imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                    imgui.text_wrapped(f"{row}  ({_differences_text(found)})")
                    imgui.pop_style_color()
                else:
                    imgui.text_wrapped(row)
        imgui.end_child()
        imgui.text_disabled(
            why_not or S.TOOLS_REPLACE_COUNT(mapped).format(count=mapped)
        )
        if differing is None:
            ready = [
                self._application_ready(device)
                for device in (target, template)
                if device is not None
            ]
            loading(
                "##repl_loading",
                S.COMPARE_LOADING.format(done=sum(ready), total=len(ready)),
            )
        elif differing:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            count = len(differing)
            imgui.text_wrapped(S.TOOLS_REPLACE_DIFFERING(count).format(count=count))
            imgui.pop_style_color()
        # The device replaced is deleted, with the key it holds.
        if (
            target is not None
            and not why_not
            and (text := loaded_key_text([target.node_id], self._get_loaded_key_ids()))
        ):
            imgui.text_wrapped(text)
        imgui.begin_disabled(mapped == 0)
        if (
            imgui.button(S.TOOLS_REPLACE_RUN, imgui.ImVec2(-1, 0))
            and target is not None
            and template is not None
            and not why_not
        ):
            count, errors = self._on_replace_device(target.node_id, template.node_id)
            if any(d.node_id == target.node_id for d in self._get_devices()):
                # Refused or taken back: the device is still there, as it was.
                self._status = S.TOOLS_NOTHING_CHANGED.format(reason="  ".join(errors))
            else:
                self._status = M.TOOLS_REPLACE_DONE(count).format(count=count)
                if errors:
                    lost = "\n".join(f"- {error}" for error in errors)
                    self._status += f"\n{S.TOOLS_REPLACE_LOST}\n{lost}"
                if moved := self._get_differing_links():
                    self._status += f"\n{S.TOOLS_REPLACE_DIFFERING_LINKS}\n"
                    self._status += "\n".join(map(_moved_text, moved))
        imgui.end_disabled()
        self._render_status()

    # -- Shift Addresses ---------------------------------------------------

    def _render_shift_tab(self) -> None:
        # Pick what to shift: device individual addresses, or group addresses.
        if radio_button(S.TOOLS_SHIFT_MODE_IA, self._shift_mode == "ia"):
            self._shift_mode = "ia"
        imgui.same_line()
        if radio_button(S.TOOLS_SHIFT_MODE_GA, self._shift_mode == "ga"):
            self._shift_mode = "ga"
        imgui.separator()
        if self._shift_mode == "ga":
            self._render_shift_ga_tab()
        else:
            self._render_shift_ia_tab()

    def _render_shift_ia_tab(self) -> None:
        devices = self._get_devices()
        if not devices:
            imgui.text_disabled(S.TOOLS_NO_DEVICES)
            return
        _desc(S.TOOLS_SHIFT_DESC)
        imgui.separator_text(S.TOOLS_TAB_SHIFT)
        imgui.text_disabled(S.TOOLS_SHIFT_OFFSET)
        _help_marker(S.TOOLS_SHIFT_HINT)
        imgui.set_next_item_width(px(160.0))
        _, self._shift_offset = imgui.input_int("##shift_offset", self._shift_offset)
        shown = self._filtered(devices, "shift")
        self._device_toolbar(devices, shown)
        # One list = multi-select + live preview: checked rows show -> new (red if invalid).
        if imgui.begin_child("##shift_list", px_vec2(0.0, 260.0), True):
            for d in shown:
                selected = d.node_id in self._selected_nodes
                changed, new_sel = checkbox(f"##sh{d.node_id}", selected)
                if changed:
                    self._toggle(d.node_id, new_sel)
                    selected = new_sel
                self._device_row_label(d)
                new = shifted_ia(d.individual_address, self._shift_offset)
                if selected and new is None:
                    imgui.same_line()
                    imgui.text_colored(
                        status_color("error"), f"  ->  {M.TOOLS_SHIFT_INVALID}"
                    )
                elif selected:
                    imgui.same_line()
                    imgui.text(f"  ->  {new}")
        imgui.end_child()
        # Every checked device is shifted, also one the filter hides.
        selected = self._selected_devices(devices)
        valid = {
            d.node_id: new
            for d in selected
            if (new := shifted_ia(d.individual_address, self._shift_offset)) is not None
        }
        after = [valid.get(d.node_id, d.individual_address) for d in devices]
        # Devices without product data are not moved: only a new address can meet theirs.
        wanted = set(valid.values())
        after += wanted & {d.individual_address for d in self._get_unloaded_devices()}
        self._render_shift_count(
            len(selected),
            len(valid),
            len(valid.keys() - {d.node_id for d in shown}),
            address_used_twice((address for address in after if address), wanted),
        )
        imgui.begin_disabled(not valid or self._shift_offset == 0)
        if imgui.button(S.TOOLS_SHIFT_RUN, imgui.ImVec2(-1, 0)):
            count, errors = self._on_shift_addresses(
                [d.node_id for d in selected], self._shift_offset
            )
            if count:
                # Moved: the devices are no longer chosen, so a second click moves nothing.
                self._selected_nodes.clear()
            self._status = self._summary(
                M.TOOLS_SHIFT_DONE(count).format(count=count), errors
            )
        imgui.end_disabled()
        self._render_status()

    def _render_shift_ga_tab(self) -> None:
        gas = self._get_group_addresses()
        if not gas:
            imgui.text_disabled(S.TOOLS_SHIFT_NO_GAS)
            return
        style = self._get_group_address_style()
        _desc(S.TOOLS_SHIFT_GA_DESC)
        imgui.separator_text(S.TOOLS_SHIFT_GA_TITLE)
        imgui.text_disabled(S.TOOLS_SHIFT_OFFSET)
        _help_marker(S.TOOLS_SHIFT_GA_HINT)
        imgui.set_next_item_width(px(160.0))
        _, self._shift_offset = imgui.input_int("##shift_ga_offset", self._shift_offset)

        self._ga_filter = filter_box(
            "##flt_shift_ga", S.TOOLS_FILTER_HINT, self._ga_filter
        )
        shown = self._addresses_to_shift(gas)
        before = len(self._selected_gas)
        counts = self._count_addresses(shown, style)
        _select_all_none("ga", shown.ids, self._selected_gas, counts.checked)
        if len(self._selected_gas) != before:
            self._ga_counts = None
            counts = self._count_addresses(shown, style)
        imgui.same_line()
        imgui.text_disabled(
            S.TOOLS_SELECTED_COUNT.format(sel=counts.selected, total=len(gas))
        )

        if imgui.begin_child("##shift_ga_list", px_vec2(0.0, 260.0), True):
            # Only the rows in view: a project can have many thousand group addresses.
            clipper = imgui.ListClipper()
            clipper.begin(len(shown.rows), checkbox_row_height())
            if shown.rows:
                clipper.include_item_by_index(0)  # where Tab goes from the last one
            while clipper.step():
                for index in range(clipper.display_start, clipper.display_end):
                    self._render_address_to_shift(shown.rows[index], style)
        imgui.end_child()
        counts = self._count_addresses(shown, style)
        self._render_shift_count(
            counts.selected, counts.valid, counts.hidden, counts.taken
        )
        imgui.begin_disabled(counts.valid == 0 or self._shift_offset == 0)
        if imgui.button(S.TOOLS_SHIFT_GA_RUN, imgui.ImVec2(-1, 0)):
            count, errors = self._on_shift_group_addresses(
                [g.id for g in gas if g.id in self._selected_gas], self._shift_offset
            )
            if count:
                self._selected_gas.clear()
                self._ga_counts = None
            self._status = self._summary(
                M.TOOLS_SHIFT_GA_DONE(count).format(count=count), errors
            )
        imgui.end_disabled()
        self._render_status()

    def _render_shift_count(
        self, selected: int, valid: int, hidden: int, taken: str | None
    ) -> None:
        """How many addresses the click changes, and how many of them the filter hides, for the
        ``selected`` ones of which ``valid`` can be moved (``hidden`` of these out of sight);
        ``taken``: a new address that is already in use."""
        # All or nothing: one that would leave the range, or get an address in use, keeps all of
        # them where they are.
        moving = selected > 0 and self._shift_offset != 0
        refused = valid < selected
        in_use = taken if moving and not refused else None
        changing = valid if moving and not refused and in_use is None else 0
        imgui.text_disabled(S.TOOLS_SHIFT_COUNT(changing).format(count=changing))
        if refused:
            note, color = M.TOOLS_SHIFT_INVALID, status_color("error")
        elif in_use is not None:
            note = M.TOPOLOGY_ADDRESS_IN_USE.format(address=in_use)
            color = status_color("error")
        elif changing and hidden:
            note = S.TOOLS_SHIFT_HIDDEN(hidden).format(count=hidden)
            color = status_color("warning")
        else:
            return
        same_line_if_fits(imgui.calc_text_size(note).x)
        imgui.text_colored(color, note)

    def _addresses_to_shift(self, gas: Sequence[GroupAddressRow]) -> _ShownAddresses:
        needle = self._ga_filter.strip().lower()
        shown = self._shown_gas
        if shown is None or shown.source is not gas or shown.needle != needle:
            rows = [g for g in gas if needle in f"{g.address} {g.name}".lower()]
            shown = _ShownAddresses(gas, needle, rows, {g.id for g in rows})
            self._shown_gas = shown
        return shown

    def _count_addresses(
        self, shown: _ShownAddresses, style: GroupAddressStyle
    ) -> _ShiftCounts:
        """The counts for the check marks as they are: ``_ga_counts`` is cleared with each
        change of one."""
        counts, offset = self._ga_counts, self._shift_offset
        if (
            counts is None
            or counts.shown is not shown
            or counts.offset != offset
            or counts.style != style
        ):
            chosen = self._selected_gas
            selected = [g for g in shown.source if g.id in chosen]
            valid = [g for g in selected if shifted_ga(g.raw, offset, style)]
            moved = {g.id for g in valid}
            twice = address_used_twice(
                (g.raw + offset if g.id in moved else g.raw for g in shown.source),
                {g.raw + offset for g in valid},
            )
            counts = _ShiftCounts(
                shown,
                offset,
                style,
                selected=len(selected),
                checked=sum(g.id in shown.ids for g in selected),
                valid=len(valid),
                hidden=sum(g.id not in shown.ids for g in valid),
                taken=None if twice is None else format_ga(twice, style),
            )
            self._ga_counts = counts
        return counts

    def _render_address_to_shift(
        self, ga: GroupAddressRow, style: GroupAddressStyle
    ) -> None:
        """One row of the list, one line high like all of them: checked, it shows the new
        address (red if invalid)."""
        changed, selected = checkbox(f"##shga{ga.id}", ga.id in self._selected_gas)
        if changed:
            if selected:
                self._selected_gas.add(ga.id)
            else:
                self._selected_gas.discard(ga.id)
            self._ga_counts = None
        imgui.same_line()
        imgui.text(f"{ga.address}  {ga.name}".replace("\n", " "))
        if not selected:
            return
        new = shifted_ga(ga.raw, self._shift_offset, style)
        imgui.same_line()
        if new is None:
            error = status_color("error")
            imgui.text_colored(error, f"  ->  {M.TOOLS_SHIFT_INVALID}")
        else:
            imgui.text(f"  ->  {new}")

    # -- shared device multi-selection (Shift + Labels) --------------------

    def _toggle(self, node_id: int, on: bool) -> None:
        if on:
            self._selected_nodes.add(node_id)
        else:
            self._selected_nodes.discard(node_id)

    def _selected_devices(self, devices: list[Device]) -> list[Device]:
        return [d for d in devices if d.node_id in self._selected_nodes]

    def _info(self, device: Device) -> DeviceInfo | None:
        cached = self._info_cache.get(device.node_id)
        if cached is None or cached[0]() is not device:
            cached = weakref.ref(device), self._get_device_info(device.node_id)
            self._info_cache[device.node_id] = cached
        return cached[1]

    def _describe(self, device: Device) -> str:
        """Short device description for a list row: product, else order number, else manufacturer."""
        info = self._info(device)
        if info is None:
            return ""
        return info.product_name or info.order_number or info.manufacturer_name

    def _unnamed_description(self, device: Device) -> str:
        """The description shown after a device the user did not name (one they named shows only
        its name), unless its label already shows it."""
        if device.name:
            return ""
        desc = self._describe(device)
        return "" if desc in device_label(device) else desc

    def _matches(self, device: Device, flt: str) -> bool:
        if not flt:
            return True
        hay = f"{device_label(device)} {self._describe(device)}"
        return flt in hay.lower()

    def _filtered_with_places(self, devices: list[Device]) -> list[Device]:
        """Render the filter box of the Labels tab and return the devices matching it: each word
        anywhere in the row's text, the product or the place, so that the name of a distribution
        board finds the devices in it."""
        self._device_filter = filter_box(
            "##flt_labels", S.TOOLS_LABELS_FILTER_HINT, self._device_filter
        )
        words = search_words(self._device_filter)
        if not words:
            return devices
        return [
            d
            for d in devices
            if has_words(
                words,
                search_text(
                    (
                        device_label(d),
                        self._describe(d),
                        self._get_space_path(d.node_id),
                    )
                ),
            )
        ]

    def _filtered(self, devices: list[Device], key: str) -> list[Device]:
        """Render the filter box for ``key`` and return the devices matching it."""
        self._device_filter = filter_box(
            f"##flt_{key}", S.TOOLS_FILTER_HINT, self._device_filter
        )
        flt = self._device_filter.strip().lower()
        return [d for d in devices if self._matches(d, flt)]

    def _device_row_label(self, device: Device) -> None:
        """Render '<ia>  <name>' after a row's checkbox, an unnamed device's description after
        it, all on one line."""
        imgui.same_line()
        imgui.text(device_label(device).replace("\n", " "))
        desc = self._unnamed_description(device)
        if desc:
            imgui.same_line()
            imgui.text_disabled(f" · {desc}".replace("\n", " "))

    def _device_toolbar(self, devices: list[Device], shown: list[Device]) -> None:
        """All / None (acting on the filtered ``shown`` set) + a 'N of M selected' counter."""
        _select_all_none("devices", {d.node_id for d in shown}, self._selected_nodes)
        imgui.same_line()
        sel = sum(1 for d in devices if d.node_id in self._selected_nodes)
        imgui.text_disabled(S.TOOLS_SELECTED_COUNT.format(sel=sel, total=len(devices)))

    # -- Labels ------------------------------------------------------------

    def _render_labels_tab(self) -> None:
        devices = self._get_devices()
        _desc(S.TOOLS_LABELS_DESC)
        # Devices to include.
        imgui.separator_text(S.TOOLS_TAB_LABELS)
        shown = self._filtered_with_places(devices)
        self._device_toolbar(devices, shown)
        if imgui.begin_child("##label_list", px_vec2(0.0, 200.0), True):
            for d in shown:
                selected = d.node_id in self._selected_nodes
                changed, new_sel = checkbox(f"##lb{d.node_id}", selected)
                if changed:
                    self._toggle(d.node_id, new_sel)
                self._device_row_label(d)
        imgui.end_child()
        self._render_field_picker()
        self._render_output_controls()
        self._keep_label_settings()
        chosen = self._selected_devices(devices)
        can_export = bool(chosen) and bool(self._label_fields)
        if not self._label_fields:
            imgui.text_colored(status_color("warning"), S.TOOLS_LABELS_NO_FIELDS)
        imgui.begin_disabled(not can_export or self._label_dialog is not None)
        button = (
            S.TOOLS_LABELS_EXPORT
            if self._label_mode == _MODE_CSV
            else S.TOOLS_LABELS_EXPORT_HTML
        )
        if imgui.button(button, imgui.ImVec2(-1, 0)):
            self._start_label_export(chosen)
        imgui.end_disabled()
        self._render_status()

    def _label_settings(self) -> LabelSettings:
        """What is chosen now, as far as it is kept."""
        grid = self._label_grid
        return LabelSettings(
            fields=tuple(label_render.order_fields(self._label_fields)),
            output=OUTPUTS[self._label_mode],
            own_sheet=self._label_use_custom,
            cols=grid.cols,
            rows=grid.rows,
            label_w_mm=_as_typed(grid.label_w_mm),
            label_h_mm=_as_typed(grid.label_h_mm),
            margin_top_mm=_as_typed(grid.margin_top_mm),
            margin_left_mm=_as_typed(grid.margin_left_mm),
            gap_x_mm=_as_typed(grid.gap_x_mm),
            gap_y_mm=_as_typed(grid.gap_y_mm),
        )

    def _keep_label_settings(self) -> None:
        now = self._label_settings()
        if now != self._label_kept:
            self._label_kept = now
            self._save_label_settings(now)

    def _render_field_picker(self) -> None:
        """Checkboxes for the label fields, in canonical order, wrapped across the width."""
        imgui.separator_text(S.TOOLS_LABELS_FIELDS_TITLE)
        labels = S.TOOLS_LABEL_FIELD_OPTIONS
        for index, fid in enumerate(label_render.FIELD_IDS):
            label = f"{labels.get(fid, fid)}##fld_{fid}"
            if index:
                same_line_if_fits(checkbox_width(label), px(16.0))
            selected = fid in self._label_fields
            changed, now = checkbox(label, selected)
            if changed:
                if now:
                    self._label_fields.add(fid)
                else:
                    self._label_fields.discard(fid)

    def _render_output_controls(self) -> None:
        imgui.separator_text(S.TOOLS_LABELS_OUTPUT)
        for mode, label in (
            (_MODE_CSV, S.TOOLS_LABELS_MODE_CSV),
            (_MODE_SHEET, S.TOOLS_LABELS_MODE_SHEET),
            (_MODE_LEGEND, S.TOOLS_LABELS_MODE_LEGEND),
        ):
            if radio_button(label, self._label_mode == mode):
                self._label_mode = mode
            imgui.same_line()
        imgui.new_line()
        if self._label_mode == _MODE_SHEET:
            self._render_sheet_controls()
        elif self._label_mode == _MODE_LEGEND:
            self._render_heading()

    def _render_heading(self) -> None:
        """The heading of the legend, which follows the project's name until it is changed."""
        usual = self._page_title(S.TOOLS_LABELS_LEGEND_TITLE)
        imgui.text_disabled(S.TOOLS_LABELS_HEADING)
        imgui.set_next_item_width(-1)
        changed, typed = imgui.input_text(
            "##legend_heading",
            usual if self._legend_heading is None else self._legend_heading,
        )
        if changed:
            self._legend_heading = None if typed == usual else typed

    def _page_title(self, kind: str) -> str:
        """``kind`` of page (labels or legend) with the name of the project."""
        name = " ".join(self._get_project_name().split())
        return f"{kind}: {name}" if name else kind

    def _render_sheet_controls(self) -> None:
        _, self._label_use_custom = checkbox(
            S.TOOLS_LABELS_SHEET_CUSTOM, self._label_use_custom
        )
        if self._label_use_custom:
            self._render_grid()
        else:
            imgui.same_line()
            imgui.text_disabled(f"({label_render.SHEET_L7651.name})")
        self._render_first_label()

    def _label_sheet(self) -> label_render.LabelSheet:
        if self._label_use_custom:
            return self._label_grid.to_sheet()
        return label_render.SHEET_L7651

    def _render_first_label(self) -> None:
        """The label of the first sheet to begin at, by its number, with its row and column."""
        sheet = self._label_sheet()
        number = sheet.label_in_range(self._label_first)
        imgui.set_next_item_width(px(120.0))
        changed, typed = imgui.input_int(S.TOOLS_LABELS_FIRST, number)
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.TOOLS_LABELS_FIRST_HINT)
        if changed:
            number = self._label_first = sheet.label_in_range(typed)
        row, column = sheet.place(number)
        imgui.same_line()
        imgui.text_disabled(
            S.TOOLS_LABELS_FIRST_PLACE.format(
                row=row, column=column, number=number, last=sheet.per_page
            )
        )

    def _render_grid(self) -> None:
        g = self._label_grid
        imgui.set_next_item_width(px(120.0))
        _, g.cols = imgui.input_int(S.TOOLS_LABELS_GRID_COLS, g.cols)
        imgui.set_next_item_width(px(120.0))
        _, g.rows = imgui.input_int(S.TOOLS_LABELS_GRID_ROWS, g.rows)
        _, wh = imgui.input_float2(
            S.TOOLS_LABELS_GRID_LABEL_MM, (g.label_w_mm, g.label_h_mm)
        )
        g.label_w_mm, g.label_h_mm = wh
        _, tl = imgui.input_float2(
            S.TOOLS_LABELS_GRID_MARGIN_MM, (g.margin_top_mm, g.margin_left_mm)
        )
        g.margin_top_mm, g.margin_left_mm = tl
        _, xy = imgui.input_float2(S.TOOLS_LABELS_GRID_GAP_MM, (g.gap_x_mm, g.gap_y_mm))
        g.gap_x_mm, g.gap_y_mm = xy

    def _start_label_export(self, devices: list[Device]) -> None:
        """Build the file body for the chosen mode and open a save dialog."""
        fields = label_render.order_fields(self._label_fields)
        records = [self._label_record(d) for d in devices]
        header, rows = label_render.build_table(records, fields, S.TOOLS_LABEL_FIELDS)
        self._label_prints_sheet = self._label_mode == _MODE_SHEET
        if self._label_mode == _MODE_CSV:
            self._label_content = csv_text(header, rows)
            self._label_open_after = False
            self._label_dialog = file_dialogs.save_file(
                S.TOOLS_LABELS_EXPORT, "labels.csv", ["CSV", "*.csv"]
            )
            return
        if self._label_mode == _MODE_SHEET:
            self._label_content = label_render.render_labels_html(
                rows,
                self._label_sheet(),
                first=self._label_first,
                title=self._page_title(S.TOOLS_LABELS_SHEET_TITLE),
                shortened=S.TOOLS_LABELS_SHORTENED,
            )
        else:
            title = self._page_title(S.TOOLS_LABELS_LEGEND_TITLE)
            heading = title if self._legend_heading is None else self._legend_heading
            self._label_content = label_render.render_legend_html(
                header, rows, fields, heading=heading.strip(), title=title
            )
        self._label_open_after = True
        self._label_dialog = file_dialogs.save_file(
            S.TOOLS_LABELS_EXPORT_HTML, "labels.html", ["HTML", "*.html"]
        )

    def _label_record(self, device: Device) -> dict[str, str]:
        """Resolve one device into a field-id -> string map for the selected label fields."""
        info = self._get_device_info(device.node_id)
        rec: dict[str, str] = {
            "ia": device.individual_address,
            "name": device.name or self._shown_without_name(device),
            "application": device.app.name if device.app else "",
        }
        if info is not None:
            rec.update(
                description=info.description,
                order=info.order_number,
                manufacturer=info.manufacturer_name,
                product=info.product_name,
                hardware=info.hardware_name,
                serial=serial_text(serial_from_project(info.serial_number)) or "",
            )
            # On paper, the product is not printed again beside a name that already shows it. A
            # CSV file keeps it: there it is data, in a column of its own.
            if (
                not device.name
                and self._label_mode != _MODE_CSV
                and "name" in self._label_fields
                and info.product_name in rec["name"]
            ):
                rec["product"] = ""
        # Lazily resolve the two expensive fields only when the user selected them.
        if "location" in self._label_fields:
            rec["location"] = self._get_space_path(device.node_id)
        if "gas" in self._label_fields:
            rec["gas"] = "; ".join(self._get_device_gas(device))
        return rec

    def _shown_without_name(self, device: Device) -> str:
        """What the list shows instead of the name of a device that has none of its own."""
        shown = device.display_name or "?"
        desc = self._unnamed_description(device)
        return f"{shown}  ·  {desc}" if desc else shown

    def _poll_label_dialog(self) -> None:
        if self._label_dialog is None or not self._label_dialog.ready():
            return
        path = self._label_dialog.result()
        self._label_dialog = None
        if not path:
            return
        is_html = self._label_open_after
        path = file_dialogs.with_extension(path, ".html" if is_html else ".csv")
        try:
            if is_html:
                write_whole_text(path, self._label_content)
            else:
                write_csv(path, self._label_content)
            file_dialogs.saved(path)
            self._status = S.TOOLS_LABELS_DONE.format(path=path)
            if self._label_prints_sheet:
                # That sheet is used now, the next one can be a full one.
                self._label_first = 1
            if is_html:
                open_path(path)
        except OSError as exc:
            self._status = f"{exc}"

    # -- Project Diff ------------------------------------------------------

    def _render_diff_tab(self) -> None:
        _desc(f"{S.TOOLS_DIFF_DESC} {S.TOOLS_DIFF_NOT_COMPARED}")
        imgui.separator_text(S.TOOLS_TAB_DIFF)
        self._poll_diff_job()
        running = self._diff_job is not None
        imgui.begin_disabled(running)
        if imgui.button(S.TOOLS_DIFF_PICK):
            self._diff_dialog = file_dialogs.open_file(
                S.TOOLS_DIFF_PICK_TITLE,
                "",
                [
                    S.TOOLS_DIFF_FILTER,
                    "*.knxproj *.xknx *.zip",
                    S.TOOLS_SELECT_ALL,
                    "*",
                ],
            )
        if self.show_backups is not None:
            same_line_if_fits(button_width(S.TOOLS_DIFF_BACKUPS))
            if imgui.button(S.TOOLS_DIFF_BACKUPS):
                self.show_backups()
            if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
                imgui.set_tooltip(S.TOOLS_DIFF_BACKUPS_TIP)
        imgui.end_disabled()
        if self._diff_other_name:
            # What it was compared with on a line of its own, the outcome right after it.
            imgui.push_text_wrap_pos(0.0)
            imgui.text(S.TOOLS_DIFF_COMPARED_WITH.format(name=self._diff_other_name))
            imgui.pop_text_wrap_pos()
        compared = bool(self._diff_other_name)

        def outcome(text: str) -> str:
            """``text``, beside what it was compared with where it fits there."""
            if compared:
                same_line_if_fits(imgui.calc_text_size(text).x)
            return text

        if self._diff_job is not None:
            self._render_diff_progress(self._diff_job)
            return
        if self._diff_password_path is not None:
            self._render_diff_password(self._diff_password_path)
            compared = False
        if self._diff_error:
            text = outcome(self._diff_error)
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), text)
            imgui.pop_text_wrap_pos()
            return
        result = self._diff_result
        if result is None:
            return
        if result.total == 0:
            text = outcome(S.TOOLS_DIFF_IDENTICAL)
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("success"), text)
            imgui.text_disabled(S.TOOLS_DIFF_NOT_COMPARED)
            imgui.pop_text_wrap_pos()
            return
        imgui.text_disabled(
            outcome(S.TOOLS_DIFF_COUNT(result.total).format(count=result.total))
        )
        # Every comparison starts with an empty filter.
        if self._diff_filter is None or self._diff_filter.result is not result:
            self._diff_filter = DiffFilter(result)
        self._render_diff_filter(self._diff_filter)
        shown = self._diff_filter.shown()
        titles = (
            S.TOOLS_DIFF_PROJECT,
            S.TOOLS_DIFF_DEVICES,
            S.TOOLS_DIFF_GAS,
            S.TOOLS_DIFF_GROUPS,
            S.TOOLS_DIFF_SPACES,
            S.TOOLS_DIFF_FUNCTIONS,
            S.TOOLS_DIFF_TOPOLOGY,
            S.TOOLS_DIFF_TRADES,
        )
        if imgui.begin_child("##diff_result"):
            if not any(shown):
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(S.TOOLS_DIFF_NOTHING_FITS)
                imgui.pop_text_wrap_pos()
            for title, entries in zip(titles, shown, strict=True):
                self._render_diff_section(title, entries)
        imgui.end_child()

    def _render_diff_filter(self, shown: DiffFilter) -> None:
        """The filter of the result, and beside it (below it in a narrow window) which side it
        shows."""

        def label(sides: Sides) -> str:
            return {
                "all": S.TOOLS_DIFF_ALL,
                "changed": S.TOOLS_DIFF_DIFFERENT,
                "open_project": S.TOOLS_DIFF_ONLY_OPEN,
                "other_project": S.TOOLS_DIFF_ONLY_OTHER.format(
                    name=fit_text(self._diff_other_name, px(200.0))
                ),
            }[sides]

        style = imgui.get_style()
        room = imgui.get_content_region_avail().x
        width = min(
            max(imgui.calc_text_size(label(sides)).x for sides in SIDES)
            + imgui.get_frame_height()
            + 2 * style.frame_padding.x,
            room,
        )
        beside = room - width - style.item_spacing.x >= px(200.0)
        shown.text = filter_box(
            "##diff_filter",
            S.TOOLS_DIFF_FILTER_HINT,
            shown.text,
            reserve=width + style.item_spacing.x if beside else 0.0,
        )
        if beside:
            imgui.same_line()
        imgui.set_next_item_width(width)
        if begin_combo("##diff_sides", label(shown.sides)):
            for sides in SIDES:
                if combo_entry(f"{label(sides)}##{sides}", sides == shown.sides):
                    shown.sides = sides
            end_combo()

    def _render_diff_progress(self, job: DiffJob) -> None:
        """How far a running comparison is, with the button that stops it."""
        if job.total:
            text = S.TOOLS_DIFF_PROGRESS.format(done=job.done, total=job.total)
            imgui.progress_bar(job.done / job.total, imgui.ImVec2(-1, 0), text)
        else:
            # Reading the projects: no count yet, the bar moves back and forth.
            busy_bar("##diff_busy", imgui.ImVec2(-1, 0), S.TOOLS_DIFF_READING)
        imgui.begin_disabled(job.cancel_requested)
        if imgui.button(S.BTN_CANCEL):
            job.cancel()
        imgui.end_disabled()

    def _poll_diff_job(self) -> None:
        """Take the outcome of a comparison over once it has ended."""
        job = self._diff_job
        if job is None or not job.future.done():
            return
        self._diff_job = None
        self._show_diff_outcome(self._diff_job_path, job.future.result())

    def _render_diff_section(self, title: str, entries: list[DiffEntry]) -> None:
        if not entries:
            return
        imgui.separator_text(f"{title} ({len(entries)})")
        imgui.push_id(title)
        width = imgui.get_content_region_avail().x
        beside = imgui.calc_text_size(f"[{S.TOOLS_DIFF_ONLY_OTHER.format(name='')}]").x
        room = min(max(width * _DIFF_NAME_SHARE, px(200.0)), width - beside)
        other = fit_text(self._diff_other_name, room)
        for e in entries:
            if e.only_in is None:
                tag = S.TOOLS_DIFF_DIFFERENT
            elif e.only_in == "open_project":
                tag = S.TOOLS_DIFF_ONLY_OPEN
            else:
                tag = S.TOOLS_DIFF_ONLY_OTHER.format(name=other)
            # Neither side is good or bad, so both have the same color.
            color = status_color("warning" if e.only_in is None else "info")
            imgui.text_colored(color, f"[{tag}]")
            if (
                e.only_in == "other_project"
                and other != self._diff_other_name
                and imgui.is_item_hovered()
            ):
                imgui.set_tooltip(self._diff_other_name)
            detail = "; ".join(change_text(c, other) for c in e.changes) or e.detail
            text = f"{entry_name(e)}  {detail}".rstrip()
            # Beside the side, or below it where only a narrow column would be left.
            same_line_if_fits(min(imgui.calc_text_size(text).x, px(200.0)))
            # By the entry, not by its place, which the filter changes.
            imgui.push_id(str(id(e)))
            self._render_diff_entry(e, text)
            if e.rows:
                self._render_diff_rows(e)
            imgui.pop_id()
        imgui.pop_id()

    def _render_diff_entry(self, entry: DiffEntry, text: str) -> None:
        """The text of an entry; that of one in the open project looks like a link, and a click
        shows its element."""
        result = self._diff_result
        if entry.element is None or result is None or self._on_show_compared is None:
            imgui.text_wrapped(text)
            return
        at = imgui.get_cursor_screen_pos()
        width = max(imgui.get_content_region_avail().x, 1.0)
        height = imgui.calc_text_size(text, False, width).y
        if imgui.selectable(
            f"##show {entry.key}", False, 0, imgui.ImVec2(width, height)
        )[0]:
            self._on_show_compared(result, entry)
        if imgui.is_item_hovered():
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
        imgui.set_cursor_screen_pos(at)
        link = imgui.get_style_color_vec4(imgui.Col_.text_link)
        imgui.push_style_color(imgui.Col_.text, link)
        imgui.text_wrapped(text)
        imgui.pop_style_color()
        # Its name is underlined (of a long one the first line), as the color alone is also that
        # of the side.
        name = min(imgui.calc_text_size(entry_name(entry)).x, width)
        below = at.y + imgui.get_text_line_height()
        imgui.get_window_draw_list().add_line(
            imgui.ImVec2(at.x, below),
            imgui.ImVec2(at.x + name, below),
            imgui.get_color_u32(link),
        )

    def _render_diff_rows(self, entry: DiffEntry) -> None:
        """The parameters and group objects of a changed device, the group addresses of a
        function or the devices of a trade, collapsed: what each is in the open project and in the
        other one."""
        label = S.TOOLS_DIFF_COUNT(len(entry.rows)).format(count=len(entry.rows))
        found = self._diff_filter is not None and self._diff_filter.found_in_rows(entry)
        # Open where the filter found something in them. This is a node of its own for imgui, so
        # that they are open or closed as before once the filter is cleared.
        if found:
            imgui.set_next_item_open(True, imgui.Cond_.once)
        node = "found" if found else "rows"
        if not tree_node(f"{label}###diff_{node}_{entry.key}"):
            return
        for section, title in (
            ("parameter", S.COMPARE_SECTION_PARAMETERS),
            ("group_object", S.COMPARE_SECTION_COM_OBJECTS),
            ("group_address", S.TOOLS_DIFF_GAS),
            ("device", S.TOOLS_DIFF_DEVICES),
        ):
            rows = [r for r in entry.rows if r.section == section]
            if not rows:
                continue
            imgui.text_disabled(title)
            flags = (
                imgui.TableFlags_.borders_inner_v
                | imgui.TableFlags_.row_bg
                | imgui.TableFlags_.resizable
            )
            if not imgui.begin_table(f"##diff_{section}_{entry.key}", 3, flags):
                continue
            imgui.table_setup_column(S.COMPARE_COL_FIELD)
            imgui.table_setup_column(S.TOOLS_DIFF_OPEN_PROJECT)
            imgui.table_setup_column(self._diff_other_name)
            headers_row()
            for row in rows:
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text_wrapped(row.label)
                imgui.table_set_column_index(1)
                imgui.text_wrapped(with_role_name(row.current, row.roles[0]) or "-")
                imgui.table_set_column_index(2)
                imgui.text_wrapped(with_role_name(row.other, row.roles[1]) or "-")
            imgui.end_table()
        imgui.tree_pop()

    def _poll_diff_dialog(self) -> None:
        if self._diff_dialog is None or not self._diff_dialog.ready():
            return
        files = self._diff_dialog.result()
        self._diff_dialog = None
        if not files:
            return
        path = files[0]
        self._diff_other_name = Path(path).name
        self._diff_password = ""
        self._run_diff(path, None)

    def _run_diff(self, path: str, password: str | None) -> None:
        """Start the comparison; it runs on a worker thread, the tab shows how far it is."""
        self._diff_result, self._diff_error = None, ""
        self._diff_password_path = None
        self._diff_job_path = path
        self._diff_job = self._on_diff_projects(path, password)

    def _show_diff_outcome(self, path: str, outcome: DiffOutcome) -> None:
        if outcome.canceled:
            self._diff_other_name = ""
            return
        self._diff_result, self._diff_error = outcome.result, outcome.error
        self._diff_password_path = path if outcome.needs_password else None
        self._diff_password_focus = outcome.needs_password

    def _render_diff_password(self, path: str) -> None:
        """Ask for the password of the other, password-protected project."""
        imgui.text_wrapped(S.TOOLS_DIFF_PASSWORD_PROMPT)
        imgui.set_next_item_width(px(260.0))
        if self._diff_password_focus:
            imgui.set_keyboard_focus_here()
            self._diff_password_focus = False
        submitted, self._diff_password = imgui.input_text(
            "##diff_password",
            self._diff_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        imgui.same_line()
        imgui.begin_disabled(not self._diff_password)
        clicked = imgui.button(S.TOOLS_DIFF_COMPARE)
        imgui.end_disabled()
        if (clicked or submitted) and self._diff_password:
            password, self._diff_password = self._diff_password, ""
            self._run_diff(path, password)

    # -- Topology Check ----------------------------------------------------

    def _render_topology_tab(self) -> None:
        findings = self._get_address_findings()
        _desc(S.TOOLS_TOPOLOGY_DESC)
        imgui.separator_text(S.TOOLS_TAB_TOPOLOGY)
        if findings is None:
            loading("##topology_loading", S.TOOLS_TOPOLOGY_LOADING)
            return
        if not findings:
            imgui.text_colored(status_color("success"), S.TOOLS_TOPOLOGY_OK)
            return
        imgui.text_disabled(
            S.TOOLS_TOPOLOGY_COUNT(len(findings)).format(count=len(findings))
        )
        _help_marker(S.TOOLS_TOPOLOGY_NAV)
        if imgui.begin_child("##topo_findings"):
            for key, finding in zip(row_keys(findings), findings, strict=True):
                imgui.push_style_color(
                    imgui.Col_.text, status_color(SEVERITY_KIND[finding.severity])
                )
                clicked = imgui.selectable(f"{finding.message}###topo{key}", False)[0]
                imgui.pop_style_color()
                if clicked and finding.device_node_id is not None:
                    self._on_navigate(finding.device_node_id)
        imgui.end_child()

    # -- shared ------------------------------------------------------------

    @staticmethod
    def _summary(done: str, errors: list[str]) -> str:
        """What a bulk edit did, and why it could not do the rest."""
        if not errors:
            return done
        lines = [f"{done}  {S.TOOLS_ERRORS(len(errors)).format(count=len(errors))}"]
        lines += errors[:_ERRORS_SHOWN]
        if (more := len(errors) - _ERRORS_SHOWN) > 0:
            lines.append(M.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        return "\n".join(lines)

    def _show_status(self, text: str) -> None:
        self._status = text

    def _render_status(self) -> None:
        if self._status:
            imgui.spacing()
            imgui.text_wrapped(self._status)
