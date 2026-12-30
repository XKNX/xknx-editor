from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.description import (
    ICON_DOWNLOAD,
    MAX_LEADING_LENGTH,
    MIN_DESCRIPTION_LENGTH,
    described_row_label,
    leading_description,
    render_device_marks,
    set_pending_downloads,
    shows_description_icon,
)


def test_none_and_empty_get_no_icon() -> None:
    assert shows_description_icon(None) is False
    assert shows_description_icon("") is False


def test_short_description_gets_no_icon() -> None:
    assert shows_description_icon("x" * MIN_DESCRIPTION_LENGTH) is False
    assert shows_description_icon("Küche EG") is False


def test_long_description_gets_an_icon() -> None:
    assert shows_description_icon("x" * (MIN_DESCRIPTION_LENGTH + 1)) is True
    assert shows_description_icon("Taster links, Dimmen langer Tastendruck") is True


def test_multi_line_description_gets_an_icon() -> None:
    assert shows_description_icon("EG\nKüche") is True
    assert shows_description_icon("Küche EG\n") is False


def test_whitespace_only_gets_no_icon() -> None:
    assert shows_description_icon("   " * 10) is False


def test_pending_marker_shows_details_on_click_and_disappears_when_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    pending = {7: "Download pending: Parameters, Group Addresses"}
    shown: list[str] = []
    positions: list[tuple[float, float]] = []
    real_colored, real_text = imgui.text_colored, imgui.text_unformatted

    def colored(color: imgui.ImVec4, text: str) -> None:
        if text == ICON_DOWNLOAD:
            pos = imgui.get_cursor_screen_pos()
            positions.append((pos.x + 2, pos.y + 2))
        real_colored(color, text)

    def text(value: str, *args: Any) -> None:
        shown.append(value)
        real_text(value, *args)

    monkeypatch.setattr(imgui, "text_colored", colored)
    monkeypatch.setattr(imgui, "text_unformatted", text)
    set_pending_downloads(lambda node_id: pending.get(node_id, ""))

    def frame() -> bool:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(500, 400))
        imgui.begin("Tree")
        imgui.selectable("Device", False)
        render_device_marks(7, "", show_pending=True)
        opened = imgui.is_popup_open("##pending_download_7")
        imgui.end()
        imgui.end_frame()
        return opened

    try:
        frame()
        frame()
        assert positions
        io.add_mouse_pos_event(*positions[-1])
        frame()
        assert pending[7] in shown
        io.add_mouse_button_event(0, True)
        assert frame()
        io.add_mouse_button_event(0, False)
        io.add_mouse_pos_event(400, 300)
        shown.clear()
        assert frame()
        assert pending[7] in shown
        pending.clear()
        positions.clear()
        frame()
        assert positions == []
    finally:
        set_pending_downloads(None)
        imgui.destroy_context(ctx)


@pytest.mark.parametrize(
    ("description", "shown", "rest"),
    [
        (None, "", None),
        ("", "", None),
        ("  \n ", "", None),
        ("\n Window left \n", "Window left", None),
        ("x" * MAX_LEADING_LENGTH, "x" * MAX_LEADING_LENGTH, None),
        ("Left\r\nBeside the door", "Left", "Left\r\nBeside the door"),
        ("Left\n\nx", "Left", "Left\n\nx"),
    ],
)
def test_the_first_line_of_a_description_leads(
    description: str | None, shown: str, rest: str | None
) -> None:
    assert leading_description(description) == (shown, rest)
    # What is left gets the icon, never a second text on the row.
    assert shows_description_icon(rest) is (rest is not None)


def test_a_long_description_is_shortened_before_the_name() -> None:
    long = "x" * (MAX_LEADING_LENGTH - 1) + " and more"
    assert leading_description(long) == ("x" * (MAX_LEADING_LENGTH - 1) + "…", long)


@pytest.mark.parametrize(
    "description", [None, "Left", "A ## B", "###", "#", "a###b", "C#"]
)
def test_the_row_of_a_described_device_shows_all_and_keeps_its_id(
    description: str | None,
) -> None:
    label = described_row_label("1.1.5", description, "Sensor #", "dev7")
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        imgui.new_frame()
        imgui.begin("Tree")
        # imgui shows a label up to its first "##".
        text = label.split("##", 1)[0].replace("\u2060", "").rstrip()
        assert text == "  ".join(p for p in ("1.1.5", description, "Sensor #") if p)
        assert imgui.get_id(label) == imgui.get_id("###dev7")
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
