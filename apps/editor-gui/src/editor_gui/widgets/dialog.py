"""Modal dialogs and tool windows with one look.

Every dialog opens centred on the main window, at most as large as it (it scrolls then), and
stays centred while its content changes its size (content loads later), until the user moves it.
It shows only once its size settled where it is centred (wrapped text changes a dialog's size over
its first frames): it appears where it stays, never somewhere else first. When the screen changes its size (a browser window
resized, a phone turned), it is centred and fitted to it again. It has a title bar and does not
remember a position it was moved to. Its buttons sit in one row of equal-width buttons: the actions
left-aligned (the first triggered by Enter), the button that dismisses the dialog (Cancel, Close,
No, ...) right-aligned and triggered by Escape. A dialog is at least as wide as that row; only on a
screen too narrow for it the buttons take more rows. Tool windows open centred too while they
float, and are centred again on a screen that changed its size; they can be docked and keep their
dock place and size.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.imgui_context import current_context
from editor_gui.widgets.backgrounds import window_border
from editor_gui.widgets.dpi import px, px_vec2
from editor_gui.widgets.tree import title_gap

_MIN_BUTTON_WIDTH = 90.0
# The width of a dialog that asks a question or tells something (unscaled pixels): one or two
# sentences take about two lines.
QUESTION_WIDTH = 480.0
# The frame in which Escape last dismissed a dialog, and Enter last accepted one.
_escape_frame = [-1]
_enter_frame = [-1]
# The last frame in which each dialog (by title) had a list, menu or dialog open above it.
_covered_frames: dict[str, int] = {}
# Off by more than this (pixels) from where it was placed, a dialog was moved by the user.
_MOVED_TOLERANCE = 1.5
# Room a dialog leaves to each edge of a screen it does not fit on, at 100 % scaling.
_SCREEN_MARGIN = 6.0
# Frames a dialog stays hidden at most while its size settles (content that keeps changing its
# size shows after them anyway).
_SETTLE_FRAMES = 8


@dataclass
class _Placement:
    """Where an open dialog is: its size, whether it is off centre and whether the user moved it,
    and the size of the screen it was placed on."""

    size: tuple[float, float]
    screen: tuple[float, float]
    off_centre: bool = False
    moved: bool = False
    # Whether it shows: once its size settled (see _track_placement).
    shown: bool = False
    # The frames it was hidden while its size settled.
    settling: int = 0


# The open dialogs' placements, by dialog id.
_placements: dict[str, _Placement] = {}
# The width (pixels, with the window padding) the row of buttons of an open dialog needs, by
# dialog id: the dialog is at least that wide where the screen has the room.
_button_rows: dict[str, float] = {}
# The open dialogs whose row of buttons can be dismissed (its last button enabled), so that their
# title bar has a close button; and those whose close button was clicked, by dialog id.
_closable: set[str] = set()
_closed: set[str] = set()
# The open dialogs that change the project directly and stay open (see begin_dialog), by dialog id.
_undoable: set[str] = set()
# A dialog whose content failed in this many frames in a row is closed: its buttons, which it
# would be closed with, are never reached.
_FAILING_FRAMES = 3
# The last frame in which the content of a dialog failed, and in how many in a row, by dialog id.
_failures: dict[str, tuple[int, int]] = {}
# The dialogs closed because of that (see closed_by_error), by dialog id.
_closed_by_error: set[str] = set()


def _screen_size() -> tuple[float, float]:
    size = imgui.get_main_viewport().size
    return (size.x, size.y)


def _work_center() -> imgui.ImVec2:
    """The centre of the room windows have: the main window less its menu bar. A window centred
    on the whole main window would reach above that room, and imgui would push it back down every
    other frame: the dialog jumps."""
    viewport = imgui.get_main_viewport()
    return imgui.ImVec2(
        viewport.work_pos.x + viewport.work_size.x / 2,
        viewport.work_pos.y + viewport.work_size.y / 2,
    )


def _work_size() -> imgui.ImVec2:
    """The size of the room windows have, see :func:`_work_center`."""
    return imgui.get_main_viewport().work_size


def _center_next_window(title: str | None = None) -> None:
    """Centre the next window when it appears and, for the dialog ``title``, again whenever it got
    off centre because its size changed, unless the user moved it, and whenever the screen changed
    its size (a browser window resized, a phone turned), also when the user moved it."""
    placement = _placements.get(title) if title is not None else None
    recentre = placement is not None and (
        (placement.off_centre and not placement.moved)
        or placement.screen != _screen_size()
    )
    imgui.set_next_window_pos(
        _work_center(),
        imgui.Cond_.always if recentre else imgui.Cond_.appearing,
        imgui.ImVec2(0.5, 0.5),
    )


def _fit_screen(
    title: str | None = None, width: float | None = None, min_width: float = 0.0
) -> int:
    """Keep the next window within the screen (a phone): at most as large as the main window
    less a margin, scrolling what does not fit, and at least ``min_width`` pixels wide where the
    screen has the room. Returns the window flags for that: a horizontal scroll bar once the window
    is as wide as the screen allows (``width`` in pixels is the width it is given, else the size it
    had)."""
    work = _work_size()
    margin = 2 * px(_SCREEN_MARGIN)
    room = imgui.ImVec2(max(work.x - margin, px(160)), max(work.y - margin, px(120)))
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(min(min_width, room.x), 0.0), room
    )
    placement = _placements.get(title) if title is not None else None
    if placement is not None and placement.screen != _screen_size():
        # Scrolling sideways, a window keeps the width its content had: on a screen that changed
        # its size, the content (wrapped text) fits the window again first.
        return 0
    wanted = width if width is not None else placement.size[0] if placement else 0.0
    return imgui.WindowFlags_.horizontal_scrollbar if wanted >= room.x - 1.0 else 0


def screen_room() -> float:
    """The width a dialog can have on the screen (a phone's is narrow), in pixels."""
    return max(_work_size().x - 2 * px(_SCREEN_MARGIN), px(160))


def _screen_room_width() -> float:
    """The width a dialog can have on the screen, in unscaled pixels (as :func:`_fit_screen`)."""
    return screen_room() / px(1.0)


def _near(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return abs(a[0] - b[0]) <= _MOVED_TOLERANCE and abs(a[1] - b[1]) <= _MOVED_TOLERANCE


def _track_placement(title: str) -> None:
    """Note the current dialog's placement after it began: off centre when its size changed since
    the last frame, moved when it is neither centred for its current nor for its last size while
    the mouse button is held (a drag; ImGui itself shifts a window a little to keep it on the
    screen, which is no move). On a screen that changed its size it was centred again (see
    :func:`_center_next_window`) and counts as not moved."""
    pos, size = imgui.get_window_pos(), imgui.get_window_size()
    center = _work_center()
    current = (size.x, size.y)
    centred_now = _near((pos.x, pos.y), (center.x - size.x / 2, center.y - size.y / 2))
    placement = _placements.get(title)
    if (
        placement is None
        or imgui.is_window_appearing()
        or placement.screen != _screen_size()
    ):
        # A dialog fitting its content is not placed yet in the frame it appears. Shown before,
        # it stays shown on a screen that changed its size.
        _placements[title] = _Placement(
            current,
            _screen_size(),
            off_centre=not centred_now,
            shown=placement is not None
            and placement.shown
            and not imgui.is_window_appearing(),
        )
        return
    centred_before = _near(
        (pos.x, pos.y),
        (center.x - placement.size[0] / 2, center.y - placement.size[1] / 2),
    )
    if (
        not centred_now
        and not centred_before
        and imgui.is_mouse_down(imgui.MouseButton_.left)
    ):
        placement.moved = True
    if not placement.shown:
        placement.settling += 1
        # As large as in the last frame: it shows from the next frame on. imgui places a hidden
        # window centred only once it shows, at the size it has then.
        settled = placement.size == current
        placement.shown = settled or placement.settling >= _SETTLE_FRAMES
    placement.off_centre = not centred_now
    placement.size = current


@contextmanager
def floating_window_border() -> Generator[None]:
    """Windows begun inside get a border that stands out from their background, also in a theme
    without window borders (Microsoft Style), while the fields in them keep the theme's lighter
    one."""
    style = imgui.get_style()
    imgui.push_style_color(imgui.Col_.border, window_border())
    imgui.push_style_var(
        imgui.StyleVar_.window_border_size, max(style.window_border_size, 1.0)
    )
    try:
        yield
    finally:
        imgui.pop_style_var()
        imgui.pop_style_color()


def begin_dialog(
    title: str,
    *,
    width: float | None = None,
    height: float | None = None,
    min_width: float = 0.0,
    flags: int = 0,
    undoable: bool = False,
) -> bool:
    """Begin the modal dialog ``title`` (opened with ``imgui.open_popup(title)``).

    Call :func:`end_dialog` when this returns ``True``. It stays centred while its size changes until
    the user moves it. ``width`` (unscaled pixels) fixes the
    width and the height follows the content; with ``height`` as well the dialog starts at that
    size and can be resized. Without either it fits its content, at least ``min_width`` (unscaled
    pixels) wide; wrapped text has no width of its own and gets only as wide as the buttons then.
    :data:`QUESTION_WIDTH` is the width of a question or message, so all of them look the same.
    On a screen narrower than ``width`` or ``min_width`` (a phone) the dialog gets the
    width there is, so its wrapped text reflows. It is at least as wide as its row of
    :func:`dialog_buttons` (as measured in the last frame).

    ``undoable``: what is done in the dialog changes the project at once while it stays open, so
    Undo and Redo work in it. In every other dialog they do nothing (see :func:`front_dialog`).
    """
    if not imgui.is_popup_open(title):
        # Asked for every frame while closed (a tree asks for one per row): nothing to set up.
        # What is kept by title belongs to the dialog of this title another window has open,
        # if one has (#391: forgotten every frame, it stayed hidden and took every click).
        if not _open_by_title(title):
            _forget(title)
        return False
    _center_next_window(title)
    buttons = _button_rows.get(title, 0.0) / px(1.0)
    min_width = max(min_width, buttons)
    if width is not None:
        width = min(max(width, buttons), _screen_room_width())
    flags |= _fit_screen(title, px(width) if width is not None else None, px(min_width))
    if width is not None and height is not None:
        # Its own size again on a screen that changed its size (a browser window made larger
        # again), within the room the screen has.
        placement = _placements.get(title)
        refit = placement is not None and placement.screen != _screen_size()
        imgui.set_next_window_size(
            px_vec2(width, height),
            imgui.Cond_.always if refit else imgui.Cond_.appearing,
        )
    elif width is not None:
        imgui.set_next_window_size(px_vec2(width, 0.0), imgui.Cond_.always)
    else:
        flags |= imgui.WindowFlags_.always_auto_resize
    flags |= imgui.WindowFlags_.no_saved_settings
    _hide_while_settling(title)
    with floating_window_border():
        opened = imgui.begin_popup_modal(title, None, flags)[0]
    if opened:
        _closed_by_error.discard(title)
        if undoable:
            _undoable.add(_lasting_id(title))
        else:
            _undoable.discard(_lasting_id(title))
        _track_placement(title)
        if title in _closable and not flags & imgui.WindowFlags_.no_title_bar:
            _title_close_button(title)
    else:
        _forget(title)
    return opened


def _hide_while_settling(title: str) -> None:
    """Hide the dialog ``title`` in this frame while its size has not settled (it lays its
    content out all the same, measuring its size); imgui centres it when it shows."""
    placement = _placements.get(title)
    if placement is not None and placement.shown:
        return
    window = internal.find_window_by_name(title)
    # The bindings type it as non-optional, but it is None before the dialog's first frame (imgui
    # hides a new window in its first frame itself).
    if window is not None:  # pyright: ignore[reportUnnecessaryComparison]
        # Counted down once as the window begins: hidden in this frame.
        window.hidden_frames_cannot_skip_items = max(
            window.hidden_frames_cannot_skip_items, 2
        )


def _open_by_title(title: str) -> bool:
    """Whether a dialog of the title ``title`` is open in some window (dialogs of the same title
    in different windows are different popups, but one window of that name)."""
    context = current_context()
    return any(
        popup.window is not None and popup.window.name == title  # pyright: ignore[reportUnnecessaryComparison]
        for popup in context.open_popup_stack
    )


def _forget(title: str) -> None:
    """Drop what the dialog ``title`` kept while it was open (placement, buttons, close)."""
    _placements.pop(title, None)
    _button_rows.pop(title, None)
    _closable.discard(title)
    _closed.discard(title)
    _undoable.discard(_lasting_id(title))
    _covered_frames.pop(title, None)


def _title_close_button(title: str) -> None:
    """The close button at the right of the current dialog's title bar, placed as on the other
    windows (see :func:`_title_bar_gaps`). A click dismisses the dialog as Escape does: its
    :func:`dialog_buttons` returns the last button then."""
    window = internal.get_current_window()
    style = imgui.get_style()
    bar = window.title_bar_rect()
    pad = max(style.frame_padding.y - style.window_border_size, 0.0)
    size = imgui.get_font_size()
    pos = imgui.ImVec2(bar.max.x - pad - size, bar.min.y + style.frame_padding.y)
    # The title bar is outside the window's content, where items are clipped away.
    imgui.push_clip_rect(bar.min, bar.max, False)
    # Not in the Tab order, as imgui's own title bar buttons: Tab moves through the content.
    imgui.push_item_flag(imgui.ItemFlags_.no_tab_stop | imgui.ItemFlags_.no_nav, True)
    if internal.close_button(window.get_id("#CLOSE"), pos):
        _closed.add(title)
    imgui.pop_item_flag()
    imgui.pop_clip_rect()


# Drawn inside every dialog just before it ends, while it is the current popup: the browser UI
# (``editor_gui.web``) shows its file dialogs nested in the topmost open dialog this way, so that
# dialog stays open below them.
nested_content: Callable[[], None] | None = None


def end_dialog() -> None:
    context = current_context()
    # Not in a dialog closed in this frame: a popup opened in it never shows, but keeps every
    # later one waiting.
    closed = len(context.open_popup_stack) < len(context.begin_popup_stack)
    if nested_content is not None and not closed:
        nested_content()
    if len(context.open_popup_stack) > len(context.begin_popup_stack):
        title = internal.get_current_window().root_window.name
        _covered_frames[title] = imgui.get_frame_count()
    imgui.end_popup()


def content_failed() -> str | None:
    """Note that an error interrupts the drawing of the current window; call it before imgui is
    brought back to the state before. Returns the title of the dialog it is in (the topmost one
    begun), None outside a dialog. A dialog that fails in several frames in a row is closed, with
    what was opened from it; those below it stay open."""
    context = current_context()
    for level in reversed(range(len(context.begin_popup_stack))):
        window = context.begin_popup_stack[level].window
        if not window.flags & imgui.WindowFlags_.modal:
            continue
        title, frame = window.name, imgui.get_frame_count()
        last, count = _failures.get(title, (-1, 0))
        count = count + 1 if last == frame - 1 else 1
        _failures[title] = (frame, count)
        if count >= _FAILING_FRAMES:
            del _failures[title]
            # Not when it was closed in this frame, before the error.
            if level < len(context.open_popup_stack):
                internal.close_popup_to_level(level, True)
            _closed_by_error.add(title)
        return title.split("##")[0]
    return None


def closed_by_error(title: str) -> bool:
    """Whether the dialog ``title`` was closed because its content failed; told once. For a dialog
    that is opened again as long as something is asked for: what opens it takes that for Cancel,
    else the dialog comes back at once and fails again."""
    if title not in _closed_by_error:
        return False
    _closed_by_error.discard(title)
    return True


def keep_dialog_open(title: str) -> bool:
    """Open the dialog ``title``, and again when another one has closed it: for a question that
    has to be answered. ``False`` while another popup is open, which this one would close."""
    if imgui.is_popup_open(title):
        return True
    if imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
        return False
    imgui.open_popup(title)
    return True


def _lasting_id(title: str) -> str:
    """The part of ``title`` that stays when a dialog changes its title while it is open (its
    window keeps the name it was opened with)."""
    return title[title.find("###") :] if "###" in title else title


def front_dialog() -> str | None:
    """The title the topmost open dialog was opened with, None without one. An open menu or
    drop-down list is no dialog: with one open in a dialog, it is that dialog."""
    top = internal.get_top_most_popup_modal()
    # The bindings type it as non-optional, but it is None without a modal dialog.
    return top.name if top is not None else None  # pyright: ignore[reportUnnecessaryComparison]


def is_undoable(title: str) -> bool:
    """Whether the open dialog ``title`` changes the project directly (see :func:`begin_dialog`)."""
    return _lasting_id(title) in _undoable


def close_dialogs_here() -> None:
    """Close the dialogs and menus opened in the current window, e.g. because what they ask about
    is gone. Those of other windows stay open."""
    here = internal.get_current_window()
    for level, popup in enumerate(current_context().open_popup_stack):
        window = popup.window
        # The bindings type the window as non-optional, but it is None until its first frame.
        if window is None:  # pyright: ignore[reportUnnecessaryComparison]
            continue
        if window.id_ != here.id_ and internal.is_window_within_begin_stack_of(
            window, here
        ):
            internal.close_popup_to_level(level, False)
            return


def focus_when_appearing() -> None:
    """Give the next input the keyboard focus when its dialog appears, so typing goes into it at
    once (e.g. a password asked for)."""
    if imgui.is_window_appearing():
        imgui.set_keyboard_focus_here()


@contextmanager
def outlined_tabs() -> Generator[None]:
    """Outline the tabs of the tab bars begun inside, so they read as tabs in every theme (light
    themes draw the selected tab in the window colour); their content goes in :func:`tab_page`.

    The bar's own line below the tabs is left out: it is drawn in the selected tab's colour and
    reaches into the window padding, where :func:`tab_page` frames the content instead.
    """
    imgui.push_style_var(imgui.StyleVar_.tab_border_size, 1.0)
    imgui.push_style_var(imgui.StyleVar_.tab_bar_border_size, 0.0)
    try:
        yield
    finally:
        imgui.pop_style_var(2)


@contextmanager
def tab_page(str_id: str, height: float = 0.0) -> Generator[None]:
    """A framed page for the selected tab's content, right below the tabs.

    Call it first thing in the tab item. The selected tab opens into the page (no frame line below
    it), and the page has the window's colour, like the selected tab of light themes. ``height`` (in
    scaled pixels) fixes the page height so sibling tabs stay the same size; the default (0) sizes
    the page to its content.
    """
    tab_min, tab_max = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() - imgui.get_style().item_spacing.y)
    imgui.push_style_color(imgui.Col_.child_bg, imgui.ImVec4(0.0, 0.0, 0.0, 0.0))
    flags = imgui.ChildFlags_.always_use_window_padding
    if height <= 0.0:
        flags |= imgui.ChildFlags_.auto_resize_y
    imgui.begin_child(str_id, imgui.ImVec2(0.0, height), flags)
    imgui.pop_style_color()
    try:
        yield
    finally:
        imgui.end_child()
        # One open path on pixel centres, like imgui's own borders: from the selected tab's right
        # border around the page to its left border. The ends reach the far edge of those border
        # pixels, so the frame meets them without a gap.
        lo, hi = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        x0, y0 = round(lo.x) + 0.5, round(lo.y) + 0.5
        x1, y1 = round(hi.x) - 0.5, round(hi.y) - 0.5
        draw = imgui.get_window_draw_list()
        draw.path_line_to(imgui.ImVec2(round(tab_max.x) - 1.0, y0))
        draw.path_line_to(imgui.ImVec2(x1, y0))
        draw.path_line_to(imgui.ImVec2(x1, y1))
        draw.path_line_to(imgui.ImVec2(x0, y1))
        draw.path_line_to(imgui.ImVec2(x0, y0))
        draw.path_line_to(imgui.ImVec2(round(tab_min.x) + 1.0, y0))
        draw.path_stroke(imgui.get_color_u32(imgui.Col_.border))


def dialog_room(minimum: float = 60.0) -> float:
    """The height a part of the current dialog may take from the cursor down, so that the dialog
    with its row of :func:`dialog_buttons` below still fits the screen; at least ``minimum``
    (unscaled pixels)."""
    style = imgui.get_style()
    screen = max(_work_size().y - 2 * px(_SCREEN_MARGIN), px(120))
    # The gap below the part, spacing, separator and spacing above the buttons, the buttons, and
    # the bottom padding of the window.
    buttons = (
        4 * style.item_spacing.y
        + style.separator_size
        + imgui.get_frame_height()
        + style.window_padding.y
    )
    return max(px(minimum), screen - imgui.get_cursor_pos_y() - buttons)


def dialog_buttons(
    *labels: str,
    enabled: Sequence[bool] | None = None,
    rects: list[tuple[float, float, float, float]] | None = None,
    close_result: int | None = None,
) -> int | None:
    """A row of equal-width buttons below a separator, the primary one first. A dialog of
    :func:`begin_dialog` grows to the row's width; where equal widths do not fit the room there is
    (a narrow screen, or a window that cannot grow), each button is as wide as its label, and a
    button that does not fit the row any more starts a new one.

    The last label is the button that dismisses the dialog: it sits at the right edge and Escape
    triggers it while the dialog has focus. The others sit left-aligned; Enter triggers the first
    one (the action, e.g. "Delete" or "OK") while the dialog has focus, unless it is disabled or
    a multi-line text field takes the Enter. Returns the index of the clicked button, or
    ``None``. ``rects`` receives each button's screen rectangle (x, y, width, height).
    ``close_result`` is returned for Escape and the title bar's close button instead of the last
    label's index, for a dialog whose last button is an answer of its own.
    """
    style = imgui.get_style()
    own = [
        max(
            px(_MIN_BUTTON_WIDTH),
            imgui.calc_text_size(label, hide_text_after_double_hash=True).x
            + 2 * style.frame_padding.x,
        )
        for label in labels
    ]
    imgui.spacing()
    imgui.separator()
    imgui.spacing()
    row_x = imgui.get_cursor_pos_x()
    room = imgui.get_content_region_avail().x
    # A dialog grows to its buttons (see begin_dialog), up to the width of the screen.
    title = internal.get_current_window().root_window.name
    padding = 2 * style.window_padding.x
    fit = max(room, screen_room() - padding) if title in _placements else room
    gap = style.item_spacing.x
    equal = max(own)
    widths = (
        [equal] * len(labels)
        if len(labels) * equal + (len(labels) - 1) * gap <= fit
        else own
    )
    if title in _placements:
        _button_rows[title] = min(sum(widths) + (len(labels) - 1) * gap, fit) + padding
    dismiss = len(labels) - 1
    if close_result is None:
        close_result = dismiss
    clicked: int | None = None
    # A key pressed in the frame the dialog appears in was for the one before it.
    appearing = internal.get_current_window().root_window.appearing
    # Nor is one that ended a drop-down list opened in it: Enter picks an entry, Escape closes the
    # list, and either gives the focus back to the dialog in the same frame.
    if _covered_frames.get(title, -1) == imgui.get_frame_count() - 1:
        appearing = True
    # The title bar's close button dismisses the dialog too, while its dismiss button can.
    if enabled is None or enabled[dismiss]:
        _closable.add(title)
        if title in _closed:
            _closed.discard(title)
            clicked = close_result
    else:
        _closable.discard(title)
    x = row_x
    for index, label in enumerate(labels):
        width = widths[index]
        if index and x + gap + width <= row_x + fit:
            imgui.same_line()
            x += gap
        elif index:
            x = row_x
        if index == dismiss:
            right = row_x + max(0.0, room - width)
            if right > x:
                imgui.set_cursor_pos_x(right)
                x = right
        disabled = enabled is not None and not enabled[index]
        imgui.begin_disabled(disabled)
        if imgui.button(label, imgui.ImVec2(width, 0.0)):
            clicked = index
        imgui.end_disabled()
        x += width
        if rects is not None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            rects.append((low.x, low.y, high.x - low.x, high.y - low.y))
        if (
            index == dismiss
            and clicked is None
            and not disabled
            and not appearing
            # Not while a dialog or popup opened from this one has the focus: Escape is for that.
            and imgui.is_window_focused(
                imgui.FocusedFlags_.root_and_child_windows
                | imgui.FocusedFlags_.no_popup_hierarchy
            )
            and imgui.is_key_pressed(imgui.Key.escape, repeat=False)
            # Closing a dialog focuses the one below at once, in the same frame: one press closes
            # only the first dialog it reaches.
            and imgui.get_frame_count() != _escape_frame[0]
        ):
            clicked = close_result
            _escape_frame[0] = imgui.get_frame_count()
    if (
        clicked is None
        and not appearing
        and len(labels) > 1
        and (enabled is None or enabled[0])
        and _enter_pressed()
    ):
        clicked = 0
    return clicked


def _enter_pressed() -> bool:
    """Whether Enter accepts the dialog now: pressed while it has the focus (not a dialog or
    popup opened from it), and not taken by a text field still being edited (a multi-line one; a
    one-line field gives the focus up on Enter). One press accepts only one dialog."""
    pressed = imgui.is_key_pressed(
        imgui.Key.enter, repeat=False
    ) or imgui.is_key_pressed(imgui.Key.keypad_enter, repeat=False)
    if (
        not pressed
        or imgui.is_any_item_active()
        or imgui.get_frame_count() == _enter_frame[0]
        or not imgui.is_window_focused(
            imgui.FocusedFlags_.root_and_child_windows
            | imgui.FocusedFlags_.no_popup_hierarchy
        )
    ):
        return False
    _enter_frame[0] = imgui.get_frame_count()
    return True


# The size of the screen each floating window was last shown on, by window title.
_window_screens: dict[str, tuple[float, float]] = {}


def follow_screen(title: str, width: float, height: float = 0.0) -> int:
    """Keep the floating window ``title`` that is begun next within the screen (as a dialog): at
    most as large as the main window, and when the screen changed its size since its last frame
    (a browser window resized, a phone turned) centred again at its size of ``width`` x ``height``
    (unscaled pixels; a height of 0 fits the content). Call it after the window's own placement and
    pass the flags it returns to ``imgui.begin``. A docked window stays where it is docked."""
    screen = _screen_size()
    changed = _window_screens.get(title, screen) != screen
    _window_screens[title] = screen
    flags = _fit_screen(width=px(width))
    window = imgui.internal.find_window_by_name(title)
    # The bindings type these as non-optional, but they can be None.
    docked = window is not None and window.dock_node is not None  # pyright: ignore[reportUnnecessaryComparison]
    if changed and not docked:
        imgui.set_next_window_pos(
            _work_center(), imgui.Cond_.always, imgui.ImVec2(0.5, 0.5)
        )
        imgui.set_next_window_size(px_vec2(width, height), imgui.Cond_.always)
        # Scrolling sideways, a window keeps the width its content had.
        flags = 0
    return flags


def begin_tool_window(
    title: str, p_open: bool | None, *, width: float, height: float, flags: int = 0
) -> tuple[bool, bool | None]:
    """Begin a movable, dockable, non-modal window.

    It opens centred while it floats, first at ``width`` x ``height`` (unscaled pixels), and is
    centred at that size again when the screen changes its size (see :func:`follow_screen`).
    Returns ``imgui.begin``'s ``(expanded, open)``; call ``imgui.end()`` in any case.
    """
    _center_next_window()
    imgui.set_next_window_size(px_vec2(width, height), imgui.Cond_.first_use_ever)
    flags |= follow_screen(title, width, height)
    with floating_window_border(), _title_bar_gaps(title):
        expanded, still_open = imgui.begin(title, p_open, flags)
    if still_open and closed_from_tab(title):
        still_open = False
    return expanded, still_open


# Windows whose tab was closed with its close button (drawn by ``dock_menus``, not by imgui, so
# imgui does not report it).
_tab_closes: set[str] = set()


def close_from_tab(title: str) -> None:
    """Close the window ``title`` when it begins next (its tab's close button was pressed)."""
    _tab_closes.add(title)


def closed_from_tab(title: str) -> bool:
    """Whether the tab of the window ``title`` was closed since it began last."""
    if title not in _tab_closes:
        return False
    _tab_closes.discard(title)
    return True


@contextmanager
def _title_bar_gaps(title: str) -> Generator[None]:
    """While the window ``title`` begins: its title bar's arrow and close button as far from its
    left and right edges as from its top and bottom (imgui keeps the frame padding there), and its
    title as far from the arrow as in a section header. Not while the window is docked: its
    section draws its tab bar then, with the usual padding."""
    window = imgui.internal.find_window_by_name(title)
    if window is not None and window.dock_node is not None:  # pyright: ignore[reportUnnecessaryComparison]
        yield
        return
    style = imgui.get_style()
    # imgui places the buttons the frame padding inside the border at the sides, but from the
    # window's outer edge at the top (the border covers the first row there, the line below the
    # title bar its last); and it puts the inner spacing twice between the arrow and the title.
    imgui.push_style_var(
        imgui.StyleVar_.frame_padding,
        imgui.ImVec2(
            max(style.frame_padding.y - style.window_border_size, 0.0),
            style.frame_padding.y,
        ),
    )
    imgui.push_style_var(
        imgui.StyleVar_.item_inner_spacing,
        imgui.ImVec2(title_gap() / 2, style.item_inner_spacing.y),
    )
    try:
        yield
    finally:
        imgui.pop_style_var(2)
