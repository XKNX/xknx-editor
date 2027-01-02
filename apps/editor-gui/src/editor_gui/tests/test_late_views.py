"""After an edit the views that only tell something about the project follow one after the other,
one in each frame, and show what they showed until then."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.dpt import DPTBinary

from editor_gui import file_dialogs
from editor_gui.app.frame import FrameMixin
from editor_gui.late_views import LateViews
from editor_gui.plugins.cockpit.plugin import CockpitPlugin
from editor_gui.plugins.cockpit.service import CockpitService
from editor_gui.plugins.health import HealthPlugin
from editor_gui.plugins.monitor import MonitorPlugin
from editor_gui.plugins.monitor import plugin as monitor_plugin
from editor_gui.plugins.project.tests.application_change_support import _setup
from editor_gui.widgets import dpt_value, type_choice
from xknxeditor.app import settings
from xknxeditor.app.plugins.base import API_VERSION, PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.health.service import HealthService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.runtime.wiring import build_monitor

# pyright: reportPrivateUsage=false


class _Frames:
    def __init__(self) -> None:
        self.frame = 0
        self.time = 0.0
        self.revision = 0
        self.woken = 0
        self.late = LateViews(
            lambda: self.revision,
            self.wake,
            frame=lambda: self.frame,
            now=lambda: self.time,
        )

    def wake(self) -> None:
        self.woken += 1

    def draw(self, waiting: list[str], *, edit: bool = False) -> list[str]:
        """The views made anew in the next frame, of those ``waiting``."""
        self.frame += 1
        self.time += 1 / 60
        self.revision += edit
        made = [view for view in list(waiting) if self.late.turn(view)]
        for view in made:
            waiting.remove(view)
        return made


def test_the_frame_of_an_edit_makes_none_and_each_after_it_one() -> None:
    frames = _Frames()
    waiting = ["monitor", "health", "status"]
    assert frames.draw(waiting, edit=True) == []
    assert frames.draw(waiting) == ["monitor"]
    assert frames.draw(waiting) == ["health"]
    assert frames.draw(waiting) == ["status"]
    # The next frame is drawn at once while a view waits.
    assert frames.woken == 3 + 2 + 1


def test_a_view_that_changes_without_an_edit_follows_at_once() -> None:
    frames = _Frames()
    frames.draw([], edit=True)
    frames.draw(["a", "b"])
    assert frames.draw(["a"]) == ["a"]


@pytest.mark.parametrize("every", [1, 2])
def test_while_one_edit_follows_the_other_every_view_has_its_turn(every: int) -> None:
    frames = _Frames()
    views = ["monitor", "health", "overview", "status"]
    turns: Counter[str] = Counter()
    for number in range(600):
        # All of them are behind again after each edit.
        made = frames.draw(views.copy(), edit=number % every == 0)
        assert len(made) <= 1
        turns.update(made)
    assert set(turns) == set(views) and max(turns.values()) - min(turns.values()) <= 1


def test_a_slow_frame_of_an_edit_still_makes_none() -> None:
    frames = _Frames()
    frames.frame, frames.revision = 1, 1
    assert not frames.late.turn("monitor")
    frames.time += 2.0  # the trees and the editor take this long
    assert not frames.late.turn("health") and not frames.late.turn("monitor")


def test_a_view_that_is_not_shown_any_more_waits_no_longer() -> None:
    frames = _Frames()
    waiting = ["monitor", "health"]
    assert frames.draw(waiting, edit=True) == []
    # The tab of the one next in turn is hidden.
    assert frames.draw(["health"]) + frames.draw(["health"]) == ["health"]
    frames.draw(["monitor"], edit=True)
    frames.frame, frames.time = 9999, 3600.0
    assert frames.draw(["monitor"], edit=True) == []


class _Window:
    """Health, the Device Overview and the Group Monitor side by side, as in the app."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder = folder
        catalog, self.project, _ = _setup(folder)
        self.device = self.project.devices[0].node_id
        self.ga = self.project.create_group_address("1/1/1", "Light", "1.001")
        project = self.project
        self.connection = ConnectionService()
        api = PluginAPI(API_VERSION, project, catalog, self.connection, LogService())
        api.late_view = LateViews(lambda: (project.generation, project.revision)).turn
        self.health = HealthPlugin(api)
        self.overview = CockpitPlugin(api)
        self.monitor = MonitorPlugin(api, *build_monitor(api))
        # What is made anew, counted in each frame.
        self.made: Counter[str] = Counter()

        def counted(owner: Any, name: str, view: str) -> None:
            real: Callable[..., Any] = getattr(owner, name)

            def call(*args: Any, **kwargs: Any) -> Any:
                self.made[view] += 1
                return real(*args, **kwargs)

            monkeypatch.setattr(owner, name, call)

        counted(HealthService, "snapshot", "health")
        counted(CockpitService, "_build", "overview")
        counted(monitor_plugin, "build_index", "monitor")

    def frame(self) -> Counter[str]:
        """Draw a frame; what was made anew in it."""
        self.made.clear()
        imgui.new_frame()
        for plugin in (self.health, self.overview, self.monitor):
            imgui.begin(plugin.name)
            plugin.panels[0].render()
            imgui.end()
        imgui.end_frame()
        return +self.made

    def link_receiver(self) -> None:
        """Link a group object that only receives: the group address then has no known source of
        its value, which Health tells."""
        assert self.ga is not None
        receiver = next(
            co
            for co in self.project.devices[0].get_visible_com_objects()
            if not co.flags.transmit and co.db_id is not None
        )
        assert self.project.link_com_object_to_ga(receiver.db_id, self.ga) is not None

    def shown(self) -> tuple[bool, str, str]:
        """Whether Health misses a value source of the group address, and the names the Device
        Overview and the monitor show."""
        findings = self.health.service._cache or []
        (row,) = self.overview._service._cache or []
        entry = self.monitor._index.group_addresses.get(0x0901)
        return (
            any(f.ga_id == self.ga for f in findings),
            row.name,
            entry.name if entry is not None else "",
        )


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    for module in (settings, persistence):
        monkeypatch.setattr(module, "config_dir", lambda: tmp_path)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _Window(tmp_path, monkeypatch)
    # Opened, all of them are made at once.
    assert made.frame().total() == 3
    assert made.frame().total() == 0
    yield made
    made.project.close()
    imgui.destroy_context(context)


def test_no_frame_after_an_edit_makes_more_than_one_view(window: _Window) -> None:
    project = window.project
    assert window.ga is not None
    window.link_receiver()
    for _ in range(5):
        window.frame()
    before = window.shown()
    assert before[0]
    project.set_device_name(window.device, before[1], "Renamed")
    project.rename_group_address(window.ga, "Lamp")
    project.set_group_address_written_by_another_program(window.ga, True)
    assert window.frame().total() == 0
    assert window.shown() == before
    frames = [window.frame() for _ in range(5)]
    assert [made.total() for made in frames] == [1, 1, 1, 0, 0]
    assert set[str]().union(*frames) == {"health", "overview", "monitor"}
    assert window.shown() == (False, "Renamed", "Lamp")


def test_what_is_done_with_the_list_of_health_rests_on_the_project_as_it_is(
    window: _Window, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, panel = window.project, window.health._panel
    assert window.ga is not None
    window.link_receiver()
    for _ in range(5):
        window.frame()
    project.remove_group_address(window.ga)
    # The new one has the id of the old one, as another program with the project open can give it:
    # this one gives it to no other.
    project._svc._state(project.pid).store.highest_removed_address = 0
    assert project.create_group_address("1/1/2", "Other", "1.001") == window.ga
    window.frame()
    assert window.shown()[0]
    panel._on_mark_written([window.ga])
    (other,) = project.group_addresses
    assert not other.has_another_program_sender

    file = tmp_path / "health.csv"
    chosen = SimpleNamespace(ready=lambda: True, result=lambda: str(file))
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_args: chosen)
    real = imgui.button
    monkeypatch.setattr(
        imgui, "button", lambda text, *a: real(text, *a) or "health_export" in text
    )
    window.frame()
    window.frame()
    written = file.read_text("utf-8-sig")
    assert written and "1/1/1" not in written


def test_a_copy_and_the_command_bar_have_the_current_names_and_types(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, panel = window.project, window.monitor._panel
    assert window.ga is not None
    view = panel._views[MonitorKind.GROUP]
    project.rename_group_address(window.ga, "Lamp")
    project.set_group_address_dpt(window.ga, "DPST-5-10")
    window.frame()
    assert view._last_index.group_addresses[0x0901].name == "Light"
    assert view._get_current_index().group_addresses[0x0901].name == "Lamp"

    project.set_group_address_dpt(window.ga, "DPST-5-1")
    filled: list[object] = []
    monkeypatch.setattr(
        panel._cmd_value, "set_payload", lambda dpt, *_args: filled.append(dpt)
    )
    telegram = SimpleNamespace(
        frame=SimpleNamespace(group_value=True, destination=0x0901, value_payload=1)
    )
    monkeypatch.setattr(view, "focused", telegram)
    window.frame()
    assert filled == ["DPST-5-1"]


def test_the_numbers_in_the_status_bar_are_read_in_one_hold(window: _Window) -> None:
    project = window.project
    held = [False]

    @contextmanager
    def reading() -> Iterator[bool]:
        yield not held[0]

    counted = SimpleNamespace(
        generation=1,
        revision=1,
        reading=reading,
        devices=project.devices,
        group_addresses=project.group_addresses,
    )
    app: Any = SimpleNamespace(
        _project_service=counted,
        _counts=(None, (0, 0)),
        _late_views=SimpleNamespace(turn=lambda _view: True),
    )
    count = cast(Any, FrameMixin)._project_counts
    assert count(app) == (1, 1)
    # A task holds the project: its reads are empty placeholders.
    held[0], counted.revision, counted.devices = True, 2, []
    count(app)
    held[0], counted.devices = False, project.devices
    assert count(app) == (1, 1)


def test_another_project_never_shows_what_the_one_before_did(window: _Window) -> None:
    project = window.project
    project.save_as(window.folder / "B.xknx")
    project.set_device_name(window.device, window.shown()[1], "In B")
    for _ in range(5):
        window.frame()
    assert window.shown()[1] == "In B"
    project.open(window.folder / "p.xknx")
    # In the first frame, without waiting for a turn.
    window.frame()
    assert window.shown()[1] != "In B"
    project.close()
    window.frame()
    assert window.monitor._index.devices == {}


def test_a_value_is_not_sent_with_the_type_of_before(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The monitor can be some frames behind an edit; its Write button is not."""
    panel, service = window.monitor._panel, window.monitor.service
    sent: list[object] = []
    monkeypatch.setattr(service, "can_send", lambda: True)
    monkeypatch.setattr(service, "send_payload", lambda *args: sent.append(args))
    panel._cmd_address = "1/1/1"
    window.frame()
    monkeypatch.setattr(panel._cmd_value, "can_write", lambda *_args: True)
    monkeypatch.setattr(panel._cmd_value, "payload", lambda: "value")
    real = imgui.button
    monkeypatch.setattr(
        imgui, "button", lambda text, *a: real(text, *a) or "mon_cmd_write" in text
    )
    window.frame()
    assert len(sent) == 1
    assert window.ga is not None
    window.project.set_group_address_dpt(window.ga, "DPST-9-1")
    window.frame()
    assert len(sent) == 1


def test_a_value_is_not_sent_with_the_chosen_type_once_the_project_has_one(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also in the frames in which the monitor does not show the type of the project yet. The
    chosen type itself never reaches the project."""
    project, panel = window.project, window.monitor._panel
    service = window.monitor.service
    sent: list[tuple[str, object]] = []
    monkeypatch.setattr(service, "can_send", lambda: True)
    monkeypatch.setattr(service, "send_payload", lambda *args: sent.append(args))
    ga = project.create_group_address("1/1/2", "Untyped")
    assert ga is not None
    revision, undoable = project.revision, project.can_undo()
    panel._cmd_address = "1/1/2"
    for _ in range(5):
        window.frame()
    picked = ["DPST-1-1"]
    monkeypatch.setattr(
        type_choice,
        "dpt_combo",
        lambda _id, token, *_: (True, picked.pop()) if picked else (False, token),
    )
    window.frame()
    real = imgui.button
    monkeypatch.setattr(
        imgui, "button", lambda text, *a: real(text, *a) or "mon_cmd_write" in text
    )
    window.frame()
    assert sent == [("1/1/2", DPTBinary(0))]
    # Nothing to undo, and no type.
    assert (project.revision, project.can_undo()) == (revision, undoable)
    entry = project.get_group_address(ga)
    assert entry is not None and not entry.datapoint_type

    project.set_group_address_dpt(ga, "DPST-9-1")
    window.frame()
    assert len(sent) == 1
    # The type of the project is shown: its value has to be entered first.
    for _ in range(5):
        window.frame()
    assert panel._cmd_type.of(0x0902) == "DPST-1-1"
    assert isinstance(panel._cmd_value._editor, dpt_value._Number)
    assert len(sent) == 1


def test_another_project_drops_the_type_chosen_in_the_monitor(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, panel = window.project, window.monitor._panel
    assert project.create_group_address("1/1/2", "Untyped") is not None
    panel._cmd_address = "1/1/2"
    for _ in range(5):
        window.frame()
    picked = ["DPST-1-1"]
    monkeypatch.setattr(
        type_choice,
        "dpt_combo",
        lambda _id, token, *_: (True, picked.pop()) if picked else (False, token),
    )
    window.frame()
    window.frame()
    assert panel._cmd_type.of(0x0902) == "DPST-1-1"
    # The same file again counts as another project: it may have been changed meanwhile.
    project.open(window.folder / "p.xknx")
    window.frame()
    assert panel._cmd_type.of(0x0902) is None
