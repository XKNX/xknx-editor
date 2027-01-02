"""A result window for a device pre-flight (dry run).

Shows whether the device already matches the configuration, what differs (the settings, links and
group objects with the device's and the project's value) and, per memory segment / property, how
many bytes would change. The pre-flight runs on a background thread; its result is handed in via
:meth:`submit_result` / :meth:`submit_error` (thread-safe) and picked up on the next UI frame. The
window can export both, with the current (Ist) and planned (Soll) bytes of every location, to a
text file.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.strings import get_locale
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import begin_tool_window
from editor_gui.widgets.dpi import px
from editor_gui.widgets.icon_button import ICON_COPY, icon_button
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app.plugins.project.device_info_view import load_state_text
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.preflight_names import (
    Differences,
    TestedProject,
    explain,
)
from xknxeditor.app.plugins.project.preflight_text import (
    DifferenceRow,
    difference_rows,
    location_text,
)
from xknxeditor.app.programming import (
    PREFLIGHT_CONFIG,
    PREFLIGHT_DEFAULT,
    PREFLIGHT_NOT_READ,
    PREFLIGHT_RUNTIME,
    VERDICT_BENIGN,
    VERDICT_INCOMPLETE,
    VERDICT_MATCH,
    VERDICT_NOTHING_COMPARED,
    PreflightClassification,
    classify_preflight,
    preflight_property_category,
    preflight_segment_category,
    preflight_verdict,
)
from xknxeditor.download.preflight import LoadablePart
from xknxeditor.proj.core.whole_file import write_whole_text

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from editor_gui.file_dialogs import SaveFileDialog
    from xknxeditor.download.load_state import LoadState
    from xknxeditor.download.preflight import (
        FunctionCall,
        PreflightReport,
        PropertyDiff,
        SegmentDiff,
    )

# Classification of a changed location. The config/default/runtime categories come from
# xknxeditor.app.programming (shared with the MCP evaluate tool); _CAT_MATCH is view-only.
_CAT_CONFIG = PREFLIGHT_CONFIG
_CAT_DEFAULT = PREFLIGHT_DEFAULT
_CAT_RUNTIME = PREFLIGHT_RUNTIME
_CAT_NOT_READ = PREFLIGHT_NOT_READ
_CAT_MATCH = "match"

# A value longer than this is cut in the window (a picture's bytes); the export has all of it.
_SHOWN_CHARACTERS = 200


@dataclass(frozen=True, slots=True)
class _Submitted:
    """A result, an error (``report`` is None) or a cancellation handed in for the window."""

    label: str
    scope: str
    report: PreflightReport | None = None
    error: str | None = None
    runtime: frozenset[int] = frozenset()
    driven: Mapping[int, int] = field(default_factory=dict[int, int])
    powertool: bool = False
    changed: Callable[[], bool] | None = None
    canceled: bool = False
    project: TestedProject = field(default_factory=TestedProject)


@dataclass(frozen=True, slots=True)
class _Contents:
    """What the window shows of a report, without its texts: the UI language can change while
    the window is open. Each location with its number of changed bytes and its category."""

    classes: PreflightClassification
    verdict: str
    matched: int
    segments: tuple[tuple[SegmentDiff, int, str], ...]
    properties: tuple[tuple[PropertyDiff, int, str], ...]
    function_calls: tuple[FunctionCall, ...]
    differences: Differences


def _part_text(part: LoadablePart, state: LoadState | None) -> str:
    """A part with its load state, worded as Read from Device words them."""
    match part:
        case LoadablePart.APPLICATION_PROGRAM:
            label = M.DEVICE_INFO_APPLICATION
        case LoadablePart.ADDRESS_TABLE:
            label = M.DEVICE_INFO_ADDRESS_TABLE
        case LoadablePart.ASSOCIATION_TABLE:
            label = M.DEVICE_INFO_ASSOCIATION_TABLE
        case LoadablePart.GROUP_OBJECT_TABLE:
            label = M.DEVICE_INFO_GROUP_OBJECT_TABLE
        case LoadablePart.FILTER_TABLE:
            label = M.DEVICE_INFO_FILTER_TABLE
    return f"{label}: {M.STATUS_UNDEFINED if state is None else load_state_text(state)}"


class PreflightResultWindow:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Set from the worker thread, consumed on the UI thread.
        self._pending: _Submitted | None = None
        self._label = ""
        self._scope = ""
        self._report: PreflightReport | None = None
        # Worked out once per report: it compares all its bytes, too slow for every frame.
        self._contents: _Contents | None = None
        self._error: str | None = None
        self._canceled = False
        # Tells whether the project or the device was changed since the test, and what it said
        # in this frame.
        self._changed: Callable[[], bool] | None = None
        self._outdated = False
        # Absolute addresses of device-managed (runtime) bytes, e.g. a download
        # detection byte the firmware resets after a download; a difference there
        # is benign, so those locations are annotated instead of flagged.
        self._runtime: frozenset[int] = frozenset()
        # Absolute address -> bitmask of bits an active parameter actually writes.
        # A changed bit outside this mask is only reset to the application default
        # (the device holds an older value), which is benign, not a configured change.
        self._driven: Mapping[int, int] = {}
        self._powertool = False
        # The project as the test started with it, which names the differences.
        self._project = TestedProject()
        # The differences in words, made once per result and language.
        self._rows: tuple[DifferenceRow, ...] = ()
        self._rows_locale: str | None = None
        self._show = False
        # The export's file dialog while it is open, and the text it saves: another result can
        # come in meanwhile.
        self._save_dialog: SaveFileDialog | None = None
        self._save_text = ""
        self._export_error: str | None = None

    # -- worker thread: no imgui here -------------------------------------
    def submit_result(
        self,
        label: str,
        scope: str,
        report: PreflightReport,
        runtime_addresses: set[int] | frozenset[int] = frozenset(),
        driven_bits: Mapping[int, int] | None = None,
        powertool: bool = False,
        changed: Callable[[], bool] | None = None,
        project: TestedProject | None = None,
    ) -> None:
        """Show ``report``. ``changed`` is asked in every frame whether the project or the
        device was changed since, so that the result may be outdated. ``project`` names the
        differences."""
        with self._lock:
            self._pending = _Submitted(
                label,
                scope,
                report,
                # Addresses observed rewritten by the device count as device-managed too,
                # so the per-row view agrees with the classified totals.
                runtime=frozenset(runtime_addresses) | report.device_written,
                driven=driven_bits if driven_bits is not None else {},
                powertool=powertool,
                changed=changed,
                project=project or TestedProject(),
            )

    def submit_error(self, label: str, scope: str, error: str) -> None:
        with self._lock:
            self._pending = _Submitted(label, scope, error=error)

    def submit_canceled(self, label: str, scope: str) -> None:
        """The user canceled the test: told in an open window, in place of an earlier result;
        a closed one stays closed."""
        with self._lock:
            self._pending = _Submitted(label, scope, canceled=True)

    # -- UI thread --------------------------------------------------------
    def render(self) -> None:
        self._poll_export()
        self._take_pending()
        if not self._show:
            return
        opened, p_open = begin_tool_window(
            S.PREFLIGHT_RESULT_TITLE, self._show, width=720, height=520
        )
        if p_open is not None:
            self._show = p_open
        if opened:
            self._render_body()
        imgui.end()

    def _take_pending(self) -> None:
        """Take over the result or error handed in since the last frame, if any."""
        with self._lock:
            pending, self._pending = self._pending, None
        if pending is None:
            return
        self._label, self._scope = pending.label, pending.scope
        self._report, self._error = pending.report, pending.error
        self._runtime, self._driven = pending.runtime, pending.driven
        self._powertool = pending.powertool
        self._changed, self._outdated = pending.changed, False
        self._canceled = pending.canceled
        if not pending.canceled:
            self._show = True
        self._contents = None
        self._project = pending.project
        self._rows, self._rows_locale = (), None
        if self._report is not None:
            self._contents = self._contents_of(self._report)
            # Only the names of group addresses are looked up from here on.
            self._project = replace(pending.project, fields=None, view=())

    def _contents_of(self, report: PreflightReport) -> _Contents:
        segments = tuple(
            (s, s.changed_bytes, self._segment_category(s)) for s in report.segments
        )
        properties = tuple(
            (p, p.changed_bytes, self._property_category(p)) for p in report.properties
        )
        classes = classify_preflight(report, self._runtime, self._driven)
        return _Contents(
            classes,
            preflight_verdict(report, classes),
            sum(c == _CAT_MATCH for _, _, c in (*segments, *properties)),
            segments,
            properties,
            report.function_calls,
            explain(report, self._runtime, self._driven, self._project),
        )

    def _difference_rows(self, contents: _Contents) -> tuple[DifferenceRow, ...]:
        """The differences in words, in the current language."""
        locale = get_locale()
        if self._rows_locale != locale:
            self._rows = tuple(difference_rows(contents.differences, self._project))
            self._rows_locale = locale
        return self._rows

    def _render_body(self) -> None:
        self._outdated = self._changed is not None and self._changed()
        # The device as the device lists show it, then the scope: its label dimmed, its value not.
        # On the line of the copy button at the end.
        imgui.align_text_to_frame_padding()
        imgui.text(self._label)
        before, _, after = S.PREFLIGHT_SCOPE.partition("{scope}")
        imgui.same_line(spacing=px(24))
        if before.strip():
            imgui.text_disabled(before.strip())
            imgui.same_line()
        imgui.text(self._scope)
        if after.strip():
            imgui.same_line()
            imgui.text_disabled(after.strip())
        imgui.same_line(spacing=px(24))
        # Text is plain (not selectable), so offer explicit copy-to-clipboard.
        if icon_button(ICON_COPY, "preflight_copy", S.COPY_LOG):
            imgui.set_clipboard_text(self._clipboard_text())
        imgui.separator()
        # Reassure up front: a test never writes to the device. (text_disabled doesn't wrap, so
        # wrap manually with the disabled color, or the long sentence overflows the window width.)
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(S.PREFLIGHT_NO_CHANGES_MADE)
        imgui.pop_style_color()

        if self._canceled:
            imgui.text_wrapped(M.OPERATION_CANCELED_BY_USER)
            return
        if self._error is not None:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(f"{S.PREFLIGHT_FAILED}: {self._error}")
            imgui.pop_style_color()
            return

        report, contents = self._report, self._contents
        if report is None or contents is None:
            return

        imgui.push_style_color(imgui.Col_.text, status_color("info"))
        imgui.text_wrapped(
            S.PREFLIGHT_POWERTOOL_NOTE if self._powertool else S.PREFLIGHT_ETS6_NOTE
        )
        imgui.pop_style_color()
        imgui.spacing()

        # Break the changed bytes into three buckets so a difference count is never
        # scary without context: real configured changes vs. bytes only reset to the
        # application default (device holds an older value) vs. device-managed runtime
        # bytes. The last two are benign; only the first is a change you made.
        classes = contents.classes
        config_bytes = classes.config_bytes
        default_bytes = classes.default_bytes
        runtime_bytes = classes.runtime_bytes
        config_locations = classes.config_locations

        if self._outdated:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.PREFLIGHT_OUTDATED)
            imgui.pop_style_color()

        if report.exceeded_capacities:
            # Before everything else: no download changes anything until this is solved.
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(S.PREFLIGHT_TOO_LARGE)
            imgui.indent()
            for exceeded in report.exceeded_capacities:
                imgui.text_wrapped(
                    S.PREFLIGHT_CAPACITY.format(
                        location=M.PREFLIGHT_PROP_LABEL.format(
                            object=exceeded.object_index,
                            property=exceeded.property_id,
                        ),
                        planned=exceeded.planned,
                        capacity=exceeded.capacity,
                    )
                )
            imgui.unindent()
            imgui.pop_style_color()

        not_loaded = report.not_loaded
        if not_loaded:
            # First: the bytes can match all the same, after an unload or a download that
            # ended before its end.
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.PREFLIGHT_NOT_LOADED)
            imgui.indent()
            for entry in not_loaded:
                imgui.text(_part_text(entry.part, entry.state))
            imgui.unindent()
            imgui.pop_style_color()

        verdict = contents.verdict
        if config_locations:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text(
                S.PREFLIGHT_WOULD_CHANGE.format(
                    bytes=S.PREFLIGHT_BYTES_DIFFER(config_bytes).format(
                        count=config_bytes
                    ),
                    locations=S.PREFLIGHT_LOCATIONS(config_locations).format(
                        count=config_locations
                    ),
                )
            )
            imgui.pop_style_color()
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
            if not self._powertool:
                imgui.text_wrapped(S.PREFLIGHT_ETS5_HINT)
            imgui.pop_style_color()
        elif verdict in (VERDICT_NOTHING_COMPARED, VERDICT_INCOMPLETE):
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(
                S.PREFLIGHT_NOTHING_COMPARED
                if verdict == VERDICT_NOTHING_COMPARED
                else S.PREFLIGHT_INCOMPLETE
            )
            imgui.pop_style_color()
        elif self._outdated:
            pass  # It may have matched then; that says nothing now.
        elif verdict == VERDICT_BENIGN:
            # No configured differences: the device carries the configuration. The
            # remaining diffs are the benign buckets explained below, so say so
            # plainly instead of claiming a byte-identical match.
            imgui.push_style_color(imgui.Col_.text, status_color("success"))
            imgui.text_wrapped(S.PREFLIGHT_ONLY_BENIGN)
            imgui.pop_style_color()
        elif verdict == VERDICT_MATCH:
            imgui.push_style_color(imgui.Col_.text, status_color("success"))
            imgui.text(S.PREFLIGHT_MATCH)
            imgui.pop_style_color()
        if default_bytes:
            imgui.push_style_color(imgui.Col_.text, status_color("info"))
            imgui.text_wrapped(
                S.PREFLIGHT_DEFAULT_NOTE(default_bytes).format(bytes=default_bytes)
            )
            imgui.pop_style_color()
        if runtime_bytes:
            imgui.text_disabled(
                S.PREFLIGHT_RUNTIME_NOTE(runtime_bytes).format(bytes=runtime_bytes)
            )

        for part in report.load_state_unknown:
            imgui.text_disabled(_part_text(part, None))

        imgui.text_disabled(
            S.PREFLIGHT_SUMMARY_COUNTS.format(
                matched=contents.matched, changed=config_locations
            )
        )

        imgui.begin_disabled(self._save_dialog is not None)
        if imgui.button(S.PREFLIGHT_EXPORT):
            self._start_export(report)
        imgui.end_disabled()
        if self._export_error is not None:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self._export_error)
            imgui.pop_style_color()
        imgui.separator()
        rows = self._difference_rows(contents)
        if not rows:
            self._render_table(contents)
        elif begin_tab_bar("##preflight_tabs"):
            # The count is no part of the id: the tab stays open when another result comes in.
            label = S.PREFLIGHT_TAB_DIFFERENCES.format(count=len(rows))
            if imgui.begin_tab_item(f"{label}###preflight_differences")[0]:
                self._render_differences(rows + self._not_compared_rows(contents))
                imgui.end_tab_item()
            count = (
                len(contents.segments)
                + len(contents.properties)
                + len(contents.function_calls)
            )
            label = S.PREFLIGHT_TAB_MEMORY.format(count=count)
            if imgui.begin_tab_item(f"{label}###preflight_memory")[0]:
                self._render_table(contents)
                imgui.end_tab_item()
            imgui.end_tab_bar()

    @staticmethod
    def _not_compared_rows(contents: _Contents) -> tuple[DifferenceRow, ...]:
        """What the test did not compare, shown below the differences: they are not all there
        may be."""
        return (
            *(
                DifferenceRow(
                    location_text(diff),
                    S.PREFLIGHT_STATUS_NOT_READ,
                    "-",
                    unassigned=True,
                )
                for diff, _, _ in (*contents.segments, *contents.properties)
                if diff.unread_bytes
            ),
            *(
                DifferenceRow(
                    S.PREFLIGHT_FUNCTION_LABEL.format(
                        object=call.object_label, property=call.property_id
                    ),
                    S.PREFLIGHT_STATUS_NOT_COMPARED,
                    "-",
                    S.PREFLIGHT_FUNCTION_TOOLTIP,
                    unassigned=True,
                )
                for call in contents.function_calls
            ),
        )

    def _render_differences(self, rows: tuple[DifferenceRow, ...]) -> None:
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.resizable
        )
        avail = imgui.get_content_region_avail()
        if not begin_data_table(
            "##preflight_differences", 3, flags, imgui.ImVec2(avail.x, avail.y)
        ):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column(S.PREFLIGHT_COL_SETTING, stretch, 2.0)
        imgui.table_setup_column(S.PREFLIGHT_COL_DEVICE, stretch, 1.0)
        imgui.table_setup_column(S.PREFLIGHT_COL_PROJECT, stretch, 1.0)
        data_table_headers()
        # A device with another configuration differs in thousands of settings.
        clipper = imgui.ListClipper()
        clipper.begin(len(rows))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                self._render_difference(rows[index])
        imgui.end_table()

    @staticmethod
    def _render_difference(row: DifferenceRow) -> None:
        imgui.table_next_row()
        for column, text in enumerate((row.name, row.device, row.project)):
            imgui.table_set_column_index(column)
            # One line per row, as the clipper needs it.
            shown = " ".join(text.split())
            if len(shown) > _SHOWN_CHARACTERS:
                shown = f"{shown[:_SHOWN_CHARACTERS]}…"
            note = row.note if column == 1 else ""
            if note:
                shown += " (?)"
            cut = imgui.calc_text_size(shown).x > imgui.get_content_region_avail().x
            if row.unassigned:
                imgui.text_colored(status_color("warning"), shown)
            else:
                imgui.text(shown)
            if (cut or note) and imgui.is_item_hovered():
                imgui.set_tooltip(
                    "\n\n".join(part for part in (shown if cut else "", note) if part)
                )

    def _render_table(self, contents: _Contents) -> None:
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        avail = imgui.get_content_region_avail()
        if not begin_data_table(
            "##preflight", 4, flags, imgui.ImVec2(avail.x, avail.y)
        ):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        imgui.table_setup_column(S.PREFLIGHT_COL_LOCATION)
        imgui.table_setup_column(
            S.PREFLIGHT_COL_SIZE, imgui.TableColumnFlags_.width_fixed, px(70)
        )
        imgui.table_setup_column(
            S.PREFLIGHT_COL_STATUS, imgui.TableColumnFlags_.width_fixed, px(120)
        )
        imgui.table_setup_column(
            S.PREFLIGHT_COL_CHANGED, imgui.TableColumnFlags_.width_fixed, px(90)
        )
        data_table_headers()

        for segment, changed_bytes, category in contents.segments:
            self._render_row(
                self._segment_location(segment),
                len(segment.planned),
                changed_bytes,
                category=category,
            )
        for prop, changed_bytes, category in contents.properties:
            self._render_row(
                M.PREFLIGHT_PROP_LABEL.format(
                    object=prop.object_label, property=prop.property_id
                ),
                len(prop.planned),
                changed_bytes,
                category=category,
                default_tooltip=S.PREFLIGHT_FIXED_TOOLTIP,
            )
        for call in contents.function_calls:
            self._render_function_call(call)
        imgui.end_table()

    def _render_function_call(self, call: FunctionCall) -> None:
        """The row of a function property the test did not call."""
        imgui.table_next_row()
        imgui.table_set_column_index(0)
        imgui.text(
            S.PREFLIGHT_FUNCTION_LABEL.format(
                object=call.object_label, property=call.property_id
            )
        )
        imgui.table_set_column_index(1)
        imgui.text_disabled("-")
        imgui.table_set_column_index(2)
        self._status_cell(
            status_color("warning"),
            S.PREFLIGHT_STATUS_NOT_COMPARED,
            S.PREFLIGHT_FUNCTION_TOOLTIP,
        )
        imgui.table_set_column_index(3)
        imgui.text_disabled("-")

    @staticmethod
    def _segment_location(segment: SegmentDiff) -> str:
        """The segment's location column: its address, marked when in the user memory or in
        a coupler's filter table."""
        return location_text(segment)

    @staticmethod
    def _property_category(prop: PropertyDiff) -> str:
        """A property write is a configured value, unless it is a step of the procedure or the
        procedure's own fixed value."""
        return preflight_property_category(prop) or (
            _CAT_NOT_READ if prop.unread_bytes else _CAT_MATCH
        )

    def _segment_category(self, segment: SegmentDiff) -> str:
        """The segment's overall category, taking the most actionable of its bytes."""
        return preflight_segment_category(segment, self._runtime, self._driven) or (
            _CAT_NOT_READ if segment.unread_bytes else _CAT_MATCH
        )

    def _render_row(
        self,
        location: str,
        size: int,
        changed_bytes: int,
        category: str = _CAT_MATCH,
        default_tooltip: str | None = None,
    ) -> None:
        """One row of the table; ``default_tooltip`` explains a default other than the memory
        bits no parameter drives (a property's fixed value)."""
        imgui.table_next_row()
        imgui.table_set_column_index(0)
        imgui.text(location)
        imgui.table_set_column_index(1)
        imgui.text_disabled(f"{size} B")
        imgui.table_set_column_index(2)
        if category == _CAT_RUNTIME:
            self._status_cell(
                status_color("info"),
                S.PREFLIGHT_STATUS_RUNTIME,
                S.PREFLIGHT_RUNTIME_TOOLTIP,
            )
        elif category == _CAT_DEFAULT:
            self._status_cell(
                status_color("info"),
                S.PREFLIGHT_STATUS_DEFAULT,
                default_tooltip or S.PREFLIGHT_DEFAULT_TOOLTIP,
            )
        elif category == _CAT_CONFIG:
            self._status_cell(status_color("warning"), S.PREFLIGHT_STATUS_CHANGE, None)
        elif category == _CAT_NOT_READ:
            self._status_cell(
                status_color("warning"), S.PREFLIGHT_STATUS_NOT_READ, None
            )
        else:
            self._status_cell(status_color("success"), S.PREFLIGHT_STATUS_MATCH, None)
        imgui.table_set_column_index(3)
        imgui.text_disabled(str(changed_bytes) if changed_bytes else "-")

    @staticmethod
    def _status_cell(color: imgui.ImVec4, label: str, tooltip: str | None) -> None:
        imgui.push_style_color(imgui.Col_.text, color)
        imgui.text(label)
        imgui.pop_style_color()
        if tooltip is not None and imgui.is_item_hovered():
            imgui.set_tooltip(tooltip)

    def _start_export(self, report: PreflightReport) -> None:
        """Ask where to save the report, with the file dialog every export uses (in the browser UI
        a file of the server, downloaded to the browser if wanted)."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = re.sub(r'[<>:"/\\|?*\s]+', "_", self._label).strip("_") or "device"
        self._save_text = self._export_text(report)
        self._export_error = None
        self._save_dialog = file_dialogs.save_file(
            S.PREFLIGHT_EXPORT_TITLE,
            f"{name}-{stamp}.txt",
            [S.PREFLIGHT_TEXT_FILES, "*.txt", S.PREFLIGHT_ALL_FILES, "*"],
        )

    def _poll_export(self) -> None:
        dialog, text = self._save_dialog, self._save_text
        if dialog is None or not dialog.ready():
            return
        self._save_dialog, self._save_text = None, ""
        result = dialog.result()
        if not result:
            return
        path = Path(result)
        if not path.suffix:
            path = Path(file_dialogs.with_extension(result, ".txt"))
        try:
            write_whole_text(path, text)
            file_dialogs.saved(path)
        except OSError as exc:
            self._export_error = S.MEMORY_FILE_FAILED.format(error=exc)

    def _clipboard_text(self) -> str:
        header = f"{self._label}  {S.PREFLIGHT_SCOPE.format(scope=self._scope)}"
        if self._canceled:
            return f"{header}\n{M.OPERATION_CANCELED_BY_USER}"
        if self._error is not None:
            return f"{header}\n{S.PREFLIGHT_FAILED}: {self._error}"
        if self._report is not None:
            return f"{header}\n{self._export_text(self._report)}"
        return header

    def _export_text(self, report: PreflightReport) -> str:
        classes = classify_preflight(report, self._runtime, self._driven)
        verdict = preflight_verdict(report, classes).replace("_", " ")
        lines = [
            f"# Pre-flight {self._label} scope={self._scope} "
            f"generated={datetime.now().isoformat(timespec='seconds')}",
            f"result: {verdict} (configured={classes.config_bytes} "
            f"default={classes.default_bytes} device-managed={classes.runtime_bytes})",
            *(
                ["outdated: the project or the device was changed since this test"]
                if self._outdated
                else []
            ),
            report.summary(),
            "",
        ]
        contents = self._contents
        if contents is not None and (rows := self._difference_rows(contents)):
            lines.append(f"## differences ({len(rows)})")
            for row in rows:
                lines.append(row.name)
                lines.append(f"  device   : {row.device}")
                lines.append(f"  generated: {row.project}")
                if row.note:
                    lines.append(f"  note     : {row.note}")
            lines.append("")
        for segment in report.segments:
            lines.append(
                f"## {segment.space} {segment.address:#06x} ({len(segment.planned)}B) "
                f"changed={segment.changed_bytes}"
                + (f" unread={segment.unread_bytes}" if segment.unread_bytes else "")
            )
            lines.append(f"device   : {segment.current.hex()}")
            lines.append(f"generated: {segment.planned.hex()}")
        for prop in report.properties:
            lines.append(
                f"## object {prop.object_label} property {prop.property_id} "
                f"changed={prop.changed_bytes}"
                + (f" unread={prop.unread_bytes}" if prop.unread_bytes else "")
            )
            lines.append(f"device   : {prop.current.hex()}")
            lines.append(f"generated: {prop.planned.hex()}")
        return "\n".join(lines) + "\n"
