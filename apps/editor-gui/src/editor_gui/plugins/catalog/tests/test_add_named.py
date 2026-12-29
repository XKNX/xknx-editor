"""Devices named while they are added: the name typed, the running number, what is shown before."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.catalog.tests._catalog_window import BLACK, OLD, WHITE
from xknxeditor.proj.core.text_limits import MAX_NAME

from ._catalog_window import WHITE_ROW, CatalogWindow
from .catalog_window_support import ADD, B_ONLINE, _browse, _line, _place
from .catalog_window_support import empty as empty
from .catalog_window_support import online as online
from .catalog_window_support import window as window
from .local_rows_support import context as context

# pyright: reportPrivateUsage=false

NAME, NUMBER = "##catalog_add_name", "##catalog_add_count"


def _type(window: CatalogWindow, text: str) -> None:
    window.click(NAME)
    imgui.get_io().add_input_characters_utf8(text)
    window.frame(3)


def _number(window: CatalogWindow, number: int) -> None:
    window.enter_number(NUMBER, number)
    window.key(imgui.Key.enter)


def _names(window: CatalogWindow) -> list[str]:
    devices = sorted(window.project.devices, key=lambda device: device.node_id)
    return [device.name for device in devices]


def _own_names(window: CatalogWindow) -> list[str]:
    """The names stored, "" for a device that shows its product's."""
    project = window.project
    assert project._pid is not None
    return [row.name for row in project._svc.devices(project._pid)]


def test_one_device_gets_the_name_as_typed(window: CatalogWindow) -> None:
    window.click(WHITE_ROW)
    _type(window, "Lamp 08")
    window.click(ADD)
    assert _names(window) == ["Lamp 08"]
    # The next one has none again.
    assert window._fields[NAME] == ""
    window.click(ADD)
    assert _own_names(window) == ["Lamp 08", ""]


def test_several_get_a_running_number_in_one_step(window: CatalogWindow) -> None:
    _place(window, "1.2", "Kitchen")
    window.click(WHITE_ROW)
    _type(window, "Push Button")
    _number(window, 3)
    assert window.shows("Push Button 1 … Push Button 3")
    steps = len(window.project.history())
    window.click(ADD)
    assert _names(window) == ["Push Button 1", "Push Button 2", "Push Button 3"]
    assert window.devices() == [(WHITE, OLD, "1.2", "Kitchen")] * 3
    assert (window._fields[NAME], window.numbers[NUMBER]) == ("", 1)
    assert not window.shows("Push Button 1 … Push Button 3")
    assert len(window.project.history()) == steps + 1
    window.project.undo()
    assert window.devices() == []


def test_a_number_at_the_end_counts_on(window: CatalogWindow) -> None:
    window.click(WHITE_ROW)
    _type(window, "Lamp 08")
    _number(window, 3)
    assert window.shows("Lamp 08 … Lamp 10")
    window.click(ADD)
    assert _names(window) == ["Lamp 08", "Lamp 09", "Lamp 10"]


def test_without_a_name_nothing_changes(window: CatalogWindow) -> None:
    window.click(WHITE_ROW)
    _number(window, 2)
    window.frame(2)
    assert not any(" … " in text for text in window.texts)
    window.click(ADD)
    assert _own_names(window) == ["", ""]


def test_a_name_too_long_with_its_number_is_refused(window: CatalogWindow) -> None:
    window.click(WHITE_ROW)
    _type(window, "x" * MAX_NAME)
    assert not window.shows(S.CATALOG_ADD_NAME_TOO_LONG)
    _number(window, 2)
    assert window.shows(S.CATALOG_ADD_NAME_TOO_LONG)
    window.click(ADD)
    # Nothing is added, and what was typed is still there.
    assert window.devices() == []
    assert (window._fields[NAME], window.numbers[NUMBER]) == ("x" * MAX_NAME, 2)
    _number(window, 1)
    window.click(ADD)
    assert _names(window) == ["x" * MAX_NAME]


def test_a_double_click_and_the_menu_leave_the_name(window: CatalogWindow) -> None:
    _type(window, "Hall")
    window.double_click(WHITE_ROW)
    window.menu(WHITE_ROW, S.CATALOG_ADD_TO, _line(window, "1.2"))
    assert _own_names(window) == ["", ""]
    assert window._fields[NAME] == "Hall"


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize(
    ("number", "expected"), [(1, ["Hall"]), (2, ["Hall 1", "Hall 2"])]
)
def test_an_online_product(
    online: CatalogWindow, local: bool, number: int, expected: list[str]
) -> None:
    if local:
        online.provide((BLACK, OLD))
    _browse(online)
    online.click(next(r for r in online.listed() if r.startswith(B_ONLINE)))
    _type(online, "Hall")
    _number(online, number)
    online.click(ADD)
    # Typed for the next product while this one is still downloading.
    _type(online, "Kitchen")
    online.work()
    assert _names(online) == expected
    assert online._fields[NAME] == "Kitchen"


FONT = Path(panel_module.__file__).parents[3] / "assets/fonts/XKNXSans-Regular.ttf"


@pytest.fixture
def locale() -> Iterator[None]:
    before = get_locale()
    yield
    set_locale(before)


@pytest.mark.usefixtures("locale")
@pytest.mark.parametrize("width", [320.0, 360.0, 412.0, 700.0])
def test_the_field_and_the_names_fit_in_every_language(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch, width: float
) -> None:
    imgui.get_io().font_default = imgui.get_io().fonts.add_font_from_file_ttf(
        str(FONT), 16.0
    )
    ends: dict[str, tuple[float, float, float, float]] = {}

    def noted(name: str) -> None:
        real = getattr(imgui, name)

        def call(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            ends[label] = low.x, low.y, high.x, high.y
            return result

        monkeypatch.setattr(imgui, name, call)

    for name in ("text", "input_text_with_hint", "text_wrapped"):
        noted(name)
    window.width = width
    window.plugin.panel._name = "Push Button beside the Door"
    window.plugin.panel._count = 100
    names = "Push Button beside the Door 1 … Push Button beside the Door 100"
    for language in LANGUAGES:
        set_locale(language.code)
        ends.clear()
        window.frame(3)
        label, field, shown = (ends[k] for k in (S.CATALOG_DETAIL_NAME, NAME, names))
        edge = width - imgui.get_style().window_padding.x
        assert max(label[2], field[2], shown[2]) <= edge, language.code
        assert label[2] < field[0] and field[2] - field[0] > 100, language.code
        assert shown[1] >= field[3], language.code
