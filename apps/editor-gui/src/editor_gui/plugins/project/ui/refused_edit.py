"""The reasons why a value typed into a field was refused, which the panels show beside their
fields: Ctrl+S tells them instead of saying that all is saved."""

from __future__ import annotations

from imgui_bundle import imgui

# How many frames after the app gave a field the keyboard back it counts as entered by the app.
_ENTERING_FRAMES = 2

# The frame each reason was told last.
_told: dict[str, int] = {}
# The field the app gave the keyboard back, and the frame it did.
_typed_on = (0, 0)


def refused(reason: str | None) -> str:
    """Note why a value was refused, for a field that shows it: called when the value is refused,
    and as long as the field keeps the refused text. Returns the reason, "" for none."""
    if not reason:
        return ""
    _told[reason] = imgui.get_frame_count()
    return reason


def refused_since(frame: int) -> list[str]:
    """The reasons told in this frame or later; older ones are forgotten."""
    for reason in [reason for reason, told in _told.items() if told < frame]:
        del _told[reason]
    return list(_told)


def typing_goes_on(field: int) -> None:
    """The app gives the field the keyboard back, which it took to let it store its text."""
    global _typed_on
    _typed_on = (field, imgui.get_frame_count())


def entered_by_user() -> bool:
    """Whether the user has just entered the field drawn last, so that the reason of its last
    refusal has done its work. Not when the app gave it the keyboard back."""
    if not imgui.is_item_activated():
        return False
    field, frame = _typed_on
    return (
        imgui.get_item_id() != field
        or imgui.get_frame_count() - frame > _ENTERING_FRAMES
    )
