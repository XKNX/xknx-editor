"""A device/space description shown after its row: a short one inline, a longer one behind a small
note icon whose tooltip shows the full text. Before it, a device commissioned with KNX Data Secure
shows a shield."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection

from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.dpi import px
from editor_gui.widgets.tree import node_label, same_row

# FontAwesome 4 "comment-o" (the icon font the app loads).
ICON_DESCRIPTION = ""
# FontAwesome 4 "shield": the device is commissioned with KNX Data Secure.
ICON_SECURE = ""
ICON_DOWNLOAD = ""
# Width the description wraps at in its tooltip, at 100 % scaling.
_WRAP_WIDTH = 420.0
# A description this short or shorter is shown inline; a longer one (or one of several lines)
# goes behind the note icon.
MIN_DESCRIPTION_LENGTH = 20
# Shown before the name of a device, a description is cut off after this many characters.
MAX_LEADING_LENGTH = 40
# WORD JOINER: the bundled font draws nothing for it, in no width.
_WORD_JOINER = "\u2060"


# The devices commissioned with KNX Data Secure (node ids) and the shield's tooltip, from the
# project (see set_secure_devices).
_secure_devices: Callable[[], Collection[int]] = frozenset
_secure_tooltip: Callable[[], str] = str
_pending_download: Callable[[int], str] | None = None


def set_pending_downloads(tooltip: Callable[[int], str] | None) -> None:
    """Where device rows read their pending download text; empty means no marker."""
    global _pending_download
    _pending_download = tooltip


def set_secure_devices(
    devices: Callable[[], Collection[int]], tooltip: Callable[[], str]
) -> None:
    """Where the rows learn which devices are commissioned with KNX Data Secure, and the text the
    shield shows while hovered."""
    global _secure_devices, _secure_tooltip
    _secure_devices, _secure_tooltip = devices, tooltip


def is_secure_device(node_id: int) -> bool:
    return node_id in _secure_devices()


def render_device_marks(
    node_id: int, description: str | None, *, show_pending: bool = False
) -> bool:
    """Append security, pending download and description markers. Return whether one is hovered."""
    secure_hovered = is_secure_device(node_id) and secure_icon()
    pending_hovered = False
    if (
        show_pending
        and _pending_download is not None
        and (text := _pending_download(node_id))
    ):
        pending_hovered = _hover_icon(ICON_DOWNLOAD, None, status_color("warning"))
        popup = f"##pending_download_{node_id}"
        if pending_hovered:
            wrapped_tooltip(text)
            if imgui.is_mouse_clicked(0):
                imgui.open_popup(popup)
        if imgui.begin_popup(popup):
            imgui.push_text_wrap_pos(px(_WRAP_WIDTH))
            imgui.text_unformatted(text)
            imgui.pop_text_wrap_pos()
            imgui.end_popup()
    return render_description(description) or secure_hovered or pending_hovered


def row_details_wanted() -> bool:
    """Whether to show the details of the last item, a row of a tree, in a tooltip: only once the
    mouse rests on it for a moment, on each row anew. One that follows the mouse over the tree
    would cover the rows below."""
    return imgui.is_item_hovered(
        imgui.HoveredFlags_.delay_normal
        | imgui.HoveredFlags_.no_shared_delay
        | imgui.HoveredFlags_.stationary
    )


def secure_tooltip() -> str:
    """What the shield shows while hovered."""
    return _secure_tooltip()


def secure_icon_width() -> float:
    return imgui.calc_text_size(ICON_SECURE).x


def secure_icon(*, x: float | None = None) -> bool:
    """The shield on the line of the previous item, after it or at screen position ``x``;
    returns whether it is hovered."""
    hovered = _hover_icon(ICON_SECURE, x)
    if hovered:
        imgui.set_tooltip(_secure_tooltip())
    return hovered


def shows_description_icon(description: str | None) -> bool:
    """Whether ``description`` is shown behind the note icon (vs inline): when it is long or has
    more than one line."""
    if description is None:
        return False
    text = description.strip()
    return len(text) > MIN_DESCRIPTION_LENGTH or "\n" in text


def leading_description(description: str | None) -> tuple[str, str | None]:
    """What of ``description`` is shown before the name of a device: its first line, shortened when
    it is long; and what is still to be shown after the name: nothing when that is all of it, else
    the whole description, which is then long enough for the icon."""
    text = (description or "").strip()
    shown = text.split("\n", 1)[0].rstrip()
    if len(shown) > MAX_LEADING_LENGTH:
        shown = f"{shown[:MAX_LEADING_LENGTH].rstrip()}…"
    return shown, None if shown == text else text


def described_row_label(
    address: str, description: str | None, name: str, ident: str
) -> str:
    """The label of a device's row with its description before its name: "1.1.5  Window left
    Presence Detector". The row is known by ``ident`` alone, whatever the texts are."""
    shown, _rest = leading_description(description)
    text = "  ".join(part for part in (address, shown, name) if part)
    # imgui ends the text of a label at "##".
    return node_label(re.sub("#(?=#)", f"#{_WORD_JOINER}", text), ident)


def render_description(description: str | None) -> bool:
    """Append ``description`` after the previous item: a short one inline (dimmed), a longer or
    multi-line one behind a hover icon. Spaces and line breaks around it are left out. Returns
    whether the icon is hovered (always ``False`` for the inline form)."""
    text = (description or "").strip()
    if not text:
        return False
    if shows_description_icon(text):
        return description_icon(text)
    with same_row():
        imgui.text_disabled(text)
    return False


def description_icon_width() -> float:
    return imgui.calc_text_size(ICON_DESCRIPTION).x


def description_icon(description: str, *, x: float | None = None) -> bool:
    """The icon on the line of the previous item, after it or at screen position ``x``, showing
    ``description`` while hovered; returns whether it is hovered."""
    hovered = _hover_icon(ICON_DESCRIPTION, x)
    if hovered:
        description_tooltip(description.strip())
    return hovered


def _hover_icon(icon: str, x: float | None, tint: imgui.ImVec4 | None = None) -> bool:
    """``icon`` on the line of the previous item, after it or at screen position ``x``, dimmed and
    in the text colour while hovered; returns whether it is hovered."""
    with same_row():
        if x is not None:
            imgui.set_cursor_screen_pos(
                imgui.ImVec2(x, imgui.get_cursor_screen_pos().y)
            )
        pos = imgui.get_cursor_screen_pos()
        size = imgui.calc_text_size(icon)
        # The rows the icon sits on claim the hover themselves, so test its rectangle.
        hovered = imgui.is_window_hovered(
            imgui.HoveredFlags_.allow_when_blocked_by_active_item
        ) and imgui.is_mouse_hovering_rect(
            pos, imgui.ImVec2(pos.x + size.x, pos.y + imgui.get_text_line_height())
        )
        color = imgui.Col_.text if hovered else imgui.Col_.text_disabled
        imgui.text_colored(tint or imgui.get_style().color_(color), icon)
    return hovered


def description_tooltip(description: str) -> None:
    """The tooltip of the description icon: ``description``, wrapped."""
    wrapped_tooltip(description)


def tooltip_beside(text: str, low: imgui.ImVec2, high: imgui.ImVec2) -> None:
    """A :func:`wrapped_tooltip` for the row from ``low`` to ``high`` instead of the mouse: right
    of it, else left of it, so that the rows around it stay in sight; without room beside it below
    or above it."""
    padding, gap = imgui.get_style().window_padding, imgui.get_style().item_spacing.x
    size = imgui.calc_text_size(text, wrap_width=px(_WRAP_WIDTH))
    width, height = size.x + 2 * padding.x, size.y + 2 * padding.y
    viewport = imgui.get_window_viewport()
    left, top = viewport.work_pos.x, viewport.work_pos.y
    right, bottom = left + viewport.work_size.x, top + viewport.work_size.y
    y = max(top, min(low.y, bottom - height))
    if high.x + gap + width <= right:
        x = high.x + gap
    elif low.x - gap - width >= left:
        x = low.x - gap - width
    else:
        x = max(left, min(low.x, right - width))
        y = high.y if high.y + height <= bottom else max(top, low.y - height)
    imgui.set_next_window_pos(imgui.ImVec2(x, y))
    wrapped_tooltip(text)


def wrapped_tooltip(text: str) -> None:
    """A tooltip showing ``text`` wrapped at the description width (for texts that may hold a
    long description), or at the width of the screen where that is narrower, as on a phone."""
    style = imgui.get_style()
    screen = imgui.get_main_viewport().size.x - style.window_padding.x
    # imgui keeps a window this far from the edges and cuts off what does not fit then.
    screen -= 2 * style.display_safe_area_padding.x
    imgui.begin_tooltip()
    imgui.push_text_wrap_pos(min(px(_WRAP_WIDTH), screen))
    imgui.text_unformatted(text)
    imgui.pop_text_wrap_pos()
    imgui.end_tooltip()
