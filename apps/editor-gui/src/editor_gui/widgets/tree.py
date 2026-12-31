"""Rows of the panel trees: a narrow margin around a node's arrow, and rows without an arrow
(devices, group addresses) just inside the label of the node they belong to, highlighted while
their context menu is open. Section headers with their title close to the arrow."""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets.backgrounds import child_background, content_background
from editor_gui.widgets.bidi import visual_order
from editor_gui.widgets.dpi import px

# Space left and right of a node's arrow, at 100 % scaling.
_ARROW_MARGIN = 3.0
# How far a row without an arrow starts right of its parent's label, at 100 % scaling.
_LEAF_INSET = 8.0
# Room a row has above and below its label besides the spacing to the next row, at 100 % scaling:
# rows 24 px apart.
_ROW_EXTRA = 4.0
# imgui's arrow in a box of the font size: the closed one reaches from 0.2 to 0.8 of it
# across and has 0.15 of it free above and below (a triangle of radius 0.4, see RenderArrow).
_ARROW_START = 0.2
_ARROW_END = 0.8
_ARROW_FREE_HEIGHT = 0.5 - 0.4 * 0.866


# The next row takes the keyboard: whether it is selected then; None for none.
_keyboard_to_next: bool | None = None


def give_keyboard(selects: bool | None) -> None:
    """Called right before a tree row: it takes the keyboard once it is drawn and
    :func:`keyboard_moved_here` is asked, which tells ``selects``, and scrolls into view. None: no
    row takes it."""
    global _keyboard_to_next
    _keyboard_to_next = selects


def focus_tree() -> None:
    """Give the tree area being drawn the keyboard, but none of its rows."""
    internal.focus_window(internal.get_current_window())
    internal.set_nav_id(
        0, internal.NavLayer.main, 0, internal.ImRect(0.0, 0.0, 0.0, 0.0)
    )


def cancel_arrow_key() -> None:
    """The arrow key just pressed moves the keyboard nowhere. While no row has it (see
    :func:`focus_tree`), imgui answers the key with a request for the first row of the window,
    which :func:`imgui.internal.nav_move_request_cancel` leaves open."""
    context = imgui.get_current_context()
    context.nav_init_request = False
    context.nav_init_request_from_move = False
    context.nav_init_result.clear()
    internal.nav_move_request_cancel()


def _take_keyboard(item: int) -> None:
    """The item drawn last has the keyboard, as if an arrow key had moved it there."""
    window = internal.get_current_window()
    internal.focus_window(window)
    internal.set_focus_id(item, window)
    imgui.set_nav_cursor_visible(True)
    internal.scroll_to_item(internal.ScrollFlags_.keep_visible_edge_y)


def keyboard_moved_here() -> bool:
    """Whether the keyboard (an arrow key, Tab) just moved the focus onto the item drawn last:
    a tree row is selected then, as by a click. With Ctrl held the focus moves alone, as in
    Windows Explorer. Not when a panel takes the focus first (it focuses its first row then,
    with no key pressed)."""
    global _keyboard_to_next
    item = imgui.get_item_id()
    if _keyboard_to_next is not None:
        selects, _keyboard_to_next = _keyboard_to_next, None
        _take_keyboard(item)
        return selects
    context = imgui.get_current_context()
    return (
        item != 0
        and context.nav_just_moved_to_id == item
        and context.nav_cursor_visible
        and not imgui.get_io().key_ctrl
    )


def ctrl_space_here() -> bool:
    """Whether Ctrl+Space was just pressed on the item drawn last, which has the keyboard: a tree
    row is added to the selection then, or taken out, as by a click with Ctrl."""
    item = imgui.get_item_id()
    return (
        item != 0
        and imgui.get_current_context().nav_activate_id == item
        and imgui.get_io().key_ctrl
        and imgui.is_key_pressed(imgui.Key.space, False)
    )


def row_chosen() -> bool:
    """Whether the tree row drawn last is chosen: clicked (not on its arrow, which opens or
    closes it), or moved onto with the keyboard."""
    clicked = imgui.is_item_clicked() and not imgui.is_item_toggled_open()
    return clicked or keyboard_moved_here()


def tree_node(label: str, flags: int = 0) -> bool:
    """``imgui.tree_node_ex`` with the narrow arrow margin. The row takes the spacing to the next
    one, and a little more, as room above and below its label, so that its highlight (selected,
    hovered) reaches the next row's: several selected rows make one area."""
    spacing = imgui.get_style().item_spacing
    padding = imgui.ImVec2(px(_ARROW_MARGIN), _row_room() / 2)
    imgui.push_style_var(imgui.StyleVar_.frame_padding, padding)
    imgui.push_style_var(imgui.StyleVar_.item_spacing, imgui.ImVec2(spacing.x, 0.0))
    try:
        return imgui.tree_node_ex(label, flags | imgui.TreeNodeFlags_.frame_padding)
    finally:
        imgui.pop_style_var(2)


def node_label(text: str, ident: str) -> str:
    """The label of a :func:`tree_node` that shows ``text`` and is remembered as open or closed by
    ``ident`` alone, so that it stays so when its name or count changes. ``ident`` is not used
    twice among the nodes of one parent."""
    # imgui starts the id anew at every "###": a "#" just before would become part of it.
    return f"{text}{' ' if text.endswith('#') else ''}###{ident}"


def note_row(label: str, flags: int = 0) -> None:
    """A grey :func:`tree_node` row nothing happens on (no highlight, no click): a note in place
    of a row, e.g. while its product downloads, its text where the row's label would be."""
    style = imgui.get_style()
    imgui.push_style_color(imgui.Col_.text, style.color_(imgui.Col_.text_disabled))
    # Disabled for the input only; the grey comes from the text colour, not a dimmed alpha.
    imgui.push_style_var(imgui.StyleVar_.disabled_alpha, 1.0)
    imgui.begin_disabled()
    try:
        tree_node(label, flags)
    finally:
        imgui.end_disabled()
        imgui.pop_style_var()
        imgui.pop_style_color()


def row_selectable(label: str, selected: bool, flags: int = 0) -> tuple[bool, bool]:
    """``imgui.selectable`` for a tree row without an arrow, laid out as a :func:`tree_node` row:
    as high, with its label as far down, and its highlight reaching the next row."""
    spacing = imgui.get_style().item_spacing
    room = _row_room()
    height = imgui.get_text_line_height() + room
    imgui.push_style_var(imgui.StyleVar_.item_spacing, imgui.ImVec2(spacing.x, 0.0))
    imgui.push_style_var(
        imgui.StyleVar_.selectable_text_align,
        imgui.ImVec2(imgui.get_style().selectable_text_align.x, 0.5),
    )
    try:
        result = imgui.selectable(label, selected, flags, imgui.ImVec2(0.0, height))
    finally:
        imgui.pop_style_var(2)
    # Texts after it on its line (see same_row) sit on its label's line.
    internal.get_current_window().dc.prev_line_text_base_offset = room / 2
    return result


# Rows this far (in rows) above and below the visible part of a tree are drawn too: keyboard
# navigation moves to the next row, and only drawn rows can be its target.
_ROWS_AROUND = 3
# The parts of the tree area being drawn whose rows are drawn though out of view (top and bottom on
# the screen): see _find_rows_in_use.
_rows_in_use: list[tuple[float, float]] = []


def row_out_of_view(*, keep: bool = False, rows: int = 1) -> bool:
    """Whether the next row without an arrow (as :func:`row_selectable` draws it), or all of the
    next ``rows``, is far outside the visible part of its window: it then takes its room empty, and
    the caller draws nothing of it. A tree of a large project draws thousands of rows each frame
    otherwise. Not in a :func:`begin_tree_area` when the keyboard looks for a row there or its
    context menu is open.
    ``keep``: never (the selected row, whose keyboard shortcuts work wherever it is, the one
    being dragged and the one to scroll to)."""
    if keep:
        return False
    height = imgui.get_text_line_height() + _row_room()
    top = imgui.get_cursor_screen_pos().y
    if rows > 1:
        # As high as the rows one by one: imgui puts each on a whole pixel.
        bottom = top
        for _ in range(rows - 1):
            bottom = float(int(bottom + height))
        height += bottom - top
    clip = internal.get_current_window().clip_rect
    around = (imgui.get_text_line_height() + _row_room()) * _ROWS_AROUND
    if clip.min.y - around <= top + height and top <= clip.max.y + around:
        return False
    for low, high in _rows_in_use:
        if low - around <= top + height and top <= high + around:
            return False
    spacing = imgui.get_style().item_spacing
    imgui.push_style_var(imgui.StyleVar_.item_spacing, imgui.ImVec2(spacing.x, 0.0))
    try:
        imgui.dummy(imgui.ImVec2(1.0, height))
    finally:
        imgui.pop_style_var()
    return True


def row_height() -> float:
    """How far apart the rows of a tree are, for ``ListClipper.begin``: in whole pixels, as imgui
    places them on the screen. Measured by the clipper, a height with a fraction (at 110 %
    scaling) grows once the first row is above the screen, and the tree jumps."""
    return float(int(imgui.get_text_line_height() + _row_room()))


def _find_rows_in_use() -> None:
    """Note the rows of the tree area being drawn that are needed wherever it is scrolled: those
    where a pressed key looks for the row to move to (a page further for Page Down, beside the
    focused row for an arrow key, which may be scrolled away), the first and last ones then too
    (Page Down stops at the last one, Shift+Tab goes from the first to the last), and the one
    whose context menu is open (the menu closes when its row is not drawn)."""
    _rows_in_use[:] = _rows_moved_to()
    menu = _open_menu_row()
    if menu is not None:
        _rows_in_use.append((menu.min.y, menu.max.y))


def _rows_moved_to() -> list[tuple[float, float]]:
    """The parts of the window being drawn (top and bottom on the screen) where a pressed key looks
    for the row to move to, and its first and last rows then too; none without such a key."""
    window = internal.get_current_window()
    context = imgui.get_current_context()
    focused = context.nav_window
    if (
        not context.nav_move_scoring_items
        or focused is None  # pyright: ignore[reportUnnecessaryComparison]
        or focused.id_ != window.id_
    ):
        return []
    target = context.nav_scoring_rect
    first = window.pos.y - window.scroll.y
    last = first + window.content_size.y
    return [(target.min.y, target.max.y), (first, first), (last, last)]


class VisibleRows:
    """Draws only the rows needed of a list whose rows have known heights: those in view, those a
    pressed key looks at and the one the keyboard is on, wherever the list is scrolled; the others
    take their room empty. For a list of several kinds of rows (groups and what is in them), where
    ``imgui.ListClipper`` does not fit. Heights are in whole pixels, from one row to the next.

    Keep one per list. Call :meth:`begin` in the list's window before its first row and
    :meth:`drawn` after each row drawn."""

    def __init__(self) -> None:
        self._parts: list[tuple[float, float]] = []
        # Where the next row is in the content: imgui rounds a height with a fraction up instead of
        # down above the screen, which would move the rows by a pixel as the list scrolls.
        self._top = 0.0
        # The row the keyboard was on when last drawn: its imgui id, top and bottom in the content.
        self._focused: tuple[int, float, float] | None = None

    def begin(self) -> None:
        window = internal.get_current_window()
        clip = window.clip_rect
        self._top = imgui.get_cursor_pos_y()
        self._parts = [(clip.min.y, clip.max.y), *_rows_moved_to()]
        if self._focused is not None:
            ident, top, bottom = self._focused
            if ident == imgui.get_current_context().nav_id:
                start = window.pos.y - window.scroll.y
                self._parts.append((start + top, start + bottom))

    def drawn(self) -> None:
        """Note the row just drawn if the keyboard is on it."""
        ident = imgui.get_item_id()
        if ident != 0 and ident == imgui.get_current_context().nav_id:
            window = internal.get_current_window()
            start = window.pos.y - window.scroll.y
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._focused = (ident, low.y - start, high.y - start)

    def rows(
        self, count: int, height: float, spacing: float | None = None
    ) -> Iterator[int]:
        """The rows to draw of the next ``count``, each ``height`` high; the room of the others is
        taken in between. ``spacing``: how much of the height is the room below a row, which the
        last row of a list does without (default: the item spacing; 0 for :func:`tree_node`)."""
        if spacing is None:
            spacing = imgui.get_style().item_spacing.y
        window = internal.get_current_window()
        top = window.pos.y - window.scroll.y + self._top
        needed: set[int] = set()
        for low, high in self._parts:
            first = int((low - top) // height) - _ROWS_AROUND
            last = int((high - top) // height) + _ROWS_AROUND
            needed.update(range(max(first, 0), min(last + 1, count)))
        end = 0
        for index in sorted(needed):
            self._skip(index - end, height, spacing)
            imgui.set_cursor_pos_y(self._top)
            self._top += height
            yield index
            end = index + 1
        self._skip(count - end, height, spacing)

    def scroll_to(self, index: int, height: float) -> None:
        """Scroll the list just far enough that row ``index`` of the next ones, each ``height``
        high, is in view."""
        window = internal.get_current_window()
        top = self._top + index * height
        room = window.inner_rect.get_height()
        if top < window.scroll.y:
            imgui.set_scroll_y(top)
        elif top + height > window.scroll.y + room:
            imgui.set_scroll_y(top + height - room)

    def _skip(self, count: int, height: float, spacing: float) -> None:
        if count <= 0:
            return
        across = imgui.get_style().item_spacing.x
        imgui.push_style_var(
            imgui.StyleVar_.item_spacing, imgui.ImVec2(across, spacing)
        )
        imgui.set_cursor_pos_y(self._top)
        imgui.dummy(imgui.ImVec2(1.0, count * height - spacing))
        imgui.pop_style_var()
        self._top += count * height


def _row_room() -> float:
    """Room of a tree row above and below its label together."""
    return imgui.get_style().item_spacing.y + px(_ROW_EXTRA)


@contextmanager
def same_row() -> Generator[None]:
    """Items after the previous one on its line, leaving the room below the line it left (a tree
    row leaves none: its highlight fills the room to the next row)."""
    lines = internal.get_current_window().dc
    below = lines.cursor_pos.y - lines.cursor_pos_prev_line.y - lines.prev_line_size.y
    imgui.same_line()
    spacing = imgui.get_style().item_spacing
    imgui.push_style_var(
        imgui.StyleVar_.item_spacing, imgui.ImVec2(spacing.x, max(below, 0.0))
    )
    try:
        yield
    finally:
        imgui.pop_style_var()


def collapsing_header(label: str, flags: int = 0) -> bool:
    """``imgui.collapsing_header`` with the arrow as far from the left as from the top and bottom,
    and its title as far from the arrow (imgui leaves two frame paddings and more there). Same id
    rules as imgui: ``##`` hides the rest, ``###`` sets the id."""
    title = label.split("##", 1)[0]
    ident = label[label.index("###") :] if "###" in label else label
    style = imgui.get_style()
    font = imgui.get_font_size()
    margin = arrow_margin()
    content_x = imgui.get_cursor_screen_pos().x
    arrow_box_x = max(0.0, margin - _header_reach() - _ARROW_START * font)
    imgui.push_id(ident)
    imgui.push_style_var(
        imgui.StyleVar_.frame_padding, imgui.ImVec2(arrow_box_x, style.frame_padding.y)
    )
    try:
        opened = imgui.collapsing_header("##header", flags)
    finally:
        imgui.pop_style_var()
        imgui.pop_id()
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    x = content_x + arrow_box_x + _ARROW_END * font + margin
    draw = imgui.get_window_draw_list()
    draw.push_clip_rect(low, high, True)
    draw.add_text(
        imgui.ImVec2(x, low.y + style.frame_padding.y),
        imgui.get_color_u32(imgui.Col_.text),
        visual_order(title),
    )
    draw.pop_clip_rect()
    return opened


def _header_reach() -> float:
    """How far imgui widens a section header's frame into the window padding (it places the
    arrow from where the content starts, the cursor)."""
    return int(internal.get_current_window().window_padding.x * 0.5 - 1.0)


def header_arrow(content_x: float, top: float, color: int) -> None:
    """imgui's closed arrow, in ``color``, of the size and at the place of a section header's
    (see :func:`collapsing_header`) in a row as high as a field whose content starts at
    ``content_x`` and whose top is ``top``."""
    font = imgui.get_font_size()
    box = imgui.ImVec2(
        content_x + max(0.0, arrow_margin() - _header_reach() - _ARROW_START * font),
        top + imgui.get_style().frame_padding.y,
    )
    internal.render_arrow(imgui.get_window_draw_list(), box, color, imgui.Dir.right)


def header_title_offset() -> float:
    """How far right of where the content starts a section header's title is: the text after a
    :func:`header_arrow` starts there."""
    font = imgui.get_font_size()
    return (
        max(0.0, arrow_margin() - _header_reach() - _ARROW_START * font)
        + _ARROW_END * font
        + arrow_margin()
    )


def arrow_margin() -> float:
    """Distance of a section header's arrow from the header's top and bottom, and from its left
    and its title (see :func:`collapsing_header`)."""
    return (
        imgui.get_style().frame_padding.y + _ARROW_FREE_HEIGHT * imgui.get_font_size()
    )


def title_gap() -> float:
    """Gap between the box of imgui's arrow, as large as the font, and the title after it, so that
    the title is as far from the arrow as in a section header."""
    return arrow_margin() - (1.0 - _ARROW_END) * imgui.get_font_size()


def label_offset() -> float:
    """Distance from the left of a :func:`tree_node` row to its label."""
    return imgui.get_font_size() + 2 * px(_ARROW_MARGIN)


def leaf_shift(*, nodes: bool = False) -> float:
    """Indent that moves rows without an arrow under a :func:`tree_node` to just inside its
    label: selectables, or leaf tree nodes with ``nodes`` (they keep the room of an arrow)."""
    shift = px(_LEAF_INSET) - imgui.get_style().indent_spacing
    return shift if nodes else shift + label_offset()


def begin_tree_area(str_id: str, height: float = 0.0, *, real: bool = True) -> bool:
    """The area a panel's tree scrolls in below its filter box: the rest of the panel (or
    ``height``), scrolling sideways too when names are wider than the panel (a phone). End it
    with ``imgui.end_child()`` whatever this returns. ``real`` False: what is drawn is the
    placeholder of a busy project, so the area stays as large as it was and where it is
    scrolled to."""
    with child_background(content_background()):
        opened = imgui.begin_child(
            str_id,
            imgui.ImVec2(0.0, height),
            0,
            imgui.WindowFlags_.horizontal_scrollbar,
        )
    if opened and not real:
        start = imgui.get_cursor_pos()
        imgui.dummy(internal.get_current_window().content_size)
        imgui.set_cursor_pos(start)
    if opened:
        scroll_while_dragging()
        _find_rows_in_use()
        _highlight_menu_row()
    return opened


# The row whose context menu is open: the id of its tree area's window, its rectangle relative to
# the window's scrolled content, and the frame it was seen in.
_menu_row: tuple[int, tuple[float, float, float, float], int] | None = None


def context_menu(str_id: str) -> bool:
    """``imgui.begin_popup_context_item`` for the row just drawn in a tree area: while its menu is
    open, the row keeps its hover highlight, so it is clear whose menu it is. End the menu with
    ``imgui.end_popup()`` when this returns True."""
    global _menu_row
    window = internal.get_current_window()
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    if not imgui.begin_popup_context_item(str_id):
        return False
    # A tree node's highlight reaches to the right edge of the area, past its label.
    right = max(high.x, window.work_rect.max.x)
    x, y = window.pos.x - window.scroll.x, window.pos.y - window.scroll.y
    _menu_row = (
        window.id_,
        (low.x - x, low.y - y, right - x, high.y - y),
        imgui.get_frame_count(),
    )
    return True


def _open_menu_row() -> internal.ImRect | None:
    """Where on the screen the row of the tree area being drawn is whose context menu was open in
    the last frame, None for none."""
    if _menu_row is None:
        return None
    window = internal.get_current_window()
    ident, (left, top, right, bottom), frame = _menu_row
    if ident != window.id_ or frame < imgui.get_frame_count() - 1:
        return None
    x, y = window.pos.x - window.scroll.x, window.pos.y - window.scroll.y
    return internal.ImRect(left + x, top + y, right + x, bottom + y)


def _highlight_menu_row() -> None:
    """Behind the rows of the tree area being drawn, the hover highlight of the row whose context
    menu was open in the last frame."""
    row = _open_menu_row()
    if row is not None:
        imgui.get_window_draw_list().add_rect_filled(
            row.min, row.max, imgui.get_color_u32(imgui.Col_.header_hovered)
        )


# While something is dragged, the area scrolls when the pointer is this close to its top or bottom
# (rows, at most a third of the area), the faster the closer, up to this many rows per second.
_DRAG_EDGE_ROWS = 1.5
_DRAG_SCROLL_ROWS = 20.0


def scroll_while_dragging(top: float | None = None) -> None:
    """Scroll the tree area (or table) being drawn while a drag nears its top or bottom, so that
    every row can be reached as a place to drop on. ``top``: where on the screen its rows start,
    below a header that stays."""
    if imgui.get_drag_drop_payload_py_id() is None:  # pyright: ignore[reportUnnecessaryComparison]
        return
    window = internal.get_current_window()
    low, high = window.inner_rect.min, window.inner_rect.max
    start = low.y if top is None else top
    mouse = imgui.get_io().mouse_pos
    if not low.x <= mouse.x <= high.x or not low.y <= mouse.y <= high.y:
        return
    row = imgui.get_frame_height_with_spacing()
    edge = min(row * _DRAG_EDGE_ROWS, (high.y - start) / 3)
    if edge <= 0:
        return
    if mouse.y < start + edge:
        # Over the header as at the first row in view.
        closeness = min((start + edge - mouse.y) / edge, 1.0)
    elif mouse.y > high.y - edge:
        closeness = -(mouse.y - (high.y - edge)) / edge
    else:
        return
    step = closeness * row * _DRAG_SCROLL_ROWS * imgui.get_io().delta_time
    imgui.set_scroll_y(
        min(max(imgui.get_scroll_y() - step, 0.0), imgui.get_scroll_max_y())
    )


@contextmanager
def leaf_rows(*, nodes: bool = False) -> Generator[None]:
    """Draw the rows without an arrow of the node just opened (see :func:`leaf_shift`)."""
    shift = leaf_shift(nodes=nodes)
    # ``indent(0)`` would indent by the default spacing.
    if shift:
        imgui.indent(shift)
    try:
        yield
    finally:
        if shift:
            imgui.unindent(shift)
