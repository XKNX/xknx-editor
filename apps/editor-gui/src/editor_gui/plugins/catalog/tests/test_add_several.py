"""Several devices of one product added with one click on "Add Device": the number typed, where
they go, the one undo step and the one message, also when not all of them can be added."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.plugin import address_ranges
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.catalog.messages import S as M
from xknxeditor.app.plugins.catalog.tests._catalog_window import BLACK, OLD, WHITE
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.service import AddedDevices
from xknxeditor.catalog import ProductSummary
from xknxeditor.prod.errors import ParseError
from xknxeditor.proj.core.medium import MEDIUM_TP, MediumError

from ._catalog_window import BLACK_ITEM, WHITE_ROW, CatalogWindow
from .add_to_space_support import _plugin
from .catalog_window_support import ADD, B_ONLINE, LINE, _browse, _line, _place
from .catalog_window_support import empty as empty
from .catalog_window_support import online as online
from .catalog_window_support import window as window
from .local_rows_support import context as context

# pyright: reportPrivateUsage=false

NUMBER = "##catalog_add_count"


def _added(number: int, name: str = "White") -> str:
    return M.CATALOG_ADDED(number).format(count=number, name=name)


def _some(added: int, wanted: int, reason: str, name: str = "White") -> str:
    text = M.CATALOG_ADDED_SOME(wanted).format(added=added, count=wanted, name=name)
    return f"{text}\n{reason}"


def _addresses(window: CatalogWindow) -> list[str | None]:
    return [device.individual_address for device in window.project.devices]


def test_the_number_typed_is_added_in_one_step(window: CatalogWindow) -> None:
    _place(window, "1.2", "Kitchen")
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, 6)
    steps = len(window.project.history())
    window.click(ADD)
    assert window.devices() == [(WHITE, OLD, "1.2", "Kitchen")] * 6
    assert _addresses(window) == [f"1.2.{n}" for n in range(1, 7)]
    assert (window.notices, window.told) == ([_added(6, "White (1.2.1-1.2.6)")], [])
    history = window.project.history()
    assert len(history) == steps + 1
    window.project.undo()
    assert window.devices() == []


def test_automatic_takes_the_current_line_of_the_room(window: CatalogWindow) -> None:
    project = window.project
    _place(window, "1.2", "Kitchen")
    room = project.device_target[1]
    assert room is not None
    line = next(line for line, text in project.line_choices() if text.startswith("1.2"))
    project.set_space_default_line(room, line)
    window.pick(LINE, S.CATALOG_ADD_LINE_AUTO)
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, 2)
    window.click(ADD)
    assert window.devices() == [(WHITE, OLD, "1.2", "Kitchen")] * 2


def test_automatic_goes_below_a_main_line_and_tells_the_address(
    window: CatalogWindow,
) -> None:
    project = window.project
    for area in reversed(project.get_areas()):
        for line in project.get_lines(area.id):
            project.set_line_medium(line.id, MEDIUM_TP)
    window.click(WHITE_ROW)
    window.click(ADD)
    assert _addresses(window) == ["1.1.1"]
    # A line chosen still goes before.
    window.pick(LINE, _line(window, "1.0"))
    window.click(ADD)
    assert set(_addresses(window)) == {"1.1.1", "1.0.1"}
    assert window.notices == [
        M.CATALOG_ADD_OK.format(name=f"White ({address})")
        for address in ("1.1.1", "1.0.1")
    ]


@pytest.mark.parametrize(
    ("addresses", "expected"),
    [
        ([], ""),
        ([None, ""], ""),
        (["1.1.3"], "1.1.3"),
        (["1.1.3", "1.1.4"], "1.1.3-1.1.4"),
        (["1.1.3", "1.1.4", "1.1.5", "1.1.9"], "1.1.3-1.1.5, 1.1.9"),
        (["1.1.3", "1.2.4", None, "1.2.5"], "1.1.3, 1.2.4-1.2.5"),
    ],
)
def test_consecutive_addresses_are_told_as_a_range(
    addresses: list[str | None], expected: str
) -> None:
    assert address_ranges(addresses) == expected


def test_the_field_is_1_again_after_adding(window: CatalogWindow) -> None:
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, 3)
    window.key(imgui.Key.enter)
    assert window.numbers[NUMBER] == 3
    window.click(ADD)
    assert window.numbers[NUMBER] == 1
    window.click(ADD)
    assert len(window.devices()) == 4
    assert window.notices == [
        _added(3, "White (1.1.1-1.1.3)"),
        M.CATALOG_ADD_OK.format(name="White (1.1.4)"),
    ]


@pytest.mark.parametrize(("typed", "kept"), [(0, 1), (100, 100), (101, 100)])
def test_the_number_is_from_1_to_100(
    window: CatalogWindow, typed: int, kept: int
) -> None:
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, typed)
    window.key(imgui.Key.enter)
    assert window.numbers[NUMBER] == kept
    window.click(ADD)
    assert len(window.devices()) == kept


def test_a_double_click_and_the_menu_add_one(window: CatalogWindow) -> None:
    window.enter_number(NUMBER, 5)
    window.key(imgui.Key.enter)
    assert window.numbers[NUMBER] == 5
    window.double_click(WHITE_ROW)
    assert len(window.devices()) == 1
    window.menu(WHITE_ROW, S.CATALOG_ADD_TO, _line(window, "1.2"))
    assert len(window.devices()) == 2


@pytest.mark.parametrize("local", [False, True])
def test_several_of_an_online_product(online: CatalogWindow, local: bool) -> None:
    if local:
        online.provide((BLACK, OLD))
    _browse(online)
    _place(online, "1.2", "Hall")
    online.click(next(r for r in online.listed() if r.startswith(B_ONLINE)))
    online.enter_number(NUMBER, 4)
    online.click(ADD)
    assert online.numbers[NUMBER] == 1
    # Chosen for other products while it is still downloading.
    _place(online, "1.1", "Kitchen")
    online.work()
    assert online.online.asked == ([] if local else [BLACK_ITEM])
    assert online.devices() == [(BLACK, OLD, "1.2", "Hall")] * 4
    assert (online.notices, online.told) == ([_added(4, "Black (1.2.1-1.2.4)")], [])


@pytest.mark.parametrize("room", [2, 0])
def test_a_line_that_gets_full(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch, room: int
) -> None:
    # Only the first ``room`` addresses of the line are free.
    free = window.project._svc.next_free_individual_address_for_segment

    def next_free(*args: Any, **kwargs: Any) -> int:
        number = free(*args, **kwargs)
        if number > room:
            raise ValueError("no free individual address on this line")
        return number

    monkeypatch.setattr(
        window.project._svc, "next_free_individual_address_for_segment", next_free
    )
    steps = len(window.project.history())
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, 5)
    window.click(ADD)
    # None is added without an address.
    assert _addresses(window) == ["1.1.1", "1.1.2"][:room]
    name = "White (1.1.1-1.1.2)" if room else "White"
    assert window.told == [_some(room, 5, M.CATALOG_ADD_LINE_FULL, name)]
    assert window.notices == []
    assert len(window.project.history()) == steps + (1 if room else 0)


def test_a_refused_device_ends_it(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As when a device being programmed or a full security table is in the way.
    project = window.project
    checked = project._checked_steps
    shown: list[str] = []
    monkeypatch.setattr(project, "_refused", shown.append)

    def refuse_the_third(edits: Callable[[], Any], refused: Any) -> Any:
        if len(project.devices) == 2:
            project._refuse_edit("A device is being programmed.")
            return refused
        return checked(edits, refused)

    monkeypatch.setattr(project, "_checked_steps", refuse_the_third)
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, 5)
    window.click(ADD)
    assert len(window.devices()) == 2
    # One message, with the number and the reason.
    reason = "A device is being programmed."
    assert window.told == [_some(2, 5, reason, "White (1.1.1-1.1.2)")]
    assert (window.notices, shown) == ([], [])
    project.undo()
    assert window.devices() == []


def test_an_error_midway_adds_nothing(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = window.project
    add = project._svc.add_device

    def broken(*args: Any, **kwargs: Any) -> int:
        if len(project.devices) == 2:
            raise ParseError("not allowed")
        return add(*args, **kwargs)

    monkeypatch.setattr(project._svc, "add_device", broken)
    steps = len(project.history())
    window.click(WHITE_ROW)
    window.enter_number(NUMBER, 5)
    window.click(ADD)
    assert window.told == [M.CATALOG_ADD_NO_APP]
    assert (window.devices(), len(project.history())) == ([], steps)


# -- without a window --------------------------------------------------------


class Adding:
    """``count`` devices added to a stand-in project; what is asked and told is kept."""

    def __init__(self, count: int, *, secure: bool, password: str | None) -> None:
        self.added: list[dict[str, Any]] = []
        self.refused: list[str] = []
        self.notices: list[str] = []
        self.certificates: list[int] = []
        self.asked: list[tuple[Callable[[], None], Callable[[], None]]] = []
        self.progress: list[str] = []
        self.error: Exception | None = None
        project = SimpleNamespace(
            is_open=True,
            download_generation=1,
            project_password=password,
            add_same_devices=self._add,
            device_target=(None, None),
            secure_commissioning_of=lambda _id: self.added[0]["secure"],
        )
        app = SimpleNamespace(
            name="App", facts=SimpleNamespace(is_secure_enabled=secure)
        )
        plugin = _plugin(
            project,
            self.notices,
            self.refused,
            catalog=SimpleNamespace(
                get_application=lambda _id: app,
                product_name=lambda p: p.name,
                io_lock=threading.RLock(),
            ),
            run_background=self._run,
            request_project_password=lambda _why, then, cancel: self.asked.append(
                (then, cancel)
            ),
            ask_device_certificate=self.certificates.append,
        )
        product = ProductSummary("P", "H", "Dimmer", None, "M-1_A-1", "M-1", None)
        self.start = lambda: plugin._add_several(product, 5, 3, count)

    def _run(self, text: str, work: Callable[[], None]) -> None:
        self.progress.append(text)
        work()

    def _add(self, count: int, _label: object, **kwargs: Any) -> AddedDevices:
        if self.error is not None:
            raise self.error
        secure = kwargs["secure_commissioning"]
        self.added.append(kwargs | {"secure": True if secure is None else secure})
        return AddedDevices(list(range(count)))


@pytest.mark.parametrize(("answer", "secure"), [(0, True), (1, False)])
def test_the_project_password_is_asked_for_once(answer: int, secure: bool) -> None:
    adding = Adding(6, secure=True, password=None)
    adding.start()
    ((*answers,),) = adding.asked
    assert adding.added == []
    answers[answer]()
    assert len(adding.asked) == 1
    (added,) = adding.added
    assert added["secure_commissioning"] is secure
    assert (added["space_id"], added["segment_id"]) == (3, 5)
    # No dialog for each certificate; the message says when they are asked for.
    assert adding.certificates == []
    text = _added(6, "Dimmer")
    later = f"{text}\n{M.CATALOG_ADD_CERTIFICATES_LATER}"
    assert adding.notices == [later if secure else text]
    assert adding.progress == [M.ADDING_DEVICES(6).format(count=6)] * 2


def test_no_password_is_asked_for_when_there_is_one() -> None:
    adding = Adding(2, secure=True, password="secret")
    adding.start()
    assert adding.asked == [] and adding.added[0]["secure_commissioning"] is None


def test_a_medium_that_does_not_fit_is_told_once() -> None:
    adding = Adding(6, secure=False, password=None)
    adding.error = MediumError("device_line_medium", device="Dimmer")
    adding.start()
    assert adding.refused == [medium_error_text(adding.error)]
    assert adding.notices == []


# -- on a phone --------------------------------------------------------------

FONT = Path(panel_module.__file__).parents[3] / "assets/fonts/XKNXSans-Regular.ttf"


@pytest.fixture
def locale() -> Iterator[None]:
    before = get_locale()
    yield
    set_locale(before)


@pytest.mark.usefixtures("locale")
@pytest.mark.parametrize("width", [320.0, 360.0, 412.0, 700.0])
def test_the_field_shows_whole_in_every_language(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch, width: float
) -> None:
    assert FONT.is_file()
    font = imgui.get_io().fonts.add_font_from_file_ttf(str(FONT), 16.0)
    imgui.get_io().font_default = font
    ends: dict[str, tuple[float, float, float, float]] = {}

    def noted(name: str) -> None:
        real = getattr(imgui, name)

        def call(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            ends[label] = low.x, low.y, high.x, high.y
            return result

        monkeypatch.setattr(imgui, name, call)

    for name in ("button", "input_int", "text"):
        noted(name)
    window.width = width
    for language in LANGUAGES:
        set_locale(language.code)
        ends.clear()
        window.frame(3)
        label, field, button = (
            ends[key]
            for key in (S.CATALOG_ADD_COUNT_LABEL, NUMBER, S.CATALOG_DETAIL_ADD)
        )
        edge = width - imgui.get_style().window_padding.x
        assert max(label[2], field[2], button[2]) <= edge, language.code
        assert label[2] < field[0] and label[1] < field[3], language.code
        # The button beside the field, or below it.
        assert button[0] > field[2] or button[1] >= field[3], language.code
