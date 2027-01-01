"""Generic sectioned view of a device's raw application parameters.

Shows catalog parameters, blob fields or native provider sections selected by
``plugin_params.mapping_for_device``. Edits use the project plugin's shared handler.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.e64pro import EditHandler, Workspace
from editor_gui.plugins.project.ui.e64pro_bus import BusView
from editor_gui.plugins.project.ui.e64pro_report import ReportView
from editor_gui.plugins.project.ui.insta_dgwd import Exchange as DgwdExchange
from editor_gui.plugins.project.ui.plugin_changes import LinksQuestion
from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.theme import status_color
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.tables import headers_row
from editor_gui.widgets.tree import begin_tree_area, collapsing_header, tree_node
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
from xknxeditor.app.plugin_blob_readers.dali_backup import read as dali_details
from xknxeditor.app.plugin_params import (
    CollectionBinding,
    PluginAction,
    PluginMapping,
    PluginSectionView,
    collect_from_device,
    collection_item_id,
    mapping_for_device,
    shown_only_sections,
)
from xknxeditor.app.plugin_providers import PluginConfirmation
from xknxeditor.app.plugins.project.failure_text import failure
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.dali.profiles import is_read_only
from xknxeditor.proj.core.whole_file import write_whole
from xknxeditor.vendor.triton import DeviceType

if TYPE_CHECKING:
    from editor_gui.file_dialogs import OpenFileDialog, SaveFileDialog
    from editor_gui.plugins.project.ui.dali_commissioning import DaliRunner
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService


# The triton LCD display types the setup dropdown offers, as (enum value, product label). The
# labels are product names and stay untranslated.
_TRITON_DISPLAY_TYPES: tuple[tuple[str, str], ...] = (
    (DeviceType.INTERFACE_6136UP.value, "6136UP"),
    (DeviceType.TRITON_6323.value, "triton 6323"),
    (DeviceType.TRITON_6325.value, "triton 6325"),
)
_TRITON_DEFAULT_TYPE = DeviceType.TRITON_6325.value


def _display_type_index(value: str | None) -> int:
    """Index of ``value`` in the display-type dropdown, falling back to the triton 6325."""
    values = [type_value for type_value, _label in _TRITON_DISPLAY_TYPES]
    if value in values:
        return values.index(value)
    return values.index(_TRITON_DEFAULT_TYPE)


ParamEditHandler = Callable[["Device", str, str], None]
# Generic structural handlers for list-containers: the panel calls these with the
# ``CollectionBinding`` from the active section. Vendor code (project plugin) decides what
# backend writer to invoke based on ``binding.container_tag``.
AddItemHandler = Callable[["Device", "CollectionBinding", str, str], None]
RemoveItemHandler = Callable[["Device", "CollectionBinding", str], None]
# Optional "program the plug-in state onto the device" action, enabled only when the
# project-plugin wires it for a device that has a vendor BLOB (Siemens N141/03 today).
ProgramDcaHandler = Callable[["Device"], None]
# Setup actions for a blob-only triton LCD display that has no configuration yet. The project
# plugin wires these; the panel stays pure-imgui and only calls them.
SetupDisplayHandler = Callable[["Device", str], None]
ImportPrjHandler = Callable[["Device"], None]
ExportPrjHandler = Callable[["Device"], None]
DetectDisplayType = Callable[["Device"], "str | None"]
# Runs a native action of a section button or a confirmed change (see ``PluginAction``).
ActionHandler = Callable[["Device", Mapping[str, object]], object]

_VISIBLE_PARAMETER_ROWS = 12
# The largest file a section button reads.
_ACTION_FILE_LIMIT = 16 << 20


@lru_cache(maxsize=4)
def _dali_details(data: bytes, name: str, read_only: bool) -> list[PluginSectionView]:
    sections = dali_details(data, name)
    return shown_only_sections(sections) if read_only else sections


@dataclass
class PluginParamsPanel:
    """Stateful panel body that renders the sectioned parameter view with inline text editing."""

    _on_edit: ParamEditHandler
    _on_add_item: AddItemHandler | None = None
    _on_remove_item: RemoveItemHandler | None = None
    _on_program_dca: ProgramDcaHandler | None = None
    # Triton LCD setup area (shown for a blob-only triton display with no config yet).
    _on_setup_display: SetupDisplayHandler | None = None
    _on_import_prj: ImportPrjHandler | None = None
    _on_export_prj: ExportPrjHandler | None = None
    _detect_display_type: DetectDisplayType | None = None
    _on_action: ActionHandler | None = None
    _generation: Callable[[], int] = lambda: 0
    _revision: Callable[[], int] = lambda: 0
    # Inside it, a change that removes group address links raises ``RemovesLinks``.
    _refuse_links: Callable[[], AbstractContextManager[None]] = nullcontext
    _mapping_for: Callable[[Device], PluginMapping | None] | None = None
    _sections_for: Callable[[Device, PluginMapping], list[PluginSectionView]] | None = (
        None
    )
    _project_generation: int | None = None
    _filter: str = ""
    _closed_sections: dict[int, set[str]] = field(default_factory=dict[int, set[str]])
    _seen_sections: dict[int, set[str]] = field(default_factory=dict[int, set[str]])
    _edit_buffers: dict[tuple[int, str], tuple[str, str]] = field(
        default_factory=dict[tuple[int, str], tuple[str, str]]
    )
    # The stored value of a text field when it was entered.
    _entered_values: dict[tuple[int, str], str] = field(
        default_factory=dict[tuple[int, str], str]
    )
    _new_type_idx: dict[tuple[int, str], int] = field(
        default_factory=dict[tuple[int, str], int]
    )
    _new_name: dict[tuple[int, str], str] = field(
        default_factory=dict[tuple[int, str], str]
    )
    _setup_type_idx: dict[int, int] = field(default_factory=dict[int, int])
    _edit_errors: dict[int, str] = field(default_factory=dict[int, str])
    # A question of the plug-in before a change, with the action that makes it, and the
    # project revision it was asked in.
    _confirmations: dict[int, tuple[PluginConfirmation, int]] = field(
        default_factory=dict[int, tuple[PluginConfirmation, int]]
    )
    _links_question: LinksQuestion = field(default_factory=LinksQuestion)
    _selected_section: dict[int, str] = field(default_factory=dict[int, str])
    # Expand All / Collapse All: the open state every tree node gets in the next frame, and
    # the tree's id generation (a new one forgets the open nodes below closed ones).
    _open_all: bool | None = None
    _tree_generation: int = 0
    # The file dialog of a section button that opens or saves a file.
    _action_open: tuple[Device, PluginAction, OpenFileDialog] | None = None
    _action_save: tuple[Device, bytes, SaveFileDialog] | None = None
    # The project generation the file is saved from.
    _save_generation: int | None = None

    _e64_write: EditHandler | None = None
    _e64_project: ProjectService | None = None
    _e64_run: DaliRunner | None = None
    _e64_reports: dict[int, ReportView] = field(default_factory=dict[int, ReportView])
    _e64_views: dict[int, Workspace] = field(default_factory=dict[int, Workspace])
    _e64_bus: dict[int, BusView] = field(default_factory=dict[int, BusView])
    # A gateway with a gc16 backup per DALI channel: the channel shown, and the drafts of each.
    _gc16_channels: dict[int, int] = field(default_factory=dict[int, int])
    _gc16_views: dict[tuple[int, int], Workspace] = field(
        default_factory=dict[tuple[int, int], Workspace]
    )
    _dgwd_project: ProjectService | None = None
    _dgwd_views: dict[int, DgwdExchange] = field(
        default_factory=dict[int, DgwdExchange]
    )

    def _sync_project(self) -> None:
        generation = self._generation()
        if (
            self._project_generation is not None
            and generation != self._project_generation
        ):
            self._e64_views.clear()
            self._e64_reports.clear()
            self._e64_bus.clear()
            self._gc16_channels.clear()
            self._gc16_views.clear()
            self._dgwd_views.clear()
            self._closed_sections.clear()
            self._seen_sections.clear()
            self._edit_buffers.clear()
            self._entered_values.clear()
            self._new_type_idx.clear()
            self._new_name.clear()
            self._setup_type_idx.clear()
            self._edit_errors.clear()
            self._confirmations.clear()
            self._links_question = LinksQuestion()
            self._selected_section.clear()
            # A file chosen for the previous project is not imported into this one.
            self._action_open = None
        self._project_generation = generation

    def render(self, device: Device) -> None:
        self._sync_project()
        self._poll_files()
        imgui.push_id(f"plugin_parameters_{self._project_generation}_{device.node_id}")
        try:
            self._render(device)
        finally:
            imgui.pop_id()

    def _render(self, device: Device) -> None:
        mapping = (self._mapping_for or mapping_for_device)(device)
        if mapping is None:
            imgui.text_disabled(S.PLUGIN_PARAMS_NO_MAPPING)
            return
        if mapping.blob_reader == "dali_backup" and e64pro.supports(device):
            imgui.text_colored(status_color("info"), mapping.title)
            imgui.text_wrapped(_transfer_note(device, mapping))
            self._render_program_dca(device)
            self._render_e64(device)
            return
        try:
            sections = self._sections(device, mapping)
        except ValueError as exc:
            imgui.text_colored(status_color("error"), str(exc))
            return
        project = self._e64_project if mapping.blob_reader == "dali_backup" else None
        channels = project.dali_channels(device) if project is not None else []
        if not sections and not channels:
            if mapping.provider:
                return
            if (
                mapping.blob_reader == "triton_lcd"
                and self._on_setup_display is not None
            ):
                self._render_triton_setup(device)
                return
            imgui.text_disabled(S.PLUGIN_PARAMS_EMPTY)
            return
        imgui.text_colored(status_color("info"), mapping.title)
        if not mapping.provider:
            imgui.text_wrapped(_transfer_note(device, mapping))
        if error := self._edit_errors.get(device.node_id):
            imgui.text_colored(status_color("error"), error)
        self._render_confirmation(device)
        if self._dgwd_project is not None:
            from xknxeditor.app.insta_dgwd import supports

            if supports(device):
                self._dgwd_views.setdefault(device.node_id, DgwdExchange()).render(
                    device, self._dgwd_project
                )
        if mapping.blob_reader == "triton_lcd":
            self._render_triton_actions(device)
        self._render_program_dca(device)
        if project is not None and channels:
            self._render_gc16(
                device,
                channels,
                project,
                lambda: self._render_sections(device, sections),
            )
            return
        self._render_sections(device, sections)

    def _render_program_dca(self, device: Device) -> None:
        # "Program DCA" shortcut: visible when the project plugin exposes the handler and
        # the device actually carries a vendor BLOB. One-click upload of the plug-in's
        # property-image to the gateway, bypassing the generic Parameters download.
        if self._on_program_dca is not None and _has_vendor_blob(device):
            if imgui.button(f"{M.PLUGIN_PARAMS_PROGRAM_DCA}##dca_{device.node_id}"):
                self._on_program_dca(device)
            imgui.same_line()
            imgui.text_disabled(S.PLUGIN_PARAMS_PROGRAM_DCA_HINT)

    def _render_e64(self, device: Device) -> None:
        if device.node_id not in self._e64_views:
            self._e64_views[device.node_id] = Workspace()
        workspace = self._e64_views[device.node_id]
        backup = e64pro.backup(device)
        read_only = is_read_only(device.app.id if device.app is not None else None)
        if read_only:
            imgui.text_wrapped(S.DALI_READ_ONLY)
        if self._e64_project is not None:
            workspace.xml.render(
                device,
                backup[1] if backup else None,
                self._e64_project,
                read_only=read_only,
            )
        if backup is None:
            imgui.text_disabled(S.PLUGIN_PARAMS_EMPTY)
            return
        if (
            self._e64_project is not None
            and self._e64_run is not None
            and not read_only
        ):
            workspace.program(device, self._e64_project, self._e64_run)
        try:
            root = e64pro.document(backup[1])
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return

        def details() -> None:
            self._render_sections(
                device, _dali_details(backup[1], backup[0], read_only)
            )

        if self._e64_write is None:
            details()
        else:

            def report() -> None:
                if self._e64_project is not None and self._e64_run is not None:
                    self._e64_reports.setdefault(device.node_id, ReportView()).render(
                        device, self._e64_project, self._e64_run
                    )

            def service() -> None:
                if self._e64_project is not None and self._e64_run is not None:
                    self._e64_bus.setdefault(device.node_id, BusView()).render(
                        device, self._e64_project, self._e64_run
                    )

            workspace.render(
                device,
                backup[1],
                root,
                self._e64_write,
                details,
                project=self._e64_project,
                report=report if self._e64_run is not None else None,
                service=service if self._e64_run is not None else None,
                read_only=read_only,
            )

    def _render_gc16(
        self,
        device: Device,
        channels: list[int],
        project: ProjectService,
        details: Callable[[], None],
    ) -> None:
        """The scenes and time control of a gateway that keeps one gc16 backup per DALI channel, and
        ``details``."""
        first = next(iter(e64pro.saved_channels(device)), channels[0])
        channel = self._gc16_channels.get(device.node_id, first)
        if channel not in channels:
            channel = first
        backup = project.dali_channel_data(device, channel)
        assert backup is not None
        _, data, fmt, saved = backup
        read_only = is_read_only(device.app.id if device.app is not None else None)

        def above() -> None:
            if read_only:
                imgui.text_wrapped(S.DALI_READ_ONLY)
            if len(channels) > 1 or channel:
                imgui.set_next_item_width(
                    min(px(220), imgui.get_content_region_avail().x * 0.65)
                )
                changed, index = combo(
                    M.DALI_CHANNEL,
                    channels.index(channel),
                    [M.DALI_CHANNEL_N.format(n=n + 1) for n in channels],
                )
                if changed:
                    self._gc16_channels[device.node_id] = channels[index]
            if not saved:
                imgui.text_wrapped(S.DALI_NOTHING_SAVED)

        try:
            root = e64pro.document(data, fmt)
            types = project.dali_color_types(device, channel)
        except ValueError as exc:
            above()
            imgui.text_wrapped(str(exc))
            details()
            return
        workspace = self._gc16_views.setdefault((device.node_id, channel), Workspace())
        workspace.render(
            device,
            data,
            root,
            partial(project.edit_e64pro, channel=channel),
            details,
            fmt=fmt,
            colour_types=types,
            read_only=read_only,
            above=above,
        )

    def _render_sections(
        self, device: Device, sections: list[PluginSectionView]
    ) -> None:
        self._filter = filter_box(
            "##plugin_params_filter", S.CONFIGURE_PARAM_FILTER_HINT, self._filter
        )
        needle = self._filter.lower().strip()
        if sections and all(section.key for section in sections):
            self._render_navigation(device, sections, needle)
            return
        total_rows = 0
        for section in sections:
            rows = _filter_rows(section, needle)
            if section.collection is not None and self._on_add_item is not None:
                # Collection sections render Add/Remove regardless of filter matches —
                # the user needs to see them to add the first item on an empty line.
                self._render_collection_section(device, section, rows)
                total_rows += max(len(rows), 1)
                continue
            if not rows:
                continue
            total_rows += len(rows)
            self._render_section(
                device,
                section.section,
                rows,
                filtering=bool(needle),
                collapsed=section.collapsed,
            )
        if total_rows == 0 and needle:
            imgui.text_disabled(S.PLUGIN_PARAMS_FILTER_EMPTY)

    def _render_navigation(
        self, device: Device, sections: list[PluginSectionView], needle: str
    ) -> None:
        by_key = {section.key: section for section in sections}
        children: dict[str, list[PluginSectionView]] = {}
        for section in sections:
            children.setdefault(section.parent_key, []).append(section)
        visible: set[str] = set()
        for section in sections:
            if (
                not needle
                or _filter_rows(section, needle)
                or needle in section.section.lower()
            ):
                key = section.key
                visited: set[str] = set()
                while key in by_key and key not in visited:
                    visited.add(key)
                    visible.add(key)
                    key = by_key[key].parent_key
        if not visible:
            imgui.text_disabled(S.PLUGIN_PARAMS_FILTER_EMPTY)
            return
        selected = self._selected_section.get(device.node_id, "")
        if selected not in visible:
            selected = next(s.key for s in sections if s.key in visible)
            self._selected_section[device.node_id] = selected
        open_all = self._open_all
        self._open_all = None
        if any(children.get(s.key) for s in sections):
            if imgui.button(S.PLUGIN_PARAMS_EXPAND_ALL):
                self._open_all = True
            same_line_if_fits(button_width(S.PLUGIN_PARAMS_COLLAPSE_ALL))
            if imgui.button(S.PLUGIN_PARAMS_COLLAPSE_ALL):
                self._open_all = False
                self._tree_generation += 1

        def tree(parent: str, depth: int = 0) -> None:
            if depth > 64:
                return
            for section in children.get(parent, []):
                if section.key not in visible:
                    continue
                flags = (
                    imgui.TreeNodeFlags_.open_on_arrow
                    | imgui.TreeNodeFlags_.span_avail_width
                )
                if section.key == self._selected_section[device.node_id]:
                    flags |= imgui.TreeNodeFlags_.selected
                if not children.get(section.key):
                    flags |= imgui.TreeNodeFlags_.leaf
                if not section.parent_key or needle:
                    flags |= imgui.TreeNodeFlags_.default_open
                if open_all is not None:
                    imgui.set_next_item_open(open_all)
                opened = tree_node(
                    f"{section.section}##{section.key}:{self._tree_generation}", flags
                )
                if imgui.is_item_clicked() and not imgui.is_item_toggled_open():
                    self._selected_section[device.node_id] = section.key
                if opened:
                    tree(section.key, depth + 1)
                    imgui.tree_pop()

        def details() -> None:
            key = self._selected_section[device.node_id]
            section = by_key[key]
            if section.actions and self._on_action is not None:
                imgui.push_id(f"actions:{key}")
                for index, action in enumerate(section.actions):
                    label = f"{action.label}##{index}"
                    if index:
                        same_line_if_fits(button_width(label))
                    if imgui.button(label):
                        self._press(device, action)
                imgui.pop_id()
            for child in children.get(key, []):
                if (
                    child.key in visible
                    and imgui.selectable(f"{child.section}##list:{child.key}", False)[0]
                ):
                    self._selected_section[device.node_id] = child.key
            rows = _filter_rows(section, needle)
            if rows:
                imgui.push_id(key)
                # The properties area scrolls itself: the table shows every row.
                self._render_section(
                    device, section.section, rows, filtering=True, bounded=False
                )
                imgui.pop_id()

        available = imgui.get_content_region_avail()
        narrow = available.x < px(620)
        height = px(200) if narrow else max(available.y, px(280))
        if not narrow:
            if not imgui.begin_table(
                "##native_navigation",
                2,
                imgui.TableFlags_.resizable | imgui.TableFlags_.borders_inner_v,
            ):
                return
            imgui.table_setup_column(
                "##tree", imgui.TableColumnFlags_.width_fixed, px(230)
            )
            imgui.table_setup_column(
                "##properties", imgui.TableColumnFlags_.width_stretch
            )
            imgui.table_next_row()
            imgui.table_next_column()
        if begin_tree_area("##native_tree", height):
            tree("")
        imgui.end_child()
        if narrow:
            details()
        else:
            imgui.table_next_column()
            if imgui.begin_child("##native_properties", imgui.ImVec2(0, height)):
                details()
            imgui.end_child()
            imgui.end_table()

    def _render_triton_setup(self, device: Device) -> None:
        """Setup area for a blob-only triton LCD display with no configuration yet: a hint, a
        display-type dropdown (pre-selected from auto-detection) and the two setup actions."""
        assert self._on_setup_display is not None
        key = device.node_id
        if key not in self._setup_type_idx:
            detected = (
                self._detect_display_type(device)
                if self._detect_display_type is not None
                else None
            )
            self._setup_type_idx[key] = _display_type_index(detected)
        imgui.text_wrapped(S.PLUGIN_PARAMS_SETUP_HINT)
        labels = [label for _value, label in _TRITON_DISPLAY_TYPES]
        idx = self._setup_type_idx[key]
        if idx >= len(labels):
            idx = 0
        imgui.set_next_item_width(px(240.0))
        changed, idx = combo(
            f"{S.PLUGIN_PARAMS_SETUP_TYPE}##triton_type_{key}", idx, labels
        )
        if changed:
            self._setup_type_idx[key] = idx
        if imgui.button(f"{S.PLUGIN_PARAMS_SETUP_BUTTON}##triton_setup_{key}"):
            self._on_setup_display(device, _TRITON_DISPLAY_TYPES[idx][0])
        if self._on_import_prj is not None:
            imgui.same_line()
            if imgui.button(f"{S.PLUGIN_PARAMS_LOAD_PRJ}##triton_prj_{key}"):
                self._on_import_prj(device)

    def _render_triton_actions(self, device: Device) -> None:
        """Import/export row shown above a configured triton LCD display, so a ".prj" can be loaded
        or saved after the display is already set up (the setup area is gone by then)."""
        key = device.node_id
        acted = False
        if self._on_import_prj is not None:
            if imgui.button(f"{S.PLUGIN_PARAMS_LOAD_PRJ}##triton_prj_{key}"):
                self._on_import_prj(device)
            acted = True
        if self._on_export_prj is not None:
            if acted:
                imgui.same_line()
            if imgui.button(f"{S.PLUGIN_PARAMS_EXPORT_PRJ}##triton_prj_export_{key}"):
                self._on_export_prj(device)

    def _sections(
        self, device: Device, mapping: PluginMapping
    ) -> list[PluginSectionView]:
        return (self._sections_for or collect_from_device)(device, mapping)

    def _render_section(
        self,
        device: Device,
        section_label: str,
        rows: list[_SectionRow],
        *,
        filtering: bool = False,
        collapsed: bool = False,
        bounded: bool = True,
    ) -> None:
        device_key = device.node_id
        closed = self._closed_sections.setdefault(device_key, set())
        seen = self._seen_sections.setdefault(device_key, set())
        if section_label not in seen:
            seen.add(section_label)
            if collapsed:
                closed.add(section_label)
        if filtering:
            # While a filter is active, force every matching section open so the matches are
            # visible, without touching the user's remembered collapse state (it is restored the
            # moment the filter is cleared).
            imgui.set_next_item_open(True)
            if collapsing_header(f"{_one_line(section_label)}  ({len(rows)})"):
                self._render_standard_table(
                    device, section_label, rows, filtering=True, bounded=bounded
                )
            return
        imgui.set_next_item_open(section_label not in closed)
        shown = collapsing_header(f"{_one_line(section_label)}  ({len(rows)})")
        if not shown:
            closed.add(section_label)
            return
        closed.discard(section_label)
        self._render_standard_table(device, section_label, rows, bounded=bounded)

    def _render_collection_section(
        self,
        device: Device,
        section: PluginSectionView,
        rows: list[_SectionRow],
    ) -> None:
        """Collection-backed section: Add form on top, table with Remove column below.

        Driven entirely by ``section.collection`` — the panel is vendor-agnostic. For a
        container that offers a type dropdown (``item_types`` non-empty) the Add form shows
        a combo + optional name field; for a container without a type picker only a name
        field is shown. Remove sends the row's item id back through ``on_remove_item``.
        """
        binding = section.collection
        assert binding is not None
        device_key = device.node_id
        closed = self._closed_sections.setdefault(device_key, set())
        label = f"{section.section}  ({len(rows)})"
        is_open = section.section not in closed
        if is_open:
            imgui.set_next_item_open(True, imgui.Cond_.appearing)
        shown = collapsing_header(label)
        if not shown:
            closed.add(section.section)
            return
        closed.discard(section.section)

        key = (device.node_id, section.section)
        imgui.text_disabled(
            S.PLUGIN_PARAMS_ADD_TO.format(section=binding.display_label)
        )
        type_id = ""
        if binding.item_types and self._on_add_item is not None:
            labels = [lbl for _tid, lbl in binding.item_types]
            type_idx = self._new_type_idx.get(key, 0)
            if type_idx >= len(labels):
                type_idx = 0
            imgui.set_next_item_width(px(360.0))
            type_changed, type_idx = combo(
                f"{S.PLUGIN_PARAMS_TYPE}##add_{section.section}", type_idx, labels
            )
            if type_changed:
                self._new_type_idx[key] = type_idx
            type_id = binding.item_types[type_idx][0]
        name = ""
        if binding.needs_name:
            name = self._new_name.get(key, "")
            imgui.set_next_item_width(px(240.0))
            name_changed, name = imgui.input_text(
                f"{S.PLUGIN_PARAMS_NAME}##add_{section.section}", name
            )
            if name_changed:
                self._new_name[key] = name
        if self._on_add_item is not None and imgui.button(
            f"{S.PLUGIN_PARAMS_ADD}##add_{section.section}"
        ):
            final_name = (name or "").strip() or f"{binding.display_label} new"
            add = self._on_add_item
            if self._change(
                device,
                lambda: add(device, binding, type_id, final_name),
                binding.display_label,
            ):
                self._new_name[key] = ""
        imgui.separator()

        if not rows:
            imgui.text_disabled(S.PLUGIN_PARAMS_NO_ENTRIES)
            return
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
        )
        if not imgui.begin_table(f"##coll_{section.section}", 3, flags):
            return
        imgui.table_setup_column(
            S.PLUGIN_PARAMS_COL_ENTRY, imgui.TableColumnFlags_.width_stretch, 0.5
        )
        imgui.table_setup_column(
            S.PLUGIN_PARAMS_COL_DETAILS, imgui.TableColumnFlags_.width_stretch, 0.4
        )
        imgui.table_setup_column("", imgui.TableColumnFlags_.width_fixed, px(72.0))
        headers_row()
        for row in rows:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(row.label)
            imgui.table_next_column()
            imgui.text(row.value)
            imgui.table_next_column()
            item_id = collection_item_id(row.label)
            if (
                item_id
                and self._on_remove_item is not None
                and imgui.button(
                    f"{S.PLUGIN_PARAMS_REMOVE}##{section.section}_{row.label}"
                )
            ):
                remove = self._on_remove_item
                self._change(
                    device,
                    partial(remove, device, binding, item_id),
                    binding.display_label,
                )
        imgui.end_table()

    def _render_standard_table(
        self,
        device: Device,
        section_label: str,
        rows: list[_SectionRow],
        *,
        filtering: bool = False,
        bounded: bool = True,
    ) -> None:
        if any(r.group for r in rows):
            self._render_grouped_table(
                device, section_label, rows, filtering=filtering, bounded=bounded
            )
            return
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
        )
        scrolling = bounded and len(rows) > _VISIBLE_PARAMETER_ROWS
        row_height = imgui.get_frame_height() + 2 * imgui.get_style().cell_padding.y
        height = 0.0
        if scrolling:
            flags |= imgui.TableFlags_.scroll_y
            header_height = (
                imgui.get_text_line_height() + 2 * imgui.get_style().cell_padding.y
            )
            height = header_height + _VISIBLE_PARAMETER_ROWS * row_height
        if not imgui.begin_table(
            f"##plugin_params_{section_label}", 3, flags, imgui.ImVec2(0.0, height)
        ):
            return
        self._setup_param_columns()
        if scrolling:
            imgui.table_setup_scroll_freeze(0, 1)
        headers_row()
        if scrolling:
            clipper = imgui.ListClipper()
            clipper.begin(len(rows), row_height)
            while clipper.step():
                for idx in range(clipper.display_start, clipper.display_end):
                    self._render_row(device, rows[idx], min_height=row_height)
        else:
            for row in rows:
                self._render_row(device, row)
        imgui.end_table()

    def _render_grouped_table(
        self,
        device: Device,
        section_label: str,
        rows: list[_SectionRow],
        *,
        filtering: bool = False,
        bounded: bool = True,
    ) -> None:
        """Keep parameter pages collapsible and bound scrolling to long pages."""
        idx = 0
        while idx < len(rows):
            first = rows[idx]
            key = first.group_key or first.group
            end = idx + 1
            while end < len(rows) and (rows[end].group_key or rows[end].group) == key:
                end += 1
            page = [replace(row, group="", group_key="") for row in rows[idx:end]]
            if not first.group:
                self._render_standard_table(
                    device, section_label + ":ungrouped", page, bounded=bounded
                )
            else:
                if filtering:
                    imgui.set_next_item_open(True)
                if tree_node(
                    f"{first.group}##{section_label}:{key}",
                    imgui.TreeNodeFlags_.span_avail_width,
                ):
                    self._render_standard_table(
                        device, section_label + ":" + key, page, bounded=bounded
                    )
                    imgui.tree_pop()
            idx = end

    def _setup_param_columns(self) -> None:
        imgui.table_setup_column(
            S.PLUGIN_PARAMS_COL_NAME, imgui.TableColumnFlags_.width_stretch, 0.6
        )
        imgui.table_setup_column(
            S.PLUGIN_PARAMS_COL_VALUE, imgui.TableColumnFlags_.width_stretch, 0.25
        )
        imgui.table_setup_column(
            S.PLUGIN_PARAMS_COL_DEFAULT, imgui.TableColumnFlags_.width_stretch, 0.15
        )

    def _render_row(
        self, device: Device, row: _SectionRow, *, min_height: float = 0.0
    ) -> None:
        imgui.table_next_row(min_row_height=min_height)
        imgui.table_next_column()
        imgui.text(row.label)
        if row.raw_value is not None and imgui.is_item_hovered():
            imgui.set_tooltip(f"{row.ref_id}\n{row.raw_value}")
        imgui.table_next_column()
        if not row.writable:
            # Read-only rows (BLOB-sourced sections). When the schema provides a choice list
            # the value is already a humanized label; show it directly. For plain scalars we
            # just print the value.
            imgui.text(row.value)
            imgui.table_next_column()
            imgui.text_disabled(_default_label(row))
            return
        # The edit buffer wins over the DOM value while the user is typing; the commit
        # happens on Enter / focus-lost, so what is typed is one undo step.
        key = (device.node_id, row.ref_id)
        buffered = self._edit_buffers.get(key)
        if buffered is not None and buffered[0] != row.value:
            self._edit_buffers.pop(key)
            buffered = None
        current = buffered[1] if buffered is not None else row.value
        imgui.set_next_item_width(-1.0)
        if row.choices:
            # Enum field: a combo with the humanized labels. The DOM holds the raw token the
            # value already matched one of; find its index to seed the combo. On a change the
            # raw token (not the label) is dispatched so the backend path stays unchanged.
            labels = [label for _tok, label in row.choices]
            raw_values = [tok for tok, _label in row.choices]
            # Resolve current -> index; if the stored value is not in the choice set (vendor
            # pre-release or stale enum), append it so the user still sees it.
            try:
                current_idx = raw_values.index(current)
            except ValueError:
                try:
                    current_idx = labels.index(current)
                except ValueError:
                    current_idx = len(labels)
                    labels = [*labels, current]
                    raw_values = [*raw_values, current]
            changed, new_idx = combo(f"##val_{row.ref_id}", current_idx, labels)
            if changed:
                new_token = raw_values[new_idx]
                self._edit(device, row, new_token)
                self._edit_buffers.pop(key, None)
            imgui.table_next_column()
            imgui.text_disabled(_default_label(row))
            return
        flags = imgui.InputTextFlags_.enter_returns_true
        if "\n" in current:
            # A text of several lines (a panel's two-line name) keeps them; Enter still commits.
            style = imgui.get_style()
            changed, new_value = imgui.input_text_multiline(
                f"##val_{row.ref_id}",
                current,
                imgui.ImVec2(
                    -1.0,
                    (current.count("\n") + 1) * imgui.get_text_line_height()
                    + 2 * style.frame_padding.y,
                ),
                flags | imgui.InputTextFlags_.ctrl_enter_for_new_line,
            )
        else:
            changed, new_value = imgui.input_text_with_hint(
                f"##val_{row.ref_id}", row.hint, current, flags
            )
        # A field that is left holds what was typed, so it is stored then as on Enter: text
        # that stays on show without being stored is lost when the project is closed.
        # Escape puts the text back the field had when it was entered: that is no edit, also when
        # the value was changed elsewhere since.
        if imgui.is_item_activated():
            self._entered_values[key] = row.value
        left = imgui.is_item_deactivated_after_edit()
        entered = self._entered_values.get(key, row.value)
        if changed or (left and new_value not in (row.value, entered)):
            self._edit(device, row, new_value)
            self._edit_buffers.pop(key, None)
        elif new_value != current:
            self._edit_buffers[key] = (row.value, new_value)
        imgui.table_next_column()
        imgui.text_disabled(_default_label(row))

    def _edit(self, device: Device, row: _SectionRow, value: str) -> None:
        # A refused value is not stored and the field shows the stored one again, so the reason
        # stays on show under the title until the next edit of the device is stored.
        field_name = " ".join(part for part in (row.group, row.label) if part)
        self._change(
            device, lambda: self._on_edit(device, row.ref_id, value), field_name
        )

    def _change(
        self,
        device: Device,
        call: Callable[[], object],
        label: str = "",
        *,
        confirmed: bool = False,
    ) -> bool:
        """Make a change of the device; whether it was made. One the plug-in asks about, or one
        that removes group address links, is made only once the user has ``confirmed`` it. The
        reason of one refused is shown under the title, after ``label``."""
        from xknxeditor.app.plugins.project.service import RemovesLinks

        node_id = device.node_id
        self._confirmations.pop(node_id, None)
        self._links_question.drop(node_id)
        self._edit_errors.pop(node_id, None)
        try:
            with nullcontext() if confirmed else self._refuse_links():
                call()
        except PluginConfirmation as question:
            self._confirmations[node_id] = (question, self._revision())
        except RemovesLinks as links:
            self._links_question.ask(node_id, self._stamp(), links, call)
        except Exception as exc:
            text = failure(exc)
            self._edit_errors[node_id] = refused(f"{label}: {text}" if label else text)
        else:
            return True
        return False

    def _stamp(self) -> tuple[int, int]:
        return self._generation(), self._revision()

    def _press(self, device: Device, action: PluginAction) -> None:
        if action.save is not None:
            name, data = action.save
            dialog = file_dialogs.save_file(action.label, name)
            self._action_save = (device, data, dialog)
            self._save_generation = self._generation()
        elif action.open_filters:
            dialog = file_dialogs.open_file(
                action.label, filters=[*action.open_filters]
            )
            self._action_open = (device, action, dialog)
        else:
            self._run_action(device, action.edit, action.label)

    def _poll_files(self) -> None:
        """Take the file of a section button's dialog; once per frame."""
        if self._action_open is not None and self._action_open[2].ready():
            device, action, dialog = self._action_open
            self._action_open = None
            paths = dialog.result()
            if paths:
                try:
                    with Path(paths[0]).open("rb") as source:
                        data = source.read(_ACTION_FILE_LIMIT + 1)
                    if len(data) > _ACTION_FILE_LIMIT:
                        raise OSError(M.PLUGIN_ACTION_FILE_TOO_LARGE)
                except OSError as exc:
                    self._edit_errors[device.node_id] = f"{action.label}: {exc}"
                else:
                    edit = {**action.edit, "file": Path(paths[0]).name, "data": data}
                    self._run_action(device, edit, action.label)
        if self._action_save is not None and self._action_save[2].ready():
            device, data, dialog = self._action_save
            self._action_save = None
            target = dialog.result()
            if target:
                try:
                    write_whole(target, data)
                    file_dialogs.saved(target)
                    self._edit_errors.pop(device.node_id, None)
                except OSError as exc:
                    # Another project opened meanwhile may have another device of this id.
                    if self._save_generation == self._generation():
                        self._edit_errors[device.node_id] = str(exc)

    def _run_action(
        self, device: Device, edit: Mapping[str, object], label: str = ""
    ) -> None:
        on_action = self._on_action
        assert on_action is not None
        self._change(device, lambda: on_action(device, edit), label)

    def _render_confirmation(self, device: Device) -> None:
        """The question before a change: of the links it removes, or the plug-in's with Yes
        and No."""
        if call := self._links_question.render(device.node_id, self._stamp()):
            self._change(device, call, confirmed=True)
        pending = self._confirmations.get(device.node_id)
        if pending is None:
            return
        question, revision = pending
        # A change since then may have replaced what the question is about.
        if revision != self._revision():
            self._confirmations.pop(device.node_id, None)
            return
        imgui.text_wrapped(question.question)
        if imgui.button(f"{S.BTN_YES}##plugin_confirm_yes"):
            if self._on_action is None:
                self._confirmations.pop(device.node_id, None)
            else:
                self._run_action(device, question.edit)
        no = f"{S.BTN_NO}##plugin_confirm_no"
        same_line_if_fits(button_width(no))
        if imgui.button(no):
            self._confirmations.pop(device.node_id, None)


@dataclass(frozen=True, slots=True)
class _SectionRow:
    ref_id: str
    label: str
    value: str
    default: str
    writable: bool
    choices: tuple[tuple[str, str], ...] = ()
    group: str = ""
    group_key: str = ""
    raw_value: str | None = None
    hint: str = ""


def _one_line(text: str) -> str:
    """``text`` with its line breaks as spaces, for a header that shows one line."""
    return " ".join(text.split())


def _default_label(row: _SectionRow) -> str:
    """The "Vorgabe" (default) cell text: an enum default resolved to its humanized label.

    For a dropdown row the stored default is a raw token (e.g. ``3``); showing that number is as
    cryptic as the old raw value column was, so map it through the row's choices to the label the
    dropdown itself shows (``RGBW Colour``). Non-enum rows, or a default not in the choice set,
    fall back to the raw default (or ``-`` when empty).
    """
    if row.choices and row.default:
        for token, label in row.choices:
            if token == row.default:
                return label
    return row.default or "-"


def _filter_rows(section: PluginSectionView, needle: str) -> list[_SectionRow]:
    out: list[_SectionRow] = []
    # A filter match against the section name keeps every row of that section — searching
    # for "sensor" should surface the whole "Siemens Line 0 - Sensors" block even though the
    # row labels only hold the sensor instance names (e.g. "#1: Pushbutton 1").
    section_matches = bool(needle) and needle in section.section.lower()
    for p in section.parameters:
        if (
            needle
            and not section_matches
            and needle not in p.name.lower()
            and needle not in p.label.lower()
            and needle not in p.value.lower()
            and needle not in p.group.lower()
        ):
            continue
        out.append(
            _SectionRow(
                ref_id=p.ref_id,
                label=p.label,
                value=p.value,
                default=p.default_value,
                writable=p.writable,
                choices=p.choices,
                group=p.group,
                group_key=p.group_key,
                raw_value=p.raw_value,
                hint=p.hint,
            )
        )
    return out


def _transfer_note(device: Device, mapping: PluginMapping) -> str:
    """How the settings of ``device`` get there: not all of them go with a normal download."""
    if mapping.blob_reader == "triton_lcd":
        return S.PLUGIN_PARAMS_LVS_NOTE.format(button=S.PLUGIN_PARAMS_EXPORT_PRJ)
    if mapping.blob_reader == "siemens_dali" and _has_vendor_blob(device):
        return S.PLUGIN_PARAMS_DCA_NOTE.format(button=M.PLUGIN_PARAMS_PROGRAM_DCA)
    if (
        mapping.blob_reader == "dali_backup"
        and e64pro.saved_channels(device)
        and not mapping.blob_read_only(
            device.app.id if device.app is not None else None
        )
    ):
        if e64pro.supports(device):
            return S.PLUGIN_PARAMS_DCA_NOTE.format(button=S.E64_PROGRAM)
        return S.PLUGIN_PARAMS_DALI_NOTE.format(tab=M.EDITOR_TAB_DALI)
    return S.PLUGIN_PARAMS_EDIT_NOTE


def _has_vendor_blob(device: Device) -> bool:
    """Does the device carry a non-empty BinaryData entry? Gates the Program-DCA button."""
    from xknxeditor.app.plugin_blob_readers.siemens_dali.layout import line_count

    if device.app is None or not line_count(device.app.id):
        return False
    return any(entry.data and entry.name == "BLOB_PARA" for entry in device.binary_data)
