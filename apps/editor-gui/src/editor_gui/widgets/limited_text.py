"""A text field that takes no more characters than the KNX project schema allows.

Typing or pasting more leaves out what does not fit, and the field says so. A text that is longer
already (from an import) is shown whole and can be shortened; left before it is short enough, the
field goes back to it. What happened is also told in a toast once the field is left
(:func:`take_notices`), as the message at the field is gone then."""

from __future__ import annotations

from dataclasses import dataclass, field

from imgui_bundle import imgui

from editor_gui.widgets.dpi import px
from editor_gui.widgets.strings import S


@dataclass
class _Edit:
    """The edit of the field that has the keyboard."""

    item: int
    # The text the field had when it took the keyboard.
    original: str
    # The text after the last change.
    text: str
    # The last frame the field was drawn in with the keyboard.
    frame: int
    # The texts above the limit it had so far, which an undo brings back.
    seen: set[str] = field(default_factory=set[str])
    # Whether something typed or pasted was left out.
    cut: bool = False


_edits: list[_Edit] = []
_notices: list[str] = []


def take_notices() -> list[str]:
    """What the fields left since the last call have to tell, once."""
    taken = list(_notices)
    _notices.clear()
    return taken


def _edit_of(item: int, text: str) -> _Edit:
    """The running edit of the field ``item``; a new one of ``text`` when it just began."""
    frame = imgui.get_frame_count()
    if _edits and _edits[0].item == item and _edits[0].frame >= frame - 1:
        _edits[0].frame = frame
        return _edits[0]
    edit = _Edit(item, text, text, frame, {text})
    _edits[:] = [edit]
    return edit


def _keep_within(data: imgui.InputTextCallbackData, edit: _Edit, limit: int) -> None:
    """Take out what the last change added beyond ``limit``: it ends at the cursor, so the text
    behind the cursor stays."""
    # Typed as a single character, but it is the whole text.
    text = str(data.buf)
    allowed = max(limit, len(edit.text))
    if len(text) > allowed and text not in edit.seen:
        before = text.encode()[: data.cursor_pos].decode()
        kept = before[: max(len(before) - (len(text) - allowed), 0)]
        start = len(kept.encode())
        data.delete_chars(start, len(before.encode()) - start)
        text = kept + text[len(before) :]
        edit.cut = True
    elif len(text) < limit:
        edit.cut = False
    edit.text = text
    if len(text) > limit:
        edit.seen.add(text)


def limited_input(
    label: str, text: str, limit: int, hint: str | None = None
) -> tuple[bool, str]:
    """``imgui.input_text`` (with ``hint``: ``input_text_with_hint``) for at most ``limit``
    characters, counted as the schema does: an umlaut or an emoji is one."""

    def on_edit(data: imgui.InputTextCallbackData) -> int:
        _keep_within(data, _edit_of(data.id_, text), limit)
        return 0

    flags = imgui.InputTextFlags_.callback_edit
    if hint is None:
        changed, new = imgui.input_text(label, text, flags, on_edit)
    else:
        changed, new = imgui.input_text_with_hint(label, hint, text, flags, on_edit)
    item = imgui.get_item_id()
    if imgui.is_item_active():
        edit = _edit_of(item, text)
        if len(new) > limit:
            _tell_at_field(S.TEXT_TOO_LONG.format(length=len(new), limit=limit))
        elif edit.cut:
            _tell_at_field(S.TEXT_CUT.format(limit=limit))
    elif imgui.is_item_deactivated():
        edit = _edit_of(item, text)
        _edits.clear()
        if len(new) > limit and new != edit.original:
            _notices.append(S.TEXT_NOT_STORED.format(length=len(new), limit=limit))
            new = edit.original
        elif edit.cut and new != edit.original:
            _notices.append(S.TEXT_CUT.format(limit=limit))
    return changed, new


def _tell_at_field(message: str) -> None:
    """Show ``message`` below the field drawn last, without moving what is below it."""
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    imgui.set_next_window_pos(imgui.ImVec2(low.x, high.y + px(2.0)))
    if imgui.begin_tooltip():
        imgui.push_text_wrap_pos(px(320.0))
        imgui.text_unformatted(message)
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()
