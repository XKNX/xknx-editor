"""The hex view as it is used: marking, copying, searching and jumping, with an empty, a small
and a very large segment, and against a reference."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.hex_view import HexView
from editor_gui.widgets.strings import S

_BASE = 0x4000
_SIZE = (900.0, 700.0)
_Texts = list[tuple[float, float, str]]


class _Screen:
    """One window with a hex view; the mouse and the keys act on it through real input."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.view = HexView()
        self.data = bytes(range(0x10, 0x40))
        self.base = _BASE
        self.byte_map: dict[int, tuple[str, str]] | None = None
        self.ref: bytes | None = None
        self.unknown = b""
        self.unknown_in_ref = False
        self.bytes: _Texts = []
        self.labels: list[str] = []
        self.buttons: dict[str, tuple[float, float]] = {}
        self.clipboard: list[str] = []
        self.height = _SIZE[1]
        self._patch = monkeypatch
        monkeypatch.setattr(imgui, "set_clipboard_text", self.clipboard.append)
        for name in ("text", "text_disabled"):
            self._note(name, lambda text: text)
        self._note("text_colored", lambda _color, text: text)
        button, selectable = imgui.button, imgui.selectable

        def placed(real: Any) -> Any:
            def draw(label: str, *args: Any) -> Any:
                result = real(label, *args)
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.buttons[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
                return result

            return draw

        monkeypatch.setattr(imgui, "button", placed(button))
        monkeypatch.setattr(imgui, "selectable", placed(selectable))

    def _note(self, name: str, text_of: Any) -> None:
        real = getattr(imgui, name)

        def show(*args: Any) -> None:
            self.labels.append(text_of(*args))
            real(*args)

        self._patch.setattr(imgui, name, show)

    def frame(self) -> None:
        self.bytes, self.labels, self.buttons = [], [], {}
        noted = self.bytes
        real = imgui.get_window_draw_list

        class _List:
            def __init__(self) -> None:
                self.real = real()

            def add_text(self, pos: imgui.ImVec2, col: int, text: str) -> None:
                noted.append((pos.x, pos.y, text))
                self.real.add_text(pos, col, text)

            def __getattr__(self, name: str) -> Any:
                return getattr(self.real, name)

        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(_SIZE[0], self.height))
        imgui.begin("Memory")
        with self._patch.context() as patch:
            patch.setattr(imgui, "get_window_draw_list", _List)
            self.view.draw(
                self.data,
                self.base,
                self.byte_map,
                self.ref,
                self.unknown,
                self.unknown_in_ref,
            )
        imgui.end()
        imgui.end_frame()
        imgui.render()

    def at(self, text: str) -> tuple[float, float]:
        """The middle of a byte shown."""
        x, y, _ = next(t for t in self.bytes if t[2] == text)
        size = imgui.calc_text_size(text)
        return x + size.x / 2, y + size.y / 2

    def move(self, place: tuple[float, float]) -> None:
        imgui.get_io().add_mouse_pos_event(*place)
        self.frame()
        self.frame()

    def press(self, down: bool) -> None:
        imgui.get_io().add_mouse_button_event(0, down)
        self.frame()

    def click(self, place: tuple[float, float]) -> None:
        self.move(place)
        self.press(True)
        self.press(False)

    def keys(self, *keys: imgui.Key) -> None:
        for down in (True, False):
            for key in keys:
                imgui.get_io().add_key_event(key, down)
            self.frame()

    def marked(self) -> tuple[int, int] | None:
        view: Any = self.view
        if view._sel_anchor is None:
            return None
        ends = sorted((view._sel_anchor, view._sel_cursor))
        return ends[0], ends[1]

    def copy(self) -> str:
        """What the Copy button puts on the clipboard."""
        self.frame()
        self.click(next(p for t, p in self.buttons.items() if t.endswith("hx_copy")))
        return self.clipboard[-1]

    def addresses(self) -> list[int]:
        """The first byte of each row drawn, by its value in ``data`` of row numbers."""
        rows = sorted({y for _x, y, text in self.bytes if len(text) == 2})
        return [
            int(
                "".join(t for _x, at, t in self.bytes if at == y and len(t) == 2)[:6],
                16,
            )
            for y in rows
        ]


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Screen]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(*_SIZE)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    # The keys are the same on every system.
    io.config_mac_osx_behaviors = False
    shown = _Screen(monkeypatch)
    shown.frame()
    shown.frame()
    yield shown
    imgui.destroy_context(context)


def _rows(count: int, cols: int = 16) -> bytes:
    """Rows that each start with their number, in three octets."""
    return b"".join(row.to_bytes(3, "big") + bytes(cols - 3) for row in range(count))


def test_an_empty_segment_says_so(screen: _Screen) -> None:
    screen.data = b""
    screen.ref = b"\x01"
    screen.frame()
    assert screen.labels == [S.HEX_EMPTY]
    assert screen.bytes == [] and screen.buttons == {}


def test_a_single_byte_is_shown_with_its_values(screen: _Screen) -> None:
    screen.data = b"\xf0"
    screen.frame()
    screen.move(screen.at("F0"))
    assert "240 / -16  (0xF0)" in screen.labels
    assert "1111 0000" in screen.labels
    # Too short for the larger ones.
    after = screen.labels[screen.labels.index("Uint16 / Int16:") + 1 :]
    assert after[0] == "---"


def test_the_values_at_a_byte(screen: _Screen) -> None:
    screen.data = bytes.fromhex("41200000 8001")
    screen.frame()
    screen.move(screen.at("41"))
    assert "16672 / 16672  (0x4120)" in screen.labels
    assert "1092616192  (0x41200000)" in screen.labels
    assert "10" in screen.labels
    screen.move(screen.at("80"))
    assert "32769 / -32767  (0x8001)" in screen.labels


def test_a_click_marks_shift_extends_and_a_drag_marks_a_range(screen: _Screen) -> None:
    screen.click(screen.at("12"))
    assert screen.marked() == (2, 2)
    assert screen.copy() == "12"
    # Backwards and over the end of a row.
    imgui.get_io().add_key_event(imgui.Key.mod_shift, True)
    screen.click(screen.at("25"))
    imgui.get_io().add_key_event(imgui.Key.mod_shift, False)
    assert screen.marked() == (2, 0x15)
    assert screen.copy() == " ".join(f"{b:02X}" for b in range(0x12, 0x26))
    screen.move(screen.at("33"))
    screen.press(True)
    screen.move(screen.at("30"))
    screen.press(False)
    assert screen.marked() == (0x20, 0x23)
    assert screen.copy() == "30 31 32 33"
    # Moving on with the button released marks nothing more.
    screen.move(screen.at("10"))
    assert screen.marked() == (0x20, 0x23)


def test_the_keys_mark_everything_and_copy(screen: _Screen) -> None:
    screen.move(screen.at("10"))
    screen.keys(imgui.Key.mod_ctrl, imgui.Key.a)
    assert screen.marked() == (0, len(screen.data) - 1)
    screen.view.uppercase = False
    screen.keys(imgui.Key.mod_ctrl, imgui.Key.c)
    assert screen.clipboard == [" ".join(f"{b:02x}" for b in screen.data)]


def test_a_mark_past_the_end_of_shorter_data_is_dropped(screen: _Screen) -> None:
    screen.click(screen.at("3F"))
    assert screen.marked() == (0x2F, 0x2F)
    screen.data = screen.data[:0x2F]
    screen.frame()
    assert screen.marked() is None
    assert f"{S.HEX_COPY}###hx_copy" in screen.buttons


def test_a_button_below_does_not_mark_the_byte_hidden_behind_it(
    screen: _Screen,
) -> None:
    screen.data = _rows(400)
    screen.view.show_ascii = False
    screen.frame()
    behind = 0
    # The last row shown is cut off by the area's end, at another place for each height.
    for height in range(660, 684):
        screen.height = float(height)
        screen.frame()
        screen.frame()
        x, y = screen.buttons[f"{S.HEX_COPY}###hx_copy"]
        y += 1 - imgui.get_frame_height() / 2  # Its upper edge.
        line = imgui.get_text_line_height()
        behind += any(
            abs(x - (left + 7)) < 11 and top - 2 <= y < top + line + 2
            for left, top, _ in screen.bytes
        )
        screen.move((x, y))
        assert screen.view._hover_addr is None  # pyright: ignore[reportPrivateUsage]
    # Otherwise this shows nothing.
    assert behind


def test_only_the_rows_in_view_are_drawn(screen: _Screen) -> None:
    screen.view.show_ascii = False
    screen.data = _rows(0x10000)  # 1 MiB
    screen.frame()
    rows = screen.addresses()
    assert rows == list(range(len(rows)))
    assert 10 < len(rows) < 60


@pytest.mark.parametrize(
    ("typed", "row"),
    [
        ("408000", 0x800),  # In the middle.
        ("0", 0),  # Before the segment.
        ("FFFFFFFF", 0xFFFF),  # After it.
    ],
)
def test_jumping_to_an_address_shows_its_row(
    screen: _Screen, typed: str, row: int
) -> None:
    screen.view.show_ascii = False
    screen.base = 0x400000
    screen.data = _rows(0x10000)
    screen.frame()
    screen.view._scroll_to = 9000.0  # pyright: ignore[reportPrivateUsage]
    screen.frame()
    with screen._patch.context() as patch:  # pyright: ignore[reportPrivateUsage]
        patch.setattr(imgui, "input_text", lambda *_: (True, typed))
        screen.frame()
    screen.view._goto_buf = ""  # pyright: ignore[reportPrivateUsage]
    screen.frame()
    screen.frame()
    rows = screen.addresses()
    assert row in rows and len(rows) < 60


def test_a_parameter_is_searched_and_jumped_to(screen: _Screen) -> None:
    screen.view.show_ascii = False
    screen.data = _rows(1000)
    screen.byte_map = {
        0: ("Delay", "5"),
        1: ("Delay", "5"),
        900 * 16: ("Brightness", "80"),
    }
    screen.frame()
    screen.click((400.0, _parameter_line(screen)))
    screen.frame()
    assert {"Delay", "Brightness"} <= set(screen.buttons)
    # What is typed filters the list, whatever its case.
    for character in "bright":
        imgui.get_io().add_input_character(ord(character))
        screen.frame()
    screen.frame()
    assert "Delay" not in screen.buttons
    screen.click(screen.buttons["Brightness"])
    screen.frame()
    screen.frame()
    assert 900 in screen.addresses()
    screen.move(screen.at(f"{900 & 0xFF:02X}"))
    byte = 900 * 16 + 2
    assert screen.view._hover_addr == byte  # pyright: ignore[reportPrivateUsage]


def _parameter_line(screen: _Screen) -> float:
    """The height of the drop-down with the parameters: right below the row of buttons."""
    return (
        next(iter(screen.buttons.values()))[1] + imgui.get_frame_height_with_spacing()
    )


def test_the_parameter_of_the_byte_under_the_mouse(screen: _Screen) -> None:
    screen.byte_map = {1: ("Delay", "5 s")}
    screen.frame()
    screen.move(screen.at("11"))
    assert screen.labels[-4:] == [S.HEX_PARAMETER, "Delay", S.HEX_VALUE, "5 s"]
    screen.move(screen.at("12"))
    assert screen.labels[-4:] == [S.HEX_PARAMETER, "---", S.HEX_VALUE, "---"]


def test_a_reference_counts_every_byte_that_differs_or_is_missing(
    screen: _Screen,
) -> None:
    same = "  " + S.HEX_NO_DIFFS
    screen.ref = screen.data
    screen.frame()
    assert same in screen.labels
    # Two other bytes, and the last three missing.
    ref = bytearray(screen.data[:-3])
    ref[0] ^= 1
    ref[5] ^= 1
    screen.ref = bytes(ref)
    screen.frame()
    assert "  " + S.HEX_DIFFS(5).format(count=5) in screen.labels
    assert same not in screen.labels
    screen.move(screen.at("10"))
    assert "17  (0x11)  !=" in screen.labels
    screen.move(screen.at("11"))
    assert "17  (0x11)  ==" in screen.labels
    screen.move(screen.at("3F"))
    assert S.HEX_NOT_IN_REFERENCE in screen.labels
    # A longer reference is no match either.
    screen.ref = screen.data + b"\x00"
    screen.frame()
    assert "  " + S.HEX_DIFFS(1).format(count=1) in screen.labels


def test_bytes_without_a_value_are_marked_and_not_compared(screen: _Screen) -> None:
    screen.unknown = b"\0\1\0"
    ref = bytearray(screen.data)
    ref[1] ^= 1
    ref[2] ^= 1
    screen.ref = bytes(ref)
    screen.frame()
    shown = [text for _x, _y, text in screen.bytes]
    assert "--" in shown and "11" not in shown
    assert "  " + S.HEX_DIFFS(1).format(count=1) in screen.labels
    # The values at such a byte, and at one a wider value would take in.
    screen.move(screen.at("--"))
    values = dict(itertools.pairwise(screen.labels))
    assert values["Uint8 / Int8:"] == S.HEX_NOT_DETERMINED
    assert values[S.HEX_BINARY] == values["Uint16 / Int16:"] == "---"
    assert values[S.HEX_REFERENCE_BYTE] == "16  (0x10)"
    screen.move(screen.at("10"))
    values = dict(itertools.pairwise(screen.labels))
    assert values["Uint8 / Int8:"].startswith("16 / 16")
    assert values["Uint16 / Int16:"] == "---"
    screen.click(screen.at("10"))
    imgui.get_io().add_key_event(imgui.Key.mod_shift, True)
    screen.click(screen.at("12"))
    imgui.get_io().add_key_event(imgui.Key.mod_shift, False)
    assert screen.copy() == "10 -- 12"


def test_bytes_the_reference_has_no_value_for_show_the_data(screen: _Screen) -> None:
    screen.unknown, screen.unknown_in_ref = b"\0\1\0", True
    screen.ref = screen.data[:1] + b"\0" + screen.data[2:]
    screen.frame()
    assert "  " + S.HEX_NO_DIFFS in screen.labels
    assert "--" not in [text for _x, _y, text in screen.bytes]
    screen.move(screen.at("11"))
    values = dict(itertools.pairwise(screen.labels))
    assert values["Uint8 / Int8:"].startswith("17 / 17")
    assert values[S.HEX_REFERENCE_BYTE] == S.HEX_NOT_DETERMINED


def test_the_options_change_columns_and_case(screen: _Screen) -> None:
    screen.view.cols = 8
    screen.view.uppercase = False
    screen.base = 0x4ABC
    screen.frame()
    screen.frame()
    assert "3f" in [text for _x, _y, text in screen.bytes]
    assert [t for t in screen.labels if t.startswith("4a")][:2] == ["4abc", "4ac4"]
    assert "  4abc..4aeb" in screen.labels
    screen.click(screen.buttons[f"{S.HEX_OPTIONS}##hx_options"])
    before = screen.marked()
    screen.frame()
    assert imgui.get_current_context() is not None and screen.marked() == before
