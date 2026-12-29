"""Mass Linker: link many communication objects at once, without ordering two parallel lists.

Instead of two positional lists, each object is a table row and its target is set explicitly
per row, so the order of rows never matters:

- **Object <> GA**: rows are com-objects; each row picks an existing group address (inline combo).
  Helpers fill the targets fast: "assign sequential from <address>" and "match by name".
- **Object <> Object**: rows are source com-objects; each row picks a target com-object. Every
  pair gets a freshly created group address (name template + optional start address, which "Find
  Free Range" sets to the next gap that is large enough for all of them). A pair that
  shares a group address already is left out, unless another address is typed for it.
- **Log**: chronological record of every mass operation.

The panel is imgui-only glue: the assignment logic is the pure :func:`sequential_targets` /
:func:`match_by_name`, and the create/link work is injected callbacks (implemented on the project
plugin over ``ProjectService``), so the logic is testable without a UI.
"""

from __future__ import annotations

import contextlib
import itertools
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    close_dialogs_here,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px, px_vec2
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.project_session import GetSession, SessionWatch, one_session
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.tree import node_label, tree_node
from editor_gui.widgets.x_button import x_button
from xknxeditor.app.device import address_order, device_label, object_size_text
from xknxeditor.app.local_time import time_text
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.object_linking import shared_group_addresses
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.device import ComObject, Device
    from xknxeditor.app.plugins.project.service import Assignment
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

type _SuggestionInputs = tuple[
    GroupAddressStyle,
    str,
    str,
    tuple[tuple[bool, str, str, str, str | None], ...],
    tuple[tuple[int, str], ...],
]

LinkResult = tuple[int, list[str]]  # (linked count, error messages)
# How long a note under the row buttons stays.
_NOTE_SECONDS = 4.0


def _iter_group_addresses(
    nodes: list[GroupRangeInfo],
) -> Iterator[GroupAddressInfo]:
    for node in nodes:
        yield from _iter_group_addresses(node.children)
        yield from node.group_addresses


def _dpt_label(co: ComObject) -> str:
    """Compact datapoint-type label for the table, e.g. '1.1' (or '-' when unset)."""
    major = _obj_major(co)
    if major is None:
        return "-"
    minor = _obj_minor(co)
    return f"{major}.{minor}" if minor is not None else str(major)


def _obj_major(co: ComObject) -> int | None:
    """The com-object's datapoint-type major number (for DPT compatibility), or None."""
    return getattr(getattr(co, "dpt", None), "major", None) or None


def _obj_minor(co: ComObject) -> int | None:
    """The com-object's datapoint subtype ('1.011' -> 11), or None when it has none."""
    dpt = getattr(co, "dpt", None)
    minor = getattr(dpt, "minor", None)
    return minor if getattr(dpt, "has_subtype", bool(minor)) else None


def _match_text(co: ComObject) -> str:
    """What an object is matched by: its name and its function ('B: Kanal B' 'Schalten'), as its
    row shows them, so the objects of one channel are told apart."""
    function = getattr(co, "function_text", "") or ""
    if function and function != co.name:
        return f"{co.name} {function}"
    return co.name


def _words(text: str) -> str:
    """``text`` in lower case with every run of punctuation and spaces one space, so
    'B: Kanal B-Schalten' and 'b kanal b schalten' compare equal."""
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def _co_text(co: ComObject) -> str:
    """Distinguishable com-object label: number, name, function, DPT and size — so objects that
    share a channel name (e.g. several 'G: Schlafzimmer') can still be told apart by their function
    ('Switch', 'Status', ...) in lists/combos."""
    parts = [f"#{co.number}", co.name or "?"]
    function = getattr(co, "function_text", "")
    if function and function != co.name:
        parts.append(function)
    dpt = _dpt_label(co)
    if dpt != "-":
        parts.append(dpt)
    if getattr(co, "object_size", ""):
        parts.append(object_size_text(co.object_size))
    return "  ".join(parts)


# The status color (see ``status_color``, None: dimmed) and glyph of each row status.
_STATUS_STYLE: dict[str, tuple[str | None, str]] = {
    "ready": ("success", "OK"),
    "ambiguous": ("warning", "!"),
    "incompatible": ("error", "x"),
    "unmatched": (None, "-"),
}


def _status_glyph(status: str) -> None:
    """The glyph of a row's ``status`` in its color."""
    kind, glyph = _STATUS_STYLE.get(status, _STATUS_STYLE["unmatched"])
    if kind is None:
        imgui.text_disabled(glyph)
    else:
        imgui.text_colored(status_color(kind), glyph)


def _status_of(
    target_ga: int | None,
    obj_major: int | None,
    ga_major: int | None,
    obj_minor: int | None = None,
    ga_minor: int | None = None,
) -> str:
    """Status of a chosen target: unmatched (no target), incompatible (DPT major differs),
    ambiguous (a DPT major is unknown, or both have a subtype and they differ, as a status
    1.011 on a switching address 1.001), or ready (majors match)."""
    if target_ga is None:
        return "unmatched"
    if obj_major is None or ga_major is None:
        return "ambiguous"
    if obj_major != ga_major:
        return "incompatible"
    if obj_minor is not None and ga_minor is not None and obj_minor != ga_minor:
        return "ambiguous"
    return "ready"


def _dpt_label_from_token(token: str | None) -> str:
    """Compact label of a group-address DPT token ('DPST-10-1' -> '10.1', 'DPT-1' -> '1'), as the
    objects' DPT column shows it; empty when unknown."""
    if not token:
        return ""
    parts = token.replace("DPST-", "").replace("DPT-", "").split("-")
    return ".".join(parts) if all(part.isdigit() for part in parts) else ""


def _dpt_major_from_token(token: str | None) -> int | None:
    """Major number from a group-address DPT token ('DPST-1-1'/'DPT-1' -> 1); None if unknown."""
    if not token:
        return None
    parts = token.replace("DPST-", "").replace("DPT-", "").split("-")
    return int(parts[0]) if parts and parts[0].isdigit() else None


def _dpt_minor_from_token(token: str | None) -> int | None:
    """Subtype from a group-address DPT token ('DPST-1-11' -> 11); None without one."""
    if not token or not token.startswith("DPST-"):
        return None
    parts = token.removeprefix("DPST-").split("-")
    if len(parts) != 2 or not parts[1].isdigit():
        return None
    return int(parts[1])


def _named_addresses(
    gas: list[tuple[int, str, int | None]],
) -> list[tuple[int, str, int | None]]:
    """``gas`` with the words of each name instead of the name, without those that have none."""
    return [(gid, words, gmaj) for gid, name, gmaj in gas if (words := _words(name))]


def _named_in(name: str, text: str) -> bool:
    """Whether the words ``text`` hold the address name ``name``, a short one as whole words."""
    return name in text if len(name) >= 3 else f" {name} " in f" {text} "


def autopair(
    obj_name: str,
    obj_major: int | None,
    gas: list[tuple[int, str, int | None]],
    *,
    obj_minor: int | None = None,
    ga_minors: dict[int, int | None] | None = None,
) -> tuple[int | None, str]:
    """Best existing group address for one object by name, constrained by DPT major.

    ``gas`` is ``(ga_id, ga_name, ga_major)``, ``ga_minors`` their subtypes. Names compare by
    their words (case, punctuation and spacing aside). Returns ``(ga_id, status)`` where status
    is: ``ready`` (name match + compatible/known-equal DPT), ``ambiguous`` (matched but DPT
    unknown on a side, or only a match of another subtype, as a status object 1.011 for a
    switching address 1.001), ``incompatible`` (only wrong-major matches exist — not assigned,
    must be fixed), or ``unmatched`` (no name match). Exact name wins over substring; among
    compatible matches the object's own subtype wins; first match in order wins.
    """
    return _pair(obj_name, obj_major, obj_minor, _named_addresses(gas), ga_minors or {})


def _pair(
    obj_name: str,
    obj_major: int | None,
    obj_minor: int | None,
    named: list[tuple[int, str, int | None]],
    minors: dict[int, int | None],
) -> tuple[int | None, str]:
    """:func:`autopair` with the addresses of :func:`_named_addresses`, which many objects can
    share."""
    key = _words(obj_name)
    if not key:
        return None, "unmatched"
    exact = [(gid, gmaj) for gid, low, gmaj in named if low == key]
    # Substring matching only for names long enough to be meaningful (avoids "on"/"1" matching
    # half the project); a shorter address name ("WC") has to be a word of the object's.
    contains = (
        [(gid, gmaj) for gid, low, gmaj in named if key in low or _named_in(low, key)]
        if len(key) >= 3
        else []
    )
    candidates = exact or contains
    if not candidates:
        return None, "unmatched"
    if obj_major is None:
        return candidates[0][0], "ambiguous"  # can't verify DPT
    compatible = [gid for gid, gmaj in candidates if gmaj == obj_major]
    if compatible and obj_minor is not None:
        same = [gid for gid in compatible if minors.get(gid) == obj_minor]
        unknown_minor = [gid for gid in compatible if minors.get(gid) is None]
        if not same and not unknown_minor:
            return compatible[
                0
            ], "ambiguous"  # only another subtype -> the user decides
        compatible = same or unknown_minor
    if len(compatible) == 1:
        return compatible[0], "ready"
    if len(compatible) > 1:
        return compatible[0], "ambiguous"  # several equally valid targets -> confirm
    unknown = [gid for gid, gmaj in candidates if gmaj is None]
    if unknown:
        return unknown[0], "ambiguous"
    return None, "incompatible"  # only different-major matches -> block


def sequential_targets(
    existing: list[tuple[int, int]], start_value: int, count: int
) -> list[int | None]:
    """Assign the first ``count`` existing group addresses with value >= ``start_value``.

    ``existing`` is ``(raw_value, ga_id)`` pairs (any order). Returns a list of ``count`` ga-ids
    (``None`` once the existing addresses run out), taken in ascending raw-value order — so N
    objects link to the next N existing addresses from a chosen start, no manual ordering needed.
    """
    ordered = sorted(v for v in existing if v[0] >= start_value)
    ids = [ga_id for _value, ga_id in ordered]
    return [ids[i] if i < len(ids) else None for i in range(count)]


GA_MAX_VALUE = 65535  # a KNX group address is a 16-bit value; 0 (0/0/0) is reserved.


def first_free_values(
    used: set[int], start: int, count: int, *, limit: int = GA_MAX_VALUE
) -> list[int]:
    """The next ``count`` group-address raw values >= ``max(start, 1)``, skipping ``used`` and 0.

    Mirrors the bulk linker's suggestion for object<->object links ("first available"
    address). ``used`` is not mutated; already-suggested values are skipped so a batch never
    proposes the same address twice. Never returns a value above ``limit`` (the 16-bit maximum):
    if the address space is exhausted, fewer than ``count`` values are returned.
    """
    taken = set(used)
    out: list[int] = []
    value = max(start, 1)
    while len(out) < count and value <= limit:
        if value not in taken:
            out.append(value)
            taken.add(value)
        value += 1
    return out


def start_address_allowed(field: str, style: GroupAddressStyle) -> str:
    """Why what is typed in ``field`` is refused when it is no group address in ``style``: the
    range allowed."""
    from xknxeditor.proj.core.addressing import format_ga

    return S.RANGE_ALLOWED.format(
        field=field,
        low=format_ga(1, style),
        high=format_ga(GA_MAX_VALUE, style),
    )


def match_by_name(name: str, existing: list[tuple[int, str]]) -> int | None:
    """Pick the existing group address whose name best matches ``name`` (or ``None``).

    Prefers a case-insensitive exact match, then a two-way substring containment. ``existing`` is
    ``(ga_id, ga_name)`` pairs; the first best match in list order wins.
    """
    key = name.strip().lower()
    if not key:
        return None
    contains: int | None = None
    for ga_id, ga_name in existing:
        low = ga_name.strip().lower()
        if low == key:
            return ga_id
        if contains is None and (key in low or low in key):
            contains = ga_id
    return contains


def _hint(text: str) -> None:
    """A greyed hint, wrapped to the panel so it stays readable in narrow layouts."""
    imgui.push_style_color(
        imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
    )
    imgui.text_wrapped(text)
    imgui.pop_style_color()


# Numbers the rows, for the ids of their fields.
_row_keys = itertools.count()


@dataclass
class _Row:
    """One source com-object with its chosen target (a group-address id or a target com-object)."""

    device_name: str
    co: ComObject
    target_ga: int | None = None
    target_co: ComObject | None = None
    status: str = "unmatched"  # unmatched | ready | ambiguous | incompatible
    multiple_matches: bool = False
    ga_addr: str = (
        ""  # object<->object: per-pair GA address override (empty = suggested)
    )
    ga_name: str = ""  # object<->object: per-pair GA name override (empty = suggested)
    target_device: str = (
        ""  # object<->object: the target object's device (address and name)
    )
    node_id: int = 0  # the device of ``co``
    target_node: int = 0  # the device of ``target_co``
    by_hand: bool = False  # the user picked the group address of the row, or none
    # object<->object: the target the shared group addresses were last read for, and their ids
    shared: tuple[int | None, list[int]] = (None, [])
    # object<->object: the typed address Link All linked it through
    linked_addr: str = ""
    # object<->object: why Link All refused the row, and what it asked for (see ``request``)
    refused: tuple[tuple[int | None, str, str], str] | None = None
    # Stays when rows above go, so a text being typed stays in the field of its row.
    key: int = field(default_factory=_row_keys.__next__)

    @property
    def label(self) -> str:
        return f"{self.device_name}  {_co_text(self.co)}"

    @property
    def request(self) -> tuple[int | None, str, str]:
        """What the user chose for the pair: the target object, the address and the name."""
        target = self.target_co.db_id if self.target_co is not None else None
        return target, self.ga_addr.strip(), self.ga_name.strip()

    @property
    def refusal(self) -> str:
        """Why Link All refused the pair, until something about it is changed."""
        if self.refused is None or self.refused[0] != self.request:
            return ""
        return self.refused[1]


@dataclass
class _LogEntry:
    time: str
    text: str


@dataclass
class _FlatGa:
    ga_id: int
    value: int
    text: str
    name: str
    major: int | None = None
    dpt: str = ""  # compact DPT label ('10.1'), empty when the address has none
    minor: int | None = None  # its DPT subtype, None without one


class MassLinkerPanel:
    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        get_range_tree: Callable[[], list[GroupRangeInfo]],
        is_open: Callable[[], bool],
        on_link_ga_co: Callable[[list[tuple[ComObject, int]]], LinkResult],
        on_link_co_co: Callable[
            [
                list[tuple[ComObject, ComObject, str, str]],
                Callable[[int, str], None],
            ],
            LinkResult,
        ],
        get_selected_node_id: Callable[[], int | None],
        group_style: Callable[[], GroupAddressStyle],
        get_links_for_co: Callable[[int], list[Assignment]] | None = None,
        get_session: GetSession = one_session,
        is_loading: Callable[[], bool] | None = None,
    ) -> None:
        self._session = SessionWatch(get_session)
        self._get_devices = get_devices
        self._get_range_tree = get_range_tree
        self._is_open = is_open
        self._on_link_ga_co = on_link_ga_co
        self._on_link_co_co = on_link_co_co
        self._get_selected_node_id = get_selected_node_id
        self._group_style = group_style
        # Resolves a com-object's existing links (id, group_address_id, is_sending) so a freshly
        # added object shows the group address it is ALREADY linked to instead of "no target".
        self._get_links_for_co = get_links_for_co
        # Whether a background task holds the project: it reads as empty meanwhile.
        self._is_loading = is_loading

        self._rows1: list[_Row] = []  # Object <> GA rows
        self._rows2: list[_Row] = []  # Object <> Object rows
        self._seq_start = ""  # "assign sequential from" address (tab 1)
        self._name_template = "{source}"
        self._co_start = ""  # start address for created GAs (tab 2)
        self._suggestion_cache: (
            tuple[_SuggestionInputs, dict[int, tuple[str, str]]] | None
        ) = None
        # What Find Free Range told and whether it found nothing, with the suggestions then shown:
        # it stands until they change.
        self._range_note: tuple[dict[int, tuple[str, str]], str, bool] | None = None
        # The range tree last read, and the group addresses _flat_gas listed from it.
        self._flat_cache: (
            tuple[list[GroupRangeInfo], list[_FlatGa], dict[int, _FlatGa]] | None
        ) = None

        # The objects of a row's device by their database id, with the list they come from.
        self._object_cache: dict[
            int, tuple[list[ComObject], dict[int | None, ComObject]]
        ] = {}

        self._log_entries: list[_LogEntry] = []
        self._result: _LogEntry | None = None
        self._result_errors: list[str] = []

        # Object picker state (adds rows to whichever list is active).
        self._pick_into: list[_Row] | None = None
        self._pick_obj_selected: set[int] = set()
        self._pick_filter = ""
        self._tgt_filter = ""  # shared search filter for the per-row target combo
        # The target combo lists only group addresses of the object's DPT (or without one).
        self._dpt_only = True
        self._problems_only = False  # table filter: hide rows that are already ready
        # Defer open_popup() to render()'s root scope (must match begin_popup_modal's id scope).
        self._open_obj_pending = False
        self._open_result_pending = False
        self._pending_remove: tuple[int, int] | None = None  # (tab, row index)
        # A short note under the row buttons (e.g. why '+ Selected Device' added nothing), shown
        # until the given time.
        self._notice: tuple[str, float] | None = None

    # -- rendering ---------------------------------------------------------

    def render(self) -> None:
        if self._session.switched():
            close_dialogs_here()
            self._reset()  # dropped project: queued db-ids are now stale
        if not self._is_open():
            _hint(S.ML_NO_PROJECT)
            return
        self._refresh_objects()
        if begin_tab_bar("##mass_linker_tabs"):
            if imgui.begin_tab_item(S.ML_TAB_GA_CO)[0]:
                self._render_ga_co_tab()
                imgui.end_tab_item()
            if imgui.begin_tab_item(S.ML_TAB_CO_CO)[0]:
                self._render_co_co_tab()
                imgui.end_tab_item()
            if imgui.begin_tab_item(S.ML_TAB_LOG)[0]:
                self._render_log_tab()
                imgui.end_tab_item()
            imgui.end_tab_bar()
        if self._open_obj_pending:
            imgui.open_popup(S.ML_PICK_OBJECTS_TITLE)
            self._open_obj_pending = False
        if self._open_result_pending:
            imgui.open_popup(S.ML_RESULT_TITLE)
            self._open_result_pending = False
        self._render_object_picker()
        self._render_result_popup()

    def _reset(self) -> None:
        self._rows1.clear()
        self._rows2.clear()
        self._pending_remove = None
        self._pick_into = None
        self._pick_obj_selected.clear()
        self._open_obj_pending = False
        self._open_result_pending = False
        self._suggestion_cache = None
        self._range_note = None
        self._flat_cache = None
        self._object_cache.clear()

    def _really_empty(self) -> bool:
        """Whether a read that gave nothing can be trusted when made again: a project held by a
        background task (e.g. rebuilding its devices after a language switch) reads as empty."""
        return self._is_loading is not None and not self._is_loading()

    def _refresh_objects(self) -> None:
        """Take the objects of the rows from the current devices, as the project may have changed
        since they were added: a renamed one shows its new name, and one that is gone (its device
        deleted, or hidden by a parameter) goes from the table, or as a target from its row.
        SQLite gives the ids of deleted objects to new ones, so the object must be the same one of
        the application too."""
        if not self._rows1 and not self._rows2:
            self._object_cache.clear()
            return
        devices = self._get_devices()
        if not devices:
            if not self._really_empty():
                return
            devices = self._get_devices()
        by_node = {device.node_id: device for device in devices}
        labels: dict[int, str] = {}

        def current(node_id: int, old: ComObject) -> ComObject | None:
            device = by_node.get(node_id)
            if device is None:
                return None
            if node_id not in labels:
                labels[node_id] = device_label(device)
                visible = device.get_visible_com_objects()
                cached = self._object_cache.get(node_id)
                if cached is None or cached[0] is not visible:
                    self._object_cache[node_id] = (
                        visible,
                        {co.db_id: co for co in visible},
                    )
            co = self._object_cache[node_id][1].get(old.db_id)
            return co if co is not None and co.id == old.id else None

        for rows in (self._rows1, self._rows2):
            kept: list[_Row] = []
            for row in rows:
                co = current(row.node_id, row.co)
                if co is None:
                    continue
                row.co = co
                row.device_name = labels[row.node_id]
                if row.target_co is not None:
                    row.target_co = current(row.target_node, row.target_co)
                    row.target_device = (
                        labels[row.target_node] if row.target_co is not None else ""
                    )
                kept.append(row)
            rows[:] = kept

    # -- Object <> GA tab --------------------------------------------------

    def _render_ga_co_tab(self) -> None:
        names = _button_names()
        _guide(
            S.ML_GUIDE_GA_CO,
            [
                S.ML_GUIDE_GA_CO_1.format(**names),
                S.ML_GUIDE_GA_CO_2.format(**names),
                S.ML_GUIDE_GA_CO_3.format(**names),
            ],
        )
        self._row_toolbar(self._rows1)
        flat, by_id = self._flat_gas()
        self._refresh_statuses(
            by_id
        )  # keep statuses fresh + drop targets deleted meanwhile

        # Exception-first summary: the table is a confirmation, so surface the problem counts.
        counts = {"ready": 0, "ambiguous": 0, "incompatible": 0, "unmatched": 0}
        for r in self._rows1:
            counts[r.status] = counts.get(r.status, 0) + 1
        if self._rows1:
            imgui.text_disabled(
                S.ML_SUMMARY.format(
                    ready=counts["ready"],
                    amb=counts["ambiguous"],
                    bad=counts["incompatible"],
                    none=counts["unmatched"],
                )
            )
            _continue_row(_checkbox_width(S.ML_SHOW_PROBLEMS))
            _, self._problems_only = checkbox(S.ML_SHOW_PROBLEMS, self._problems_only)

        # Room below for the buttons, more where they wrap onto further lines (a phone).
        below = (
            px(96.0)
            + _extra_lines(
                [
                    _button_width(S.ML_MATCH_NAME),
                    _field_width(px(120.0), S.ML_SEQ_FROM),
                    _button_width(S.ML_ASSIGN_SEQ),
                ]
            )
            * imgui.get_frame_height_with_spacing()
        )
        table_h = max(imgui.get_content_region_avail().y - below, px(120.0))
        if imgui.begin_child("##ml1_table", imgui.ImVec2(0.0, table_h)):
            self._render_ga_table(flat, by_id)
        imgui.end_child()
        self._apply_pending_remove()

        # Re-pair by name (DPT-constrained) or link to a contiguous existing block from a start.
        if imgui.button(S.ML_MATCH_NAME):
            self._match_all(flat)
        _continue_row(_field_width(px(120.0), S.ML_SEQ_FROM))
        imgui.set_next_item_width(px(120.0))
        _, self._seq_start = imgui.input_text(S.ML_SEQ_FROM, self._seq_start)
        _continue_row(_button_width(S.ML_ASSIGN_SEQ))
        # Not from the first address because of a typing error.
        start = self._sequential_start()
        imgui.begin_disabled(start is None)
        if imgui.button(S.ML_ASSIGN_SEQ) and start is not None:
            self._assign_sequential(flat, by_id, start)
        imgui.end_disabled()
        # Link everything with a target that isn't blocked by a DPT conflict.
        linkable = [
            r
            for r in self._rows1
            if r.target_ga in by_id and r.status != "incompatible"
        ]
        imgui.begin_disabled(not linkable)
        if imgui.button(S.ML_LINK_ALL.format(count=len(linkable)), imgui.ImVec2(-1, 0)):
            self._do_link_ga_co(linkable)
        imgui.end_disabled()

    def _render_ga_table(self, flat: list[_FlatGa], by_id: dict[int, _FlatGa]) -> None:
        if not self._rows1:
            _hint(S.ML_TABLE_EMPTY)
            return
        flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table("##ml1", 6, flags | imgui.TableFlags_.scroll_y):
            return
        imgui.table_setup_column("##st", imgui.TableColumnFlags_.width_fixed, px(22.0))
        imgui.table_setup_column(
            S.ML_COL_DEVICE, imgui.TableColumnFlags_.width_stretch, 0.26
        )
        imgui.table_setup_column(
            S.ML_COL_OBJECT, imgui.TableColumnFlags_.width_stretch, 0.26
        )
        imgui.table_setup_column(
            M.ML_COL_DPT, imgui.TableColumnFlags_.width_fixed, px(52.0)
        )
        imgui.table_setup_column(
            S.ML_COL_TARGET_GA, imgui.TableColumnFlags_.width_stretch, 0.36
        )
        imgui.table_setup_column("##rm", imgui.TableColumnFlags_.width_fixed, px(26.0))
        data_table_headers()
        for i, row in enumerate(self._rows1):
            if self._problems_only and row.status == "ready":
                continue
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            _status_glyph(row.status)
            if imgui.is_item_hovered():
                imgui.set_tooltip(_status_tip(row.status))
            imgui.table_set_column_index(1)
            imgui.text_unformatted(row.device_name)
            imgui.table_set_column_index(2)
            imgui.text_unformatted(_co_text(row.co))
            imgui.table_set_column_index(3)
            imgui.text_disabled(_dpt_label(row.co))
            imgui.table_set_column_index(4)
            self._target_ga_combo(row, flat, by_id)
            imgui.table_set_column_index(5)
            if _remove_button(f"rm1{i}"):
                self._pending_remove = (1, i)
        imgui.end_table()

    def _target_ga_combo(
        self, row: _Row, flat: list[_FlatGa], by_id: dict[int, _FlatGa]
    ) -> None:
        cur = by_id.get(row.target_ga) if row.target_ga is not None else None
        label = f"{cur.text}  {cur.name}" if cur else S.ML_TARGET_NONE
        imgui.set_next_item_width(-1)
        if begin_combo(f"##tga{row.key}", label, imgui.ComboFlags_.height_large):
            self._tgt_filter = filter_box(
                f"##tgaflt{row.key}", S.ML_FILTER_HINT, self._tgt_filter
            )
            _, self._dpt_only = checkbox(S.ML_MATCHING_DPT_ONLY, self._dpt_only)
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.ML_MATCHING_DPT_TIP)
            flt = self._tgt_filter.strip().lower()
            if imgui.selectable(S.ML_TARGET_NONE, row.target_ga is None)[0]:
                self._set_target(row, None, by_id, by_hand=True)
            obj_major = _obj_major(row.co)
            for g in flat:
                if self._dpt_only:
                    # Same main type; an address without one takes the object's when linked.
                    if None not in (obj_major, g.major) and g.major != obj_major:
                        continue
                    text = f"{g.text}  {g.name}"
                else:
                    text = f"{g.text}  {g.name}  ({g.dpt or S.ML_GA_NO_DPT})"
                if flt and flt not in text.lower():
                    continue
                if imgui.selectable(f"{text}##g{g.ga_id}", g.ga_id == row.target_ga)[0]:
                    self._set_target(row, g.ga_id, by_id, by_hand=True)
            end_combo()

    @staticmethod
    def _set_target(
        row: _Row,
        ga_id: int | None,
        by_id: dict[int, _FlatGa],
        *,
        by_hand: bool = False,
    ) -> None:
        row.target_ga = ga_id
        row.by_hand = by_hand
        row.multiple_matches = False
        MassLinkerPanel._refresh_target(row, by_id)

    @staticmethod
    def _refresh_target(row: _Row, by_id: dict[int, _FlatGa]) -> None:
        ga_id = row.target_ga
        ga = by_id.get(ga_id) if ga_id is not None else None
        row.status = _status_of(
            ga_id,
            _obj_major(row.co),
            ga.major if ga is not None else None,
            _obj_minor(row.co),
            ga.minor if ga is not None else None,
        )

        if row.multiple_matches and row.status == "ready":
            row.status = "ambiguous"

    def _refresh_statuses(self, by_id: dict[int, _FlatGa]) -> None:
        """Recompute the status of assigned rows from the current tree; a target that was deleted
        meanwhile is cleared so it can't be linked to a dead id. Unassigned rows keep their status
        (unmatched/incompatible) from the last pairing until the user re-pairs.

        While the project is busy (e.g. rebuilding its devices after a language switch) it reads
        as one without group addresses: the targets stay until it can be read."""
        if not by_id:
            if not self._really_empty():
                return
            by_id = self._flat_gas()[1]
        for row in self._rows1:
            if row.target_ga is None:
                continue
            if row.target_ga not in by_id:
                self._set_target(row, None, by_id)
            else:
                self._refresh_target(row, by_id)

    def _autopair_rows(self, flat: list[_FlatGa], *, only_empty: bool) -> None:
        """Fill row targets by DPT-constrained name matching. Recomputes status for every row;
        only rows without a target are (re)assigned unless ``only_empty`` is False, and of these not
        the ones the user chose no address for."""
        # Split into words once for all rows, and only when a row is matched by name.
        named: list[tuple[int, str, int | None]] | None = None
        minors = {g.ga_id: g.minor for g in flat}
        by_id = {g.ga_id: g for g in flat}
        for row in self._rows1:
            if only_empty and (row.target_ga is not None or row.by_hand):
                self._refresh_target(row, by_id)  # refresh status only
                continue
            if named is None:
                named = _named_addresses([(g.ga_id, g.name, g.major) for g in flat])
            ga_id, status = _pair(
                _match_text(row.co),
                _obj_major(row.co),
                _obj_minor(row.co),
                named,
                minors,
            )
            self._set_target(row, ga_id, by_id)
            # A compatible target can still be one of several equally good matches.
            row.multiple_matches = status == "ambiguous" and row.status == "ready"
            row.status = status

    def _match_all(self, flat: list[_FlatGa]) -> None:
        self._autopair_rows(flat, only_empty=False)

    def _sequential_start(self) -> int | None:
        """The address Assign Sequential starts from (0, before all, when none is given), or None
        while the text is no group address."""
        return self._typed_start(self._seq_start, 0)

    def _typed_start(self, text: str, lowest: int) -> int | None:
        """The start address in ``text`` (``lowest`` when none is given), or None while it is no
        group address."""
        from xknxeditor.proj.core.addressing import parse_ga

        if not text.strip():
            return lowest
        try:
            return parse_ga(text, self._group_style())
        except ValueError:
            return None

    def _assign_sequential(
        self, flat: list[_FlatGa], by_id: dict[int, _FlatGa], start: int
    ) -> None:
        targets = sequential_targets(
            [(g.value, g.ga_id) for g in flat], start, len(self._rows1)
        )
        for row, ga_id in zip(self._rows1, targets, strict=True):
            self._set_target(row, ga_id, by_id)

    # -- Object <> Object tab ----------------------------------------------

    def _render_co_co_tab(self) -> None:
        names = _button_names()
        _guide(
            S.ML_GUIDE_CO_CO,
            [
                S.ML_GUIDE_CO_CO_1.format(**names),
                S.ML_GUIDE_CO_CO_2.format(**names),
                S.ML_GUIDE_CO_CO_3.format(**names),
                S.ML_GUIDE_CO_CO_4,
            ],
        )
        self._row_toolbar(self._rows2)
        suggestions = self._co_suggestions()
        # Room below for the fields, more where they wrap onto a further line (a phone).
        below = (
            px(116.0)
            + _extra_lines(
                [
                    _field_width(px(220.0), S.ML_NAME_TEMPLATE),
                    _field_width(px(140.0), S.ML_START_ADDRESS),
                    _button_width(S.ML_FIND_RANGE),
                ]
            )
            * imgui.get_frame_height_with_spacing()
            + imgui.calc_text_size(
                self._start_note()[0], wrap_width=imgui.get_content_region_avail().x
            ).y
            + imgui.get_style().item_spacing.y
        )
        table_h = max(imgui.get_content_region_avail().y - below, px(120.0))
        if imgui.begin_child("##ml2_table", imgui.ImVec2(0.0, table_h)):
            self._render_co_table(suggestions)
        imgui.end_child()
        self._apply_pending_remove()

        imgui.set_next_item_width(px(220.0))
        _, self._name_template = imgui.input_text(
            S.ML_NAME_TEMPLATE, self._name_template
        )
        _continue_row(_field_width(px(140.0), S.ML_START_ADDRESS))
        imgui.set_next_item_width(px(140.0))
        _, self._co_start = imgui.input_text(S.ML_START_ADDRESS, self._co_start)
        _continue_row(_button_width(S.ML_FIND_RANGE))
        imgui.begin_disabled(not self._can_find_range())
        if imgui.button(S.ML_FIND_RANGE):
            self._find_free_range()
        imgui.end_disabled()
        note, refused = self._start_note()
        if refused:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(note)
            imgui.pop_style_color()
        else:
            _hint(note)
        paired = self._linkable_rows()
        imgui.begin_disabled(not paired)
        if imgui.button(S.ML_LINK_ALL.format(count=len(paired)), imgui.ImVec2(-1, 0)):
            self._do_link_co_co()
        imgui.end_disabled()

    def _start_note(self) -> tuple[str, bool]:
        """The line below the start address, and whether it tells what is wrong with it: no
        group address, too little room from there on, or no free range found."""
        text = self._co_start.strip()
        if self._typed_start(text, 1) is None:
            return start_address_allowed(S.ML_START_ADDRESS, self._group_style()), True
        suggestions = self._co_suggestions()
        if self._range_note is not None and self._range_note[0] is suggestions:
            return self._range_note[1:]
        if text and any(
            not address and not self._rows2[i].ga_addr.strip()
            for i, (address, _name) in suggestions.items()
        ):
            return S.NO_ROOM_FROM.format(start=text), True
        return S.ML_START_HINT, False

    def _can_find_range(self) -> bool:
        """Whether a row needs an address and the start address is one. Not while the project is
        busy: it reads as one without group addresses then."""
        if self._typed_start(self._co_start, 1) is None:
            return False
        if self._is_loading is not None and self._is_loading():
            return False
        # Without the suggestions, which read all group addresses: this is asked in every frame.
        return any(
            row.target_co is not None
            and not row.ga_addr.strip()
            and not self._is_done(row)
            for row in self._rows2
        )

    def _find_free_range(self) -> None:
        """Put the start of the next gap with room for all rows that need an address into the
        start address, or tell why there is none."""
        from xknxeditor.proj.core.addressing import (
            format_ga,
            free_block,
            group_capacity,
            in_same_group,
        )

        style = self._group_style()
        start = self._typed_start(self._co_start, 1)
        if start is None:
            return
        done = [self._is_done(row) for row in self._rows2]
        count = len(self._rows_to_address(done))
        used = {ga.value for ga in self._flat_gas()[0]} | self._typed_values(done)
        note = ""
        found = None
        if count > (limit := group_capacity(style)):
            note = S.ML_RANGE_TOO_MANY.format(count=count, limit=limit)
        elif (found := free_block(used, start, count, style)) is None:
            note = S.ML_RANGE_NONE.format(start=format_ga(start, style))
        else:
            if self._co_start.strip() and not in_same_group(start, found, style):
                note = S.ML_RANGE_ELSEWHERE.format(
                    start=format_ga(start, style), found=format_ga(found, style)
                )
            self._co_start = format_ga(found, style)
        self._range_note = (
            (self._co_suggestions(), note, found is None) if note else None
        )

    def _rows_to_address(self, done: list[bool]) -> list[int]:
        """The rows that get a new group address and have none typed. ``done`` tells for each row
        whether it is linked already."""
        return [
            i
            for i, row in enumerate(self._rows2)
            if row.target_co is not None and not done[i] and not row.ga_addr.strip()
        ]

    def _typed_values(self, done: list[bool]) -> set[int]:
        """The group addresses typed in the rows that are not linked already."""
        from xknxeditor.proj.core.addressing import parse_ga

        style = self._group_style()
        values: set[int] = set()
        for row, is_done in zip(self._rows2, done, strict=True):
            if not is_done and (typed := row.ga_addr.strip()):
                with contextlib.suppress(ValueError, IndexError):
                    values.add(parse_ga(typed, style))
        return values

    def _shared(self, row: _Row) -> list[int]:
        """The ids of the group addresses both objects of the row are linked to. While the project
        is busy it reads as one without links: what was read last for the pair counts then."""
        if row.target_co is None or self._get_links_for_co is None:
            return []
        ids = shared_group_addresses(self._get_links_for_co, row.co, row.target_co)
        target = row.target_co.db_id
        busy = self._is_loading is not None and self._is_loading()
        if not ids and busy and row.shared[0] == target:
            return row.shared[1]
        row.shared = (target, ids)
        return ids

    def _is_done(self, row: _Row) -> bool:
        """Whether Link All leaves the row out: its objects share a group address, and the user
        typed no other one to link them through as well."""
        shared = self._shared(row)
        if not shared:
            return False
        typed = row.ga_addr.strip()
        if typed in ("", row.linked_addr):
            return True

        from xknxeditor.proj.core.addressing import parse_ga

        try:
            value = parse_ga(typed, self._group_style())
        except (ValueError, IndexError):
            return False
        by_id = self._flat_gas()[1]
        return any(ga_id in by_id and by_id[ga_id].value == value for ga_id in shared)

    def _linkable_rows(
        self,
    ) -> list[tuple[_Row, tuple[ComObject, ComObject, str, str]]]:
        """Each row to link that shows source, target, group address and name, with these: none
        while the start address is no group address. A row has no address when none is free from
        the start address on."""
        if self._typed_start(self._co_start, 1) is None:
            return []
        # The table and footer can change rows or inputs after the frame's hints were built.
        suggestions = self._co_suggestions()
        pairs: list[tuple[_Row, tuple[ComObject, ComObject, str, str]]] = []
        for i, row in enumerate(self._rows2):
            if row.target_co is None or self._is_done(row):
                continue
            sugg_addr, sugg_name = suggestions.get(i, ("", row.co.name))
            address = row.ga_addr.strip() or sugg_addr
            if address:
                name = row.ga_name.strip() or sugg_name
                pairs.append((row, (row.co, row.target_co, address, name)))
        return pairs

    def _co_suggestions(self) -> dict[int, tuple[str, str]]:
        """Per-row suggested (group-address, name) for paired object<->object rows, keyed by row
        index, without the pairs that are linked already. Address = first free value from the
        (optional) start, none while that is no group address; name = the template. These are
        shown as editable defaults; a non-empty per-row override wins over the suggestion."""
        from xknxeditor.proj.core.addressing import format_ga

        style = self._group_style()
        done = [self._is_done(row) for row in self._rows2]
        rows = tuple(
            (
                is_done,
                row.ga_addr,
                row.ga_name,
                row.co.name,
                row.target_co.name if row.target_co is not None else None,
            )
            for row, is_done in zip(self._rows2, done, strict=True)
        )
        # The tree read can temporarily return an empty list while the project is busy.
        # Compare the inputs actually read each frame, including in-place tree edits.
        addresses = tuple(
            (ga.address, ga.name)
            for ga in _iter_group_addresses(self._get_range_tree())
        )
        inputs = (style, self._co_start, self._name_template, rows, addresses)
        if self._suggestion_cache is not None and self._suggestion_cache[0] == inputs:
            return self._suggestion_cache[1]

        # Manual overrides are reserved before suggesting values for any row.
        used = {value for value, _ in addresses} | self._typed_values(done)
        # Count existing GA names so generated names stay unique across the whole project (and the
        # batch): a repeated base name gets a "(2)", "(3)", ... suffix.
        name_counts: dict[str, int] = {}
        for _, name in addresses:
            key = name.strip().lower()
            if key:
                name_counts[key] = name_counts.get(key, 0) + 1
        for row, is_done in zip(self._rows2, done, strict=True):
            if is_done:
                continue
            if row.target_co is not None and (name := row.ga_name.strip()):
                name_counts[name.lower()] = 1
        # Not from the first address because of a typing error.
        start = self._typed_start(self._co_start, 1)
        paired = [i for i, r in enumerate(self._rows2) if r.target_co is not None]
        # Only rows without a typed address need a suggested one; skipping the others means a
        # typed override never "wastes" a free value and leaves a gap for the remaining rows.
        need_addr = self._rows_to_address(done)
        values = (
            first_free_values(used, start, len(need_addr)) if start is not None else []
        )
        addr_by_row = {
            i: format_ga(values[k], style)
            for k, i in enumerate(need_addr)
            if k < len(values)
        }
        out: dict[int, tuple[str, str]] = {}
        for slot, i in enumerate(paired):
            if done[i]:
                continue  # keeps its number, so the others keep theirs
            row = self._rows2[i]
            assert row.target_co is not None
            if row.ga_name.strip():
                out[i] = (addr_by_row.get(i, ""), "")
                continue
            try:
                base = (self._name_template or "{source}").format(
                    source=row.co.name, target=row.target_co.name, n=slot + 1
                )
            except (KeyError, IndexError, ValueError, AttributeError, TypeError):
                base = row.co.name or f"GA {slot + 1}"
            base = base[:MAX_NAME]
            # Make the name unique vs existing GAs AND earlier batch rows: suffix "(2)", "(3)",
            # ... and skip any suffix that is itself already taken (e.g. an existing "Foo (2)").
            if base.strip().lower() not in name_counts:
                name = base
            else:
                n = 2
                while _numbered(base, n).strip().lower() in name_counts:
                    n += 1
                name = _numbered(base, n)
            name_counts[name.strip().lower()] = (
                1  # reserve the chosen name for later rows
            )
            out[i] = (addr_by_row.get(i, ""), name)
        self._suggestion_cache = (inputs, out)
        return out

    def _render_co_table(self, suggestions: dict[int, tuple[str, str]]) -> None:
        if not self._rows2:
            _hint(S.ML_TABLE_EMPTY)
            return
        flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table("##ml2_status", 7, flags | imgui.TableFlags_.scroll_y):
            return
        imgui.table_setup_column(
            S.ML_COL_OBJECT, imgui.TableColumnFlags_.width_stretch, 0.34
        )
        imgui.table_setup_column(
            M.ML_COL_DPT, imgui.TableColumnFlags_.width_fixed, px(52.0)
        )
        imgui.table_setup_column(
            S.ML_COL_TARGET_CO, imgui.TableColumnFlags_.width_stretch, 0.34
        )
        imgui.table_setup_column(
            S.ML_COL_GA_ADDR, imgui.TableColumnFlags_.width_fixed, px(96.0)
        )
        imgui.table_setup_column(
            S.ML_COL_GA_NAME, imgui.TableColumnFlags_.width_stretch, 0.32
        )
        imgui.table_setup_column(
            S.ML_COL_STATUS, imgui.TableColumnFlags_.width_stretch, 0.24
        )
        imgui.table_setup_column("##rm", imgui.TableColumnFlags_.width_fixed, px(28.0))
        data_table_headers()
        candidates = self._all_objects()
        for i, row in enumerate(self._rows2):
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            imgui.text_unformatted(row.label)
            imgui.table_set_column_index(1)
            imgui.text_disabled(_dpt_label(row.co))
            imgui.table_set_column_index(2)
            self._target_co_combo(row, candidates)
            sugg_addr, sugg_name = suggestions.get(i, ("", ""))
            imgui.table_set_column_index(3)
            self._ga_field(f"##gaadr{row.key}", row, "ga_addr", sugg_addr)
            imgui.table_set_column_index(4)
            self._ga_field(
                f"##ganame{row.key}",
                row,
                "ga_name",
                sugg_name,
                enabled=not self._is_done(row),
            )
            imgui.table_set_column_index(5)
            self._pair_status(row)
            imgui.table_set_column_index(6)
            if _remove_button(f"rm2{i}"):
                self._pending_remove = (2, i)
        imgui.end_table()

    def _pair_status(self, row: _Row) -> None:
        """Why the last Link All refused the pair, else the group addresses its objects share."""
        if row.refusal and not self._is_done(row):
            text, kind = row.refusal, "error"
        else:
            by_id = self._flat_gas()[1]
            shared = [by_id[ga].text for ga in self._shared(row) if ga in by_id]
            if not shared:
                return
            text = S.ML_PAIR_LINKED.format(addresses=", ".join(shared))
            kind = "success"
        # Wrapped, as a touch screen has no tooltip for what is cut off.
        imgui.push_style_color(imgui.Col_.text, status_color(kind))
        imgui.text_wrapped(text)
        imgui.pop_style_color()

    @staticmethod
    def _ga_field(
        ident: str, row: _Row, attr: str, suggestion: str, *, enabled: bool = True
    ) -> None:
        """Editable per-pair GA field: the suggestion is shown as a hint while empty, so the user
        sees the address/name that will be created and can override it. Disabled until paired."""
        imgui.set_next_item_width(-1)
        imgui.begin_disabled(row.target_co is None or not enabled)
        if attr == "ga_name":
            changed, value = limited_input(ident, row.ga_name, MAX_NAME, suggestion)
        else:
            changed, value = imgui.input_text_with_hint(
                ident, suggestion, getattr(row, attr)
            )
        if changed:
            setattr(row, attr, value)
        imgui.end_disabled()

    def _target_co_combo(
        self, row: _Row, candidates: list[tuple[str, int, ComObject]]
    ) -> None:
        """The partner object: every device's objects under a header with the device's address and
        name, devices in address order. The filter matches the device or the object."""
        label = (
            f"{row.target_device}  ·  {_co_text(row.target_co)}"
            if row.target_co is not None
            else S.ML_TARGET_NONE
        )
        imgui.set_next_item_width(-1)
        opened = begin_combo(f"##tco{row.key}", label, imgui.ComboFlags_.height_large)
        if row.target_co is not None and imgui.is_item_hovered():
            imgui.set_tooltip(label)  # device and object, cut off in a narrow column
        if not opened:
            return
        self._tgt_filter = filter_box(
            f"##tcoflt{row.key}", S.ML_FILTER_HINT, self._tgt_filter
        )
        _, self._dpt_only = checkbox(S.ML_MATCHING_DPT_ONLY, self._dpt_only)
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.ML_MATCHING_DPT_OBJECT_TIP)
        flt = self._tgt_filter.strip().lower()
        obj_major = _obj_major(row.co)
        # One entry per line: a device header (no object) or an object under the last header, with
        # the device's name and id.
        entries: list[tuple[str, ComObject | None, str, int]] = []
        header = ""
        for dev_label, node_id, co in candidates:
            if co.db_id == row.co.db_id:
                continue  # can't link an object to itself
            co_major = _obj_major(co)
            if (
                self._dpt_only
                and None not in (obj_major, co_major)
                and co_major != obj_major
            ):
                continue
            text = _co_text(co)
            if flt and flt not in dev_label.lower() and flt not in text.lower():
                continue
            if dev_label != header:
                header = dev_label
                entries.append((dev_label, None, dev_label, node_id))
            entries.append((text, co, dev_label, node_id))
        if imgui.selectable(S.ML_TARGET_NONE, row.target_co is None)[0]:
            row.target_co = None
            row.target_device = ""
        clipper = imgui.ListClipper()
        clipper.begin(len(entries))
        while clipper.step():
            for k in range(clipper.display_start, clipper.display_end):
                text, co, dev_label, node_id = entries[k]
                if co is None:
                    imgui.text_disabled(text)
                    continue
                selected = row.target_co is not None and row.target_co.db_id == co.db_id
                imgui.indent()
                if imgui.selectable(f"{text}##c{co.db_id}", selected)[0]:
                    row.target_co = co
                    row.target_device = dev_label
                    row.target_node = node_id
                imgui.unindent()
        end_combo()

    # -- shared rows -------------------------------------------------------

    def _row_toolbar(self, rows: list[_Row]) -> None:
        if imgui.button(S.ML_ADD_DEVICE):
            self._add_selected_device(rows)
        _continue_row(_button_width(S.ML_ADD_OBJECTS))
        if imgui.button(S.ML_ADD_OBJECTS):
            self._open_object_picker(rows)
        _continue_row(_button_width(S.ML_CLEAR_ALL))
        imgui.begin_disabled(not rows)
        if imgui.button(S.ML_CLEAR_ALL):
            rows.clear()
        imgui.end_disabled()
        count = S.ML_COUNT(len(rows)).format(count=len(rows))
        _continue_row(imgui.calc_text_size(count).x)
        imgui.text_disabled(count)
        if self._notice is not None:
            text, until = self._notice
            if time.monotonic() < until:
                # On its own line under the buttons, where it is seen after the click.
                imgui.text_colored(status_color("warning"), text)
            else:
                self._notice = None

    def _apply_pending_remove(self) -> None:
        if self._pending_remove is None:
            return
        tab, i = self._pending_remove
        self._pending_remove = None
        rows = self._rows1 if tab == 1 else self._rows2
        if 0 <= i < len(rows):
            rows.pop(i)

    def _add_selected_device(self, rows: list[_Row]) -> None:
        """Add the selected device's objects, or say briefly why nothing was added."""
        node_id = self._get_selected_node_id()
        dev = (
            next((d for d in self._get_devices() if d.node_id == node_id), None)
            if node_id is not None
            else None
        )
        if dev is None:
            self._note(S.ML_NOTE_NO_DEVICE)
            return
        if not any(co.db_id is not None for co in dev.get_visible_com_objects()):
            self._note(S.ML_NOTE_NO_OBJECTS.format(device=device_label(dev)))
        elif not self._append_objects(rows, dev):
            self._note(S.ML_NOTE_ALL_LISTED.format(device=device_label(dev)))
        self._fill_new_rows(rows)

    def _note(self, text: str) -> None:
        self._notice = (text, time.monotonic() + _NOTE_SECONDS)

    def _append_objects(
        self, rows: list[_Row], device: Device, only: set[int] | None = None
    ) -> int:
        """Add the device's objects (``only`` those with these ids) not in ``rows`` yet; returns
        how many were added."""
        existing = {r.co.db_id for r in rows}
        added = 0
        for co in device.get_visible_com_objects():
            if (
                co.db_id is not None
                and co.db_id not in existing
                and (only is None or co.db_id in only)
            ):
                added += 1
                row = _Row(device_label(device), co, node_id=device.node_id)
                # Pre-fill the target from the object's existing link so an already-linked object
                # shows its group address instead of "no target" (autopair only fills the rest).
                row.target_ga = self._existing_target_ga(co.db_id)
                rows.append(row)
                existing.add(co.db_id)
        return added

    def _fill_new_rows(self, rows: list[_Row]) -> None:
        """Match the rows just added that have no group address yet by name."""
        if rows is self._rows1:
            self._autopair_rows(self._flat_gas()[0], only_empty=True)

    def _existing_target_ga(self, co_db_id: int) -> int | None:
        """The group address this com-object is already linked to (sending link preferred), or None."""
        if self._get_links_for_co is None:
            return None
        links = self._get_links_for_co(co_db_id)
        if not links:
            return None
        sending = next((a for a in links if a.is_sending), None)
        return (sending or links[0]).group_address_id

    def _all_objects(self) -> list[tuple[str, int, ComObject]]:
        """Every device's objects with the device's address and name and its id, devices in
        address order and objects by number."""
        out: list[tuple[str, int, ComObject]] = []
        devices = sorted(
            self._get_devices(), key=lambda d: address_order(d.individual_address)
        )
        for device in devices:
            label = device_label(device)
            for co in sorted(device.get_visible_com_objects(), key=lambda c: c.number):
                if co.db_id is not None:
                    out.append((label, device.node_id, co))
        return out

    def _flat_gas(self) -> tuple[list[_FlatGa], dict[int, _FlatGa]]:
        """Every group address by its value, and by its id. Listed again only for another tree:
        the project makes a new one after each change and never edits the one it returned."""
        tree = self._get_range_tree()
        if self._flat_cache is not None and self._flat_cache[0] is tree:
            return self._flat_cache[1:]
        out = [
            _FlatGa(
                ga.id,
                ga.address,
                ga.text,
                ga.name,
                _dpt_major_from_token(ga.datapoint_type),
                _dpt_label_from_token(ga.datapoint_type),
                _dpt_minor_from_token(ga.datapoint_type),
            )
            for ga in _iter_group_addresses(tree)
        ]
        out.sort(key=lambda g: g.value)
        by_id = {g.ga_id: g for g in out}
        self._flat_cache = (tree, out, by_id)
        return out, by_id

    # -- object picker -----------------------------------------------------

    def _open_object_picker(self, rows: list[_Row]) -> None:
        self._pick_into = rows
        self._pick_obj_selected.clear()
        self._pick_filter = ""
        self._open_obj_pending = True

    def _render_object_picker(self) -> None:
        if not begin_dialog(S.ML_PICK_OBJECTS_TITLE, width=520.0, height=460.0):
            return
        self._pick_filter = filter_box(
            "##ml_pick_flt", S.ML_FILTER_HINT, self._pick_filter
        )
        flt = self._pick_filter.strip().lower()
        if imgui.begin_child("##ml_pick_tree", px_vec2(0.0, 340.0)):
            for device in self._get_devices():
                cos = [
                    co
                    for co in device.get_visible_com_objects()
                    if co.db_id is not None
                    and (
                        not flt
                        or flt in co.name.lower()
                        or flt in device_label(device).lower()
                    )
                ]
                if not cos:
                    continue
                header = node_label(device_label(device), f"dev{device.node_id}")
                if tree_node(header, imgui.TreeNodeFlags_.default_open):
                    # One click grabs every object of the device (the "drop a device" speed-up),
                    # off while they all are.
                    imgui.begin_disabled(
                        all(co.db_id in self._pick_obj_selected for co in cos)
                    )
                    if imgui.button(f"{S.ML_SELECT_ALL}##all{device.node_id}"):
                        for co in cos:
                            self._pick_obj_selected.add(co.db_id)  # type: ignore[arg-type]
                    imgui.end_disabled()
                    for co in cos:
                        assert co.db_id is not None
                        checked = co.db_id in self._pick_obj_selected
                        changed, new = checkbox(
                            f"{_co_text(co)}##co{co.db_id}", checked
                        )
                        if changed:
                            self._toggle(self._pick_obj_selected, co.db_id, new)
                    imgui.tree_pop()
        imgui.end_child()
        clicked = dialog_buttons(S.ML_ADD_SELECTED, S.ML_CANCEL)
        if clicked == 0:
            self._add_selected_objects()
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _add_selected_objects(self) -> None:
        if self._pick_into is None:
            return
        for device in self._get_devices():
            self._append_objects(self._pick_into, device, self._pick_obj_selected)
        self._fill_new_rows(self._pick_into)
        self._pick_into = None

    @staticmethod
    def _toggle(target: set[int], value: int, on: bool) -> None:
        if on:
            target.add(value)
        else:
            target.discard(value)

    # -- actions -----------------------------------------------------------

    def _do_link_ga_co(self, rows: list[_Row]) -> None:
        request = [(r.co, r.target_ga) for r in rows if r.target_ga is not None]
        count, errors = self._on_link_ga_co(request)
        self._record(M.ML_LINK_GA_CO_DONE(count).format(count=count), errors)

    def _do_link_co_co(self) -> None:
        """Link the pairs and note in their rows what became of them."""
        rows = self._linkable_rows()
        before = [len(self._shared(row)) for row, _pair in rows]
        reasons: dict[int, str] = {}
        count, errors = self._on_link_co_co(
            [pair for _row, pair in rows], reasons.__setitem__
        )
        for i, (row, _spec) in enumerate(rows):
            reason = reasons.get(i, "")
            if not reason and len(self._shared(row)) == before[i]:
                # Not refused itself, but taken back with all the others.
                reason = " ".join(errors)
            row.refused = (row.request, reason) if reason else None
            if not reason:
                row.linked_addr = row.ga_addr.strip()
        self._record(M.ML_LINK_CO_CO_DONE(count).format(count=count), errors)

    def _record(self, summary: str, errors: list[str]) -> None:
        text = summary
        if errors:
            text += "  " + S.ML_ERRORS(len(errors)).format(count=len(errors))
        self._log_entries.append(_LogEntry(time_text(datetime.now()), text))
        self._result = self._log_entries[-1]
        self._result_errors = errors
        self._open_result_pending = True

    def _render_log_tab(self) -> None:
        _desc(S.ML_DESC_LOG)
        imgui.begin_disabled(not self._log_entries)
        if imgui.button(S.ML_LOG_CLEAR):
            self._log_entries.clear()
        imgui.end_disabled()
        imgui.separator()
        if not self._log_entries:
            _hint(S.ML_LOG_EMPTY)
            return
        if imgui.begin_child("##ml_log"):
            for entry in reversed(self._log_entries):
                imgui.text_wrapped(f"[{entry.time}]  {entry.text}")
        imgui.end_child()

    def _render_result_popup(self) -> None:
        if not begin_dialog(S.ML_RESULT_TITLE, width=QUESTION_WIDTH):
            return
        if self._result is not None:
            imgui.text_wrapped(self._result.text)
        for err in self._result_errors:
            imgui.text_wrapped(err)
        if dialog_buttons(S.ML_OK) == 0:
            imgui.close_current_popup()
        end_dialog()


def _desc(text: str) -> None:
    """A dimmed, wrapping one-liner describing what a tab is for."""
    imgui.push_text_wrap_pos(0.0)
    imgui.text_disabled(text)
    imgui.pop_text_wrap_pos()
    imgui.spacing()


def _status_tip(status: str) -> str:
    """What a row's status mark means."""
    return {
        "ready": S.ML_STATUS_READY,
        "ambiguous": S.ML_STATUS_AMBIGUOUS,
        "incompatible": S.ML_STATUS_INCOMPATIBLE,
    }.get(status, S.ML_STATUS_UNMATCHED)


def _remove_button(str_id: str) -> bool:
    """A square "x" button as high as the row's drop-downs and fields (a small button has no
    frame padding and sits lower)."""
    side = imgui.get_frame_height()
    return x_button(str_id, imgui.ImVec2(side, side))


def _continue_row(width: float) -> None:
    """Continue the row when an item ``width`` wide still fits, else start a new line (a narrow
    window, a phone)."""
    imgui.same_line()
    if imgui.get_content_region_avail().x < width:
        imgui.new_line()


def _extra_lines(widths: list[float]) -> int:
    """How many more lines than one a row of items this wide takes in the current window, when
    each item that does not fit starts a new line (see :func:`_continue_row`)."""
    room = imgui.get_content_region_avail().x
    spacing = imgui.get_style().item_spacing.x
    lines, used = 0, -1.0
    for width in widths:
        if used < 0 or used + spacing + width > room:
            lines += 1
            used = width
        else:
            used += spacing + width
    return max(0, lines - 1)


def _button_width(label: str) -> float:
    return imgui.calc_text_size(label).x + 2 * imgui.get_style().frame_padding.x


def _checkbox_width(label: str) -> float:
    style = imgui.get_style()
    return (
        imgui.get_frame_height()
        + style.item_inner_spacing.x
        + imgui.calc_text_size(label).x
    )


def _field_width(width: float, label: str) -> float:
    """An input of ``width`` with its label beside it."""
    return (
        width + imgui.get_style().item_inner_spacing.x + imgui.calc_text_size(label).x
    )


def _guide(intro: str, steps: list[str]) -> None:
    """What a tab is for, then its steps, each numbered on a line of its own; a step that wraps
    stays indented under its text."""
    imgui.push_style_color(
        imgui.Col_.text, imgui.get_style().color_(imgui.Col_.text_disabled)
    )
    imgui.text_wrapped(intro)
    indent = imgui.calc_text_size("9.").x + imgui.get_style().item_spacing.x
    for number, step in enumerate(steps, 1):
        start = imgui.get_cursor_pos_x()
        imgui.text_unformatted(f"{number}.")
        imgui.same_line(start + indent)
        imgui.text_wrapped(step)
    imgui.pop_style_color()
    imgui.spacing()


def _numbered(name: str, number: int) -> str:
    """``name`` with a number to tell it from others, no longer than a name may be."""
    suffix = f" ({number})"
    return name[: MAX_NAME - len(suffix)] + suffix


def _button_names() -> dict[str, str]:
    """The buttons the guides refer to, by the names they show."""
    return {
        "add_device": S.ML_ADD_DEVICE,
        "add_objects": S.ML_ADD_OBJECTS,
        "match": S.ML_MATCH_NAME,
        "sequential": S.ML_ASSIGN_SEQ,
        "link_all": S.ML_LINK_ALL_NAME,
    }
