"""The window for linking a group object, from the "+" to the link: type, choose with the arrow keys
and press Enter, or click; it closes then unless it is kept open. A new group address is made with
the form below the list, or from a search that found nothing."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.strings import S
from xknxeditor.app.device import ComObject, Device

from .link_window_rows_support import _OBJECT, _TYPES, _Window
from .link_window_rows_support import _context as _context

KEY = imgui.Key
# The size the window opens with.
_NORMAL = (484, 560)
_NEW = 900


class _User(_Window):
    """The window as it opens, with what its buttons and texts are, and what is asked of the
    project. ``refuse``: the project refuses every link and new address."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        count: int = 100,
        *,
        width: int = _NORMAL[0],
        height: int = _NORMAL[1],
        keep_open: bool = False,
        size: str = "",
    ) -> None:
        self.buttons: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        self.told: list[str] = []
        self.created: list[tuple[str, str]] = []
        self.kept: list[bool] = []
        self.refuse = False
        self.field = 0
        self._note(monkeypatch)
        super().__init__(
            monkeypatch,
            count,
            width=width,
            height=height,
            keep_open=keep_open,
            size=size,
            on_create_and_link=self._create,
            suggest_ga=lambda *_: (f"5/0/{len(self.created) + 1}", "Suggested"),
            get_name_template=lambda: "{object}",
            set_name_template=lambda _text: None,
            set_keep_link_window=self.kept.append,
        )

    def _note(self, monkeypatch: pytest.MonkeyPatch) -> None:
        button, text, disabled = (
            imgui.button,
            imgui.text_unformatted,
            imgui.text_disabled,
        )
        filter_box = widgets.filter_box

        def noted_button(label: str, *args: Any) -> bool:
            result = button(label, *args)
            self.buttons[label.split("##")[0]] = (
                imgui.get_item_rect_min(),
                imgui.get_item_rect_max(),
            )
            return result

        def noted(real: Callable[[str], None]) -> Callable[[str], None]:
            def draw(content: str) -> None:
                self.told.append(content)
                real(content)

            return draw

        def noted_filter(label: str, *args: Any, **kwargs: Any) -> str:
            self.field = imgui.get_id(label)
            self.search_top = imgui.get_cursor_screen_pos().y
            return filter_box(label, *args, **kwargs)

        monkeypatch.setattr(imgui, "button", noted_button)
        monkeypatch.setattr(imgui, "text_unformatted", noted(text))
        monkeypatch.setattr(imgui, "text_disabled", noted(disabled))
        monkeypatch.setattr(widgets, "filter_box", noted_filter)

    def _create(
        self, _device: Device, _object: ComObject, address: str, name: str
    ) -> str | None:
        if self.refuse:
            return "refused"
        self.created.append((address, name))
        self.names_of_new[_NEW + len(self.created)] = f"{address}  {name}"
        self.links.append(_NEW + len(self.created))
        return None

    def _link(self, com_object: int, address: int) -> None:
        if self.refuse:
            self.linked.append((com_object, address))
        else:
            super()._link(com_object, address)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.buttons.clear()
            self.told.clear()
            super().frames()

    @property
    def is_open(self) -> bool:
        return self.table._add_open  # pyright: ignore[reportPrivateUsage]

    @property
    def text(self) -> str:
        return self.table._picker_filter  # pyright: ignore[reportPrivateUsage]

    @property
    def in_search(self) -> bool:
        return imgui.get_current_context().active_id == self.field != 0

    @property
    def window(self) -> Any:
        return next(
            window
            for window in imgui.get_current_context().windows
            if window.name.endswith("##addga_window")
        )

    @property
    def ids_linked(self) -> list[int]:
        return [address for _object, address in self.linked]

    def type(self, text: str) -> None:
        for character in text:
            imgui.get_io().add_input_character(ord(character))
            self.frames()
        self.frames(2)

    def press(self, label: str) -> None:
        low, high = self.buttons[label]
        self._click(imgui.ImVec2((low.x + high.x) / 2, (low.y + high.y) / 2))

    def tick(self, label: str) -> None:
        self._click(self.boxes[label])

    def in_sight(self, label: str) -> bool:
        low, high = self.buttons[label]
        inner = self.window.inner_clip_rect
        return low.y >= inner.min.y and high.y <= inner.max.y


@pytest.fixture
def chosen(monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[int]]:
    """The addresses drawn as chosen since it was last asked."""
    drawn: list[int] = []
    # Before _Window records: its recorder calls this one.
    selectable = imgui.selectable

    def noted(label: str, selected: bool, *args: Any) -> tuple[bool, bool]:
        if selected:
            drawn.append(int(label.rsplit("_", 1)[1]))
        return selectable(label, selected, *args)

    monkeypatch.setattr(imgui, "selectable", noted)

    def take() -> list[int]:
        found = list(dict.fromkeys(drawn))
        drawn.clear()
        return found

    return take


def test_the_search_is_on_top_and_takes_what_is_typed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch)
    assert user.in_search
    top = user.window.inner_clip_rect.min.y
    assert user.search_top - top < 2 * imgui.get_frame_height()
    assert user.search_top < user.list.pos.y < user.buttons[S.GA_CREATE_BUTTON][0].y
    # The whole form is in sight below the list.
    assert user.window.scroll_max.y == 0
    assert user.in_sight(S.GA_CREATE_BUTTON) and user.in_sight(S.GA_LINK_CLOSE)
    assert user.list.size.y > 5 * imgui.get_text_line_height_with_spacing()
    user.type("light 99")
    assert user.text == "light 99"


def test_type_and_enter_link_the_only_match(
    monkeypatch: pytest.MonkeyPatch, chosen: Callable[[], list[int]]
) -> None:
    user = _User(monkeypatch)
    user.type("light 99")
    chosen()
    user.frames()
    assert chosen() == [99]
    user.key(KEY.enter)
    assert user.linked == [(_OBJECT, 99)]
    assert not user.is_open


def test_enter_chooses_the_first_of_several_before_it_links(
    monkeypatch: pytest.MonkeyPatch, chosen: Callable[[], list[int]]
) -> None:
    user = _User(monkeypatch)
    user.key(KEY.enter)
    user.type("light 8")
    user.key(KEY.enter)
    assert user.linked == [] and user.is_open
    chosen()
    user.frames()
    assert chosen() == [8]
    # The search goes on where it was.
    assert user.in_search
    user.type("8")
    user.key(KEY.backspace)
    user.key(KEY.keypad_enter)
    assert user.linked == []
    user.key(KEY.keypad_enter)
    assert user.ids_linked == [8]


def test_the_arrow_keys_choose_while_the_search_keeps_the_keyboard(
    monkeypatch: pytest.MonkeyPatch, chosen: Callable[[], list[int]]
) -> None:
    user = _User(monkeypatch)
    user.type("light 9")
    # Every ninth has a name without its number.
    found = [n for n in range(100) if "9" in f"{n % 50} {'' if n % 9 == 4 else n}"]

    def after(key: imgui.Key) -> list[int]:
        user.key(key)
        chosen()
        user.frames()
        assert user.in_search
        return chosen()

    assert [after(KEY.down_arrow) for _ in found] == [[n] for n in found]
    # Round to the first and back to the last.
    assert after(KEY.down_arrow) == found[:1]
    assert after(KEY.up_arrow) == found[-1:]
    assert after(KEY.up_arrow) == found[-2:-1]
    user.key(KEY.enter)
    assert user.ids_linked == found[-2:-1]
    assert not user.is_open


def test_up_starts_at_the_last_one(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    user.type("0/1/")
    user.key(KEY.up_arrow)
    user.key(KEY.enter)
    assert user.ids_linked == [99]


def test_the_chosen_address_is_in_view(
    monkeypatch: pytest.MonkeyPatch, chosen: Callable[[], list[int]]
) -> None:
    user = _User(monkeypatch, 1000)
    user.type("0/")
    seen: list[int] = []
    for key in (KEY.up_arrow, KEY.down_arrow, *[KEY.down_arrow] * 25, KEY.up_arrow):
        user.key(key)
        chosen()
        user.frames()
        (row,) = chosen()
        assert user.in_view(row)
        seen.append(row)
    assert seen[0] == 549 and seen[1:4] == [0, 1, 2] and seen[-1] == 24


def test_another_search_forgets_the_chosen_address(
    monkeypatch: pytest.MonkeyPatch, chosen: Callable[[], list[int]]
) -> None:
    user = _User(monkeypatch)
    user.type("0/0/2")
    user.key(KEY.down_arrow)
    user.key(KEY.down_arrow)
    # Address 20 is still found, further down.
    user.key(KEY.backspace)
    chosen()
    user.frames()
    assert chosen() == []
    user.key(KEY.enter)
    assert user.linked == []


def test_the_chosen_address_stays_the_same_when_the_project_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch)
    user.type("0/0/2")
    user.key(KEY.down_arrow)
    user.key(KEY.down_arrow)
    # The first one found goes, as with an MCP client.
    del user.tree[0].children[0].group_addresses[2]
    user.tree = list(user.tree)
    user.frames(2)
    user.key(KEY.enter)
    assert user.ids_linked == [20]


def test_a_chosen_address_that_is_gone_is_not_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch)
    user.type("0/0/2")
    user.key(KEY.down_arrow)
    del user.tree[0].children[0].group_addresses[2]
    user.tree = list(user.tree)
    user.frames(2)
    user.key(KEY.enter)
    assert user.linked == []


def test_a_click_links_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    user.type("light 99")
    user.click(99)
    assert user.linked == [(_OBJECT, 99)]
    assert not user.is_open


def test_without_a_search_down_goes_into_the_groups(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch, 1000)
    # Also when the list was scrolled away from its start.
    user.open_all()
    user.scroll(3000)
    user._click(imgui.ImVec2(100, user.search_top + 5))
    assert user.in_search
    user.key(KEY.down_arrow)
    assert user.focused == 10_000 and user.in_view(10_000)
    for _ in range(4):
        user.key(KEY.down_arrow)
    assert user.focused == 2
    user.key(KEY.enter)
    assert user.ids_linked == [2]
    assert not user.is_open


def test_kept_open_it_tells_what_was_linked(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    user.tick(S.GA_LINK_KEEP_OPEN)
    assert user.kept == [True]
    user._click(imgui.ImVec2(100, user.search_top + 5))
    user.type("0/0/2")
    user.key(KEY.down_arrow)
    assert not any("0/0/2 " in text for text in user.told)
    top = user.drawn[20][1]
    user.key(KEY.enter)
    assert user.ids_linked == [2] and user.is_open and user.in_search
    assert "Linked just now: 0/0/2  Light 2" in user.told
    # Only the linked row left the list; nothing was added above it.
    assert user.drawn[20][1] < top
    # The next one is where the linked one was.
    user.key(KEY.down_arrow)
    user.key(KEY.enter)
    user.key(KEY.up_arrow)
    user.key(KEY.enter)
    assert user.ids_linked == [2, 20, 29]
    (shown,) = (text for text in user.told if text.startswith("Linked just now"))
    assert shown.startswith("Linked just now: 0/0/29  Light 29, 0/0/20  Light 20, 0/")
    # What is undone is not linked any more.
    user.links.remove(20)
    user.frames()
    assert "Linked just now: 0/0/29  Light 29, 0/0/2  Light 2" in user.told
    # Another object starts anew.
    user.add("")
    user.frames(2)
    assert not any(text.startswith("Linked just now") for text in user.told)


def test_enter_held_down_links_once(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch, keep_open=True)
    user.type("0/0/4")
    user.key(KEY.down_arrow)
    # Two are left of three once it is linked, then one.
    user.links.extend(range(41, 49))
    user.frames()
    imgui.get_io().add_key_event(KEY.enter, True)
    user.frames(120)
    imgui.get_io().add_key_event(KEY.enter, False)
    user.frames(2)
    assert user.ids_linked == [4]


def test_the_button_to_leave_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    assert "Cancel" not in user.buttons
    user.press("Close")
    assert not user.is_open
    assert user.linked == [] == user.created


@pytest.mark.parametrize("keep_open", [False, True])
def test_a_search_that_finds_nothing_offers_a_new_address(
    monkeypatch: pytest.MonkeyPatch, keep_open: bool
) -> None:
    user = _User(monkeypatch, keep_open=keep_open)
    user.type("light")
    assert S.GA_LINK_CREATE_SEARCHED not in user.buttons
    user.type(" of the pantry ")
    assert S.GA_LINK_NONE_FOUND in user.told
    assert user.in_sight(S.GA_LINK_CREATE_SEARCHED)
    user.press(S.GA_LINK_CREATE_SEARCHED)
    assert user.created == [("5/0/1", "light of the pantry")]
    assert user.is_open is keep_open
    if keep_open:
        # Ready for the next one.
        assert user.text == ""
        assert "Linked just now: 5/0/1  light of the pantry" in user.told
        user.press(S.GA_CREATE_BUTTON)
        assert user.created[1] == ("5/0/2", "Suggested")


def test_a_match_that_is_linked_already_offers_no_new_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch)
    user.links.append(99)
    user.type("light 99")
    assert S.GA_LINK_CREATE_SEARCHED not in user.buttons


def test_only_fitting_ones_are_searched_and_it_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch, size="1 Bit")
    user.set_types(*_TYPES)
    user.tick(S.GA_LINK_FITTING_ONLY)
    user._click(imgui.ImVec2(100, user.search_top + 5))
    # Address 3 has another size.
    user.type("0/0/3 scaling")
    assert user.table._picker_rows is not None  # pyright: ignore[reportPrivateUsage]
    user.type(" 5.001")
    assert S.GA_LINK_NONE_FITTING in user.told
    assert S.GA_LINK_NONE_FOUND not in user.told


def test_a_gray_address_says_why_while_the_search_has_the_keyboard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch, size="1 Bit")
    user.set_types(*_TYPES)
    user.type("5.001")
    assert user.hover(3) == "1 Byte, the object has 1 Bit"
    assert user.in_search
    user.key(KEY.enter)
    assert user.ids_linked == [3]


def test_a_refused_link_keeps_the_window_open(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    user.refuse = True
    user.type("light 99")
    user.key(KEY.enter)
    user.click(99)
    # Both were asked of the project, which tells why.
    assert user.ids_linked == [99, 99]
    assert user.is_open and user.text == "light 99"
    assert not any(text.startswith("Linked just now") for text in user.told)


def test_a_refused_new_address_keeps_the_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch, keep_open=True)
    user.refuse = True
    user.type("pantry")
    user.press(S.GA_LINK_CREATE_SEARCHED)
    assert user.is_open and user.text == "pantry" and user.created == []


def test_escape_clears_the_search_then_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    user.type("light 99")
    user.key(KEY.escape)
    assert user.is_open and user.text == "" and user.in_search
    user.key(KEY.escape)
    assert not user.is_open


def test_escape_closes_from_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _User(monkeypatch)
    user.click(10_000)
    assert not user.in_search
    user.key(KEY.escape)
    assert not user.is_open


def test_escape_in_another_field_or_window_leaves_it_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch)
    # The name of the new address, above its template.
    low, _high = user.buttons[S.GA_CREATE_BUTTON]
    user._click(imgui.ImVec2(200, low.y - 4.5 * imgui.get_frame_height_with_spacing()))
    assert imgui.get_current_context().active_id not in (0, user.field)
    user.key(KEY.escape)
    assert user.is_open
    # Beside the window.
    imgui.get_io().display_size = imgui.ImVec2(1000, 1000)
    user.frames()
    user._click(imgui.ImVec2(900, 900))
    user.key(KEY.escape)
    assert user.is_open


def test_the_plus_of_another_object_starts_a_new_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _User(monkeypatch)
    user.type("light 99")
    # The click on the "+" takes the keyboard from the search.
    internal.clear_active_id()
    user.frames()
    user.add("")
    user.frames(3)
    assert user.text == "" and user.in_search


# Phones upright and on their side, in app units.
@pytest.mark.parametrize(
    ("width", "height"), [(375, 660), (320, 480), (667, 330), (667, 250)]
)
def test_a_phone_reaches_everything_without_keys(
    monkeypatch: pytest.MonkeyPatch, width: int, height: int
) -> None:
    user = _User(monkeypatch, width=width, height=min(height, 560))
    line = imgui.get_text_line_height_with_spacing()
    # The keyboard on the screen covers about the lower half.
    if height > width:
        assert user.list.pos.y + 2 * line < height / 2
    assert user.list.size.y >= 4 * line
    # What does not fit is reached by scrolling the window.
    internal.set_scroll_y(user.window, user.window.scroll_max.y)
    user.frames(3)
    assert user.in_sight(S.GA_CREATE_BUTTON) and user.in_sight(S.GA_LINK_CLOSE)
    for low, high in user.buttons.values():
        assert low.x >= 0 and high.x <= width
    user.press(S.GA_CREATE_BUTTON)
    assert user.created == [("5/0/1", "Suggested")]
    assert not user.is_open
