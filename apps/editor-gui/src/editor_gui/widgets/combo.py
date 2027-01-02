"""Drop-downs drawn like the ones of Windows dialogs: the whole field on one background a little
darker than an input field (lighter in a dark theme), with a small solid arrow instead of ImGui's
arrow button. The theme's frame rounding and border stay.

Their entries are drawn with :func:`combo_entry`: typing moves to the matching one, as in Windows."""

from __future__ import annotations

from dataclasses import dataclass, field

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.imgui_context import current_context
from editor_gui.widgets.choice import choice_colors
from editor_gui.widgets.text_util import fit_text

# The colors of a drop-down's entries: chosen, hovered and pressed.
_ENTRY_COLORS = (
    imgui.Col_.header,
    imgui.Col_.header_hovered,
    imgui.Col_.header_active,
)
# The entry colors each open drop-down pushed, popped by end_combo (nested drop-downs stack).
_pushed: list[int] = []

# How far the drop-down background moves from an input field's toward the text color: a white
# field gives the light gray (242) of a Windows drop-down next to dark gray (#333) text.
_BACKGROUND_SHADE = 0.064
# How far a drop-down's border moves from an input field's toward the field background: the
# light gray (229) of a Windows drop-down's border next to an input field's (204).
_BORDER_SHADE = 0.5
# The arrow's width relative to the font size (8 px at the 14 px font); it is half as high.
_ARROW_WIDTH = 4.0 / 7.0
# The most rows an open list shows, and those it shows even where the room above and below the
# drop-down has fewer (it covers the drop-down then).
_ROWS = 20
_LEAST_ROWS = 8
# After this many seconds without a key, typing starts anew.
_TYPING_PAUSE = 1.0


@dataclass
class _Entry:
    id: int
    text: str
    selected: bool


@dataclass
class _OpenList:
    """The entries of an open drop-down and what was typed in it."""

    window: int
    # Those that can be chosen, as drawn in the last frame and so far in this one.
    last: list[_Entry] = field(default_factory=list[_Entry])
    entries: list[_Entry] = field(default_factory=list[_Entry])
    # What was typed, and when the last of it.
    typed: str = ""
    typed_at: float = 0.0
    # Typed before the entries were known.
    waiting: str = ""
    # The entry that gets the keyboard in this frame.
    target: int = 0


# The open drop-downs being drawn (nested ones stack), and the one that takes the typing.
_open: list[_OpenList] = []
_typing: list[_OpenList] = []


def _mix(a: imgui.ImVec4, b: imgui.ImVec4, t: float) -> imgui.ImVec4:
    return imgui.ImVec4(
        a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t, a.z + (b.z - a.z) * t, a.w
    )


def combo_background(hovered: bool = False) -> imgui.ImVec4:
    """The background of a drop-down, from the theme's input field background."""
    style = imgui.get_style()
    field = style.color_(
        imgui.Col_.frame_bg_hovered if hovered else imgui.Col_.frame_bg
    )
    return _mix(field, style.color_(imgui.Col_.text), _BACKGROUND_SHADE)


def combo_border() -> imgui.ImVec4:
    """The border of a drop-down: a little lighter than an input field's."""
    style = imgui.get_style()
    return _mix(
        style.color_(imgui.Col_.border),
        style.color_(imgui.Col_.frame_bg),
        _BORDER_SHADE,
    )


def begin_combo(
    label: str,
    preview: str,
    flags: int = 0,
    *,
    background: imgui.ImVec4 | None = None,
) -> bool:
    """A Windows-style drop-down, with an optional closed-field background.

    End it with :func:`end_combo` when it opened. Hover, border and arrow keep the shared style;
    where the theme has choice colors, the open drop-down and its chosen and hovered entries are
    in them, on the list's own background. The list is up to :data:`_ROWS` rows high, unless a
    height flag or size constraints are given.
    """
    if background is None:
        background = combo_background()
    hovered = combo_background(hovered=True)
    choice = choice_colors()
    if choice is not None and _popup_open(label):
        background = hovered = choice.fill
    colors = [
        (imgui.Col_.frame_bg, background),
        (imgui.Col_.frame_bg_hovered, hovered),
        (imgui.Col_.border, combo_border()),
    ]
    if choice is not None:
        # Read when the list's window begins, inside imgui.begin_combo.
        colors.append((imgui.Col_.popup_bg, choice.list_bg))
    arrow = not flags & (
        imgui.ComboFlags_.no_arrow_button | imgui.ComboFlags_.no_preview
    )
    if arrow:
        # ImGui draws no arrow button; the text keeps clear of the arrow drawn instead.
        if not flags & imgui.ComboFlags_.width_fit_preview:
            room = (
                imgui.calc_item_width()
                - imgui.get_frame_height()
                - imgui.get_style().frame_padding.x
            )
            preview = fit_text(preview, room)
        flags |= imgui.ComboFlags_.no_arrow_button
    for col, color in colors:
        imgui.push_style_color(col, color)
    if not flags & imgui.ComboFlags_.height_mask_ and not _size_given():
        _limit_height()
    # The list's entries reach up to its border: its padding above the first and below the last
    # is the part of the item spacing their highlight reaches past their text anyway.
    style = imgui.get_style()
    imgui.push_style_var(
        imgui.StyleVar_.window_padding,
        imgui.ImVec2(style.window_padding.x, list_padding()),
    )
    opened = imgui.begin_combo(label, preview, flags)
    imgui.pop_style_var()
    imgui.pop_style_color(len(colors))
    if arrow:
        _draw_arrow(label)
    if opened:
        pushed = 0
        if choice is not None:
            for col in _ENTRY_COLORS:
                imgui.push_style_color(col, choice.fill)
            pushed = len(_ENTRY_COLORS)
        _pushed.append(pushed)
        _open.append(_begin_list())
    return opened


def combo_entry(
    label: str,
    selected: bool = False,
    *,
    text: str | None = None,
    size: imgui.ImVec2 | None = None,
) -> bool:
    """An entry of an open drop-down; returns whether it was chosen. The ``selected`` one is in
    view when the list opens. Typing finds the entry by its label, or by ``text`` where the
    caller draws the text itself."""
    if size is None:
        clicked = imgui.selectable(label, selected)[0]
    else:
        clicked = imgui.selectable(label, selected, 0, size)[0]
    if _open:
        if selected:
            imgui.set_item_default_focus()
        shown = _open[-1]
        item = imgui.get_item_id()
        item_flags = current_context().last_item_data.item_flags
        if not item_flags & imgui.ItemFlags_.disabled:
            name = label.split("##", 1)[0] if text is None else text
            shown.entries.append(_Entry(item, name.strip().casefold(), selected))
        if item == shown.target:
            internal.focus_item()
            # Shown as with the arrow keys; Enter only chooses an entry that is.
            imgui.set_nav_cursor_visible(True)
    return clicked


def _begin_list() -> _OpenList:
    """The list whose window just began, with what is typed now taken in."""
    window = internal.get_current_window().id_
    if not imgui.is_window_focused():
        return _OpenList(window)
    kept = _typing[0] if _typing else None
    if kept is None or kept.window != window or imgui.is_window_appearing():
        kept = _OpenList(window)
        _typing[:] = [kept]
    kept.last, kept.entries, kept.target = kept.entries, [], 0
    if imgui.get_io().want_text_input:
        return kept  # typed into a field in the list
    chars = kept.waiting + "".join(map(chr, imgui.get_io().input_queue_characters))
    kept.waiting = ""
    if not kept.last:
        kept.waiting = chars
        return kept
    now = imgui.get_time()
    if now - kept.typed_at > _TYPING_PAUSE:
        kept.typed = ""
    for char in chars:
        # A space alone chooses the entry, as in any list.
        if char.isprintable() and (kept.typed or char != " "):
            _type(kept, char.casefold())
            kept.typed_at = now
    if kept.typed:
        # A space within what is typed must not choose the entry.
        internal.set_key_owner(imgui.Key.space, window)
    return kept


def _type(shown: _OpenList, char: str) -> None:
    """Take in a typed character: ``shown.target`` is the entry it leads to."""
    entries = shown.last
    at = shown.target or current_context().nav_id
    current = next((i for i, e in enumerate(entries) if e.id == at), None)
    if current is None:
        current = next((i for i, e in enumerate(entries) if e.selected), -1)
    texts = [entry.text for entry in entries]
    typed = shown.typed + char
    again = bool(shown.typed) and not shown.typed.strip(char)
    # The same digit again is a number (11) if there is an entry with it.
    if again and not (char.isdigit() and any(typed in text for text in texts)):
        typed = char
    else:
        again = False
    shown.typed = typed
    found = _find(texts, typed, current, again=again)
    if found is not None:
        shown.target = entries[found].id


def _find(texts: list[str], typed: str, current: int, *, again: bool) -> int | None:
    """The next entry that starts with ``typed``, else the first that contains it (``again``:
    the next). One more character may stay at the ``current`` entry."""
    start = current + 1 if again or len(typed) == 1 else max(current, 0)
    following = [(start + i) % len(texts) for i in range(len(texts))]
    for index in following:
        if texts[index].startswith(typed):
            return index
    places = following if again else range(len(texts))
    return next((index for index in places if typed in texts[index]), None)


def _size_given() -> bool:
    """Whether the caller set size constraints for the list."""
    given = current_context().next_window_data.has_flags
    return bool(given & internal.NextWindowDataFlags_.has_size_constraint)


def _limit_height() -> None:
    """Let the list of the drop-down drawn next be as high as its entries, up to :data:`_ROWS`
    rows and the room above or below the drop-down."""
    style = imgui.get_style()
    viewport = imgui.get_window_viewport()
    margin = style.display_safe_area_padding.y
    top = imgui.get_cursor_screen_pos().y
    above = top - viewport.pos.y - margin
    below = viewport.pos.y + viewport.size.y - margin - top - imgui.get_frame_height()
    row = imgui.get_font_size() + style.item_spacing.y
    edges = 2 * list_padding()
    rows = min(_ROWS, max(_LEAST_ROWS, int((max(above, below) - edges) / row)))
    height = min(rows * row + edges, viewport.size.y - 2 * margin)
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(0.0, 0.0), imgui.ImVec2(imgui.FLT_MAX, height)
    )


def list_padding() -> float:
    """The padding of a drop-down's list above its first and below its last entry."""
    return float(int(imgui.get_style().item_spacing.y * 0.5))


def end_combo() -> None:
    """End a drop-down :func:`begin_combo` opened (instead of ``imgui.end_combo``)."""
    if _open:
        _open.pop()
    imgui.pop_style_color(_pushed.pop() if _pushed else 0)
    imgui.end_combo()


def _popup_open(label: str) -> bool:
    """Whether the list of the drop-down ``label`` (in the current window) is open: imgui names
    it after the drop-down's id."""
    popup = internal.im_hash_str("##ComboPopup", 0, imgui.get_id(label))
    return internal.is_popup_open(popup, 0)


def combo(label: str, current: int, items: list[str]) -> tuple[bool, int]:
    """``imgui.combo`` drawn as a Windows drop-down: returns whether the choice changed and the
    index chosen."""
    preview = items[current] if 0 <= current < len(items) else ""
    changed = False
    if begin_combo(label, preview):
        for index, item in enumerate(items):
            selected = index == current
            if combo_entry(f"{item}##{index}", selected, text=item) and not selected:
                current = index
                changed = True
        end_combo()
    return changed, current


def _draw_arrow(label: str) -> None:
    """A small solid arrow at the right end of the drop-down ``label`` just drawn."""
    low = imgui.get_item_rect_min()
    high = imgui.get_item_rect_max()
    box = high.y - low.y
    # The item reaches over a visible label right of the box; the arrow belongs in the box.
    label_width = imgui.calc_text_size(label, hide_text_after_double_hash=True).x
    if label_width > 0.0:
        high = imgui.ImVec2(
            high.x - label_width - imgui.get_style().item_inner_spacing.x, high.y
        )
    draw = imgui.get_window_draw_list()
    width = round(imgui.get_font_size() * _ARROW_WIDTH)
    height = width / 2.0
    left = round(high.x - box / 2.0 - width / 2.0)
    top = round((low.y + high.y) / 2.0 - height / 2.0)
    draw.add_triangle_filled(
        imgui.ImVec2(left, top),
        imgui.ImVec2(left + width, top),
        imgui.ImVec2(left + width / 2.0, top + height),
        imgui.get_color_u32(imgui.Col_.text),
    )
