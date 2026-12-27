"""The "Compare devices" window: pick two devices and see where their configuration differs
(header, parameters, group objects). Pure diff logic lives in :mod:`device_diff`; this module only
builds snapshots on demand (cached) and renders the result."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.strings import get_locale
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.description import (
    description_icon_width,
    is_secure_device,
    render_device_marks,
    secure_icon_width,
    shows_description_icon,
)
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.icon_button import ICON_COPY, icon_button
from editor_gui.widgets.spinner import busy_bar
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.text_util import text_clipped_tooltip
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.plugins.project.device_diff import (
    AddressResolver,
    DeviceDiffResult,
    DiffRow,
    LinksResolver,
    diff_devices,
    snapshot_device,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.regional import RegionalFormat, regional_format

# Row colours (see ``status_color``): a warning when both devices have the item but it differs; an
# error when it is present on only one side (missing on the other — the empty cell shows which
# device lacks it).
_KIND_STATUS = {"changed": "warning", "added": "error", "removed": "error"}


def _header_label(key: str) -> str:
    """How the window calls the field ``key`` of the header."""
    return {
        "Name": M.CONFIGURE_NAME,
        "Address": S.CONFIGURE_INDIVIDUAL_ADDRESS,
        "Product": S.CONFIGURE_PRODUCT,
        "Application": M.CONFIGURE_APPLICATION,
    }.get(key, key)


def _one_line(text: str) -> str:
    """``text`` as one cell of a table pasted elsewhere, without its tabs and line breaks."""
    return re.sub(r"[\t\r\n]+", " ", text)


class DeviceComparePanel:
    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        get_links: LinksResolver,
        get_address: AddressResolver,
        get_revision: Callable[[], int],
        application_ready: Callable[[Device], bool] = lambda _device: True,
    ) -> None:
        self._get_devices = get_devices
        self._get_links = get_links
        self._get_address = get_address
        self._get_revision = get_revision
        # Whether a device's application is loaded; while not, it loads in the background.
        self._application_ready = application_ready
        # Nothing is compared until the user has chosen both devices.
        self._a_id: int | None = None
        self._b_id: int | None = None
        self._only_diff = True
        self._filter = ""
        # Cache the computed diff; device.get_ui() rebuilds the heavy DynamicUI, so recompute only
        # when the pair, the project revision or how values are written changes (never per frame).
        self._cache_key: tuple[int, int, int, str, RegionalFormat] | None = None
        self._result: DeviceDiffResult | None = None

    def reset(self) -> None:
        """Forget the chosen devices, the filter and the last comparison (another project)."""
        self._a_id = None
        self._b_id = None
        self._filter = ""
        self._cache_key = None
        self._result = None

    def set_primary(self, node_id: int) -> None:
        """Seed device A (from the Devices-tree context menu); keep B unless it is the same."""
        self._a_id = node_id
        if self._b_id == node_id:
            self._b_id = None
        self._cache_key = None

    def render(self) -> None:
        devices = self._get_devices()
        if len(devices) < 2:
            imgui.text_disabled(S.COMPARE_NEED_TWO)
            return
        by_id = {d.node_id: d for d in devices}
        # A chosen device that is gone (deleted, undone) is chosen no more.
        if self._a_id not in by_id:
            self._a_id = None
        if self._b_id not in by_id or self._b_id == self._a_id:
            self._b_id = None

        self._filter = filter_box("##cmp_filter", S.COMPARE_FILTER_HINT, self._filter)
        needle = self._filter.lower()
        visible = [d for d in devices if self._matches(d, needle)]
        # Both drop-downs side by side, device A left and device B right, as in the tables below.
        if imgui.begin_table("##cmp_pick", 2, imgui.TableFlags_.sizing_stretch_same):
            imgui.table_next_row()
            imgui.table_next_column()
            # Each lists the devices but the one chosen in the other.
            self._a_id = self._device_combo(
                "##cmp_a",
                self._a_id,
                [d for d in visible if d.node_id != self._b_id],
                by_id,
            )
            imgui.table_next_column()
            self._b_id = self._device_combo(
                "##cmp_b",
                self._b_id,
                [d for d in visible if d.node_id != self._a_id],
                by_id,
            )
            imgui.end_table()
        if self._a_id is None or self._b_id is None:
            imgui.text_disabled(S.COMPARE_CHOOSE_TWO)
            return
        a, b = by_id[self._a_id], by_id[self._b_id]
        result = self._diff(a, b)
        if result is None:
            return

        # The checkbox and the count centred on the copy button's line.
        top = imgui.get_cursor_pos_y()
        _, self._only_diff = checkbox(
            S.COMPARE_ONLY_DIFF, self._only_diff, centred=True
        )
        imgui.same_line()
        imgui.text_disabled(
            S.COMPARE_SUMMARY(result.difference_count).format(
                count=result.difference_count
            )
        )
        imgui.same_line()
        imgui.set_cursor_pos_y(top)
        # Copies the rows shown: off while "Only differences" leaves none.
        shown = any(
            not self._only_diff or row.kind != "same"
            for _title, rows in self._result_sections(result)
            for row in rows
        )
        if icon_button(ICON_COPY, "cmp_copy", S.COMPARE_COPY, enabled=shown):
            imgui.set_clipboard_text(self._clipboard_text(result, a, b))
        imgui.separator()

        for title, rows in self._result_sections(result):
            self._render_section(title, rows)

    def _result_sections(
        self, result: DeviceDiffResult
    ) -> list[tuple[str, list[DiffRow]]]:
        return [
            (
                S.COMPARE_SECTION_HEADER,
                [replace(row, label=_header_label(row.key)) for row in result.header],
            ),
            (S.COMPARE_SECTION_PARAMETERS, result.parameters),
            (S.COMPARE_SECTION_COM_OBJECTS, result.com_objects),
        ]

    def _clipboard_text(self, result: DeviceDiffResult, a: Device, b: Device) -> str:
        """Tab-separated ``Field<TAB>A<TAB>B`` of the shown rows (honouring 'only differences'),
        grouped by section — paste into a spreadsheet or text."""
        lines = [
            "\t".join(
                [
                    S.COMPARE_COL_FIELD,
                    _one_line(device_label(a)),
                    _one_line(device_label(b)),
                ]
            )
        ]
        for title, rows in self._result_sections(result):
            shown = [r for r in rows if not self._only_diff or r.kind != "same"]
            if not shown:
                continue
            lines.append(f"# {title}")
            lines.extend("\t".join(map(_one_line, (r.label, r.a, r.b))) for r in shown)
        return "\n".join(lines)

    def _diff(self, a: Device, b: Device) -> DeviceDiffResult | None:
        """The comparison of ``a`` with ``b``; None, with a bar that shows it, while their
        applications still load in the background (seconds for a large one)."""
        key = (
            a.node_id,
            b.node_id,
            self._get_revision(),
            get_locale(),
            regional_format(),
        )
        if self._cache_key == key and self._result is not None:
            return self._result
        # Both asked for, so both load at the same time.
        ready = [self._application_ready(a), self._application_ready(b)]
        if not all(ready):
            busy_bar(
                "##cmp_loading",
                imgui.ImVec2(-1, 0),
                S.COMPARE_LOADING.format(done=sum(ready), total=len(ready)),
            )
            return None
        self._result = diff_devices(
            snapshot_device(a, self._get_links, self._get_address),
            snapshot_device(b, self._get_links, self._get_address),
        )
        self._cache_key = key
        return self._result

    def _device_combo(
        self,
        combo_id: str,
        current: int | None,
        devices: list[Device],
        by_id: dict[int, Device],
    ) -> int | None:
        """A drop-down of ``devices`` that starts with "Select a device"; the chosen one's node
        id, or None while none is chosen."""
        cur = by_id.get(current) if current is not None else None
        description = cur.description.strip() if cur is not None else ""
        # Room after the dropdown for the KNX Data Secure shield and the description: the icon
        # (long) or the inline text (short).
        spacing = imgui.get_style().item_spacing.x
        if shows_description_icon(description):
            room = description_icon_width() + spacing
        elif description:
            room = imgui.calc_text_size(description).x + spacing
        else:
            room = 0.0
        if cur is not None and is_secure_device(cur.node_id):
            room += secure_icon_width() + spacing
        # The drop-down keeps at least half of its column, the description is cut after it.
        room = min(room, imgui.get_content_region_avail().x / 2)
        imgui.set_next_item_width(-room if room else -1)
        label = device_label(cur) if cur is not None else S.COMPARE_SELECT_DEVICE
        if begin_combo(combo_id, label):
            if imgui.selectable(
                f"{S.COMPARE_SELECT_DEVICE}##{combo_id}_none", cur is None
            )[0]:
                current = None
            for d in devices:
                if imgui.selectable(
                    f"{device_label(d)}##{combo_id}{d.node_id}",
                    d.node_id == current,
                )[0]:
                    current = d.node_id
                render_device_marks(d.node_id, d.description)
            end_combo()
        if cur is not None:
            render_device_marks(cur.node_id, description)
        return current

    @staticmethod
    def _matches(d: Device, needle: str) -> bool:
        if not needle:
            return True
        return needle in device_label(d).lower() or needle in d.description.lower()

    def _render_section(self, title: str, rows: list[DiffRow]) -> None:
        shown = [r for r in rows if not self._only_diff or r.kind != "same"]
        changed = sum(1 for r in rows if r.kind != "same")
        header = f"{title} ({changed})" if changed else title
        if not collapsing_header(
            f"{header}##cmp_{title}", imgui.TreeNodeFlags_.default_open
        ):
            return
        if not shown:
            imgui.text_disabled(S.COMPARE_NO_DIFFERENCES)
            return
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table(f"##cmp_tbl_{title}", 3, flags):
            return
        imgui.table_setup_column(
            S.COMPARE_COL_FIELD, imgui.TableColumnFlags_.width_stretch, 0.34
        )
        imgui.table_setup_column(
            S.COMPARE_COL_A, imgui.TableColumnFlags_.width_stretch, 0.33
        )
        imgui.table_setup_column(
            S.COMPARE_COL_B, imgui.TableColumnFlags_.width_stretch, 0.33
        )
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(shown))
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                self._render_row(shown[i])
        imgui.end_table()

    def _render_row(self, row: DiffRow) -> None:
        kind = _KIND_STATUS.get(row.kind)
        imgui.table_next_row()
        imgui.table_set_column_index(0)
        if kind is not None:
            imgui.text_colored(status_color(kind), row.label)
        else:
            text_clipped_tooltip(row.label)
        imgui.table_set_column_index(1)
        text_clipped_tooltip(row.a)
        imgui.table_set_column_index(2)
        text_clipped_tooltip(row.b)
