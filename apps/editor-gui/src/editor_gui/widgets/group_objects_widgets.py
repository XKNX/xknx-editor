"""The "Group Objects" table: each com-object with its assigned group addresses and flags,
including the group-address assignment column with linking/unlinking.
"""

import time
from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from functools import lru_cache
from typing import Any, NamedTuple, Protocol

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

# The module, not status_color: the theme module imports the widgets package itself.
from editor_gui import theme
from editor_gui.color import sending_green, themed
from editor_gui.widgets import text_layout
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, combo, combo_entry, end_combo
from editor_gui.widgets.description import tooltip_beside, wrapped_tooltip
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    begin_tool_window,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_value import dpt_label
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import (
    button_width,
    checkbox_width,
    same_line_if_fits,
    text_width,
)
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.object_jump import ObjectJump
from editor_gui.widgets.project_session import GetSession, SessionWatch, one_session
from editor_gui.widgets.strings import S
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
    freeze_header,
    table_header,
    table_header_menu,
)
from editor_gui.widgets.text_util import fit_text
from editor_gui.widgets.tree import (
    VisibleRows,
    node_label,
    row_height,
    scroll_while_dragging,
    tree_node,
)
from editor_gui.widgets.whole_number import whole_number
from xknxeditor.app.controlling_parameters import (
    ControllingParameter,
    controlling_parameters,
    label_and_value,
)
from xknxeditor.app.device import (
    FLAG_LABELS,
    ComObject,
    Device,
    com_object_display_name,
    com_object_search_texts,
    flag_letter,
    flag_name,
    object_size_text,
    priority_text,
)
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.dpt_formats import (
    english_name,
    english_type_name,
    translated_name,
    type_name,
)
from xknxeditor.app.word_search import (
    Words,
    has_words,
    missing_words,
    search_text,
    search_words,
)
from xknxeditor.prod.parser_v2.ui import UiNode
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.text_limits import MAX_NAME

# One com-object → group-address link: (assignment_id, group_address_id, text, is_sending).
GroupLink = tuple[int, int, str, bool]
# Resolver: com-object db id -> its links.
GroupLinkResolver = Callable[[int], list[GroupLink]]
# All assignable group addresses: (group_address_id, text).
GroupAddressCatalog = Callable[[], list[tuple[int, str]]]
# Paste a com-object's copied links onto a target: (target_db_id, [(ga_id, is_sending)], replace,
# the texts of the group addresses by their ids when they were copied). Whether it has them now.
PasteLinks = Callable[[int, list[tuple[int, bool]], bool, dict[int, str]], bool]
# The flags of group objects of a device (by their references) in the product, without what was
# changed on the device; those not known are left out.
ProductFlags = Callable[[Device, Sequence[str]], Mapping[str, Mapping[str, bool]]]
# The size of a main datapoint type, spelled as a group object's size; None when unknown.
TypeSize = Callable[[int], str | None]


# The columns before those of the flags: "#", name, type, length, priority and group addresses.
_FIRST_FLAG_COLUMN = 6


def _flag_text(attr: str, locked: bool = False) -> str:
    """The flag's name, with a note when the product locks it, and below it what the flag does."""
    name = flag_name(attr)
    does = {
        "communication": S.FLAG_HELP_COMMUNICATION,
        "read": S.FLAG_HELP_READ,
        "write": S.FLAG_HELP_WRITE,
        "transmit": S.FLAG_HELP_TRANSMIT,
        "update": S.FLAG_HELP_UPDATE,
        "read_on_init": S.FLAG_HELP_READ_ON_INIT,
    }[attr]
    return f"{S.TOOLTIP_LOCKED.format(name=name) if locked else name}\n{does}"


class RowDrop(Protocol):
    """What can be dropped on the rows of the table."""

    @property
    def dragging(self) -> bool:
        """Whether something is being dragged that a row may take."""
        ...

    def row(
        self, area: internal.ImRect, item_id: int, com_objects: Sequence[ComObject]
    ) -> None:
        """The row at ``area`` on the screen as a place to drop on, for ``com_objects``."""
        ...


class AddressUsers(Protocol):
    """The group objects linked with a group address: ``short`` for its row in the window for
    linking, ``whole`` to list them."""

    @property
    def short(self) -> str: ...

    @property
    def whole(self) -> str: ...


class CheckedEdits(NamedTuple):
    """What changes several group objects of a device (by their references) at once, each one
    undo step: a flag, the priority (None: the application's), and links by their ids."""

    set_flag: Callable[[Device, Sequence[str], str, bool], None]
    set_priority: Callable[[Device, Sequence[str], str | None], None]
    remove_links: Callable[[Sequence[int]], None]


@dataclass(frozen=True)
class PasteNotes:
    """What to tell of a paste of copied group objects, besides its links."""

    copied: int
    targets: int
    pasted: int
    # The pairs left out as their sizes differ, e.g. "#1 Switch (1 Bit) → #2 Dim (4 Bit)".
    wrong_size: tuple[str, ...] = ()


# Run a paste made of many edits as one, all of them or none, and tell what it returns.
PasteWhole = Callable[[Callable[[], PasteNotes]], None]


def paste_untold(paste: Callable[[], PasteNotes]) -> None:
    paste()


def sizes_differ(first: str, second: str) -> bool:
    """Whether two object sizes are known and not the same (a variable length is not known)."""
    known = all(size.endswith(("Bit", "Byte", "Bytes")) for size in (first, second))
    return known and first != second


def _with_size(com_object: ComObject) -> str:
    name = com_object_display_name(com_object)
    return f"#{com_object.number} {name} ({object_size_text(com_object.object_size)})"


@dataclass
class _CopiedObject:
    """One source com-object's configuration on the clipboard: its links and flag values."""

    links: list[tuple[int, bool]]  # (ga_id, is_sending), in the source's display order
    # attr -> value (C/R/W/T/U)
    flags: dict[str, bool] = field(default_factory=dict[str, bool])
    # ga_id -> its address and name, to name one that is deleted before pasting
    addresses: dict[int, str] = field(default_factory=dict[int, str])
    # The flags of its product, None when not known.
    product_flags: Mapping[str, bool] | None = None
    size: str = ""
    # Its number, name and size, to name it when it is left out.
    text: str = ""


class _PickerAddress(NamedTuple):
    """A group address in the window for linking: the texts shown, the text searched and the size
    of its datapoint type (None without a type or when the size is unknown)."""

    id: int
    text: str
    type: str
    search: str
    size: str | None

    def fits(self, object_size: str | None) -> bool:
        """Whether its size is that of an object, as far as both are known."""
        return self.size is None or object_size is None or self.size == object_size


@dataclass
class _PickerGroup:
    """A group range in the window for linking, with what is shown in it."""

    id: int
    label: str
    groups: "list[_PickerGroup]"
    addresses: list[_PickerAddress]


# Of each group range by its id, its group addresses in the window for linking.
_PickerTexts = dict[int, list[_PickerAddress]]


@dataclass
class _PickerRows:
    """What the window for linking lists, worked out once for each ``source`` (the project's groups
    or addresses: another list after each change), names of the types, search, set of linked
    addresses and size the addresses have to fit (None: any)."""

    source: list[Any]
    names: Mapping[str, str]
    linked: set[int]
    words: Words
    size: str | None
    groups: list[_PickerGroup]
    addresses: list[_PickerAddress]
    texts: _PickerTexts
    # The addresses the arrow keys go through, from top to bottom: what a search found (every
    # group is open then), or a list without groups.
    found: list[_PickerAddress]


# Colour of the last value a group address was seen carrying, by what the object does with it
# (its flags): amber = the object sends, blue = it receives, teal = both; grey-blue when the flags
# say neither. An object's older value (a different address updated more recently) is dimmed.
# Each as (on dark themes, on light themes).
_SENT_COLOR = (imgui.ImVec4(0.92, 0.74, 0.42, 1.0), imgui.ImVec4(0.62, 0.36, 0.0, 1.0))
_RECEIVED_COLOR = (
    imgui.ImVec4(0.45, 0.7, 0.92, 1.0),
    imgui.ImVec4(0.1, 0.38, 0.7, 1.0),
)
_BOTH_COLOR = (imgui.ImVec4(0.45, 0.82, 0.72, 1.0), imgui.ImVec4(0.0, 0.5, 0.42, 1.0))
_LIVE_COLOR = (imgui.ImVec4(0.6, 0.6, 0.66, 1.0), imgui.ImVec4(0.4, 0.4, 0.46, 1.0))


# The line above a table row takes the row's first pixel.
_ROW_LINE = 1


def _sign_size() -> tuple[int, int]:
    """The side of the "x" and the "+" of the link buttons and the width of their strokes, in
    whole pixels: a stroke as wide as the sign's middle, so it has a middle pixel row."""
    stroke = max(1, round(px(1.0)))
    side = round(px(5.0))
    return side + (side - stroke) % 2, stroke


def _row_room() -> int:
    """The height of a row of fields below its line."""
    style = imgui.get_style()
    return round(imgui.get_frame_height() + 2 * style.cell_padding.y) - _ROW_LINE


def _link_button_size() -> imgui.ImVec2:
    """The "x" of a linked group address and the "+" below them: one size for both, with the
    sign in its middle on whole pixels; a text line high (one more pixel where that leaves as
    much room above as below it in a row of fields)."""
    side, _ = _sign_size()
    width = round(imgui.calc_text_size("+").x + 2 * imgui.get_style().frame_padding.x)
    height = round(imgui.get_text_line_height())
    if (_row_room() - height) % 2:
        height += 1
    return imgui.ImVec2(width + (width - side) % 2, height + (height - side) % 2)


def ga_range_label(node: Any) -> str:
    """A group range as the group-address tree shows it: number and name ("1/2  Lights")."""
    base = node.name or f"[{node.id}]"
    number = getattr(node, "address", "")
    return f"{number}  {base}" if number else base


def _link_gap() -> int:
    """The room above, beside, between and below the link buttons of a cell."""
    return (_row_room() - round(_link_button_size().y)) // 2


def _link_button(str_id: str, sign: str) -> bool:
    """A link button with an "x" or a "+" of whole pixels in its middle; whether it was
    pressed."""
    size = _link_button_size()
    pressed = imgui.button(f"##{str_id}", size)
    low = imgui.get_item_rect_min()
    side, stroke = _sign_size()
    x = round(low.x + (size.x - side) / 2)
    y = round(low.y + (size.y - side) / 2)
    draw = imgui.get_window_draw_list()
    color = imgui.get_color_u32(imgui.Col_.text)

    def dot(left: float, top: float, width: float, height: float) -> None:
        draw.add_rect_filled(
            imgui.ImVec2(x + left, y + top),
            imgui.ImVec2(x + left + width, y + top + height),
            color,
        )

    if sign == "+":
        middle = (side - stroke) // 2
        dot(0, middle, side, stroke)
        dot(middle, 0, stroke, side)
    else:
        for step in range(side - stroke + 1):
            dot(step, step, stroke, stroke)
            dot(side - stroke - step, step, stroke, stroke)
    return pressed


def _begin_link_buttons() -> None:
    """Start the group addresses cell: its buttons are as far from each other as the first one
    from the cell's top and left edge and the last one from its bottom, a lone "+" in the
    middle of a row of fields."""
    style = imgui.get_style()
    gap = _link_gap()
    imgui.set_cursor_pos_y(
        imgui.get_cursor_pos_y() + gap + _ROW_LINE - style.cell_padding.y
    )
    imgui.indent(gap - style.cell_padding.x)
    imgui.push_style_var(
        imgui.StyleVar_.item_spacing, imgui.ImVec2(style.item_spacing.x, gap)
    )


def _end_link_buttons() -> None:
    """End the cell ``_begin_link_buttons`` started: the row reaches as far below the last
    button."""
    style = imgui.get_style()
    imgui.pop_style_var()
    gap = _link_gap()
    imgui.unindent(gap - style.cell_padding.x)
    below = _row_room() - gap - round(_link_button_size().y)
    window = internal.get_current_window()
    bottom = imgui.get_item_rect_max().y + below - style.cell_padding.y
    window.dc.cursor_max_pos.y = max(window.dc.cursor_max_pos.y, bottom)


def _text_beside() -> None:
    """Texts after a link button on its line start at its top, so that they sit in its middle
    (a button would put them a frame padding lower)."""
    internal.get_current_window().dc.prev_line_text_base_offset = 0.0


# How often a text is wrapped narrower at most until its lines fit as drawn, each time by twice as
# much: a cell narrower than a letter never holds one.
_WRAP_TRIES = 8


# The current font, its size and the scaling, as far as they tell how wide a text is.
_Font = tuple[str, float, float]


def _current_font() -> _Font:
    return imgui.get_font().get_debug_name(), text_layout.font_size(), px(1.0)


@lru_cache(maxsize=8192)
def _wrapped(text: str, width: float, _font: _Font) -> tuple[str, float]:
    """``text`` with a line feed wherever a cell ``width`` wide needs one, and its width on one
    line, both in the current font. Kept until the text, the width or the font changes: the rows
    in view are drawn in each frame."""
    whole = imgui.calc_text_size(text).x
    if whole <= width:
        return text, whole
    # The lines are measured with kerning but drawn without, which can be a little wider.
    room = width
    lines = text
    for attempt in range(_WRAP_TRIES):
        lines = "\n".join(text_layout.wrap(text, room))
        over = imgui.calc_text_size(lines).x - width
        if over <= 0:
            break
        room -= over * 2**attempt
    return lines, whole


def _needs_width(left: float, width: float) -> None:
    """Text from ``left`` on the screen would take ``width`` without being wrapped: what "Size
    Column to Fit" makes the column."""
    window = internal.get_current_window()
    window.dc.cursor_max_pos.x = max(window.dc.cursor_max_pos.x, left + width)


def _cell_text(text: str, font: _Font, color: imgui.ImVec4 | None = None) -> None:
    """``text`` in the current ``font``, wrapped at the right edge of the table cell from the
    cursor, as one item."""
    lines, whole = _wrapped(text, imgui.get_content_region_avail().x, font)
    if color is not None:
        imgui.text_colored(color, lines)
    else:
        imgui.text(lines)
    if lines is not text:
        _needs_width(imgui.get_item_rect_min().x, whole)


def _place_value(text: str, value: str) -> None:
    """Move the cursor to where the last ``value`` of a group address goes: beside its ``text``,
    the item just drawn, or right below it where the two do not fit on one line of the cell."""
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    imgui.same_line()
    width = imgui.calc_text_size(value).x
    one_line = high.y - low.y < 2 * imgui.get_text_line_height()
    if one_line and width <= imgui.get_content_region_avail().x:
        return
    spacing = imgui.get_style().item_spacing.x
    _needs_width(low.x, imgui.calc_text_size(text).x + spacing + width)
    imgui.set_cursor_screen_pos(imgui.ImVec2(low.x, high.y))


def _dim(color: imgui.ImVec4) -> imgui.ImVec4:
    """A faded variant, for a value older than the object's most recent one."""
    return imgui.ImVec4(color.x, color.y, color.z, 0.5)


# The share of a row in the link picker its datapoint type gets at least, when the name is too long
# for both.
_PICKER_TYPE_SHARE = 0.4
# The least width of the search field with the choice by links beside it.
_SEARCH_WIDTH = 160.0
# Width of the group-address link picker: wide enough for "address + full name" without clipping.
_PICKER_WIDTH = 460.0
# The width the users of an address are wrapped at in the popup of its row.
_USERS_WIDTH = 300.0
# The rows its list shows at least, however low the window is.
_PICKER_ROWS = 5
# The highest number of each part of a group address with three levels.
_HIGHEST_MAIN, _HIGHEST_MIDDLE, _HIGHEST_SUB = 31, 7, 255
# The share of the screen's width a text in the menu of a group object takes at most.
_MENU_SHARE = 0.8
# Valid per-instance ComObjectInstanceRef @Priority values (ComObjectPriority_t).
_PRIORITIES = ("Low", "High", "Alert")


def _value_role(com_object: ComObject) -> tuple[str, imgui.ImVec4]:
    """How the object uses the bus, from its flags: it sends (Transmit/Read), receives
    (Write/Update), or both; a label and colour for its value. This is the object's actual
    direction, distinct from which group address is marked sending."""
    flags = com_object.flags
    sends = flags.transmit or flags.read
    receives = flags.write or flags.update
    if sends and receives:
        return S.GROUP_OBJECTS_VALUE_SENT_RECEIVED, themed(*_BOTH_COLOR)
    if sends:
        return S.GROUP_OBJECTS_VALUE_SENT, themed(*_SENT_COLOR)
    if receives:
        return S.GROUP_OBJECTS_VALUE_RECEIVED, themed(*_RECEIVED_COLOR)
    return "", themed(*_LIVE_COLOR)


def _object_matches(
    com_object: ComObject,
    get_links: GroupLinkResolver,
    words: Words,
    names: Mapping[str, str],
) -> bool:
    """Whether every one of ``words`` is in a text of the object's row or in a group address
    linked to it; its type is found by its English name too when ``names`` translate it."""
    texts = com_object_search_texts(com_object)
    texts.append(english_type_name(com_object.dpt, names))
    if translated := translated_name(com_object.dpt.token, names):
        texts.append(translated)
    left = missing_words(words, search_text(texts))
    db_id = com_object.db_id
    if not left or db_id is None:
        return not left
    links = get_links(db_id)
    return has_words(left, search_text(text for _aid, _ga, text, _sending in links))


def _has_link(com_object: ComObject, get_links: GroupLinkResolver) -> bool:
    return com_object.db_id is not None and bool(get_links(com_object.db_id))


class LinkFilter(IntEnum):
    """Which group objects the table shows by their links, in the order of the drop-down."""

    ALL = 0
    LINKED = 1
    WITHOUT_LINK = 2


class _RowSize(NamedTuple):
    """What a row took when it was drawn: its height, and the width of what is in each of its
    cells (without those of the flags, which are the same in every row)."""

    height: float
    widths: tuple[float, ...]


def _on_table(window: internal.Window) -> bool:
    """Whether the keyboard is in the table that scrolls in ``window``."""
    focused = imgui.get_current_context().nav_window
    return focused is not None and focused.id_ == window.id_  # pyright: ignore[reportUnnecessaryComparison]


def _focus(window: internal.Window) -> tuple[int, bool]:
    """The item of the table the keyboard is on (0: none), and whether it was drawn yet in this
    frame: which it is with its row."""
    context = imgui.get_current_context()
    return context.nav_id if _on_table(window) else 0, context.nav_id_is_alive


def _open_popup(level: int) -> tuple[bool, bool]:
    """Whether a menu or a drop-down is open, ``level`` popups deep, and whether it was drawn yet
    in this frame: which it is with the row it belongs to."""
    popups = imgui.get_current_context().open_popup_stack
    if len(popups) <= level:
        return False, False
    window = popups[level].window
    return True, window is not None and window.active  # pyright: ignore[reportUnnecessaryComparison]


def _key_looks_for_target(window: internal.Window) -> bool:
    """Whether a pressed key (an arrow, Page Down, End, Tab, …) looks among the items drawn in
    this frame for the one to move to."""
    return imgui.get_current_context().nav_any_request and _on_table(window)


class GroupObjectsTable:
    def __init__(
        self,
        set_flag: Callable[[Device, str, str, bool], None],
        on_link: Callable[[int, int], None],
        on_unlink: Callable[[int], None],
        on_auto_create_gas: Callable[[Device, list[ComObject], str, str], str | None]
        | None = None,
        suggest_ga: Callable[[Device, ComObject], tuple[str, str]] | None = None,
        get_name_template: Callable[[], str] | None = None,
        set_name_template: Callable[[str], None] | None = None,
        on_create_and_link: Callable[[Device, ComObject, str, str], str | None]
        | None = None,
        group_style: Callable[[], object] | None = None,
        next_free_sub: Callable[[int, int], int] | None = None,
        get_ga_range_tree: Callable[[], list[Any]] | None = None,
        on_navigate_ga: Callable[[int], None] | None = None,
        on_paste_links: PasteLinks | None = None,
        paste_whole: PasteWhole = paste_untold,
        product_flags: ProductFlags = lambda _device, _ids: {},
        on_set_dpt: Callable[[Device, str, str | None], None] | None = None,
        on_set_priority: Callable[[Device, str, str | None], None] | None = None,
        on_set_description: Callable[[Device, str, str | None], None] | None = None,
        ga_menu: Callable[[int, ComObject], None] | None = None,
        get_latest_value: Callable[[str, str | None], tuple[str, str, float] | None]
        | None = None,
        get_session: GetSession = one_session,
        tell: Callable[[str], None] | None = None,
        dpt_names: Callable[[], Mapping[str, str]] = dict,
        type_size: TypeSize = lambda _main: None,
        row_drop: RowDrop | None = None,
        checked_edits: CheckedEdits | None = None,
        jump: ObjectJump | None = None,
        on_show_parameter: Callable[[Device, str], None] | None = None,
        get_keep_link_window: Callable[[], bool] = lambda: False,
        set_keep_link_window: Callable[[bool], None] = lambda _keep: None,
        get_address_users: Callable[[int], AddressUsers | None] = lambda _ga_id: None,
    ) -> None:
        """What was copied in another ``get_session`` is not pasted: its links are ids of that
        project. ``tell`` says so after Ctrl+V. ``dpt_names`` are the names of the datapoint types
        by token, from the master data. ``jump`` gives the object to scroll to.
        ``get_keep_link_window`` and ``set_keep_link_window`` remember whether the window for
        linking stays open after a link. ``get_address_users`` tells who uses a group address (by
        id) in that window, None when that is not known; it is asked for each row drawn."""
        self._get_address_users = get_address_users
        self._get_keep_link_window = get_keep_link_window
        self._set_keep_link_window = set_keep_link_window
        self._dpt_names = dpt_names
        self._type_size = type_size
        self._row_drop = row_drop
        self._jump = jump
        self._checked_edits = checked_edits
        # The checked objects as the table is drawn, in its order.
        self._checked: list[ComObject] = []
        self._remove_links_open = False
        self._get_session = get_session
        self._session = SessionWatch(get_session)
        self._tell = tell
        self._set_flag = set_flag
        # Renders the context menu items of an assigned group address: (group_address_id, object).
        self._ga_menu = ga_menu
        # The last value seen on a group address (decoded, with its arrival time), or None.
        self._get_latest_value = get_latest_value
        self._on_link = on_link
        self._on_unlink = on_unlink
        # Both return why the address was refused (the user was told), or None.
        self._on_auto_create_gas = on_auto_create_gas
        self._suggest_ga = suggest_ga
        # Read/write the program-wide group-address name template, edited inline in the "+" dialog.
        self._get_name_template = get_name_template
        self._set_name_template = set_name_template
        self._on_create_and_link = on_create_and_link
        self._group_style = group_style
        self._next_free_sub = next_free_sub
        self._get_ga_range_tree = get_ga_range_tree
        self._on_navigate_ga = on_navigate_ga
        self._on_paste_links = on_paste_links
        # Show a parameter (by its reference) that controls an object in the Parameters tab.
        self._on_show_parameter = on_show_parameter
        # What controls the object whose menu was open last: the device's parameter tree and the
        # object it was worked out for, and the parameters.
        self._controlling: (
            tuple[list[UiNode], str, list[ControllingParameter]] | None
        ) = None
        self._paste_whole = paste_whole
        self._product_flags = product_flags
        # Edit the per-instance DatapointType ("Data Type") / Priority via a dropdown of the valid
        # values; ``None`` clears the override (inherit the application default).
        self._on_set_dpt = on_set_dpt
        self._on_set_priority = on_set_priority
        # Edit the per-instance Description (free-text note) via a small popup opened from the row
        # context menu. State: the object being edited, its buffer, and a one-shot open flag.
        self._on_set_description = on_set_description
        self._desc_popup_device: Device | None = None
        self._desc_popup_co_id: str | None = None
        self._desc_buffer = ""
        self._open_desc_popup = False
        # Copied com-object configs (one per source object, in table order). Paste maps them onto
        # the checked target objects positionally.
        self._link_clipboard: list[_CopiedObject] = []
        # The session of the project they were copied in.
        self._link_session = 0
        # Paste option: merge keeps the target's existing links (add-only) instead of replacing.
        self._paste_merge = False
        self._picker_filter = ""
        # Whether the window for linking shows only addresses of the object's size.
        self._picker_fitting = False
        self._module_ids: set[str] | None = None
        self._module_search = ""
        # The search above the table: only the objects with this text in a column show.
        self._object_search = ""
        # The choice beside the search, and the objects it has shown since it was made: one that is
        # linked (or unlinked) meanwhile stays, so that more can be done with it.
        self._link_filter = LinkFilter.ALL
        self._link_shown: set[str] = set()
        self._filter_node: int | None = None
        self._selected: set[str] = set()
        # The size of each row (by its object's id) with what it was drawn from, for the rows out
        # of view, which are not drawn; and the columns and font they were drawn in.
        self._row_sizes: dict[str, tuple[object, _RowSize]] = {}
        self._sizes_for: object = None
        # The widths of the cells of the row being drawn, noted only while it is measured.
        self._cell_widths: list[float] | None = None
        # The objects whose rows the keyboard was on last and whose menu or drop-down is open:
        # drawn also out of view, else a key has nothing to act on and the menu closes.
        self._focused_row: str | None = None
        self._open_row: str | None = None
        self._batch_template = "{object}"
        self._batch_start = ""
        self._batch_open = False
        # Buffers for the per-row "create new GA" fields, prefilled when the "+" popup opens.
        self._create_addr = ""
        self._create_name = ""
        # True once the user hand-edited the name field, so changing the template no longer
        # overwrites their name. Reset each time the "+" dialog is (re)opened for an object.
        self._create_name_edited = False
        # 3-level entry: main/middle/sub; changing main or middle auto-fills the next free sub.
        # Kept as text (not input_int) so edits register per keystroke — input_int only reports the
        # change when the field loses focus, which broke the "recompute after 1s idle" debounce.
        self._create_main = "0"
        self._create_middle = "0"
        self._create_sub = "0"
        # Why the address in these fields was refused, until another one is entered.
        self._create_error = ""
        # Debounce timestamp for recomputing the next free sub after typing stops (monotonic secs).
        self._sub_recompute_at: float | None = None
        # The link/create dialog is a persistent, dockable window (not a popup that closes on a
        # click elsewhere). "+" sets its target; it stays open across tab clicks until closed.
        self._add_open = False
        self._add_device: Device | None = None
        self._add_co: ComObject | None = None
        self._picker_rows: _PickerRows | None = None
        self._picker_view = VisibleRows()
        # Whether the window stays open after a link (read when it opens), and the group addresses
        # linked in it since, the newest first.
        self._keep_open = False
        self._just_linked: list[int] = []
        # One-shot: the search field takes the keyboard; the list takes it from the search field.
        self._focus_search = False
        self._focus_list = False
        # The address chosen with the arrow keys (None: none) and its place among those found,
        # which is where the keys go on once it is linked and gone; one-shot: bring it into view.
        self._chosen_id: int | None = None
        self._chosen_at = -1
        self._show_chosen = False
        # Whether the keyboard was used last: the tooltip is that of the address chosen with it,
        # not that of the one below the mouse.
        self._keys_used_last = False
        # How many addresses the list has drawn or left out so far in this frame.
        self._listed = 0
        # The height of the form for a new address as last drawn, None before that.
        self._create_height: float | None = None

    def render(
        self,
        device: Device,
        com_objects: list[ComObject],
        get_links: GroupLinkResolver,
        get_all_group_addresses: GroupAddressCatalog,
    ) -> None:
        if self._session.switched():
            # The window and the popup are for an object of the project before.
            self._add_open = False
            self._add_device = self._add_co = None
            self._picker_rows = None
            self._open_desc_popup = False
            self._desc_popup_device = self._desc_popup_co_id = None
            self._filter_node = None
        # Its number, not its object: the device can be built again when its parameters are
        # loaded, while its group objects are already searched.
        if self._filter_node != device.node_id:
            self._filter_node = device.node_id
            self._module_ids = None
            self._module_search = ""
            self._object_search = ""
            self._choose_links(LinkFilter.ALL)
            self._selected.clear()
            self._row_sizes.clear()
            self._focused_row = self._open_row = None
            self._batch_open = self._remove_links_open = False
        self._show_requested(device, get_links)
        self._render_module_filter(device)
        total = len(com_objects)
        com_objects = self._filter_by_link(com_objects, get_links)
        if self._module_ids is not None and device.modules_known:
            visible = {
                co.id for co in device.get_filtered_com_objects(list(self._module_ids))
            }
            com_objects = [co for co in com_objects if co.id in visible]
        words = search_words(self._object_search)
        if words:
            names = self._dpt_names()
            com_objects = [
                co for co in com_objects if _object_matches(co, get_links, words, names)
            ]
        self._selected.intersection_update(co.id for co in com_objects)
        self._checked = self._checked_targets(com_objects)
        # Bulk action: create + link a group address for every selected com-object.
        if self._on_auto_create_gas is not None:
            selected = [c for c in com_objects if c.id in self._selected]
            # Every object is checked (or none) in the table's header; the row goes on in the
            # next line where the panel is narrow.
            create = S.GROUP_OBJECTS_AUTO_CREATE.format(count=len(selected))
            imgui.begin_disabled(not selected)
            if imgui.button(create):
                self._batch_open = True
            imgui.end_disabled()
            if self._on_paste_links is not None:
                targets = self._checked_targets(com_objects)
                self._handle_copy_paste_shortcuts(device, com_objects, get_links)
                copy = S.GROUP_OBJECTS_COPY_LINKS.format(count=len(targets))
                same_line_if_fits(button_width(copy))
                imgui.begin_disabled(not targets)
                if imgui.button(copy):
                    self._copy_checked(device, com_objects, get_links)
                imgui.end_disabled()
                other_project = self._copied_in_other_project()
                paste_n = (
                    0 if other_project else min(len(self._link_clipboard), len(targets))
                )
                paste = S.GROUP_OBJECTS_PASTE_LINKS.format(count=paste_n)
                same_line_if_fits(button_width(paste))
                imgui.begin_disabled(paste_n == 0)
                if imgui.button(paste):
                    self._paste_to_checked(device, com_objects)
                imgui.end_disabled()
                if other_project:
                    if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                        imgui.set_tooltip(S.GROUP_OBJECTS_PASTE_OTHER_PROJECT)
                # A disabled button tells nothing.
                elif imgui.is_item_hovered():
                    wrapped_tooltip(
                        f"{S.GROUP_OBJECTS_PASTE_LINKS_HINT}\n"
                        f"{S.GROUP_OBJECTS_PASTE_FLAGS_HINT}"
                    )
                same_line_if_fits(checkbox_width(S.GROUP_OBJECTS_PASTE_MERGE))
                _, self._paste_merge = checkbox(
                    S.GROUP_OBJECTS_PASTE_MERGE, self._paste_merge, centred=True
                )
                if imgui.is_item_hovered():
                    wrapped_tooltip(
                        f"{S.GROUP_OBJECTS_PASTE_MERGE_HINT}\n"
                        f"{S.GROUP_OBJECTS_PASTE_FLAGS_HINT}"
                    )
            if self._checked_edits is not None:
                self._render_remove_links(self._checked_edits, get_links)
            self._render_batch_popup(device, selected)
        self._render_search(len(com_objects), total)
        self._render_not_in_health(com_objects, get_links)
        if self._checked_edits is not None and self._on_auto_create_gas is not None:
            self._render_checked_hint()

        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.row_bg  # zebra striping for readability across many objects
            | imgui.TableFlags_.reorderable
            # Fills the rest of the tab and scrolls under its header row.
            | imgui.TableFlags_.scroll_y
        )
        n_cols = _FIRST_FLAG_COLUMN + len(FLAG_LABELS)
        # One letter per flag in most languages; some use a short abbreviation, which the column
        # widens for.
        padding = 2 * imgui.get_style().cell_padding.x
        flag_widths = [
            max(px(22.0), imgui.calc_text_size(flag_letter(attr)).x + padding)
            for attr, _letter, _name in FLAG_LABELS
        ]
        # The stretching columns share the rest; narrower than this the table scrolls sideways.
        # In the default layout on a screen 1440 wide it does, with the columns up to the group
        # addresses in view, so that no text ends out of sight: also in a language with long
        # labels, which do not widen them.
        stretching = [
            (S.GROUP_OBJECTS_COL_NAME, 0.330, 172.0),
            (S.GROUP_OBJECTS_COL_DPT, 0.176, 92.0),
            (S.GROUP_OBJECTS_COL_LENGTH, 0.050, 26.0),
            (S.GROUP_OBJECTS_COL_PRIO, 0.092, 48.0),
            (S.GROUP_OBJECTS_COL_GROUP_ADDRESSES, 0.352, 184.0),
        ]
        needed = columns_width(
            [px(59.0), *(px(minimum) for _, _, minimum in stretching), *flag_widths]
        )
        # One shared layout for every device (not per node id), so a column width the user sets is
        # the default for the whole window, not just the device it was set on.
        if not begin_data_table("##group_objects", n_cols, flags, needed_width=needed):
            return

        imgui.table_setup_column("#", imgui.TableColumnFlags_.width_fixed, px(59.0))
        stretch = imgui.TableColumnFlags_.width_stretch
        for label, weight, _minimum in stretching:
            imgui.table_setup_column(label, stretch, weight)
        for (attr, _letter, _name), width in zip(FLAG_LABELS, flag_widths, strict=True):
            imgui.table_setup_column(
                flag_letter(attr), imgui.TableColumnFlags_.width_fixed, width
            )
        if self._on_auto_create_gas is not None:
            self._render_headers(com_objects)
        else:
            data_table_headers()

        drop = self._row_drop
        if drop is not None and not drop.dragging:
            drop = None
        tops = self._render_rows(
            device, com_objects, get_links, get_all_group_addresses
        )
        table = internal.get_current_table()
        if drop is not None:
            scroll_while_dragging(table.bg2_clip_rect_for_draw_cmd.min.y)

        imgui.end_table()
        if drop is not None:
            self._drop_on_row(drop, device, com_objects, table, tops)
        # The link/create dialog is drawn here (not as a per-row popup) so it survives clicks on
        # other left-hand tabs and can be docked.
        self._render_add_window(get_links, get_all_group_addresses)
        self._render_description_popup()

    def _render_rows(
        self,
        device: Device,
        com_objects: list[ComObject],
        get_links: GroupLinkResolver,
        get_all_group_addresses: GroupAddressCatalog,
    ) -> list[float]:
        """Draw the rows in view and leave the room of the others empty; where on the screen each
        row starts.

        Also drawn are the row the keyboard is on, the one with an open menu, the one to scroll to and those whose size is not known, as they are new or changed. While a pressed
        key looks for the item to move to, all are drawn: it can be in any row, as imgui passes
        over the locked flags."""
        window, table = internal.get_current_window(), internal.get_current_table()
        if table.host_skip_items:
            return []  # imgui draws nothing, so nothing has a size either.
        if table.is_inside_row:
            internal.table_end_row(table)  # The header, for where the first row starts.
        font = _current_font()
        every = _key_looks_for_target(window)
        layout = self._layout_key(table, font)
        if layout != self._sizes_for:
            self._row_sizes.clear()
            self._sizes_for = layout
        wanted = self._jump.scrolls_to if self._jump is not None else None
        view = table.inner_clip_rect
        first, last = view.min.y, view.max.y
        # Below the popups the table itself may be in.
        level = len(imgui.get_current_context().begin_popup_stack)
        if not _open_popup(level)[0]:
            self._open_row = None
        tops: list[float] = []
        top = table.row_pos_y2
        # The rows left out since the last one drawn.
        skipped: list[_RowSize] = []
        for com_object in com_objects:
            shown = self._shown_in_row(com_object, get_links)
            known = self._row_sizes.get(com_object.id)
            size = known[1] if known is not None and known[0] == shown else None
            if (
                every
                or size is None
                or (top < last and top + size.height > first)
                or com_object.id in (self._focused_row, self._open_row)
                or (wanted is not None and com_object.db_id == wanted)
            ):
                self._skip_rows(table, skipped)
                skipped = []
                focus, popup = _focus(window), _open_popup(level)
                self._cell_widths = [] if size is None else None
                self._render_row(
                    device, com_object, get_links, get_all_group_addresses, font
                )
                focused = _focus(window)
                if focused[0] and focused != focus:
                    self._focused_row = com_object.id
                if _open_popup(level) != popup:
                    self._open_row = com_object.id
                # At some scalings a row above the screen is a pixel higher or lower than in it.
                top = table.row_pos_y1
                if size is None:
                    internal.table_end_row(table)
                    height = table.row_pos_y2 - table.row_pos_y1
                    size = _RowSize(height, tuple(self._cell_widths or ()))
                    self._row_sizes[com_object.id] = shown, size
            else:
                skipped.append(size)
            tops.append(top)
            top += size.height
        self._skip_rows(table, skipped)
        return tops

    @staticmethod
    def _skip_rows(table: internal.Table, sizes: list[_RowSize]) -> None:
        """Leave the room of rows of these ``sizes`` empty. The columns still know how wide what
        is in them is: "Size Column to Fit" goes by it."""
        if not sizes:
            return
        imgui.table_next_row(0, sum(size.height for size in sizes))
        # The row after them keeps its background of the alternating ones.
        table.row_bg_color_counter += len(sizes) - 1
        widths = zip(*(size.widths for size in sizes), strict=True)
        for column, width in enumerate(map(max, widths)):
            imgui.table_set_column_index(column)
            _needs_width(internal.table_get_cell_bg_rect(table, column).min.x, width)

    @staticmethod
    def _layout_key(table: internal.Table, font: _Font) -> object:
        """What the sizes of all rows depend on: the widths of the columns, the font and the
        spacing."""
        style = imgui.get_style()
        widths = [
            internal.table_get_cell_bg_rect(table, column).get_width()
            for column in range(table.columns_count)
        ]
        spacing = (style.frame_padding, style.cell_padding, style.item_spacing)
        return widths, font, [(value.x, value.y) for value in spacing]

    def _shown_in_row(
        self, com_object: ComObject, get_links: GroupLinkResolver
    ) -> object:
        """What the size of the object's row depends on, besides the layout."""
        db_id = com_object.db_id
        links = get_links(db_id) if db_id is not None else []
        values = self._latest_values(links, com_object)
        return (
            com_object_display_name(com_object),
            type_name(com_object.dpt, self._dpt_names()),
            bool(com_object.supported_dpts),
            object_size_text(com_object.object_size),
            priority_text(com_object.priority),
            db_id,
            tuple(links),
            {link: value[0] for link, value in values.items()},
        )

    def _end_cell(self) -> None:
        """Note the width of what is in the cell just drawn, while its row is measured."""
        if self._cell_widths is None:
            return
        table = internal.get_current_table()
        cell = internal.table_get_cell_bg_rect(table, table.current_column)
        right = internal.get_current_window().dc.cursor_max_pos.x
        self._cell_widths.append(right - cell.min.x)

    def _choose_links(self, choice: LinkFilter) -> None:
        self._link_filter = choice
        self._link_shown.clear()

    def _filter_by_link(
        self, com_objects: list[ComObject], get_links: GroupLinkResolver
    ) -> list[ComObject]:
        """The objects with or without a link, as chosen, and those that were it since then."""
        if self._link_filter is LinkFilter.ALL:
            return com_objects
        linked = self._link_filter is LinkFilter.LINKED
        self._link_shown.update(
            co.id for co in com_objects if _has_link(co, get_links) == linked
        )
        return [co for co in com_objects if co.id in self._link_shown]

    def _render_search(self, shown: int, total: int) -> None:
        """The search field, beside it the choice by links and how many of all objects are shown;
        these two in a line of their own where the panel is narrow."""
        labels = [
            S.GROUP_OBJECTS_SELECT_ALL,
            S.GROUP_OBJECTS_LINKED,
            S.GROUP_OBJECTS_WITHOUT_LINK,
        ]
        style = imgui.get_style()
        # The text, and the arrow beside it.
        width = (
            max(map(text_width, labels))
            + 2 * style.frame_padding.x
            + imgui.get_frame_height()
        )
        counts = S.GROUP_OBJECTS_SHOWN
        # As wide as it gets, so that the search field keeps its width.
        widest = text_width(counts.format(shown=total, total=total))
        both = width + widest + 2 * style.item_spacing.x
        beside = imgui.get_content_region_avail().x - both >= px(_SEARCH_WIDTH)
        self._object_search = filter_box(
            "##object_search",
            S.SEARCH_HINT,
            self._object_search,
            reserve=both if beside else 0.0,
        )
        if beside:
            imgui.same_line()
        imgui.set_next_item_width(width)
        changed, choice = combo("##link_filter", self._link_filter, labels)
        if changed:
            self._choose_links(LinkFilter(choice))
        same_line_if_fits(widest)
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(counts.format(shown=shown, total=total))

    def _render_not_in_health(
        self, com_objects: list[ComObject], get_links: GroupLinkResolver
    ) -> None:
        """With "Without link": how many of the objects shown Health does not count, as they do
        not communicate, so that its number can be understood."""
        if self._link_filter is not LinkFilter.WITHOUT_LINK:
            return
        count = sum(
            not co.flags.communication and not _has_link(co, get_links)
            for co in com_objects
        )
        if count:
            text = S.GROUP_OBJECTS_NOT_IN_HEALTH(count)
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
            imgui.text_wrapped(
                text.format(count=count, flag=flag_name("communication"))
            )
            imgui.pop_style_color()

    def _render_checked_hint(self) -> None:
        """Say before the click that a flag or priority goes to all checked objects, and to how
        many. The line is always there, so that the rows stay in place while checking them."""
        count = len(self._checked)
        together = S.GROUP_OBJECTS_CHANGE_TOGETHER(count).format(count=count)
        hint = S.GROUP_OBJECTS_CHECK_SEVERAL
        room = imgui.get_content_region_avail().x
        height = max(
            imgui.calc_text_size(text, wrap_width=room).y for text in (together, hint)
        )
        top = imgui.get_cursor_pos_y()
        if count > 1:
            imgui.text_wrapped(together)
        else:
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
            imgui.text_wrapped(hint)
            imgui.pop_style_color()
        imgui.set_cursor_pos_y(top + height + imgui.get_style().item_spacing.y)

    def _changed_with(self, com_object: ComObject) -> list[str]:
        """The checked objects that a change of ``com_object`` goes to; none when it changes only
        itself, as it is not checked."""
        ids = [co.id for co in self._checked]
        return ids if com_object.id in ids else []

    def _render_remove_links(
        self, edits: CheckedEdits, get_links: GroupLinkResolver
    ) -> None:
        """The button that removes all links of the checked objects, and the question it asks."""
        linked = [
            links
            for co in self._checked
            if co.db_id is not None and (links := get_links(co.db_id))
        ]
        link_ids = [link[0] for links in linked for link in links]
        label = S.GROUP_OBJECTS_REMOVE_LINKS.format(count=len(link_ids))
        same_line_if_fits(button_width(label))
        imgui.begin_disabled(not link_ids)
        if imgui.button(f"{label}###remove_links"):
            self._remove_links_open = True
        imgui.end_disabled()
        title = S.GROUP_OBJECTS_REMOVE_LINKS_TITLE
        if self._remove_links_open:
            imgui.open_popup(title)
            self._remove_links_open = False
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(S.GROUP_OBJECTS_REMOVE_LINKS_CONFIRM)
        imgui.text(S.GROUP_OBJECTS_REMOVE_LINKS_COUNT.format(count=len(link_ids)))
        imgui.text(S.GROUP_OBJECTS_REMOVE_LINKS_OBJECTS.format(count=len(linked)))
        clicked = dialog_buttons(title, S.GROUP_OBJECTS_BATCH_CANCEL)
        if clicked == 0 and link_ids:
            edits.remove_links(link_ids)
        # Without links another device is shown now, or they were removed elsewhere.
        if clicked is not None or not link_ids:
            imgui.close_current_popup()
        end_dialog()

    def _drop_on_row(
        self,
        drop: RowDrop,
        device: Device,
        com_objects: list[ComObject],
        table: internal.Table,
        tops: list[float],
    ) -> None:
        """Offer the row under the pointer, over the whole width of the ``table`` just drawn, to
        what is dragged: for all checked objects when its own is checked, else only for its own."""
        index = bisect_right(tops, imgui.get_io().mouse_pos.y) - 1
        if index < 0:
            return
        bottoms = [*tops[1:], table.row_pos_y2]
        com_object, top, bottom = com_objects[index], tops[index], bottoms[index]
        targets = [com_object]
        if com_object.id in self._selected and com_object.db_id is not None:
            targets = self._checked_targets(com_objects)
        # What is in view of it: a row scrolled up goes on behind the header.
        shown = table.inner_clip_rect
        area = internal.ImRect(
            shown.min.x,
            max(top, table.bg2_clip_rect_for_draw_cmd.min.y),
            shown.max.x,
            min(bottom, shown.max.y),
        )
        item_id = imgui.get_id(f"##drop_{device.node_id}_{com_object.id}")
        drop.row(area, item_id, targets)

    def _show_requested(self, device: Device, get_links: GroupLinkResolver) -> None:
        """Show the objects without a link when that is asked for; clear the filters that hide the
        object the table is to scroll to."""
        if self._jump is None:
            return
        if self._jump.without_link(device):
            self._module_ids = None
            self._object_search = ""
            self._choose_links(LinkFilter.WITHOUT_LINK)
            return
        wanted = self._jump.arrived(device)
        if wanted is None:
            return
        com_object = next(c for c in device.com_objects if c.db_id == wanted)
        if not self._filter_by_link([com_object], get_links):
            self._choose_links(LinkFilter.ALL)
        if self._module_ids is not None and all(
            c.db_id != wanted
            for c in device.get_filtered_com_objects(list(self._module_ids))
        ):
            self._module_ids = None
        words = search_words(self._object_search)
        if not _object_matches(com_object, get_links, words, self._dpt_names()):
            self._object_search = ""

    def _render_headers(self, com_objects: list[ComObject]) -> None:
        """The header row: a checkbox before "#" that checks every listed object (or none), then
        the column titles."""
        freeze_header()
        imgui.table_next_row(imgui.TableRowFlags_.headers)
        for column in range(imgui.table_get_column_count()):
            imgui.table_set_column_index(column)
            if not column:
                every = bool(com_objects) and all(
                    co.id in self._selected for co in com_objects
                )
                imgui.begin_disabled(not com_objects)
                changed, every = checkbox("##objects_all", every)
                imgui.end_disabled()
                if changed:
                    self._selected = {co.id for co in com_objects} if every else set()
                imgui.same_line()
            table_header(imgui.table_get_column_name(column) or "")
            flag = column - _FIRST_FLAG_COLUMN
            if flag >= 0 and imgui.is_item_hovered():
                wrapped_tooltip(_flag_text(FLAG_LABELS[flag][0]))
        table_header_menu()

    def _render_module_filter(self, device: Device) -> None:
        if not device.modules_known:
            # The device still loads: the filter's place, so the table does not move when it does.
            imgui.set_next_item_width(max(px(80), imgui.get_content_region_avail().x))
            imgui.begin_disabled()
            if begin_combo("##module_filter", S.GROUP_OBJECTS_ALL_MODULES):
                end_combo()
            imgui.end_disabled()
            return
        groups = device.get_com_object_modules()
        if not any(groups) and self._module_ids is None:
            return
        checked = (
            len(groups.keys() & self._module_ids) if self._module_ids is not None else 0
        )
        if self._module_ids is None:
            preview = S.GROUP_OBJECTS_ALL_MODULES
        elif not checked:
            preview = S.GROUP_OBJECTS_NO_MODULES
        else:
            preview = S.GROUP_OBJECTS_MODULE_COUNT(checked).format(count=checked)
        imgui.set_next_item_width(max(px(80), imgui.get_content_region_avail().x))
        style = imgui.get_style()
        max_height = min(
            20 * imgui.get_frame_height_with_spacing()
            + 2 * style.window_padding.y
            - style.item_spacing.y,
            0.6 * imgui.get_window_viewport().work_size.y,
        )
        imgui.set_next_window_size_constraints(
            imgui.ImVec2(0, 0), imgui.ImVec2(imgui.FLT_MAX, max_height)
        )
        if begin_combo(
            "##module_filter", preview, background=style.color_(imgui.Col_.frame_bg)
        ):
            # Beside the search: check every module, or none (which shows no group object).
            spacing = px(4.0)
            select_all = f"{S.GROUP_OBJECTS_SELECT_ALL}##modules_all"
            select_none = f"{S.GROUP_OBJECTS_SELECT_NONE}##modules_none"
            self._module_search = filter_box(
                "##module_search",
                S.SEARCH_HINT,
                self._module_search,
                reserve=button_width(S.GROUP_OBJECTS_SELECT_ALL)
                + button_width(S.GROUP_OBJECTS_SELECT_NONE)
                + 2 * spacing,
            )
            # Each only while it would change what is checked.
            imgui.same_line(0.0, spacing)
            imgui.begin_disabled(self._module_ids is None)
            if imgui.button(select_all):
                self._module_ids = None
            imgui.end_disabled()
            imgui.same_line(0.0, spacing)
            imgui.begin_disabled(self._module_ids is not None and not checked)
            if imgui.button(select_none):
                self._module_ids = set()
            imgui.end_disabled()
            needle = self._module_search.casefold()
            parents = device.get_com_object_module_parents()
            depths: dict[str, int] = {}
            for key, name in groups.items():
                parent = parents[key]
                depth = depths[parent] + 1 if parent is not None else 0
                depths[key] = depth
                label = name or S.GROUP_OBJECTS_WITHOUT_MODULE
                if needle not in label.casefold():
                    continue
                imgui.push_id(key)
                if depth:
                    imgui.indent(px(20) * depth)
                changed, selected = checkbox(
                    label, self._module_ids is None or key in self._module_ids
                )
                if changed:
                    if self._module_ids is None:
                        self._module_ids = set(groups)
                    if selected:
                        self._module_ids.add(key)
                    else:
                        self._module_ids.discard(key)
                    if groups.keys() <= self._module_ids:
                        # Every module checked: no filter, so modules that appear later show too.
                        self._module_ids = None
                if depth:
                    imgui.unindent(px(20) * depth)
                imgui.pop_id()
            end_combo()

    def _checked_targets(self, com_objects: list[ComObject]) -> list[ComObject]:
        """Checked com-objects that have a DB row (the copy/paste source and target set)."""
        return [
            c for c in com_objects if c.id in self._selected and c.db_id is not None
        ]

    def _capture(
        self,
        com_object: ComObject,
        get_links: GroupLinkResolver,
        product_flags: Mapping[str, Mapping[str, bool]],
    ) -> _CopiedObject:
        """Snapshot one com-object's links and flag values onto the clipboard shape."""
        db_id = com_object.db_id
        links = get_links(db_id) if db_id is not None else []
        return _CopiedObject(
            links=[(ga_id, sending) for _aid, ga_id, _text, sending in links],
            flags={
                attr: bool(getattr(com_object.flags, attr))
                for attr, _letter, _name in FLAG_LABELS
            },
            # The table shows two spaces before the name.
            addresses={
                ga_id: text.replace("  ", " ", 1) for _aid, ga_id, text, _s in links
            },
            product_flags=product_flags.get(com_object.id),
            size=com_object.object_size,
            text=_with_size(com_object),
        )

    def _copy_checked(
        self, device: Device, com_objects: list[ComObject], get_links: GroupLinkResolver
    ) -> None:
        self._copy(device, self._checked_targets(com_objects), get_links)

    def _copy(
        self, device: Device, sources: list[ComObject], get_links: GroupLinkResolver
    ) -> None:
        product_flags = self._product_flags(device, [co.id for co in sources])
        self._link_clipboard = [
            self._capture(co, get_links, product_flags) for co in sources
        ]
        self._link_session = self._get_session()

    def _copied_in_other_project(self) -> bool:
        return bool(self._link_clipboard) and self._link_session != self._get_session()

    def _apply(
        self,
        device: Device,
        target: ComObject,
        copied: _CopiedObject,
        product_flags: Mapping[str, bool] | None,
    ) -> bool:
        """Paste one clipboard entry onto a target object: its links (replace or merge) and,
        when both have the same flags in their products (``product_flags``: the target's), its
        unlocked flag values. Any other target keeps its flags: an actuator with those of a
        push-button would not listen any more. Returns whether the links were pasted."""
        db_id = target.db_id
        if db_id is None or self._on_paste_links is None:
            return False
        if not self._on_paste_links(
            db_id, copied.links, not self._paste_merge, copied.addresses
        ):
            return False
        if product_flags is None or copied.product_flags != product_flags:
            return True
        for attr, _letter, _name in FLAG_LABELS:
            if attr not in copied.flags:
                continue
            is_locked = (
                getattr(target.flags, f"{attr}_locked", False)
                if attr != "communication"
                else False
            )
            value = copied.flags[attr]
            if not is_locked and bool(getattr(target.flags, attr)) != value:
                self._set_flag(device, target.id, attr, value)
        return True

    def _paste_to_checked(self, device: Device, com_objects: list[ComObject]) -> None:
        """Map the clipboard onto the checked targets positionally (1st to 1st, 2nd to 2nd, …)."""
        self._paste_to(device, self._checked_targets(com_objects))

    def _paste_to_object(self, device: Device, com_object: ComObject) -> None:
        """Paste the first copied object onto one object ("Paste" in its context menu)."""
        self._paste_to(device, [com_object])

    def _paste_to(self, device: Device, targets: list[ComObject]) -> None:
        """Paste the copied objects onto ``targets`` in order, as far as there are both. A pair
        of different sizes is left out."""

        def paste() -> PasteNotes:
            product_flags = self._product_flags(device, [co.id for co in targets])
            wrong_size: list[str] = []
            pasted = 0
            for target, copied in zip(targets, self._link_clipboard, strict=False):
                if sizes_differ(copied.size, target.object_size):
                    wrong_size.append(f"{copied.text} → {_with_size(target)}")
                    continue
                pasted += self._apply(
                    device, target, copied, product_flags.get(target.id)
                )
            return PasteNotes(
                len(self._link_clipboard), len(targets), pasted, tuple(wrong_size)
            )

        self._paste_whole(paste)

    def _handle_copy_paste_shortcuts(
        self, device: Device, com_objects: list[ComObject], get_links: GroupLinkResolver
    ) -> None:
        """Ctrl+C / Ctrl+V for the checked rows, mirroring the toolbar buttons."""
        io = imgui.get_io()
        if io.want_text_input:
            return
        if not imgui.is_window_focused(imgui.FocusedFlags_.root_and_child_windows):
            return
        if not (io.key_ctrl or io.key_super):
            return
        if imgui.is_key_pressed(imgui.Key.c) and self._checked_targets(com_objects):
            self._copy_checked(device, com_objects, get_links)
        elif (
            imgui.is_key_pressed(imgui.Key.v)
            and self._link_clipboard
            and self._checked_targets(com_objects)
        ):
            if not self._copied_in_other_project():
                self._paste_to_checked(device, com_objects)
            elif self._tell is not None:
                self._tell(S.GROUP_OBJECTS_PASTE_OTHER_PROJECT)

    def _render_batch_popup(self, device: Device, selected: list[ComObject]) -> None:
        if self._batch_open:
            imgui.open_popup(S.GROUP_OBJECTS_BATCH_TITLE)
            self._batch_open = False
        if not begin_dialog(S.GROUP_OBJECTS_BATCH_TITLE, width=440.0):
            return
        imgui.text_disabled(S.GROUP_OBJECTS_BATCH_NAME)
        imgui.set_next_item_width(-1)
        # Share the program-wide name template with the single-link dialog (uniform input); fall
        # back to the local buffer when no template callbacks are wired.
        template = (
            self._get_name_template()
            if self._get_name_template is not None
            else self._batch_template
        )
        changed, template = imgui.input_text("##batch_name", template)
        if changed:
            if self._set_name_template is not None:
                self._set_name_template(template)
            else:
                self._batch_template = template
        self._render_placeholder_reference(S.GROUP_OBJECTS_BATCH_HINT)
        imgui.text_disabled(S.GROUP_OBJECTS_BATCH_START)
        imgui.set_next_item_width(-1)
        _, self._batch_start = imgui.input_text_with_hint(
            "##batch_start", S.GROUP_OBJECTS_BATCH_START_HINT, self._batch_start
        )
        clicked = dialog_buttons(
            S.GROUP_OBJECTS_AUTO_CREATE.format(count=len(selected)),
            S.GROUP_OBJECTS_BATCH_CANCEL,
        )
        if clicked == 0:
            refused = None
            if self._on_auto_create_gas is not None:
                refused = self._on_auto_create_gas(
                    device, selected, self._batch_start.strip(), template
                )
            # Refused: another start address can be entered.
            if refused is None:
                self._selected.clear()
                imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _latest_values(
        self, links: list[GroupLink], com_object: ComObject
    ) -> dict[int, tuple[str, str, float]]:
        """Last bus value of each linked group address, by assignment id: decoded text, arrival
        time and a sortable epoch. ``link`` text is "address  name"; look up by the leading
        address."""
        if self._get_latest_value is None:
            return {}
        values: dict[int, tuple[str, str, float]] = {}
        for assignment_id, _ga_id, text, _is_sending in links:
            address = text.split(maxsplit=1)[0] if text else ""
            live = self._get_latest_value(address, com_object.dpt.token)
            if live is not None and live[0]:
                values[assignment_id] = live
        return values

    def _render_row(
        self,
        device: Device,
        com_object: ComObject,
        get_links: GroupLinkResolver,
        get_all_group_addresses: GroupAddressCatalog,
        font: _Font,
    ) -> None:
        row_id = f"{device.node_id}_{com_object.id}"
        imgui.table_next_row()

        imgui.table_set_column_index(0)
        if self._jump is not None:
            self._jump.mark_row(com_object.db_id)
        if self._on_auto_create_gas is not None:
            sel = com_object.id in self._selected
            changed, new_sel = checkbox(f"##sel_{row_id}", sel)
            if changed:
                if new_sel:
                    self._selected.add(com_object.id)
                else:
                    self._selected.discard(com_object.id)
            imgui.same_line()
        imgui.text_disabled(str(com_object.number))
        self._end_cell()

        imgui.table_set_column_index(1)
        _cell_text(com_object_display_name(com_object), font)
        # The per-instance @Description (free-text note) has no column of its own; show it on hover.
        if com_object.description and imgui.is_item_hovered():
            imgui.set_tooltip(com_object.description)
        if (
            self._on_paste_links is not None
            or self._on_set_description is not None
            or self._on_show_parameter is not None
        ):
            self._render_row_context_menu(device, com_object, get_links)
        self._end_cell()

        imgui.table_set_column_index(2)
        if self._on_set_dpt is not None and com_object.supported_dpts:
            self._render_dpt_combo(device, com_object)
        else:
            imgui.text_disabled(type_name(com_object.dpt, self._dpt_names()))
        self._end_cell()

        imgui.table_set_column_index(3)
        imgui.text_disabled(object_size_text(com_object.object_size))
        self._end_cell()

        imgui.table_set_column_index(4)
        if self._on_set_priority is not None:
            self._render_priority_combo(device, com_object)
        else:
            imgui.text_disabled(priority_text(com_object.priority))
        self._end_cell()

        imgui.table_set_column_index(5)
        db_id = com_object.db_id
        links = get_links(db_id) if db_id is not None else []
        # Sending group address first (accent colour); the rest are receive-only.
        ordered = sorted(links, key=lambda link: not link[3])
        # The last value seen on each linked address (decoded with the object's DPT). The sending
        # address carries what the object last sent, a receive-only one what it last got; the most
        # recently updated of them is the object's current value, so show it bright and dim the
        # others. ``text`` is "address  name", so look up by the leading address token.
        values = self._latest_values(ordered, com_object)
        newest = max((at for _text, _time, at in values.values()), default=None)
        direction, value_color = _value_role(com_object)
        older = S.GROUP_OBJECTS_VALUE_OLDER
        # Only a saved object has links, and its "+".
        if db_id is not None:
            _begin_link_buttons()
        for assignment_id, ga_id, text, is_sending in ordered:
            if _link_button(f"unlink{assignment_id}", "x"):
                self._on_unlink(assignment_id)
            _text_beside()
            imgui.same_line()
            # The sending group address is emphasised.
            _cell_text(text, font, sending_green() if is_sending else None)
            if imgui.is_item_hovered():
                if self._on_navigate_ga is not None:
                    imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
                imgui.set_tooltip(S.GA_SENDING if is_sending else S.GA_RECEIVING)
            if self._on_navigate_ga is not None and imgui.is_item_clicked():
                self._on_navigate_ga(ga_id)
            if self._ga_menu is not None and imgui.begin_popup_context_item(
                f"##ga_ctx{assignment_id}"
            ):
                self._ga_menu(ga_id, com_object)
                imgui.end_popup()
            live = values.get(assignment_id)
            if live is not None:
                value_text, value_time, at = live
                current = newest is None or at >= newest
                _place_value(text, value_text)
                _cell_text(
                    value_text, font, value_color if current else _dim(value_color)
                )
                if imgui.is_item_hovered():
                    # Direction from the object's flags (what it does), not the sending-GA role;
                    # mark an address whose value is older than the object's newest.
                    notes = [n for n in (direction, None if current else older) if n]
                    suffix = f"  ({', '.join(notes)})" if notes else ""
                    imgui.set_tooltip(
                        f"{value_text}{suffix}\n{value_time}"
                        if value_time
                        else f"{value_text}{suffix}"
                    )
        if db_id is not None:
            self._render_add(device, com_object, db_id, links, get_all_group_addresses)
            _end_link_buttons()
        self._end_cell()

        for col, (attr, _letter, _name) in enumerate(
            FLAG_LABELS, start=_FIRST_FLAG_COLUMN
        ):
            imgui.table_set_column_index(col)
            current = getattr(com_object.flags, attr)
            is_locked = (
                getattr(com_object.flags, f"{attr}_locked", False)
                if attr != "communication"
                else False
            )
            if is_locked:
                imgui.begin_disabled()
            changed, new_value = checkbox(f"##{row_id}_{attr}", current)
            if changed and not is_locked:
                together = self._changed_with(com_object)
                if together and self._checked_edits is not None:
                    self._checked_edits.set_flag(device, together, attr, new_value)
                else:
                    self._set_flag(device, com_object.id, attr, new_value)
            if is_locked:
                imgui.end_disabled()
            if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                wrapped_tooltip(_flag_text(attr, is_locked))

    def _render_dpt_combo(self, device: Device, com_object: ComObject) -> None:
        """Dropdown to pin the group object's per-instance DatapointType: the object's supported
        types, plus a "Default" entry that clears the override (inherit the application default)."""
        assert self._on_set_dpt is not None
        current = com_object.dpt
        names = self._dpt_names()
        preview = (
            f"{current.code} {type_name(current, names)}"
            if current.major
            else S.GROUP_OBJECTS_DPT_DEFAULT
        )
        imgui.set_next_item_width(-1.0)
        if not begin_combo(f"##dpt_{com_object.id}", preview):
            return
        inherited = com_object.datapoint_type_override is None
        if combo_entry(S.GROUP_OBJECTS_DPT_DEFAULT, inherited) and not inherited:
            self._on_set_dpt(device, com_object.id, None)
        for dpt in com_object.supported_dpts:
            token = dpt.token
            if token is None:
                continue
            selected = token == com_object.datapoint_type_override
            if (
                combo_entry(f"{dpt.code}  {type_name(dpt, names)}", selected)
                and not selected
            ):
                self._on_set_dpt(device, com_object.id, token)
        end_combo()

    def _render_priority_combo(self, device: Device, com_object: ComObject) -> None:
        """Dropdown for the group object's per-instance Priority (Low/High/Alert), plus a "Default"
        entry that clears the override (inherit the application default)."""
        assert self._on_set_priority is not None
        current = com_object.priority
        imgui.set_next_item_width(-1.0)
        if not begin_combo(
            f"##prio_{com_object.id}",
            priority_text(current) if current else S.GROUP_OBJECTS_DPT_DEFAULT,
        ):
            return
        set_priority = self._on_set_priority
        together = self._changed_with(com_object)

        def choose(value: str | None, chosen: bool) -> None:
            if together and self._checked_edits is not None:
                # Also the value this object has: the others may have another one.
                self._checked_edits.set_priority(device, together, value)
            elif not chosen:
                set_priority(device, com_object.id, value)

        override = next(
            (
                ref.priority.value if ref.priority is not None else None
                for ref in device.com_object_instance_refs
                if ref.ref_id == com_object.id
            ),
            None,
        )
        if combo_entry(S.GROUP_OBJECTS_DPT_DEFAULT, override is None):
            choose(None, override is None)
        for priority in _PRIORITIES:
            selected = priority == override
            if combo_entry(f"{priority_text(priority)}##{priority}", selected):
                choose(priority, selected)
        end_combo()

    def _render_description_popup(self) -> None:
        """A small modal to edit the per-instance Description, opened from the row context menu."""
        if self._on_set_description is None:
            return
        if self._open_desc_popup:
            imgui.open_popup(S.GROUP_OBJECTS_EDIT_DESCRIPTION)
            self._open_desc_popup = False
        if not begin_dialog(S.GROUP_OBJECTS_EDIT_DESCRIPTION):
            return
        device, co_id = self._desc_popup_device, self._desc_popup_co_id
        if device is None or co_id is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.set_next_item_width(px(_PICKER_WIDTH))
        entered, self._desc_buffer = imgui.input_text(
            "##desc_edit",
            self._desc_buffer,
            imgui.InputTextFlags_.enter_returns_true,
        )
        clicked = dialog_buttons(S.OK, S.CANCEL)
        if clicked == 0 or entered:
            self._on_set_description(device, co_id, self._desc_buffer or None)
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_row_context_menu(
        self, device: Device, com_object: ComObject, get_links: GroupLinkResolver
    ) -> None:
        """Right-click menu on a single row: copy/paste this object's links, or copy its assigned
        addresses as plain text to the system clipboard."""
        if not imgui.begin_popup_context_item(
            f"##ctx_{device.node_id}_{com_object.id}"
        ):
            return
        if self._on_set_description is not None:
            if imgui.menu_item(S.GROUP_OBJECTS_CTX_EDIT_DESCRIPTION, "", False)[0]:
                self._desc_popup_device = device
                self._desc_popup_co_id = com_object.id
                self._desc_buffer = com_object.description
                self._open_desc_popup = True
            imgui.separator()
        if imgui.menu_item(S.GROUP_OBJECTS_CTX_COPY, "", False)[0]:
            self._copy(device, [com_object], get_links)
        other_project = self._copied_in_other_project()
        if imgui.menu_item(
            S.GROUP_OBJECTS_CTX_PASTE,
            "",
            False,
            bool(self._link_clipboard) and not other_project,
        )[0]:
            self._paste_to_object(device, com_object)
        if other_project:
            if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                imgui.set_tooltip(S.GROUP_OBJECTS_PASTE_OTHER_PROJECT)
        elif imgui.is_item_hovered():
            wrapped_tooltip(S.GROUP_OBJECTS_PASTE_FLAGS_HINT)
        db_id = com_object.db_id
        addresses = [text for _aid, _ga, text, _s in get_links(db_id)] if db_id else []
        if imgui.menu_item(S.GROUP_OBJECTS_CTX_COPY_TEXT, "", False, bool(addresses))[
            0
        ]:
            imgui.set_clipboard_text("\n".join(addresses))
        if self._on_show_parameter is not None:
            imgui.separator()
            # A script works with the device's evaluator on its own thread.
            if imgui.begin_menu(
                S.GROUP_OBJECTS_CTX_CONTROLLED_BY, not device.script_running
            ):
                self._render_controlled_by(device, com_object, self._on_show_parameter)
                imgui.end_menu()
        imgui.end_popup()

    def _controlled_by(
        self, device: Device, com_object: ComObject
    ) -> list[ControllingParameter]:
        """The parameters that control the object, worked out again only for another object or
        after an edit, not in every frame its menu is open."""
        nodes = device.get_ui()  # another list after each edit
        kept = self._controlling
        if kept is None or kept[0] is not nodes or kept[1] != com_object.id:
            found = controlling_parameters(device, com_object.id)
            kept = self._controlling = (nodes, com_object.id, found)
        return kept[2]

    def _render_controlled_by(
        self, device: Device, com_object: ComObject, show: Callable[[Device, str], None]
    ) -> None:
        """The parameters that control the object as menu items, below the page they are on; a
        click shows the parameter."""
        found = self._controlled_by(device, com_object)
        if not found:
            imgui.text_disabled(S.GROUP_OBJECTS_NOT_CONTROLLED)
        # Long labels: the menu stays on the screen of a phone too.
        width = imgui.get_main_viewport().work_size.x * _MENU_SHARE
        page = None
        for parameter, pages in found:
            if pages != page:
                page = pages
                place = " > ".join(" ".join(p.split()) for p in pages) or S.PAGE_GENERAL
                imgui.text_disabled(fit_text(place, width))
            text = fit_text(label_and_value(device, parameter), width)
            if imgui.menu_item(f"{text}###controls_{parameter.ref_id}", "", False)[0]:
                show(device, parameter.ref_id)

    def _render_create_new(self, device: Device, com_object: ComObject) -> None:
        """Quick-create section at the bottom of the '+' window: a recommended new group address (next
        free address + name from room and object function), both editable, created and linked in
        one click. Reuses the project's next-free/create-and-link logic via injected callbacks."""
        if self._on_create_and_link is None:
            return
        imgui.text_disabled(S.GA_CREATE_NEW)
        self._render_address_inputs()
        imgui.set_next_item_width(-1.0)
        name_changed, self._create_name = limited_input(
            "##newname", self._create_name, MAX_NAME, S.GA_CREATE_NAME_HINT
        )
        if name_changed:
            self._create_name_edited = True
        self._render_name_template(device, com_object)
        # Share one row: Create fills the remaining width, Close keeps a fixed width so it stays
        # inside the window (a full-width Create button pushed it off the right edge).
        close_w = max(px(90.0), button_width(S.GA_LINK_CLOSE))
        spacing = imgui.get_style().item_spacing.x
        create_w = max(
            px(120.0), imgui.get_content_region_avail().x - close_w - spacing
        )
        if imgui.button(S.GA_CREATE_BUTTON, imgui.ImVec2(create_w, 0)):
            self._create_and_link(device, com_object, self._create_name)
        imgui.same_line()
        if imgui.button(f"{S.GA_LINK_CLOSE}##newga_close", imgui.ImVec2(close_w, 0)):
            self._add_open = False

    def _create_and_link(
        self, device: Device, com_object: ComObject, name: str
    ) -> bool:
        """Create the group address in the form and link it; whether it was done. Refused, the
        window stays open, so that another address can be entered; kept open after a link, it
        suggests the next one."""
        address = self._entered_address()
        if (
            address is None
            or self._on_create_and_link is None
            or self._on_create_and_link(device, com_object, address, name) is not None
        ):
            return False
        self._add_open = self._keep_open
        if self._keep_open:
            self._suggest_new_address(device, com_object)
        return True

    def _suggest_new_address(self, device: Device, com_object: ComObject) -> None:
        """Fill the form for a new group address with the next free one and its name."""
        self._sub_recompute_at = None
        self._create_error = ""
        self._create_name_edited = False
        if self._suggest_ga is None:
            return
        self._create_addr, self._create_name = self._suggest_ga(device, com_object)
        parts = self._create_addr.split("/")
        if len(parts) == 3 and all(p.strip().lstrip("-").isdigit() for p in parts):
            self._create_main, self._create_middle, self._create_sub = (
                p.strip() for p in parts
            )

    def _render_name_template(self, device: Device, com_object: ComObject) -> None:
        """The always-visible 'Name template' editor for the program-wide auto-name template, with
        the placeholder reference behind a collapsed section below it. Editing the template
        regenerates the suggested name live (unless the user hand-edited the name field)."""
        if self._get_name_template is None or self._set_name_template is None:
            return
        imgui.text_disabled(S.GA_NAME_TEMPLATE_SECTION)
        imgui.set_next_item_width(-1.0)
        changed, template = imgui.input_text_with_hint(
            "##ganametemplate", S.GA_CREATE_NAME_HINT, self._get_name_template()
        )
        if changed:
            self._set_name_template(template)
            if not self._create_name_edited and self._suggest_ga is not None:
                _, self._create_name = self._suggest_ga(device, com_object)
        self._render_placeholder_reference()

    def _render_placeholder_reference(self, extra: str | None = None) -> None:
        """A collapsed 'Placeholders' section listing each placeholder with a short description;
        ``extra`` appends a flow-specific line (e.g. the bulk flow's ``{n}`` index)."""
        if tree_node(S.GA_NAME_TEMPLATE_PLACEHOLDERS):
            imgui.text_disabled(S.GA_NAME_TEMPLATE_HINT)
            if extra:
                imgui.text_disabled(extra)
            imgui.tree_pop()

    def _render_address_inputs(self) -> None:
        """Address entry for the new GA. In 3-level style three int fields (main/middle/sub) where
        changing main or middle auto-fills the next free sub, with the reason below when they were
        refused; otherwise a single text field."""
        if not self._three_level():
            imgui.set_next_item_width(px(_PICKER_WIDTH))
            _, self._create_addr = imgui.input_text_with_hint(
                "##newaddr", S.GA_CREATE_ADDR_HINT, self._create_addr
            )
            return

        w = px(_PICKER_WIDTH * 0.2)
        digits = imgui.InputTextFlags_.chars_decimal
        imgui.set_next_item_width(w)
        ch_main, self._create_main = imgui.input_text(
            "##ga_main", self._create_main, digits
        )
        imgui.same_line()
        imgui.text("/")
        imgui.same_line()
        imgui.set_next_item_width(w)
        ch_mid, self._create_middle = imgui.input_text(
            "##ga_mid", self._create_middle, digits
        )
        imgui.same_line()
        imgui.text("/")
        imgui.same_line()
        imgui.set_next_item_width(w)
        ch_sub, self._create_sub = imgui.input_text(
            "##ga_sub", self._create_sub, digits
        )
        if ch_main or ch_mid or ch_sub:
            self._create_error = ""
        # Debounce: recompute the next free sub ~1 s after the last keystroke in main/middle (so
        # typing a multi-digit value doesn't recompute mid-entry). Editing the sub directly cancels
        # the pending recompute (respect the manual value). input_text reports ch_* per keystroke,
        # so this fires while still in the field — no need to click out.
        if ch_main or ch_mid:
            self._sub_recompute_at = time.monotonic() + 1.0
        if ch_sub:
            self._sub_recompute_at = None
        if (
            self._sub_recompute_at is not None
            and time.monotonic() >= self._sub_recompute_at
            and self._next_free_sub is not None
        ):
            main = whole_number(self._create_main, _HIGHEST_MAIN)
            middle = whole_number(self._create_middle, _HIGHEST_MIDDLE)
            if main is not None and middle is not None:
                self._create_sub = str(self._next_free_sub(main, middle))
            self._sub_recompute_at = None
        if self._create_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(theme.status_color("error"), self._create_error)
            imgui.pop_text_wrap_pos()

    def _three_level(self) -> bool:
        return (
            self._group_style is not None
            and self._next_free_sub is not None
            and self._group_style() == GroupAddressStyle.THREE_LEVEL
        )

    def _entered_address(self) -> str | None:
        """The address in the form for a new group address. In three-level style None unless each
        of its numbers is one the address can have: the reason is shown below them then, and they
        stay as they were typed."""
        if not self._three_level():
            return self._create_addr
        main = whole_number(self._create_main, _HIGHEST_MAIN)
        middle = whole_number(self._create_middle, _HIGHEST_MIDDLE)
        sub = whole_number(self._create_sub, _HIGHEST_SUB)
        if main is not None and middle is not None and sub is not None:
            self._create_error = ""
            return f"{main}/{middle}/{sub}"
        reasons = (
            (main, S.GA_CREATE_MAIN_INVALID),
            (middle, S.GA_CREATE_MIDDLE_INVALID),
            (sub, S.GA_CREATE_SUB_INVALID),
        )
        self._create_error = "\n".join(text for part, text in reasons if part is None)
        # The next free address would replace what was typed.
        self._sub_recompute_at = None
        return None

    def _render_add(
        self,
        device: Device,
        com_object: ComObject,
        db_id: int,
        links: list[GroupLink],
        get_all_group_addresses: GroupAddressCatalog,
    ) -> None:
        # The "+" only targets this object and opens the persistent dialog; the dialog itself is
        # drawn once per frame in _render_add_window (so it does not vanish on a click elsewhere).
        if _link_button(f"add{db_id}", "+"):
            self._picker_filter = ""
            self._add_device = device
            self._add_co = com_object
            self._add_open = True
            self._keep_open = self._get_keep_link_window()
            self._just_linked = []
            self._chosen_id, self._chosen_at = None, -1
            self._focus_search = True
            self._focus_list = False
            self._suggest_new_address(device, com_object)

    def _render_add_window(
        self,
        get_links: GroupLinkResolver,
        get_all_group_addresses: GroupAddressCatalog,
    ) -> None:
        """Persistent, dockable 'link/create group address' window for the object last targeted by
        a '+': a search with the group addresses it finds, the form for a new one below. A link
        closes it, unless it is kept open; clicks on other tabs do not."""
        if not self._add_open or self._add_co is None or self._add_device is None:
            return
        device, com_object = self._add_device, self._add_co
        db_id = com_object.db_id
        if db_id is None:
            self._add_open = False
            return
        title = (
            f"{S.GA_LINK_TITLE}: {com_object_display_name(com_object)}##addga_window"
        )
        if self._focus_search:
            # Also when it is open already, behind another tab.
            imgui.set_next_window_focus()
        expanded, add_open = begin_tool_window(
            title, self._add_open, width=_PICKER_WIDTH + 24.0, height=560.0
        )
        self._add_open = bool(add_open)
        if expanded:
            before = {ga_id: text for _aid, ga_id, text, _sending in get_links(db_id)}
            self._render_picker(
                device, com_object, db_id, before, get_all_group_addresses
            )
            top = imgui.get_cursor_pos_y()
            self._render_create_new(device, com_object)
            self._create_height = imgui.get_cursor_pos_y() - top
            # A refused link is not among them: the user was told, and the window stays open.
            new = [ga_id for _aid, ga_id, *_ in get_links(db_id) if ga_id not in before]
            if new:
                self._just_linked = [*reversed(new), *self._just_linked]
                self._add_open = self._add_open and self._keep_open
        imgui.end()

    def _render_picker(
        self,
        device: Device,
        com_object: ComObject,
        db_id: int,
        linked: Mapping[int, str],
        get_all_group_addresses: GroupAddressCatalog,
    ) -> None:
        """The search with the list of the group addresses to link, and below it what was
        ``linked`` in the window just now. The keyboard stays in the search field: the arrow keys
        choose an address, Enter links it."""
        field = imgui.get_id("##ga_filter")
        active = imgui.get_current_context().active_id
        typing = active == field
        pressed = _pressed_in_field(field) if typing else None
        if imgui.is_key_pressed(imgui.Key.escape, False) and (
            # In another field Escape takes back what was typed there.
            not self._picker_filter
            if typing
            else active == 0
            and imgui.is_window_focused(imgui.FocusedFlags_.root_and_child_windows)
        ):
            self._add_open = False
        if self._focus_search:
            imgui.set_keyboard_focus_here()
            self._focus_search = False
        before = self._picker_filter
        self._picker_filter = filter_box(
            "##ga_filter",
            S.SEARCH_HINT,
            self._picker_filter,
            flags=imgui.InputTextFlags_.escape_clears_all,
        )
        io = imgui.get_io()
        if not typing or io.mouse_delta.x or io.mouse_delta.y or io.mouse_wheel:
            self._keys_used_last = False
        elif pressed is not None or self._picker_filter != before:
            self._keys_used_last = True
        _, self._picker_fitting = checkbox(S.GA_LINK_FITTING_ONLY, self._picker_fitting)
        same_line_if_fits(checkbox_width(S.GA_LINK_KEEP_OPEN))
        changed, self._keep_open = checkbox(S.GA_LINK_KEEP_OPEN, self._keep_open)
        if changed:
            self._set_keep_link_window(self._keep_open)
        size = _known_size(com_object)
        words = search_words(self._picker_filter)
        # The group-address folder tree (ranges), collapsed by default; a filter shows
        # the matching folders open. Without a tree, the addresses alone.
        rows = self._rows_to_pick(
            get_all_group_addresses,
            set(linked),
            words,
            size if self._picker_fitting else None,
        )
        chosen = self._choose(rows, pressed)
        just = [linked[ga_id] for ga_id in self._just_linked if ga_id in linked]
        # The form for a new address is in sight below; in a low window the list keeps a few
        # rows, and the window scrolls.
        form = self._create_height
        if form is None:
            form = 8 * imgui.get_frame_height_with_spacing()
        if just:
            form += imgui.get_text_line_height_with_spacing()
        height = max(
            imgui.get_content_region_avail().y - form,
            _PICKER_ROWS * imgui.get_text_line_height_with_spacing(),
        )
        if imgui.begin_child("##ga_list", imgui.ImVec2(0.0, float(int(height)))):
            if words and not rows.groups and not rows.addresses:
                self._render_nothing_found(device, com_object)
            self._picker_view.begin()
            self._listed = 0
            if self._focus_list:
                self._focus_first_row()
            for group in rows.groups:
                self._render_picker_group(
                    group, db_id, size, chosen, searching=bool(words)
                )
            self._render_picker_addresses(rows.addresses, db_id, size, chosen)
        imgui.end_child()
        if just:
            # Below the list, which would move away under the pointer otherwise.
            text = S.GA_LINK_JUST_LINKED.format(addresses=", ".join(just))
            text = text.replace("\n", " ")
            shown = fit_text(text, imgui.get_content_region_avail().x)
            imgui.text_unformatted(shown)
            if shown != text and imgui.is_item_hovered():
                wrapped_tooltip(text)
        if pressed == imgui.Key.enter:
            if chosen >= 0:
                self._on_link(db_id, rows.found[chosen].id)
            elif rows.found:
                # Of several none is linked unseen: the first is chosen, the next Enter links it.
                self._move_choice(rows.found, 1)
            # Enter leaves the field; the next address is searched in it.
            self._focus_search = True

    def _choose(self, rows: _PickerRows, pressed: imgui.Key | None) -> int:
        """Where the address chosen with the keyboard is among those found, -1 for none; the
        only one a search found is chosen as it is. ``pressed`` is the arrow key pressed."""
        found = rows.found
        step = 0
        if pressed == imgui.Key.down_arrow:
            step = 1
        elif pressed == imgui.Key.up_arrow:
            step = -1
        if step and not found and rows.groups and not rows.words:
            # The groups are open and closed with the keyboard as before.
            self._focus_list = step > 0
        at = self._chosen_at
        if self._chosen_id is not None and not (
            0 <= at < len(found) and found[at].id == self._chosen_id
        ):
            # Another search, or the project changed.
            now = next((i for i, a in enumerate(found) if a.id == self._chosen_id), -1)
            if now >= 0:
                self._chosen_at = now
            else:
                self._chosen_id = None
        if step and found:
            self._move_choice(found, step)
        if self._chosen_id is not None:
            return self._chosen_at
        return 0 if rows.words and len(found) == 1 else -1

    def _move_choice(self, found: list[_PickerAddress], step: int) -> None:
        """Choose the next address (``step`` 1) or the one before (-1), round the list."""
        at = self._chosen_at
        if self._chosen_id is not None:
            at += step
        elif at < 0:
            at = 0 if step > 0 else -1
        elif step < 0:
            # Below, the next one has taken the place of the one just linked.
            at -= 1
        self._chosen_at = at % len(found)
        self._chosen_id = found[self._chosen_at].id
        self._show_chosen = True

    def _render_nothing_found(self, device: Device, com_object: ComObject) -> None:
        """What stands in the list when nothing matches the search, with the offer to create the
        address of the form below with the text searched as its name."""
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(
            S.GA_LINK_NONE_FITTING if self._picker_fitting else S.GA_LINK_NONE_FOUND
        )
        imgui.pop_text_wrap_pos()
        if self._on_create_and_link is None:
            return
        if imgui.button(S.GA_LINK_CREATE_SEARCHED):
            name = self._picker_filter.strip()
            if self._create_and_link(device, com_object, name):
                self._picker_filter = ""

    def _focus_first_row(self) -> None:
        """Give the keyboard to the first row of the list, drawn next."""
        if imgui.get_scroll_y() > 0:
            # It may not be drawn yet.
            imgui.set_scroll_y(0.0)
            return
        imgui.set_keyboard_focus_here()
        imgui.set_nav_cursor_visible(True)
        self._focus_list = False

    def _rows_to_pick(
        self,
        get_all_group_addresses: GroupAddressCatalog,
        linked: set[int],
        words: Words,
        size: str | None,
    ) -> _PickerRows:
        tree = self._get_ga_range_tree
        names = self._dpt_names()
        source: list[Any] = get_all_group_addresses() if tree is None else tree()
        rows = self._picker_rows
        known = rows is not None and _same_texts(rows, source, names)
        if (
            rows is None
            or not known
            or rows.linked != linked
            or rows.words != words
            or rows.size != size
        ):
            groups: list[_PickerGroup] = []
            addresses: list[_PickerAddress] = []
            texts: _PickerTexts = {}
            if tree is None:
                addresses = _addresses_to_pick(source, linked, words)
            else:
                # The texts stay the same until the project changes.
                texts = rows.texts if rows is not None and known else {}
                read = _address_reader(names, self._type_size)
                groups = _groups_to_pick(source, linked, words, texts, read, size)
            found = _addresses_in(groups) if words else []
            rows = _PickerRows(
                source,
                names,
                linked,
                words,
                size,
                groups,
                addresses,
                texts,
                [*found, *addresses],
            )
            if self._picker_rows is not None and self._picker_rows.words != words:
                self._chosen_id, self._chosen_at = None, -1
            self._picker_rows = rows
        return rows

    def _render_picker_group(
        self,
        group: _PickerGroup,
        db_id: int,
        size: str | None,
        chosen: int,
        *,
        searching: bool,
    ) -> None:
        """One group-range folder in the link picker, with its folders and group addresses."""
        # Ids of their own while searching, when every group is open: the groups are open or
        # closed as before once the search is cleared.
        label = node_label(
            group.label, f"{'grfound' if searching else 'grpick'}{group.id}"
        )
        opened = drawn = False
        for _ in self._picker_view.rows(1, row_height(), 0.0):
            if searching:
                imgui.set_next_item_open(True, imgui.Cond_.always)
            opened, drawn = tree_node(label), True
            self._picker_view.drawn()
        if not drawn:
            # What tree_node would return and do.
            opened = searching or imgui.get_state_storage().get_bool(
                imgui.get_id(label)
            )
            if opened:
                imgui.tree_push(label)
        if not opened:
            return
        for child in group.groups:
            self._render_picker_group(child, db_id, size, chosen, searching=searching)
        self._render_picker_addresses(group.addresses, db_id, size, chosen)
        imgui.tree_pop()

    def _render_picker_addresses(
        self,
        addresses: list[_PickerAddress],
        db_id: int,
        size: str | None,
        chosen: int,
    ) -> None:
        """The group addresses to link, one line each with its datapoint type and who uses it; a
        click links. Those of another size than the object (``size``) are gray, and say why.
        ``chosen`` is the place of the one chosen with the keyboard in the whole list. The tooltip
        lists all users; a right click (a long press) does where nothing can hover."""
        height = float(
            int(imgui.get_text_line_height() + imgui.get_style().item_spacing.y)
        )
        chosen -= self._listed
        self._listed += len(addresses)
        if self._show_chosen and 0 <= chosen < len(addresses):
            self._picker_view.scroll_to(chosen, height)
            self._show_chosen = False
        for index in self._picker_view.rows(len(addresses), height):
            address = addresses[index]
            start = imgui.get_cursor_screen_pos()
            room = imgui.get_content_region_avail().x
            row = f"##pick{db_id}_{address.id}"
            clicked, _ = imgui.selectable(row, index == chosen)
            self._picker_view.drawn()
            fits = address.fits(size)
            users = self._get_address_users(address.id)
            short = users.short if users is not None else ""
            whole = _draw_picker_address(address, start, room, short, gray=not fits)
            told_by_keys = self._keys_used_last and index == chosen
            hovered = not self._keys_used_last and imgui.is_item_hovered()
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            menu = users is not None and imgui.begin_popup_context_item(f"{row}_users")
            if told_by_keys or hovered or menu:
                about = [] if whole else [f"{address.text}  {address.type}".rstrip()]
                if not fits:
                    about.append(
                        S.GA_LINK_OTHER_SIZE.format(size=address.size, object_size=size)
                    )
                if users is not None:
                    about.append(users.whole)
                text = "\n".join(about)
                if menu:
                    imgui.push_text_wrap_pos(px(_USERS_WIDTH))
                    imgui.text_unformatted(text)
                    imgui.pop_text_wrap_pos()
                elif text and told_by_keys:
                    tooltip_beside(text, low, high)
                elif text:
                    wrapped_tooltip(text)
            if menu:
                imgui.end_popup()
            if clicked:
                self._on_link(db_id, address.id)


def _pressed_in_field(field: int) -> imgui.Key | None:
    """Which key that chooses or links an address was pressed while the search ``field`` (its
    imgui id) has the keyboard. The arrow keys are the field's, so that they do not move the
    keyboard on to the next item."""
    for key in (imgui.Key.down_arrow, imgui.Key.up_arrow):
        internal.set_key_owner(key, field)
        if imgui.is_key_pressed(key):
            return key
    # Held down it does not link one address after the other.
    if any(
        imgui.is_key_pressed(key, False)
        for key in (imgui.Key.enter, imgui.Key.keypad_enter)
    ):
        return imgui.Key.enter
    return None


def _addresses_in(groups: Iterable[_PickerGroup]) -> list[_PickerAddress]:
    """The addresses of the ``groups`` in the order they are listed."""
    found: list[_PickerAddress] = []
    for group in groups:
        found += _addresses_in(group.groups)
        found += group.addresses
    return found


def _known_size(com_object: ComObject) -> str | None:
    """The size of the object, None when it is unknown or variable."""
    size = com_object.object_size
    return size if size.endswith(("Bit", "Byte", "Bytes")) else None


def _draw_picker_address(
    address: _PickerAddress,
    start: imgui.ImVec2,
    room: float,
    users: str,
    *,
    gray: bool,
) -> bool:
    """The texts of a row in the window for linking, ``room`` wide: the datapoint type dimmed
    behind number and name, which are cut where both do not fit, and then who uses it (``users``)
    in what number and name leave: they are never cut for it, the type is down to half of that
    room. Whether nothing but ``users`` was cut."""
    gap = imgui.calc_text_size("  ").x
    text, type_text = address.text, address.type
    users_room = 0.0
    if users:
        left = room - imgui.calc_text_size(text).x
        type_width = gap + imgui.calc_text_size(type_text).x if type_text else 0.0
        users_width = gap + imgui.calc_text_size(users).x
        users_room = min(users_width, max(left - type_width, left / 2))
        if users_room < min(users_width, gap + imgui.calc_text_size("0" * 8).x):
            # Nothing of it could be read.
            users_room = 0.0
        room -= users_room
    if type_text:
        left = room - gap - imgui.calc_text_size(text).x
        if not users_room:
            left = max(left, room * _PICKER_TYPE_SHARE)
        type_text = fit_text(type_text, left)
        room -= gap + imgui.calc_text_size(type_text).x
    if not users_room:
        text = fit_text(text, room)
    dimmed = imgui.get_color_u32(imgui.Col_.text_disabled)
    color = dimmed if gray else imgui.get_color_u32(imgui.Col_.text)
    _draw_text(start, color, text)
    x = start.x
    if type_text:
        x += imgui.calc_text_size(text).x + gap
        _draw_text(imgui.ImVec2(x, start.y), dimmed, type_text)
    if users_room:
        x += imgui.calc_text_size(type_text or text).x + gap
        users = fit_text(users, users_room - gap)
        _draw_text(imgui.ImVec2(x, start.y), dimmed, users)
    return (text, type_text) == (address.text, address.type)


def _draw_text(place: imgui.ImVec2, color: int, text: str) -> None:
    imgui.get_window_draw_list().add_text(place, color, text)


def _same_texts(rows: _PickerRows, source: list[Any], names: Mapping[str, str]) -> bool:
    """Whether the texts of ``rows`` are still those of ``source`` with these ``names`` (without
    master data another empty dict each time)."""
    return rows.source is source and (rows.names is names or not (rows.names or names))


def _address_reader(
    names: Mapping[str, str], type_size: TypeSize
) -> Callable[[Any], _PickerAddress]:
    """What makes the row of a group address; it works out each datapoint type only once."""
    types: dict[str | None, tuple[str, str, str | None]] = {}

    def read(ga: Any) -> _PickerAddress:
        token = ga.datapoint_type
        if (found := types.get(token)) is None:
            dpt = dpt_from_token(token)
            major = dpt.major
            translated = translated_name(dpt.token, names) is not None
            found = (
                dpt_label(token, names).replace("\n", " "),
                english_name(dpt.token or "", names) if translated else "",
                type_size(major) if major else None,
            )
            types[token] = found
        label, english, size = found
        text = f"{ga.text}  {ga.name}"
        search = search_text((text, label, english))
        return _PickerAddress(ga.id, text.replace("\n", " "), label, search, size)

    return read


def _addresses_to_pick(
    addresses: Iterable[tuple[int, str]], linked: set[int], words: Words
) -> list[_PickerAddress]:
    """The ``addresses`` not ``linked`` yet that match the search, each text on one line."""
    return [
        _PickerAddress(ga_id, text.replace("\n", " "), "", "", None)
        for ga_id, text in addresses
        if ga_id not in linked and has_words(words, text.casefold())
    ]


def _groups_to_pick(
    nodes: Iterable[Any],
    linked: set[int],
    words: Words,
    texts: _PickerTexts,
    read: Callable[[Any], _PickerAddress],
    size: str | None,
) -> list[_PickerGroup]:
    """The group ranges ``nodes`` with what is shown in them; while searching only those in which
    a group address matches, also one that is linked already. The names of the ranges an address
    is in count for it. With ``size`` (of an object) only addresses that fit it are shown, and the
    groups they are in. ``texts`` keeps the texts of the addresses for the next search."""
    groups: list[_PickerGroup] = []
    for node in nodes:
        left = missing_words(words, (node.name or "").casefold())
        inner = _groups_to_pick(node.children, linked, left, texts, read, size)
        rows = texts.get(node.id)
        if rows is None:
            rows = [read(ga) for ga in node.group_addresses]
            texts[node.id] = rows
        if left:
            rows = [row for row in rows if has_words(left, row.search)]
        if size is not None:
            rows = [row for row in rows if row.fits(size)]
        if (words or size is not None) and not inner and not rows:
            continue
        label = ga_range_label(node).replace("\n", " ")
        addresses = [row for row in rows if row.id not in linked]
        groups.append(_PickerGroup(node.id, label, inner, addresses))
    return groups
