"""The layout of the whole editor: every tab can be hidden and found again, also after a restart,
a dialog or a field keeps what was entered when the window gets narrow or wide, no button is cut
off at a small size with a large font, and a damaged layout file does not keep the editor from
starting. Each script runs in the app (see :mod:`editor_gui.tests._touch_app`)."""

from __future__ import annotations

import json
import multiprocessing
import shutil
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from editor_gui.tests._touch_app import SCREEN, Phone, Steps, run_app

# pyright: reportPrivateUsage=false

_WIDE = (1440, 900)
_INI = "XKNX_Editor.ini"


def _run(folder: Path, *scripts: Any, screen: tuple[int, int] = _WIDE) -> None:
    """Each script in a new start of the editor, in a process of its own."""
    for script in scripts:
        with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as process:
            process.submit(run_app, folder, script, screen).result()


def _tabs() -> dict[str, Any]:
    from imgui_bundle import hello_imgui

    windows = hello_imgui.get_runner_params().docking_params.dockable_windows
    return {w.label.split("###")[-1]: w for w in windows}


def _hidden() -> set[str]:
    return {name for name, tab in _tabs().items() if not tab.is_visible}


def _section(name: str) -> int:
    """The section a tab is in, or was in when it was hidden."""
    from imgui_bundle import imgui

    return imgui.internal.find_window_by_name(_tabs()[name].label).dock_id


def _places() -> dict[str, tuple[int, ...] | None]:
    """Where each tab's section is on the screen; None for one that is in no section."""
    from imgui_bundle import imgui

    places: dict[str, tuple[int, ...] | None] = {}
    for name, tab in _tabs().items():
        if tab.is_visible:
            node: Any = imgui.internal.find_window_by_name(tab.label).dock_node
            places[name] = node and tuple(
                round(v) for v in (node.pos.x, node.pos.y, node.size.x, node.size.y)
            )
    return places


def _form(phone: Phone, form: str) -> Steps:
    yield from phone.until(lambda: phone.app._form == form, f"the layout {form!r}")
    yield 20


def _open_project(phone: Phone) -> Steps:
    from editor_gui.settings import config_dir

    yield 20
    phone.app._do_open_project(str(config_dir() / "files" / "house.xknx"))
    yield from phone.until(
        lambda: phone.project.is_open and not phone.app._progress_running,
        "the project",
    )
    yield 20


def _key(phone: Phone, code: str) -> Steps:
    phone.send(t="key", code=code, d=True)
    yield 2
    phone.send(t="key", code=code, d=False)
    yield 6


def _open_section_menu(name: str, phone: Phone) -> Steps:
    """Click the arrow at the start of the tab bar the tab is in."""
    from imgui_bundle import imgui

    node = imgui.internal.dock_builder_get_node(_section(name))
    bar = node.tab_bar.bar_rect
    use = phone.click_at if phone.app._form == "wide" else phone.tap_at
    yield from use(bar.min.x + 8, (bar.min.y + bar.max.y) / 2)
    yield from phone.wait(f"##show_{name}")


def _hide_all_and_show_again(form: str, phone: Phone) -> Steps:
    yield from _form(phone, form)
    use = phone.click if form == "wide" else phone.tap  # a finger on the phone
    # Without a project, the Welcome window is over the sections.
    yield from _open_project(phone)
    names = [name for name, tab in _tabs().items() if tab.is_visible]
    assert len(names) == 20
    sections = {name: _section(name) for name in names}
    assert len(set(sections.values())) == (5 if form == "wide" else 2)
    for section in set(sections.values()):
        inside = [name for name in names if sections[name] == section]
        yield from _open_section_menu(inside[0], phone)
        # One after the other in the same open menu, and one of them back.
        for name in inside[1:]:
            yield from use(f"##show_{name}")
            assert not _tabs()[name].is_visible
        yield from use(f"##show_{inside[1]}")
        assert _tabs()[inside[1]].is_visible
        # A tab that comes back gets the focus, which closes the menu.
        yield from _open_section_menu(inside[1], phone)
        yield from use(f"##show_{inside[1]}")
        # The last one.
        yield from use(f"##show_{inside[0]}")
        assert not set(inside) - _hidden()
        yield from _key(phone, "Escape")
    # No section is left to show a menu: the View menu has every tab.
    from imgui_bundle import imgui

    for name in names:
        yield from use("View")
        if form == "wide":
            yield from use("Panels")
        else:
            # A finger rests on it a little: its submenu opens over the menu meanwhile.
            yield from phone.wait("Panels")
            yield from phone.tap_at(*phone.middle("Panels"), rest=8)
        yield from use(f"menu:{_tabs()[name].label}")
        assert _tabs()[name].is_visible, name
        for _ in range(3):
            if imgui.get_current_context().open_popup_stack:
                yield from _key(phone, "Escape")
        yield 4
        assert _section(name) == sections[name], name
    assert all(place is not None for place in _places().values())
    # And by a click on its name in the menu of its section.
    yield from _open_section_menu("editor", phone)
    yield from use("##show_tools")
    assert "tools" in _hidden()
    yield from use("Tools##select_tools")
    assert "tools" not in _hidden()
    assert _section("tools") == sections["tools"]


@pytest.mark.parametrize(("form", "screen"), [("wide", _WIDE), ("rows", SCREEN)])
def test_every_tab_is_hidden_and_shown_from_the_menus(
    tmp_path: Path, form: str, screen: tuple[int, int]
) -> None:
    _run(tmp_path, partial(_hide_all_and_show_again, form), screen=screen)


# The first tab of three sections, a whole section and some others.
_HIDE = ("buildings", "history", "device", "comment", "manufacturer", "editor", "tools")


def _hide_some(phone: Phone) -> Steps:
    yield 30
    for name in _HIDE:
        _tabs()[name].is_visible = False
    yield 10


def _some_are_hidden(phone: Phone) -> Steps:
    yield 30
    assert _hidden() == {*_HIDE, "project_log"}
    yield from _open_project(phone)
    assert _hidden() == {*_HIDE, "project_log"}


def _show_them(phone: Phone) -> Steps:
    yield from _some_are_hidden(phone)
    for name in _HIDE:
        _tabs()[name].is_visible = True
    yield 10
    assert _section("device") == _section("comment") != _section("operations")
    assert _section("buildings") == _section("topology")


def test_hidden_tabs_stay_hidden_after_a_restart(tmp_path: Path) -> None:
    _run(tmp_path, _hide_some, _some_are_hidden, _show_them, _all_are_shown)


def _all_are_shown(phone: Phone) -> Steps:
    yield 30
    assert _hidden() == {"project_log"}


def _show_a_building(phone: Phone) -> Steps:
    yield from _open_project(phone)
    yield from phone.click("tab:buildings")
    yield from phone.click("house###sp1")
    yield 10
    assert _tabs()["device"].label == "Building###device"
    assert "manufacturer" in _hidden()


def _hide_the_device_tab(phone: Phone) -> Steps:
    yield from _show_a_building(phone)
    _tabs()["device"].is_visible = False
    yield 10


def _only_device_is_hidden(phone: Phone) -> Steps:
    yield 30
    assert _tabs()["device"].label == "Device###device"
    assert _hidden() == {"device", "project_log"}


def test_the_manufacturer_tab_is_back_after_an_end_with_a_building_shown(
    tmp_path: Path,
) -> None:
    """It is hidden while a building is shown, not by the user. The Device tab has another
    title then, but is the same tab."""
    _run(tmp_path, _show_a_building, _all_are_shown)
    _run(tmp_path, _hide_the_device_tab, _only_device_is_hidden)


def _hide_while_narrow(phone: Phone) -> Steps:
    yield from _form(phone, "wide")
    sections = {name: _section(name) for name in _tabs()}
    yield from phone.show_on(*SCREEN)
    yield from _form(phone, "rows")
    for name in ("editor", "buildings"):
        _tabs()[name].is_visible = False
    yield 6
    yield from phone.show_on(*_WIDE)
    yield from _form(phone, "wide")
    # They were in front in the wide layout, but the user hid them since.
    assert _hidden() == {"editor", "buildings", "project_log"}
    for name in ("editor", "buildings"):
        _tabs()[name].is_visible = True
    yield 6
    assert {name: _section(name) for name in _tabs()} == sections


def test_a_tab_hidden_in_the_narrow_layout_stays_hidden_in_the_wide_one(
    tmp_path: Path,
) -> None:
    _run(tmp_path, _hide_while_narrow)


def _switch_with_things_open(phone: Phone) -> Steps:
    from imgui_bundle import imgui

    from editor_gui.app import layout

    layout._LAYOUT_SETTLE = (
        0.0  # a new size counts at once, unless something holds it up
    )
    app = phone.app
    # A dialog: the layout waits while its field is typed in, and changes behind it then.
    yield 20
    app._url_input = ""
    app._url_prompt_requested = True
    yield from phone.click("##load-url")
    phone.send(t="text", s="https://example.org/a")
    yield 4
    yield from phone.show_on(*SCREEN)
    phone.send(t="text", s="b")
    yield 4
    assert app._form == "wide"
    for screen, form in ((None, "rows"), (_WIDE, "wide")):
        if screen is None:
            yield from _key(phone, "Tab")
        else:
            yield from phone.show_on(*screen)
        yield from _form(phone, form)
        assert app._url_input == "https://example.org/ab"
        x0, y0, x1, y1 = phone.rects["##load-url"]
        size = imgui.get_io().display_size
        assert 0 <= x0 < x1 <= size.x and 0 <= y0 < y1 <= size.y
        assert phone.find("Cancel")
    yield from phone.click("Cancel")
    # A menu closes at most: afterwards every tab can still be used.
    yield from phone.click("View")
    yield from phone.show_on(*SCREEN)
    yield from _form(phone, "rows")
    yield from _key(phone, "Escape")
    yield from phone.show_on(*_WIDE)
    yield from _form(phone, "wide")
    # A field of a tab: the project's name, stored when the field is left.
    yield from _open_project(phone)
    yield from phone.click("tab:project_info")
    yield from phone.click("##project_name")
    yield from _key(phone, "End")
    phone.send(t="text", s=" by the sea")
    yield 4
    yield from phone.show_on(*SCREEN)
    yield 20
    assert app._form == "wide" and imgui.get_io().want_text_input
    before = phone.project.get_project_metadata().name
    assert "sea" not in before
    yield from _key(phone, "Enter")
    yield from _form(phone, "rows")
    assert phone.project.get_project_metadata().name == f"{before} by the sea"
    assert phone.project.undo()
    assert phone.project.get_project_metadata().name == before


def test_switching_the_layout_keeps_what_was_entered(tmp_path: Path) -> None:
    _run(tmp_path, _switch_with_things_open)


# Buttons and fields; texts wrap or show in full in a tooltip.
_CONTROLS = (
    *("button", "small_button", "arrow_button", "invisible_button", "checkbox"),
    *("radio_button", "begin_combo", "input_text", "input_text_with_hint"),
    *("slider_float", "slider_float2", "slider_int", "menu_item", "begin_menu"),
)


class _CutOff:
    """The controls that reach out of their window where it cannot be scrolled to them, by the
    page they are on (while ``page`` is set)."""

    def __init__(self) -> None:
        from imgui_bundle import imgui

        self.page = ""
        self.found: set[tuple[str, str]] = set()
        self.seen = 0
        for name in _CONTROLS:
            setattr(imgui, name, self._watched(name, getattr(imgui, name)))

    def _watched(self, name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        from imgui_bundle import imgui

        def control(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            window: Any = imgui.internal.get_current_window()
            if name in ("begin_menu", "begin_combo") and result:
                window = window.parent_window
            if not self.page or window is None or window.hidden or window.skip_items:
                return result
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            clip = window.clip_rect
            sideways = max(high.x - clip.max.x, clip.min.x - low.x) > 3
            upwards = max(high.y - clip.max.y, clip.min.y - low.y) > 3
            self.seen += 1
            while window is not None:
                sideways = sideways and window.scroll_max.x <= 0
                upwards = upwards and window.scroll_max.y <= 0
                if not window.flags & imgui.WindowFlags_.child_window:
                    break
                window = window.parent_window
            if sideways or upwards:
                self.found.add((self.page, label))
            return result

        return control

    def look(self, page: str) -> Steps:
        yield 8
        self.page = page
        yield 2
        self.page = ""


def _nothing_is_cut_off(font: float, phone: Phone) -> Steps:
    from editor_gui import theme

    app: Any = phone.app
    if phone.hub.size[0] < 1000:
        yield from _form(phone, "rows")
    yield 10
    cut = _CutOff()
    theme.set_font_scale(font)
    yield from _open_project(phone)
    app._project_plugin.show_context_help = True
    for name, tab in _tabs().items():
        if name == "project_log":
            continue
        tab.focus_window_at_next_frame = True
        yield from cut.look(name)
    yield from phone.click("View")
    yield from cut.look("View")
    yield from _key(phone, "Escape")
    for name, show in {
        "url": lambda: setattr(app, "_url_prompt_requested", True),
        "about": lambda: setattr(app, "_about_requested", True),
        "palette": app._open_palette,
        "open": app._open_project,
        "save": app._save_as,
        "settings": app._settings_window.open,
    }.items():
        show()
        yield from cut.look(name)
        yield from _key(phone, "Escape")
    app._theme_window.open = True
    yield 6
    for tab in ("Theme", "Sizes", "Colors", "Rendering"):
        yield from phone.click(tab)
        yield from cut.look(f"theme: {tab}")
    assert cut.seen > 300
    assert cut.found == set()


@pytest.mark.parametrize(
    ("screen", "font"),
    [(SCREEN, 0.5), (SCREEN, 2.0), ((1024, 700), 2.0), ((2560, 1440), 2.0)],
)
def test_no_button_is_cut_off(
    tmp_path: Path, screen: tuple[int, int], font: float
) -> None:
    _run(tmp_path, partial(_nothing_is_cut_off, font), screen=screen)


def _write_places(name: str, phone: Phone) -> Steps:
    from editor_gui.settings import config_dir

    yield 30
    assert all(place is not None for place in _places().values())
    (config_dir() / name).write_text(json.dumps(_places()), encoding="utf-8")


def _cut_off_in_the_sections(text: str) -> str:
    return text[: text.index("SizeRef", text.index("[Docking]"))]


def _panels_in_no_section(text: str) -> str:
    return "\n".join(x for x in text.split("\n") if not x.startswith("DockId="))


def _no_dock_space(text: str) -> str:
    return "\n".join(x for x in text.split("\n") if not x.startswith("DockSpace"))


def _empty(text: str) -> str:
    return ""


@pytest.fixture(scope="module")
def ended_once(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The data folder of an editor that was started and ended, with where its tabs were."""
    folder = tmp_path_factory.mktemp("ended")
    _run(folder, partial(_write_places, "default.json"))
    return folder


@pytest.mark.parametrize(
    "damage",
    [_cut_off_in_the_sections, _panels_in_no_section, _no_dock_space, _empty],
)
def test_a_damaged_layout_file_gives_the_default_layout(
    ended_once: Path, tmp_path: Path, damage: Callable[[str], str]
) -> None:
    folder = tmp_path / "data"
    shutil.copytree(ended_once, folder)
    # Windows has a folder more above it.
    (ini,) = folder.rglob(_INI)
    ini.write_text(damage(ini.read_text(encoding="utf-8")), encoding="utf-8")
    _run(folder, partial(_write_places, "damaged.json"))
    default, places = (
        json.loads((ini.parent / name).read_text(encoding="utf-8"))
        for name in ("default.json", "damaged.json")
    )
    assert len(default) == 20
    assert places.keys() == default.keys()
    for tab, place in places.items():
        # The menu bar is a pixel lower in the theme of a file that is lost.
        assert place == pytest.approx(default[tab], abs=2), tab


def _compact(phone: Phone) -> Steps:
    yield from _form(phone, "rows")
    yield from _open_project(phone)
    app = phone.app
    session = phone.project.download_generation
    revision = phone.project.revision
    # Cancel changes nothing.
    yield from phone.click("File")
    yield from phone.click("Compact Project…")
    yield from phone.click("Cancel")
    yield 10
    assert app._compact_result is None and app._bg_thread is None
    assert (phone.project.download_generation, phone.project.revision) == (
        session,
        revision,
    )
    yield from phone.click("File")
    yield from phone.click("Compact Project…")
    yield from phone.wait("Cancel")
    yield from phone.click("Compact")
    yield from phone.until(lambda: app._compact_result is not None, "the result")
    yield from phone.wait("Close")
    yield from phone.click("Close")
    assert app._compact_result is None
    assert [d.name for d in phone.project.devices] == ["Hall", "Kitchen"]


def test_a_project_is_compacted_on_a_phone(tmp_path: Path) -> None:
    _run(tmp_path, _compact, screen=SCREEN)


def _clear_the_cache(phone: Phone) -> Steps:
    from editor_gui.cache import cache_dir

    app = phone.app
    yield from _form(phone, "rows")
    kept = cache_dir() / "product-data" / "a.bin"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_bytes(bytes(2048))
    app._settings_window.open()
    for answer in ("Cancel", "Clear Cache"):
        app._clear_cache_size = 2048
        app._clear_cache_requested = True
        yield from phone.wait("Cancel")
        assert kept.exists()
        yield from phone.click(answer)
    assert not kept.exists()


def test_the_cache_is_cleared_only_when_confirmed(tmp_path: Path) -> None:
    _run(tmp_path, _clear_the_cache, screen=SCREEN)
