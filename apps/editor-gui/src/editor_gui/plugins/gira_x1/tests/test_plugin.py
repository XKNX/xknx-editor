"""The Gira X1 tab of the device editor, drawn headless: a user opens the logic of an X1, reads
it, saves its edits and sees which pages use a group address."""

from __future__ import annotations

import base64
from collections.abc import Callable, Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.gira_x1.plugin import GiraX1Plugin, _tile_rows
from editor_gui.plugins.gira_x1.strings import S
from editor_gui.strings import S as app_strings
from xknxeditor.gira_x1.content import read
from xknxeditor.gira_x1.edits import rename_datapoints
from xknxeditor.gira_x1.service import GiraX1Service
from xknxeditor.gira_x1.tests.gpa_support import (
    LIGHT_ADDRESS,
    LOCKED_GPA,
    SWITCH,
    SWITCH_ADDRESS,
    gpa,
    internal_datapoint,
    write_gpa,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle

_X1 = SimpleNamespace(app=SimpleNamespace(id="M-0008_A-F010-10-83A8"))
_RENAME = [{"op": "rename_page", "page": "Drafts", "name": "Ideas"}]


class _Dialog:
    """A file dialog the user answered with ``chosen``."""

    def __init__(self, chosen: Any) -> None:
        self._chosen = chosen

    def ready(self, _timeout: int) -> bool:
        return True

    def result(self) -> Any:
        return self._chosen


class _Tab:
    """The tab of a Gira X1 and the app's windows, with what the last frame showed."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.service = GiraX1Service()
        self.told: list[str] = []
        self.refused: list[str | None] = []
        self.saved: list[str] = []
        self.answers: list[Any] = []
        self.group_addresses = [SimpleNamespace(raw=SWITCH_ADDRESS, name="Switch")]
        project = SimpleNamespace(
            wake_ui=lambda: None,
            group_addresses=self.group_addresses,
            group_address_style=GroupAddressStyle.THREE_LEVEL,
        )
        api = SimpleNamespace(
            project=project, notify=self.told.append, tell_refused=self.refused.append
        )
        self.plugin = GiraX1Plugin(
            cast("Any", api),
            self.service,
            start=lambda _label, work, _asks: work(),
        )
        self.texts: list[str] = []
        # The middle of each button and tab by its label.
        self.buttons: dict[str, tuple[float, float]] = {}
        monkeypatch.setattr(
            file_dialogs, "open_file", lambda *_a, **_k: _Dialog(self.answers.pop(0))
        )
        monkeypatch.setattr(
            file_dialogs, "save_file", lambda *_a, **_k: _Dialog(self.answers.pop(0))
        )
        monkeypatch.setattr(file_dialogs, "saved", self.saved.append)
        for name, index in (
            ("text", 0),
            ("text_wrapped", 0),
            ("text_disabled", 0),
            ("text_colored", 1),
            ("separator_text", 0),
        ):
            self._record(monkeypatch, name, index)
        for name in ("button", "begin_tab_item"):
            self._place(monkeypatch, name)
        self.address: int | None = None

    def _place(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        real: Callable[..., Any] = getattr(imgui, name)

        def item(label: str, *args: Any) -> Any:
            result = real(label, *args)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.buttons[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            return result

        monkeypatch.setattr(imgui, name, item)

    def _record(self, monkeypatch: pytest.MonkeyPatch, name: str, index: int) -> None:
        real: Callable[..., None] = getattr(imgui, name)

        def text(*args: Any) -> None:
            self.texts.append(args[index])
            real(*args)

        monkeypatch.setattr(imgui, name, text)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.texts.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1100, 900))
            imgui.begin("Device")
            self.plugin.render_device_tab(cast("Any", _X1))
            if self.address is not None:
                self.plugin.render_group_address(self.address)
            imgui.end()
            self.plugin.render_window()
            imgui.end_frame()
            imgui.render()

    def click(self, label: str) -> None:
        self.frames(10)
        x, y = self.buttons[label]
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frames(2)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(30)

    def shows(self, text: str) -> bool:
        self.frames()
        return text in self.texts

    def open(self, path: Path) -> None:
        self.answers.append([str(path)])
        self.click(S.BTN_OPEN)


@pytest.fixture
def tab(monkeypatch: pytest.MonkeyPatch) -> Generator[_Tab]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 1000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Tab(monkeypatch)
    imgui.destroy_context(ctx)


def test_only_a_gira_x1_has_the_tab(tab: _Tab) -> None:
    other = SimpleNamespace(app=SimpleNamespace(id="M-0008_A-F020-30-B4ED"))
    unloaded = SimpleNamespace(app=None)
    assert tab.plugin.device_tab(cast("Any", _X1)) == S.TAB
    assert tab.plugin.device_tab(cast("Any", other)) is None
    assert tab.plugin.device_tab(cast("Any", unloaded)) is None
    assert tab.plugin.menu_label is None


def test_the_logic_opened_is_shown(tab: _Tab, tmp_path: Path) -> None:
    assert tab.shows(S.NOTHING_LOADED)
    tab.open(write_gpa(tmp_path))
    assert tab.told == [S.LOADED.format(name="Home")]
    assert tab.shows("Home")
    assert "Kitchen" in tab.texts and "Drafts" in tab.texts
    assert S.STATE_ACTIVE in tab.texts and S.STATE_UNASSIGNED in tab.texts


def test_a_file_that_is_no_logic_is_refused(tab: _Tab, tmp_path: Path) -> None:
    tab.open(tmp_path / "missing.gpa")
    assert tab.service.project is None
    assert tab.refused and tab.refused[0]
    assert tab.shows(S.NOTHING_LOADED)


def test_edits_are_saved_to_a_new_file(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    assert tab.shows(S.UNSAVED(1).format(count=1))
    tab.answers.append(str(tmp_path / "edited"))
    tab.click(S.BTN_SAVE)
    target = tmp_path / "edited.gpa"
    assert target.is_file()
    assert tab.saved == [str(target)]
    assert tab.told[-1] == S.SAVED.format(path=target)


def test_opening_another_file_asks_before_the_edits_are_lost(
    tab: _Tab, tmp_path: Path
) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    other = tmp_path / "other"
    other.mkdir()
    tab.open(write_gpa(other))
    assert tab.shows(S.DISCARD_TEXT)
    tab.click(S.BTN_DISCARD)
    project = tab.service.project
    assert project is not None and not project.unsaved_edits
    assert "Drafts" in [page.name for page in project.pages]


def test_the_edits_stay_when_the_question_is_cancelled(
    tab: _Tab, tmp_path: Path
) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    edited = tab.service.project
    other = tmp_path / "other"
    other.mkdir()
    tab.open(write_gpa(other))
    tab.click(app_strings.BTN_CANCEL)
    assert not tab.shows(S.DISCARD_TEXT)
    assert tab.service.project is edited
    assert edited is not None and edited.unsaved_edits


def test_a_group_address_lists_the_pages_using_it(tab: _Tab, tmp_path: Path) -> None:
    tab.address = LIGHT_ADDRESS
    assert not tab.shows(S.TAB)
    tab.open(write_gpa(tmp_path))
    assert tab.shows(S.TAB)
    assert S.USE_SENDS in tab.texts
    tab.address = (9 << 11) | 9
    assert not tab.shows(S.TAB)


def test_addresses_not_in_the_project_are_marked(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.click(f"{S.TAB_ADDRESSES} (2)###addresses")
    assert tab.shows("Switch")
    assert S.NOT_IN_PROJECT in tab.texts
    assert "1/2/1" in tab.texts and "1/2/3" in tab.texts


def test_edits_made_while_asked_are_asked_about_again(
    tab: _Tab, tmp_path: Path
) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    other = tmp_path / "other"
    other.mkdir()
    tab.open(write_gpa(other))
    assert tab.shows(S.DISCARD_TEXT)
    # An AI tool edits the logic while the question is open.
    tab.service.call(
        "edit_logic",
        {"operations": [{"op": "rename_page", "page": "Ideas", "name": "B"}]},
    )
    tab.click(S.BTN_DISCARD)
    assert tab.shows(S.DISCARD_TEXT)
    project = tab.service.project
    assert project is not None and project.unsaved_edits == 2
    tab.click(S.BTN_DISCARD)
    project = tab.service.project
    assert project is not None and not project.unsaved_edits


@pytest.mark.parametrize("there_before", [False, True])
def test_a_save_that_writes_nothing_is_not_told_as_saved(
    tab: _Tab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, there_before: bool
) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    tab.frames(10)
    target = tmp_path / "edited.gpa"
    if there_before:
        target.write_bytes(b"there before")
    real_save = tab.service.save

    def saved_meanwhile(path: str) -> str:
        # An AI tool saved the edits before.
        real_save(str(tmp_path / "by the tool.gpa"))
        return real_save(path)

    monkeypatch.setattr(tab.service, "save", saved_meanwhile)
    tab.answers.append(str(tmp_path / "edited"))
    tab.click(S.BTN_SAVE)
    assert target.exists() == there_before
    assert tab.saved == []
    assert tab.refused == ["Nothing to save: no edits."]


def test_edits_lost_with_the_project_are_told(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    tab.service.close()
    assert tab.shows(S.NOTHING_LOADED)
    assert tab.refused == [S.EDITS_LOST(1).format(count=1)]


def test_a_group_address_the_project_has_twice(tab: _Tab, tmp_path: Path) -> None:
    tab.group_addresses.append(SimpleNamespace(raw=SWITCH_ADDRESS, name="Switch 2"))
    tab.open(write_gpa(tmp_path))
    tab.click(f"{S.TAB_ADDRESSES} (2)###addresses")
    assert tab.shows("Switch, Switch 2")


def _tab_label(tab: _Tab, key: str) -> str:
    tab.frames(2)
    return next(label for label in tab.buttons if label.endswith(f"###{key}"))


def test_data_points_take_the_names_of_the_project(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.click(_tab_label(tab, "datapoints"))
    assert tab.shows("Kitchen Switch")
    # The project names 1/2/1 "Switch"; the other addresses are not in it.
    assert "Switch" in tab.texts and S.NOT_IN_PROJECT in tab.texts
    assert "Kitchen Light" in tab.texts
    tab.click(S.BTN_TAKE_NAMES)
    assert tab.shows(S.TAKE_NAMES_TEXT(1).format(count=1))
    tab.click(S.BTN_RENAME)
    project = tab.service.project
    assert project is not None and project.unsaved_edits == 1
    names = {dp.name for dp in project.content.datapoints.values()}
    assert "Switch" in names and "Kitchen Switch" not in names
    assert tab.told[-1] == S.RENAMED(1).format(count=1)


def test_data_points_are_exported_for_a_spreadsheet(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.click(_tab_label(tab, "datapoints"))
    tab.answers.append(str(tmp_path / "points"))
    tab.click(S.BTN_EXPORT_CSV)
    target = tmp_path / "points.csv"
    assert tab.saved == [str(target)]
    text = target.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].startswith(S.COLUMN_NAME)
    assert len(text.splitlines()) == 5
    assert "Kitchen Switch" in text and "KitchenSwitch" in text


def test_tiles_and_the_checks_of_the_data_points(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.click(_tab_label(tab, "tiles"))
    assert tab.shows("Kitchen Light")
    assert "Ground floor / Kitchen" in tab.texts
    assert "OnOff: Kitchen Light; Status: " in tab.texts
    tab.click(_tab_label(tab, "checks"))
    assert tab.shows(S.CHECKS_CONTENT)
    assert S.CHECK_TYPE_CLASH in tab.texts and S.CHECK_EMPTY_SLOT in tab.texts
    assert "1/2/5: Hall Light, Hall Brightness" in tab.texts


def test_a_file_protected_by_a_password(tab: _Tab, tmp_path: Path) -> None:
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    tab.open(locked)
    assert tab.shows(S.PASSWORD_TEXT)
    imgui.get_io().add_input_characters_utf8("guess")
    tab.click(app_strings.BTN_OK)
    assert tab.service.project is None
    assert tab.refused == ["the password is wrong"]
    tab.open(locked)
    imgui.get_io().add_input_characters_utf8("secret")
    tab.click(app_strings.BTN_OK)
    project = tab.service.project
    assert project is not None and project.protected
    assert tab.shows(S.PROTECTED)


def test_edits_made_while_the_password_is_asked_are_asked_about(
    tab: _Tab, tmp_path: Path
) -> None:
    tab.open(write_gpa(tmp_path))
    tab.service.call("edit_logic", {"operations": _RENAME})
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    tab.open(locked)
    assert tab.shows(S.DISCARD_TEXT)
    tab.click(S.BTN_DISCARD)
    assert tab.shows(S.PASSWORD_TEXT)
    # An AI tool edits the logic while the password is asked for.
    tab.service.call(
        "edit_logic",
        {"operations": [{"op": "rename_page", "page": "Ideas", "name": "B"}]},
    )
    imgui.get_io().add_input_characters_utf8("secret")
    tab.click(app_strings.BTN_OK)
    assert tab.shows(S.DISCARD_TEXT)
    project = tab.service.project
    assert project is not None and project.unsaved_edits == 2
    tab.click(S.BTN_DISCARD)
    imgui.get_io().add_input_characters_utf8("secret")
    tab.click(app_strings.BTN_OK)
    project = tab.service.project
    assert project is not None and project.protected and not project.unsaved_edits


def test_names_changed_while_asked_are_not_taken(tab: _Tab, tmp_path: Path) -> None:
    tab.open(write_gpa(tmp_path))
    tab.click(_tab_label(tab, "datapoints"))
    tab.click(S.BTN_TAKE_NAMES)
    assert tab.shows(S.TAKE_NAMES_TEXT(1).format(count=1))
    # An AI tool renames the data point while the question is open.
    tab.service.change(lambda a, c: rename_datapoints(a, c, {SWITCH: "Wall Switch"}))
    tab.click(S.BTN_RENAME)
    assert tab.refused == [S.RENAME_CHANGED]
    project = tab.service.project
    assert project is not None
    assert project.content.datapoints[SWITCH].name == "Wall Switch"


def test_a_tile_shows_the_internal_data_points_of_its_slots() -> None:
    ((_, cells, search),) = _tile_rows(read(gpa(), internal_datapoint(), None))
    assert cells[3] == "OnOff: Kitchen Light; Status: Door State"
    assert "door state" in search
