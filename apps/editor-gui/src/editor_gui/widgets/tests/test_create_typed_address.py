"""The form for a new group address below the "+" in a project with three levels: the address is
created as it was typed, or refused with the range allowed, and the window stays open."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.strings import S
from xknxeditor.app.device import ComObject, Device
from xknxeditor.proj.core.addressing import GroupAddressStyle, parse_ga

from .link_window_rows_support import _context as _context
from .link_window_rows_support import _Window

_FIELDS = ("##ga_main", "##ga_mid", "##ga_sub")
_RANGES = (
    lambda: S.GA_CREATE_MAIN_INVALID,
    lambda: S.GA_CREATE_MIDDLE_INVALID,
    lambda: S.GA_CREATE_SUB_INVALID,
)


class _Form(_Window):
    """The window with its three fields for the new address, suggesting 5/0/1. The project refuses
    what is no group address, as the real one does."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        keep_open: bool = False,
        style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
    ) -> None:
        self.asked: list[str] = []
        self.created: list[str] = []
        self.told: list[str] = []
        self.now = 100.0
        self.places: dict[str, imgui.ImVec2] = {}
        self.style = style
        monkeypatch.setattr(widgets.time, "monotonic", lambda: self.now)
        self._note(monkeypatch)
        super().__init__(
            monkeypatch,
            0,
            keep_open=keep_open,
            on_create_and_link=self._create,
            suggest_ga=lambda *_: ("5/0/1", "Suggested"),
            group_style=lambda: self.style,
            next_free_sub=self._next_free,
        )

    def _next_free(self, main: int, middle: int) -> int | None:
        """Main group 3 is full."""
        return None if main == 3 else main * 10 + middle

    def _note(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def noted(real: Callable[..., Any]) -> Callable[..., Any]:
            def draw(label: str, *args: Any) -> Any:
                result = real(label, *args)
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.places[label] = (low + high) / 2
                return result

            return draw

        status_text = widgets.status_text

        def noted_text(text: str, kind: str) -> None:
            self.told.append(text)
            status_text(text, kind)

        for name in ("button", "input_text", "input_text_with_hint"):
            monkeypatch.setattr(imgui, name, noted(getattr(imgui, name)))
        monkeypatch.setattr(widgets, "status_text", noted_text)

    def _create(
        self, _device: Device, _object: ComObject, address: str, _name: str
    ) -> str | None:
        self.asked.append(address)
        try:
            parse_ga(address, self.style)
        except ValueError as error:
            return str(error)
        self.created.append(address)
        self.names_of_new[900] = address
        self.links.append(900)
        return None

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.told.clear()
            super().frames()

    def enter(self, field: int, text: str) -> None:
        """Replace what is in the field, as with the keyboard."""
        self._click(self.places[_FIELDS[field]])
        self.key(imgui.Key.end)
        for _ in self.typed[field]:
            self.key(imgui.Key.backspace)
        for character in text:
            imgui.get_io().add_input_character(ord(character))
            self.frames()
        self.frames(2)
        assert self.typed[field] == text

    def put(self, field: int, text: str) -> None:
        """What no keyboard gets into the field, which takes digits and signs only."""
        name = ("_create_main", "_create_middle", "_create_sub")[field]
        setattr(self.table, name, text)
        self.frames()

    def press(self, label: str = S.GA_CREATE_BUTTON) -> None:
        self._click(self.places[label])

    @property
    def typed(self) -> tuple[str, str, str]:
        table: Any = self.table
        return table._create_main, table._create_middle, table._create_sub

    @property
    def is_open(self) -> bool:
        table: Any = self.table
        return table._add_open


def _with(field: int, text: str) -> tuple[str, ...]:
    typed = ["5", "0", "1"]
    typed[field] = text
    return tuple(typed)


@pytest.mark.parametrize("keep_open", [False, True])
@pytest.mark.parametrize(
    ("field", "text"),
    [(0, "32"), (0, "40"), (1, "8"), (1, "9"), (2, "256"), (2, "300")]
    + [(field, text) for field in range(3) for text in ("", "-1", "+1", "1.5")],
)
def test_a_wrong_number_is_refused_with_its_range(
    monkeypatch: pytest.MonkeyPatch, field: int, text: str, keep_open: bool
) -> None:
    form = _Form(monkeypatch, keep_open=keep_open)
    form.enter(field, text)
    form.press()
    assert form.asked == form.links == []
    assert form.is_open
    assert form.told == [_RANGES[field]()]
    # Nor does the next free address take its place later.
    form.now += 5
    form.frames(2)
    assert form.typed == _with(field, text)
    assert form.told == [_RANGES[field]()]


@pytest.mark.parametrize("text", ["a", "1a", "1_0", " ", "²", "\u0661", "9" * 5000])
@pytest.mark.parametrize("field", range(3))
def test_what_is_no_number_is_refused(
    monkeypatch: pytest.MonkeyPatch, field: int, text: str
) -> None:
    form = _Form(monkeypatch)
    form.put(field, text)
    form.press()
    assert form.asked == [] and form.is_open
    assert form.told == [_RANGES[field]()]
    assert form.typed == _with(field, text)


def test_every_wrong_number_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    form = _Form(monkeypatch)
    for field, text in enumerate(("40", "9", "300")):
        form.enter(field, text)
    form.press()
    assert form.told == ["\n".join(text() for text in _RANGES)]


@pytest.mark.parametrize(
    ("typed", "created"),
    [
        (("0", "0", "1"), "0/0/1"),
        (("1", "0", "0"), "1/0/0"),
        (("31", "7", "255"), "31/7/255"),
        (("01", "02", "003"), "1/2/3"),
    ],
)
def test_the_typed_address_is_created(
    monkeypatch: pytest.MonkeyPatch, typed: tuple[str, ...], created: str
) -> None:
    form = _Form(monkeypatch)
    for field, text in enumerate(typed):
        form.enter(field, text)
    form.press()
    assert form.created == [created]
    assert not form.is_open


def test_the_reserved_address_is_left_to_the_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _Form(monkeypatch)
    for field in range(3):
        form.enter(field, "0")
    form.press()
    assert form.asked == ["0/0/0"] and form.created == []
    assert form.is_open and form.typed == ("0", "0", "0")


def test_the_button_for_the_searched_name_refuses_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _Form(monkeypatch)
    form.enter(2, "300")
    table: Any = form.table
    table._picker_filter = "Pantry"
    form.frames(2)
    form.press(S.GA_LINK_CREATE_SEARCHED)
    assert form.asked == [] and form.is_open
    assert form.told == [S.GA_CREATE_SUB_INVALID]
    assert table._picker_filter == "Pantry"


def test_once_corrected_the_reason_goes_and_the_address_is_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _Form(monkeypatch)
    form.enter(2, "300")
    form.press()
    form.enter(2, "30")
    assert form.told == []
    form.press()
    assert form.created == ["5/0/30"]


def test_the_next_free_address_follows_a_corrected_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _Form(monkeypatch)
    form.enter(0, "2")
    form.now += 2
    form.frames(2)
    assert form.typed == ("2", "0", "20")
    form.enter(0, "40")
    form.now += 2
    form.frames(2)
    # There is no group 40 to look in.
    assert form.typed == ("40", "0", "20")
    form.press()
    form.enter(0, "4")
    form.now += 2
    form.frames(2)
    assert form.typed == ("4", "0", "40")
    form.press()
    assert form.created == ["4/0/40"]


def test_a_full_group_leaves_the_number_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _Form(monkeypatch)
    form.enter(0, "3")
    form.now += 2
    form.frames(2)
    assert form.typed == ("3", "0", "")
    form.press()
    assert form.asked == [] and form.is_open
    assert form.told == [S.GA_CREATE_SUB_INVALID]
    form.enter(0, "4")
    form.now += 2
    form.frames(2)
    form.press()
    assert form.created == ["4/0/40"]


def test_another_object_starts_without_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _Form(monkeypatch)
    form.enter(1, "9")
    form.press()
    assert form.told
    form.add("")
    form.frames(2)
    assert form.told == [] and form.typed == ("5", "0", "1")


@pytest.mark.parametrize(
    ("style", "text"),
    [(GroupAddressStyle.TWO_LEVEL, "1/3000"), (GroupAddressStyle.FREE, "70000")],
)
def test_other_styles_leave_the_text_to_the_project(
    monkeypatch: pytest.MonkeyPatch, style: GroupAddressStyle, text: str
) -> None:
    form = _Form(monkeypatch, style=style)
    table: Any = form.table
    table._create_addr = text
    form.frames()
    form.press()
    assert form.asked == [text] and form.created == []
    assert form.is_open and form.told == []
