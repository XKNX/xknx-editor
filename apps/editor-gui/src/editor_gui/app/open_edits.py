import time
from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui import web
from editor_gui.app._declared import Declared
from editor_gui.plugins.project.ui.configure import edit_being_stored
from editor_gui.plugins.project.ui.refused_edit import typing_goes_on
from editor_gui.window_title import wake

# The field reports what was typed in the frame after it was left. One more, for a view that
# still shows the element it belongs to then, and for the message that it was refused.
_STORING_FRAMES = 2

# Input still queued is typed into the field first: imgui takes it over a few frames. Not waited
# for longer than this many, as input can keep coming.
_INPUT_FRAMES = 30

# What the user types and clicks while the field is left waits until it has the keyboard again. Not
# longer than for both of these: an app that draws slowly, and one that draws fast, get enough.
_HELD_FRAMES = 30
_HELD_SECONDS = 1.0


def edit_open() -> bool:
    """Whether a field is in use, so it may hold a value that is not stored yet, or one was left
    just now and stores it in the next frame. Also outside a frame."""
    context = imgui.get_current_context()
    # The bindings type it as non-optional, but it is None before the window is there.
    if context is None:  # pyright: ignore[reportUnnecessaryComparison]
        return False
    return context.active_id != 0 or edit_being_stored()


def _text_field() -> int:
    """The text field that has the keyboard, else 0. Not one that a slider became for a moment."""
    context = imgui.get_current_context()
    field = context.active_id
    if field == context.input_text_state.id_ and field != context.temp_input_id:
        return field
    return 0


def _type_on(field: int) -> None:
    """Give the text field left last the keyboard again, unless the user has gone on elsewhere."""
    context = imgui.get_current_context()
    if (
        context.active_id != 0
        or context.nav_id != field
        or context.input_text_state.id_ != field
    ):
        return
    typing_goes_on(field)
    imgui.internal.activate_item_by_id(field)
    # Without this the whole text would be selected, and the next key would replace it.
    context.nav_next_activate_flags = int(
        imgui.internal.ActivateFlags_.prefer_input
        | imgui.internal.ActivateFlags_.try_to_preserve_state
    )


class OpenEditsMixin(Declared):
    """A field stores what was typed when it is left. Where the user does not leave it before (the
    window is closed, Ctrl+S, another project comes from outside), the app does, and goes on once
    the value is stored, or refused, as after a click elsewhere."""

    # What goes on then, the frame it was asked for in, and the one the field was left in.
    _after_edits: tuple[Callable[[], None], ...] = ()
    _edits_asked_at = 0
    _edits_left_at: int | None = None
    # The text field to go on typing in afterwards.
    _edits_keep_field = False
    _edits_field = 0
    _edits_resumable = False
    # Since when the input waits (the frame and the time), None while it does not.
    _input_held_since: tuple[int, float] | None = None
    # The frame before the one in which the field takes the keyboard again: then the wait ends.
    _input_held_for: int | None = None
    # The input taken out of imgui's queue for the start of a frame.
    _held_input: imgui.ImVector_InputEvent | None = None

    def _after_open_edit(
        self,
        then: Callable[[], None],
        *,
        keep_field: bool = False,
        resumable: bool = False,
    ) -> None:
        """Run ``then``: now, or while a field is in use, once it was left and has stored its
        value (UI thread, also outside a frame). With ``keep_field``, a text field gets the
        keyboard back afterwards, with the cursor where it was. With ``resumable``, the caller
        ends it with ``_resume_open_edit`` or ``_drop_open_edit``, and input waits until then."""
        if not self._after_edits:
            self._edits_resumable = False
            if not edit_open():
                self._drop_open_edit()
                then()
                return
            self._edits_asked_at = imgui.get_frame_count()
            self._edits_left_at = None
            self._edits_keep_field = True
            self._edits_field = 0
        self._edits_keep_field = self._edits_keep_field and keep_field
        self._edits_resumable = self._edits_resumable or resumable
        if then not in self._after_edits:
            self._after_edits = (*self._after_edits, then)
        self._wake_for_edits()

    def _resume_open_edit(self) -> None:
        """Give the text field left last by ``_after_open_edit`` the keyboard back: what it was
        left for did not happen (UI thread, also outside a frame)."""
        field, self._edits_field = self._edits_field, 0
        if field and not self._after_edits:
            self._give_back(field)
            self._wake_for_edits()

    def _drop_open_edit(self) -> None:
        """The field left last by ``_after_open_edit`` does not get the keyboard back, and the
        input goes where it would without it (UI thread, also outside a frame)."""
        self._edits_field = 0
        if not self._after_edits:
            self._input_held_since = None

    def _give_back(self, field: int) -> None:
        # Input that waits is for the field, or a click that leaves it: both come after it has
        # the keyboard.
        self._hold_input()
        self._input_held_for = imgui.get_frame_count()
        _type_on(field)

    def _hold_input(self) -> None:
        self._input_held_since = (imgui.get_frame_count(), time.monotonic())
        self._input_held_for = None

    def hold_input_back(self) -> None:
        """Right before imgui starts a frame, after all input was given to it: the input that
        waits is not taken in this frame."""
        queue = imgui.get_current_context().input_events_queue
        if self._input_waits() and len(queue) > 0:
            self._held_input = imgui.ImVector_InputEvent(queue)
            queue.clear()

    def return_held_input(self) -> None:
        """Right after imgui started the frame: the input is in its queue again, where imgui
        compares new input with it, before what came meanwhile."""
        held, self._held_input = self._held_input, None
        if held is None:
            return
        queue = imgui.get_current_context().input_events_queue
        newer = imgui.ImVector_InputEvent(queue)
        queue.clear()
        for events in (held, newer):
            for event in events:
                queue.push_back(event)

    def _input_waits(self) -> bool:
        """Before a frame: whether the input still waits in it."""
        if self._input_held_since is None:
            return False
        since, began = self._input_held_since
        frame = imgui.get_frame_count()
        if (
            frame > self._input_held_for
            if self._input_held_for is not None
            else frame - since >= _HELD_FRAMES
            and time.monotonic() - began >= _HELD_SECONDS
        ):
            self._input_held_since = None
        return self._input_held_since is not None

    def _finish_open_edits(self) -> None:
        """At the end of every frame, when the fields have taken its input."""
        if self._input_held_since is not None:
            self._wake_for_edits()
        elif any(imgui.is_mouse_clicked(button) for button in range(3)):
            # The user has gone on elsewhere, though perhaps not in another field.
            self._edits_field = 0
        if not self._after_edits:
            return
        frame = imgui.get_frame_count()
        if self._edits_left_at is None:
            # Asked for outside a frame: what was typed before is in this one at the earliest.
            waited = frame - self._edits_asked_at
            queued = len(imgui.get_current_context().input_events_queue) > 0
            if not queued or waited >= _INPUT_FRAMES:
                self._edits_field = _text_field()
                imgui.internal.clear_active_id()
                self._hold_input()
                self._edits_left_at = frame
        elif frame - self._edits_left_at >= _STORING_FRAMES:
            waiting, self._after_edits = self._after_edits, ()
            if self._edits_keep_field and self._edits_field:
                self._give_back(self._edits_field)
            elif not (self._edits_resumable and self._edits_field):
                self._input_held_since = None
            for then in waiting:
                then()
            return
        self._wake_for_edits()

    @staticmethod
    def _wake_for_edits() -> None:
        """The next frame at once: an idle window, or a browser UI nobody looks at, draws few."""
        if web.active_hub is not None:
            web.active_hub.wake.set()
        else:
            wake()
