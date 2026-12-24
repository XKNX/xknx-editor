"""An older copy of the project Home Assistant holds is not sent on its own: the user decides, in
the window or over MCP. The projects are real files and their models the real ones, Home Assistant
is replaced, and the time of a change is a counter."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import host
from editor_gui.host import HostOptions
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.home_assistant import plugin as plugin_module
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
from editor_gui.plugins.home_assistant.service import (
    DEBOUNCE_SECONDS,
    HomeAssistantService,
    LinkState,
)
from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.screen import Screen
from editor_gui.plugins.home_assistant.tests.test_service import (
    _Clock,  # pyright: ignore[reportPrivateUsage]
    _Link,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.proj.core import modified

# What the integration reports of the project the KNX integration holds.
_REPORTED = ("name", "guid", "tool_version", "created_by", "last_modified")


class _HomeAssistant(_Link):
    """Takes every project, keeps it when the editor or itself is started again, and reports it as
    the integration does."""

    def __init__(self) -> None:
        super().__init__()
        self.held: dict[str, Any] | None = None
        self.taken: list[dict[str, Any]] = []

    def report(self) -> None:
        self.inbox.append({"type": "knx", "loaded": True, "project": self.held})

    def restart(self) -> None:
        """A new connection, also for an editor that was started again."""
        self.generation += 1
        self.inbox.clear()
        self.report()

    def send(self, message: dict[str, Any]) -> bool:
        if not super().send(message):
            return False
        if message["type"] == "set_project":
            info = message["project"]["info"]
            self.taken.append(info)
            self.held = {key: info.get(key) for key in _REPORTED}
            self.report()
            self.inbox.append({"type": "result", "id": message["id"], "error": None})
        return True


class _Editor:
    """An editor inside Home Assistant that was just started."""

    def __init__(self, folder: Path, home_assistant: _HomeAssistant) -> None:
        self.home_assistant = home_assistant
        self.clock = _Clock()
        self.project = ProjectService(CatalogService(folder / "c.xknxcatalog"))
        self.project.set_logger(Logger(LogService(), "project"))
        home_assistant.restart()
        self.service = HomeAssistantService(
            self.project,
            lambda: cast("Any", home_assistant),
            start_worker=lambda run: run(),
            clock=self.clock,
            persist=False,
        )

    def settle(self) -> None:
        """The frames of a while in which nobody does anything."""
        for _ in range(3):
            self.service.poll()
            self.clock.now += DEBOUNCE_SECONDS
        self.service.poll()

    def open(self, path: Path) -> None:
        self.project.open(path)
        self.settle()

    def rename(self, name: str) -> None:
        self.project.set_project_name(name)
        self.settle()

    @property
    def asks(self) -> bool:
        return self.service.wants_question()

    @property
    def names(self) -> list[str]:
        """The names of the projects Home Assistant took, which tell their versions."""
        return [info["name"] for info in self.home_assistant.taken]


@pytest.fixture(autouse=True)
def changes(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    """Each change of a project is a minute after the one before; the list's one number is the
    minute of the last one."""
    minute = [0]

    def stamp(_moment: object = None) -> str:
        minute[0] += 1
        return f"2026-05-01T10:{minute[0]:02d}:00.5Z"

    monkeypatch.setattr(modified, "project_timestamp", stamp)
    host.set_current(HostOptions(home_assistant=True))
    yield minute
    host.set_current(HostOptions())


@pytest.fixture
def home_assistant() -> _HomeAssistant:
    return _HomeAssistant()


@pytest.fixture
def start(
    tmp_path: Path, home_assistant: _HomeAssistant
) -> Iterator[Callable[[], _Editor]]:
    editors: list[_Editor] = []

    def started() -> _Editor:
        for editor in editors:
            editor.project.close()
        editors.append(_Editor(tmp_path, home_assistant))
        return editors[-1]

    yield started
    for editor in editors:
        editor.project.close()


@pytest.fixture
def copies(tmp_path: Path, start: Callable[[], _Editor]) -> tuple[Path, Path]:
    """The files of a project: a copy of it with the name "Old", and the project itself, which got
    the name "New" since and which Home Assistant holds."""
    old, new = tmp_path / "old.xknx", tmp_path / "new.xknx"
    editor = start()
    editor.project.new(new)
    editor.project.set_project_name("Old")
    editor.project.close()
    shutil.copy(new, old)
    editor.open(new)
    assert editor.asks and editor.service.send_now()
    editor.settle()
    editor.rename("New")
    assert editor.names == ["Old", "New"]
    editor.home_assistant.taken.clear()
    return old, new


def test_an_older_copy_waits_for_the_user(
    start: Callable[[], _Editor], copies: tuple[Path, Path]
) -> None:
    editor = start()
    editor.open(copies[0])
    assert editor.service.state is LinkState.OLDER_COPY
    assert editor.asks and editor.service.older_for_certain
    assert editor.names == []
    # Yes: from then on it is Home Assistant's project like any other.
    assert editor.service.send_now()
    editor.settle()
    assert editor.names == ["Old"]
    assert editor.service.state is LinkState.UP_TO_DATE and not editor.asks
    editor.rename("Older, edited")
    assert editor.names == ["Old", "Older, edited"]


def test_a_declined_older_copy_is_never_sent(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    editor = start()
    editor.open(copies[0])
    editor.service.decline()
    # An edit makes it no newer version, a new connection is no answer.
    editor.rename("Older, edited")
    assert editor.service.state is LinkState.OLDER_COPY and not editor.asks
    home_assistant.restart()
    editor.settle()
    assert editor.service.state is LinkState.OLDER_COPY and not editor.asks
    assert editor.names == []


def test_a_declined_copy_opened_again_is_still_declined(
    start: Callable[[], _Editor], copies: tuple[Path, Path]
) -> None:
    editor = start()
    editor.open(copies[0])
    editor.service.decline()
    # The project itself goes on in between.
    editor.open(copies[1])
    assert editor.names == ["New"] and not editor.asks
    editor.open(copies[0])
    assert editor.names == ["New"] and not editor.asks


def test_an_older_copy_edited_before_home_assistant_connects_asks_too(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    editor = start()
    home_assistant.connected = False
    home_assistant.inbox.clear()
    editor.open(copies[0])
    editor.rename("Older, edited")
    home_assistant.connected = True
    home_assistant.restart()
    editor.settle()
    assert editor.asks and editor.names == []


def test_the_same_project_goes_on_without_a_question(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    editor = start()
    editor.open(copies[1])
    assert editor.names == ["New"] and not editor.asks
    editor.rename("Newer")
    # Home Assistant is started again, then the editor, once with a change not sent yet.
    home_assistant.restart()
    editor.settle()
    assert editor.names == ["New", "Newer", "Newer"] and not editor.asks
    editor.project.set_project_name("Newest")
    editor = start()
    editor.open(copies[1])
    assert editor.names[3:] == ["Newest"] and not editor.asks
    assert editor.service.state is LinkState.UP_TO_DATE


def test_undo_is_an_edit(
    start: Callable[[], _Editor], copies: tuple[Path, Path]
) -> None:
    editor = start()
    editor.open(copies[1])
    assert editor.project.undo()
    editor.settle()
    assert editor.names == ["New", "Old"] and not editor.asks
    editor = start()
    editor.open(copies[1])
    assert editor.names[2:] == ["Old"] and not editor.asks


def test_a_project_that_was_never_changed(
    tmp_path: Path, start: Callable[[], _Editor]
) -> None:
    path = tmp_path / "p.xknx"
    editor = start()
    editor.project.new(path)
    editor.settle()
    assert editor.service.opened_last_modified == ""
    assert editor.service.send_now()
    editor.settle()
    editor = start()
    editor.open(path)
    assert len(editor.names) == 2 and not editor.asks
    # The empty project is the older copy of what became of it.
    editor.project.close()
    copy = tmp_path / "copy.xknx"
    shutil.copy(path, copy)
    # Its first change is not sent yet when the editor ends.
    editor.project.open(path)
    editor.project.set_project_name("House")
    editor = start()
    editor.open(path)
    assert editor.names[-1] == "House" and not editor.asks
    editor.open(copy)
    assert editor.names[-1] == "House" and editor.asks


def test_a_clock_set_back_makes_no_older_copy(
    start: Callable[[], _Editor], copies: tuple[Path, Path], changes: list[int]
) -> None:
    editor = start()
    editor.open(copies[1])
    changes[0] = 0
    editor.rename("Newer")
    assert editor.names == ["New", "Newer"] and not editor.asks
    editor = start()
    editor.open(copies[1])
    assert editor.names[2:] == ["Newer"] and not editor.asks


def test_a_newer_version_that_arrives_while_the_project_is_built(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    editor = start()
    editor.open(copies[1])
    workers: list[Callable[[], None]] = []
    cast("Any", editor.service)._start_worker = workers.append
    editor.project.set_project_name("Edited here")
    editor.settle()
    assert editor.service.state is LinkState.BUILDING
    assert home_assistant.held is not None
    home_assistant.held = {
        **home_assistant.held,
        "last_modified": "2026-05-01T11:00:00Z",
    }
    home_assistant.report()
    editor.service.poll()
    workers.pop()()
    editor.settle()
    assert editor.names == ["New"]
    assert editor.service.state is LinkState.OLDER_COPY and editor.asks


# -- a project an earlier version of the editor sent, with the time it sent it ------------------


def _sent_by_an_earlier_version(home_assistant: _HomeAssistant, time: str) -> None:
    assert home_assistant.held is not None
    home_assistant.held["last_modified"] = f"2026-05-01T{time}+00:00"


def test_an_earlier_version_did_not_tell_the_age(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    # Sent after the last change of both copies.
    _sent_by_an_earlier_version(home_assistant, "10:30:00")
    for path in copies:
        editor = start()
        editor.open(path)
        assert editor.names == [] and editor.asks
        assert not editor.service.older_for_certain
    # Asked once: it is sent with the time of its last change.
    assert editor.service.send_now()
    editor.settle()
    editor = start()
    editor.open(copies[1])
    assert editor.names == ["New", "New"] and not editor.asks


def test_a_project_changed_after_an_earlier_version_sent_it(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    # "Old" was changed in the first minute, "New" in the second.
    _sent_by_an_earlier_version(home_assistant, "10:01:30")
    editor = start()
    editor.open(copies[1])
    assert editor.names == ["New"] and not editor.asks


def test_a_project_sent_by_an_earlier_version_the_moment_it_was_changed(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
) -> None:
    # It may have been changed again since, which that time does not tell.
    _sent_by_an_earlier_version(home_assistant, "10:02:00.5")
    editor = start()
    editor.open(copies[1])
    assert editor.names == [] and editor.asks


@pytest.mark.parametrize("held", ["yesterday", "yesterdayZ", 5, ["x"], {}])
def test_a_time_that_cannot_be_read_asks(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
    held: object,
) -> None:
    assert home_assistant.held is not None
    home_assistant.held["last_modified"] = held
    editor = start()
    editor.open(copies[1])
    assert editor.names == [] and editor.asks
    assert not editor.service.older_for_certain


@pytest.mark.parametrize("time", ["2026-05-01T10:01:00+02:00", "long ago"])
def test_the_same_time_is_the_same_version_however_it_is_written(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    time: str,
) -> None:
    # As a project imported from another program can have it.
    monkeypatch.setattr(modified, "project_timestamp", lambda _moment=None: time)
    editor = start()
    editor.open(copies[1])
    editor.rename("Imported")
    assert home_assistant.held is not None
    assert home_assistant.held["last_modified"] == time
    editor = start()
    editor.open(copies[1])
    assert editor.names == ["New", "Imported", "Imported"] and not editor.asks


# -- the window ---------------------------------------------------------------------------------


@pytest.fixture
def screen(
    start: Callable[[], _Editor],
    copies: tuple[Path, Path],
    home_assistant: _HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Screen]:
    editor = start()
    monkeypatch.setattr(plugin_module, "_host_link", lambda: home_assistant)
    api = SimpleNamespace(
        log=LogService(),
        notify=lambda _text: None,
        connection=SimpleNamespace(xknx=None),
    )
    plugin = HomeAssistantPlugin(cast("Any", api), editor.project)
    cast("Any", plugin)._service = editor.service
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        shown = Screen(monkeypatch, plugin)
        editor.project.open(copies[0])
        yield shown
    finally:
        imgui.destroy_context(context)


def _texts(screen: Screen) -> str:
    screen.frames(2)
    return "\n".join(screen.texts)


def test_the_window_asks_before_the_newer_version_is_replaced(
    screen: Screen, home_assistant: _HomeAssistant
) -> None:
    service = screen.plugin.service
    assert screen.dialog() == "home_assistant_question"
    shown = _texts(screen)
    times = [
        plugin_module._time(stamp)  # pyright: ignore[reportPrivateUsage]
        for stamp in (service.held_last_modified, service.opened_last_modified)
    ]
    assert times[0] != times[1]
    assert S.QUESTION_OLDER.format(name="Old", held=times[0], opened=times[1]) in shown
    assert S.QUESTION_OLDER_NOT_NOW in shown
    screen.click(S.BTN_REPLACE)
    screen.frames(5)
    assert [info["name"] for info in home_assistant.taken] == ["Old"]
    assert screen.dialog() is None


def test_not_now_keeps_the_newer_version_and_the_menu_asks_again(
    screen: Screen, home_assistant: _HomeAssistant
) -> None:
    screen.click(S.BTN_NOT_NOW)
    assert screen.dialog() is None
    status: list[tuple[str, str]] = []
    imgui.new_frame()
    screen.plugin.render_status(
        lambda text, _color, *, tooltip: status.append((text, tooltip))
    )
    imgui.end_frame()
    assert status == [(S.STATUS_OLDER_COPY, S.DETAIL_OLDER_COPY)]
    # The menu asks before it sends.
    screen.choose_in_menu(S.MENU_UPDATE_NOW)
    assert screen.dialog() == "home_assistant_question"
    assert home_assistant.taken == []
    screen.click(S.BTN_REPLACE)
    screen.frames(5)
    assert [info["name"] for info in home_assistant.taken] == ["Old"]


@pytest.mark.parametrize("answer", ["send_now", "decline"])
def test_the_window_closes_when_the_question_is_answered_elsewhere(
    screen: Screen, answer: str
) -> None:
    assert screen.dialog() == "home_assistant_question"
    getattr(screen.plugin.service, answer)()
    screen.frames(5)
    assert screen.dialog() is None


def test_the_window_stays_while_the_connection_is_lost(
    screen: Screen, home_assistant: _HomeAssistant
) -> None:
    assert screen.dialog() == "home_assistant_question"
    home_assistant.generation += 1
    screen.frames(5)
    assert screen.dialog() == "home_assistant_question"
    home_assistant.restart()
    screen.frames(5)
    screen.click(S.BTN_NOT_NOW)
    assert screen.dialog() is None and home_assistant.taken == []


def test_the_window_tells_when_the_age_is_not_known(
    screen: Screen, home_assistant: _HomeAssistant
) -> None:
    _sent_by_an_earlier_version(home_assistant, "10:30:00")
    home_assistant.report()
    screen.frames(10)
    service = screen.plugin.service
    held, opened = (
        plugin_module._time(stamp)  # pyright: ignore[reportPrivateUsage]
        for stamp in (service.held_last_modified, service.opened_last_modified)
    )
    assert screen.dialog() == "home_assistant_question"
    assert S.QUESTION_MAYBE_OLDER.format(
        name="Old", held=held, opened=opened
    ) in _texts(screen)


def test_the_window_asks_again_for_another_version(
    screen: Screen, home_assistant: _HomeAssistant
) -> None:
    screen.click(S.BTN_NOT_NOW)
    assert screen.dialog() is None
    assert home_assistant.held is not None
    home_assistant.held["last_modified"] = "2026-05-01T11:00:00Z"
    home_assistant.report()
    screen.frames(10)
    assert screen.dialog() == "home_assistant_question"
