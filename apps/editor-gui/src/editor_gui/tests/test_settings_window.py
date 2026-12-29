"""The Settings window: its pages and settings, a search over their names in the interface language
and in English, and every kind of control drawn wide and narrow."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.classic import menus_shown
from editor_gui.settings_window import SettingsWindow
from editor_gui.strings import S, get_locale, in_english, set_locale
from xknxeditor.app.settings_model import Setting, SettingsModel, SettingsPage, matches


@pytest.fixture
def german() -> Iterator[None]:
    before = get_locale()
    set_locale("de")
    yield
    set_locale(before)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _pages(values: dict[str, Any], drawn: list[str]) -> list[SettingsPage]:
    def setting(key: str, kind: Any, **extra: Any) -> Setting:
        return Setting(
            key,
            extra.pop("label", lambda: key.title()),
            kind,
            get=lambda: values[key],
            set=lambda value: values.__setitem__(key, value),
            **extra,
        )

    return [
        SettingsPage(
            "general",
            lambda: S.SETTINGS_PAGE_GENERAL,
            [
                setting(
                    "language",
                    "choice",
                    label=lambda: S.SETTING_LANGUAGE,
                    choices=lambda: [("de", "Deutsch"), ("en", "English")],
                ),
                setting("flag", "bool", hint=lambda: "A hint"),
                setting("number", "int", bounds=(1, 9)),
            ],
        ),
        SettingsPage(
            "folders",
            lambda: S.SETTINGS_PAGE_FOLDERS,
            [
                setting("text", "text", keywords=lambda: "Alpha Beta"),
                setting("secret", "password", secret=True),
                setting("path", "info", wide=True),
                Setting(
                    "buttons",
                    lambda: "Buttons",
                    "custom",
                    render=lambda: drawn.append("custom"),
                ),
                setting("desktop", "bool", shown=lambda: False),
            ],
        ),
    ]


def _window(values: dict[str, Any] | None = None) -> tuple[SettingsWindow, list[str]]:
    drawn: list[str] = []
    data = (
        values
        if values is not None
        else {
            "language": "de",
            "flag": True,
            "number": 3,
            "text": "t",
            "secret": "s",
            "path": "/x",
            "desktop": False,
        }
    )
    pages = _pages(data, drawn)
    return SettingsWindow(
        SettingsModel(lambda: pages), nested=lambda: drawn.append("nested")
    ), drawn


def test_words_are_matched_in_any_text() -> None:
    assert matches("", ["anything"])
    assert matches("fold LOG", ["Log Folder"])
    assert matches("log  folder", ["Folders", "Log"])
    assert not matches("cache", ["Log Folder"])


def test_a_setting_not_shown_here_is_left_out() -> None:
    model = SettingsModel(lambda: _pages({}, []))
    keys = [s.key for page in model.pages() for s in page.settings]
    assert "desktop" not in keys
    assert model.setting("desktop") is None
    found = model.setting("text")
    assert found is not None and found[0].key == "folders"


def test_general_stays_on_top_and_the_rest_are_alphabetical() -> None:
    model = SettingsModel(lambda: _pages({}, []))
    pages = model.pages()
    assert pages[0].key == "general"  # the default page stays on top
    rest = [p.title() for p in pages[1:]]
    assert rest == sorted(rest, key=lambda t: t.casefold())


@pytest.mark.usefixtures("german")
def test_the_search_finds_names_in_the_language_and_in_english() -> None:
    model = SettingsModel(lambda: _pages({}, []))
    # "Sprache" is the German name, "language" the English one.
    for query in ("sprache", "language"):
        found = model.search(query)
        assert [(p.key, [s.key for s in hits]) for p, hits in found] == [
            ("general", ["language"])
        ]
    # A page's title finds all of its settings (in their own order); keywords and hints are
    # searched too.
    assert [s.key for s in model.search("ordner")[0][1]] == [
        "text",
        "secret",
        "path",
        "buttons",
    ]
    assert [s.key for s in model.search("beta")[0][1]] == ["text"]
    assert [s.key for s in model.search("hint")[0][1]] == ["flag"]
    assert model.search("nothing like it") == []
    assert len(model.search("")) == 2


@pytest.mark.usefixtures("german")
def test_english_is_read_in_its_own_thread_only() -> None:
    seen: list[str] = []
    with in_english():
        assert S.SETTINGS_PAGE_GENERAL == "General"
        thread = threading.Thread(target=lambda: seen.append(S.SETTINGS_PAGE_GENERAL))
        thread.start()
        thread.join()
    assert seen == ["Allgemein"]
    assert S.SETTINGS_PAGE_GENERAL == "Allgemein"


def _frames(window: SettingsWindow, count: int = 3, width: float = 1000) -> None:
    imgui.get_io().display_size = imgui.ImVec2(width, 800)
    for _ in range(count):
        imgui.new_frame()
        window.render()
        imgui.end_frame()


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("width", [1000.0, 390.0])
def test_every_page_and_control_is_drawn(width: float) -> None:
    window, drawn = _window()
    window.open("folders")
    _frames(window, width=width)
    assert drawn.count("custom") >= 1 and "nested" in drawn
    # The page shown last stays when the window opens again; a search shows every page.
    drawn.clear()
    window.open()
    window._query = "e"  # pyright: ignore[reportPrivateUsage]
    _frames(window, width=width)
    assert "custom" in drawn


@pytest.mark.usefixtures("context")
def test_an_unknown_page_shows_the_first() -> None:
    window, drawn = _window()
    window.open("gone")
    _frames(window)
    first = window.model.pages()[0]
    assert window._page == first.key  # pyright: ignore[reportPrivateUsage]
    # Only the shown page's controls are drawn (the custom button lives on the folders page).
    assert ("custom" in drawn) == (first.key == "folders")


def test_menus_go_into_one_menu_from_the_right_when_they_do_not_fit() -> None:
    widths = [40.0, 40.0, 50.0, 70.0, 50.0, 40.0]
    assert menus_shown(widths, 400.0, 30.0) == 6
    assert menus_shown(widths, 290.0, 30.0) == 6
    # Not all fit: as many as fit beside the one menu holding the others.
    assert menus_shown(widths, 289.0, 30.0) == 5
    assert menus_shown(widths, 279.0, 30.0) == 4
    assert menus_shown(widths, 160.0, 30.0) == 3
    assert menus_shown(widths, 50.0, 30.0) == 0


@pytest.mark.usefixtures("context")
def test_the_window_knows_it_is_shown_from_anywhere() -> None:
    window, _ = _window()
    assert not window.is_open()
    window.open()
    _frames(window, count=2)
    assert window.is_open()
    # Not drawn for two frames (closed): no longer shown.
    for _ in range(2):
        imgui.new_frame()
        imgui.end_frame()
    assert not window.is_open()


@pytest.mark.usefixtures("context")
def test_a_text_applied_when_done_is_set_once_its_field_is_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_gui import settings_window

    values = {"gateway": "192.168.0.221"}
    set_to: list[str] = []
    setting = Setting(
        "gateway_ip",
        lambda: "Gateway IP",
        "text",
        get=lambda: values["gateway"],
        set=set_to.append,
        applied_when_done=True,
    )
    # one frame of the field: what it shows, what is typed, whether it is done or still active
    frames = iter(
        [
            ("192.168.0.3", True, False, True),
            ("192.168.0.30", True, False, True),
            ("192.168.0.30", False, True, False),
        ]
    )
    shown: list[str] = []
    state = {"done": False, "active": False}

    def input_text(label: str, text: str, flags: int = 0) -> tuple[bool, str]:
        shown.append(text)
        typed, changed, done, active = next(frames)
        state["done"], state["active"] = done, active
        return changed, typed

    monkeypatch.setattr(settings_window.imgui, "input_text", input_text)
    monkeypatch.setattr(
        settings_window.imgui, "is_item_deactivated_after_edit", lambda: state["done"]
    )
    monkeypatch.setattr(
        settings_window.imgui, "is_item_active", lambda: state["active"]
    )
    for _ in range(3):
        imgui.new_frame()
        settings_window._render_text_applied_when_done(setting, values["gateway"], 0)  # pyright: ignore[reportPrivateUsage]
        imgui.end_frame()
    # what is typed stays in the field, the setting is set once, when the field is done
    assert shown == ["192.168.0.221", "192.168.0.3", "192.168.0.30"]
    assert set_to == ["192.168.0.30"]
    assert settings_window._drafts == {}  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_a_text_the_setting_refuses_is_named_below_its_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E.g. a port that is no number: it raised out of the window before."""
    from editor_gui import settings_window

    stored = {"port": "8765"}

    def set_port(value: str) -> None:
        if not value.isdigit():
            raise ValueError(value)
        stored["port"] = value

    port = Setting(
        "port", lambda: "Port", "text", get=lambda: stored["port"], set=set_port
    )
    window = SettingsWindow(
        SettingsModel(lambda: [SettingsPage("mcp", lambda: "MCP", [port])])
    )
    drawn: list[str] = []
    real = imgui.text_colored
    monkeypatch.setattr(
        settings_window.imgui,
        "text_colored",
        lambda color, text: (drawn.append(text), real(color, text)),
    )
    window.open("mcp")
    _frames(window)
    real_input = imgui.input_text

    def focused(label: str, text: str, flags: int = 0) -> tuple[bool, str]:
        imgui.set_keyboard_focus_here()
        return real_input(label, text, flags)

    with monkeypatch.context() as patch:
        patch.setattr(settings_window.imgui, "input_text", focused)
        _frames(window)
    imgui.get_io().add_input_character(ord("x"))
    _frames(window)
    assert stored["port"] == "8765"
    assert drawn and set(drawn) == {S.SETTING_VALUE_REFUSED}
    # Left with Enter: the field shows the port that is set, without the message.
    imgui.get_io().add_key_event(imgui.Key.enter, True)
    _frames(window)
    drawn.clear()
    _frames(window)
    assert drawn == []
