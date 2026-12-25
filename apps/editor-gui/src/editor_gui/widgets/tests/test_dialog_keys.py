"""The keys of a dialog with an action and a dismiss button: Enter presses the action (e.g.
"Delete"), Escape the dismiss button ("Cancel")."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _pressed(
    key: imgui.Key | None,
    labels: Sequence[str] = ("Delete", "Cancel"),
    enabled: Sequence[bool] | None = None,
) -> list[int | None]:
    """What the dialog's buttons give over a few frames, ``key`` pressed in the third."""
    clicked: list[int | None] = []
    io = imgui.get_io()
    for frame in range(5):
        if key is not None and frame == 2:
            io.add_key_event(key, True)
        if key is not None and frame == 3:
            io.add_key_event(key, False)
        imgui.new_frame()
        if frame == 0:
            imgui.open_popup("Delete Space")
        if begin_dialog("Delete Space", width=300):
            imgui.text("Delete this space?")
            clicked.append(dialog_buttons(*labels, enabled=enabled))
            end_dialog()
        imgui.end_frame()
        imgui.render()
    return clicked


@pytest.mark.usefixtures("context")
def test_enter_accepts_and_escape_cancels() -> None:
    assert 0 in _pressed(imgui.Key.enter)
    assert 0 in _pressed(imgui.Key.keypad_enter)
    assert 1 in _pressed(imgui.Key.escape)
    assert set(_pressed(None)) == {None}


@pytest.mark.usefixtures("context")
def test_enter_does_nothing_where_it_should_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The action is grayed out.
    assert set(_pressed(imgui.Key.enter, enabled=(False, True))) == {None}
    # Only a dismiss button (e.g. "Close"): Enter is no action there.
    assert set(_pressed(imgui.Key.enter, labels=("Close",))) == {None}
    # A text field still being edited (a multi-line one) takes the Enter.
    monkeypatch.setattr(imgui, "is_any_item_active", lambda: True)
    assert set(_pressed(imgui.Key.enter)) == {None}


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("key", [imgui.Key.enter, imgui.Key.escape])
def test_a_key_does_not_answer_the_dialog_that_opens_with_it(key: imgui.Key) -> None:
    # The key closed another dialog in this frame: nobody has seen this one yet.
    clicked: list[int | None] = []
    io = imgui.get_io()
    imgui.new_frame()
    imgui.end_frame()
    for frame in range(4):
        io.add_key_event(key, frame % 2 == 0)
        imgui.new_frame()
        if frame == 0:
            imgui.open_popup("Delete Space")
        if begin_dialog("Delete Space", width=300):
            clicked.append(dialog_buttons("Delete", "Cancel"))
            end_dialog()
        imgui.end_frame()
    # Pressed again, it does.
    assert clicked == [None, None, 0 if key == imgui.Key.enter else 1, None]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("key", [imgui.Key.enter, imgui.Key.escape])
def test_a_key_for_a_drop_down_does_not_answer_the_dialog(key: imgui.Key) -> None:
    """Enter picks the marked entry and Escape closes the list. Either gives the focus back to the
    dialog in the same frame."""
    io = imgui.get_io()
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    clicked: list[int | None] = []
    listed: list[bool] = []
    picked: list[str] = []
    place: list[float] = []

    def frames(count: int) -> None:
        for _ in range(count):
            imgui.new_frame()
            if not listed:
                imgui.open_popup("Choose")
            if begin_dialog("Choose", width=300):
                opened = imgui.begin_combo("##room", "Kitchen")
                listed.append(opened)
                if not opened:
                    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                    place[:] = [(low.x + high.x) / 2, (low.y + high.y) / 2]
                if opened:
                    for name in ("Kitchen", "Hall"):
                        if imgui.selectable(name, name == "Kitchen")[0]:
                            picked.append(name)
                    imgui.end_combo()
                clicked.append(dialog_buttons("Create", "Cancel"))
                end_dialog()
            imgui.end_frame()
            imgui.render()

    def press(pressed: imgui.Key) -> None:
        io.add_key_event(pressed, True)
        frames(1)
        io.add_key_event(pressed, False)
        frames(3)

    frames(8)
    io.add_mouse_pos_event(*place)
    for down in (True, False):
        io.add_mouse_button_event(0, down)
        frames(2)
    io.add_mouse_pos_event(-1, -1)
    frames(2)
    assert listed[-1]
    press(imgui.Key.down_arrow)
    press(key)
    assert not listed[-1]
    assert picked == (["Hall"] if key == imgui.Key.enter else [])
    assert set(clicked) == {None}
    # The next Escape is for the dialog again (Enter would open the list, which has the focus).
    press(imgui.Key.escape)
    assert 1 in clicked
