"""Compact Project and Clear Cache in the window: what is shown, agreed to, refused and told."""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import cache, main
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.test_project_switch_dialogs import (
    _App,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.widgets.text_util import human_size
from xknxeditor.proj import ProjectWriteError, WriteProblem
from xknxeditor.proj.core.product_data import zip_members
from xknxeditor.proj.core.product_prune import STEP_STORE

# pyright: reportPrivateUsage=false

_M = "M-0083"


def _xml(body: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?><KNX xmlns="http://knx.org/xml/project/23">'
        f'<ManufacturerData><Manufacturer RefId="{_M}">{body}</Manufacturer>'
        "</ManufacturerData></KNX>"
    ).encode()


def _row(n: int) -> tuple[list[str], bytes]:
    """The product data of the hardware program of device ``n``."""
    hardware, product = f"{_M}_H-{n}", f"{_M}_H-{n}_P-{n}"
    return [product], zip_members(
        {
            f"{_M}/Hardware.xml": _xml(
                f'<Hardware><Hardware Id="{hardware}" Name="Hardware {n}"><Products>'
                f'<Product Id="{product}" Text="Dimmer {n}"/></Products><Hardware2Programs>'
                f'<Hardware2Program Id="{hardware}_HP-{n}"><ApplicationProgramRef '
                f'RefId="{_M}_A-{n}"/></Hardware2Program></Hardware2Programs></Hardware>'
                "</Hardware>"
            ),
            f"{_M}/{_M}_A-{n}.xml": _xml(
                "<ApplicationPrograms><ApplicationProgram "
                f'Id="{_M}_A-{n}" Name="Program {n}" ApplicationVersion="18"/>'
                "</ApplicationPrograms>"
            ),
        }
    )


class _CompactApp(_App):
    """The app with a project of the devices 1 to 3, each with product data of its own."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._compact_result = None
        self._compact_result_requested = False
        self._clear_cache_requested = False
        self._progress_cancel = None
        self.shown: list[str] = []
        project = self._project_service
        self.nodes: dict[int, int] = {}
        for n in (1, 2, 3):
            assert project.add_device(
                f"{_M}_H-{n}_P-{n}", f"{_M}_H-{n}_HP-{n}", f"device {n}", None
            )
        assert project._pid is not None
        for row in project._svc.devices(project._pid):
            assert row.product_ref_id is not None
            self.nodes[int(row.product_ref_id[-1])] = row.id
        project._svc.store_product_rows(
            project._pid, {f"{_M}_H-{n}_HP-{n}": _row(n) for n in (1, 2, 3)}
        )

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.shown.clear()
            imgui.new_frame()
            imgui.begin("Window")
            self._render_compact_modal()
            self._render_compact_result_modal()
            self._render_clear_cache_modal()
            imgui.end()
            imgui.end_frame()

    def remove(self, n: int) -> None:
        """Delete device ``n``, as the tree or an MCP client does it."""
        project = self._project_service
        assert project._pid is not None
        project._svc.remove_device(project._pid, self.nodes[n])

    @property
    def stored(self) -> set[int]:
        """The devices the project has product data for."""
        project = self._project_service
        assert project._pid is not None
        return {int(p[-1]) for p in project._svc.stored_products(project._pid)}


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_CompactApp]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _CompactApp(tmp_path, Clicks(monkeypatch, main))
    patch_app_global(monkeypatch, "dialog_buttons", main.dialog_buttons)
    # The details are shown open.
    patch_app_global(monkeypatch, "collapsing_header", lambda *_a, **_k: True)

    def recorded(real: Callable[[str], None]) -> Callable[[str], None]:
        def record(text: str) -> None:
            made.shown.append(text)
            real(text)

        return record

    for name in ("text", "text_wrapped", "text_disabled", "bullet_text"):
        monkeypatch.setattr(imgui, name, recorded(getattr(imgui, name)))
    yield made
    made._project_service.close()
    imgui.destroy_context(context)


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


def _count(app: _CompactApp, label: str) -> str:
    """The number beside ``label``."""
    return app.shown[app.shown.index(label) + 1]


def test_the_window_names_what_is_removed_and_tells_the_result(
    app: _CompactApp,
) -> None:
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    assert S.COMPACT_INTRO in app.shown
    assert S.COMPACT_WARNING in app.shown
    counts = {
        S.COMPACT_APPLICATIONS: "1",
        S.COMPACT_PRODUCTS: "1",
        # The other devices are of the same manufacturer.
        S.COMPACT_MANUFACTURERS: "0",
    }
    assert {label: _count(app, label) for label in counts} == counts
    named = app.shown[app.shown.index(f"{S.COMPACT_APPLICATIONS} (1)") :]
    assert named[:2] == [f"{S.COMPACT_APPLICATIONS} (1)", "Program 2 V1.2"]
    assert "Dimmer 2" in named
    assert not {"Dimmer 1", "Dimmer 3"} & set(named)
    assert app.stored == {1, 2, 3}

    assert app.press(S.COMPACT_CONFIRM)
    assert app.stored == {1, 3}
    app.frames()
    assert S.COMPACT_RESULT_TEXT in app.shown
    assert {label: _count(app, label) for label in counts} == counts
    size = human_size(app.file("A").stat().st_size)
    assert _count(app, S.COMPACT_SIZE_AFTER) == size
    assert app.press(S.COMPACT_CLOSE)
    app.frames()
    assert not _popup_open()


class _TaskApp(_CompactApp):
    """The app with its own background tasks behind the progress window. A task has done its work
    before the frame it was started in goes on (a small project); its thread ends then too, or
    only when the test says so (``end``)."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._progress_requested = self._progress_running = False
        self._export_failure = None
        self._export_failure_requested = False
        self.end = threading.Event()
        self.end.set()

    def _run_bg(self, text: str, fn: Callable[[], None], **options: Any) -> None:
        done = threading.Event()

        def work() -> None:
            fn()
            done.set()
            self.end.wait(20)

        KnxGuiApp._run_bg(self, text, work, **options)
        assert done.wait(20)
        if self.end.is_set() and self._bg_thread is not None:
            self._bg_thread.join(20)

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.shown.clear()
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_bg()
            self._render_progress_modal()
            self._render_export_failure_modal()
            self._render_compact_modal()
            self._render_compact_result_modal()
            imgui.end()
            imgui.end_frame()


@pytest.fixture
def task_app(
    app: _CompactApp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[_TaskApp]:
    params = SimpleNamespace(fps_idling=SimpleNamespace(fps_idle=0.0, fps_max=0.0))
    monkeypatch.setattr(
        "editor_gui.app.background.hello_imgui.get_runner_params", lambda: params
    )
    folder = tmp_path / "tasks"
    folder.mkdir()
    made = _TaskApp(folder, app.clicks)
    made.shown = app.shown  # what the fixture of ``app`` records
    yield made
    made.end.set()
    made._project_service.close()


@pytest.mark.parametrize("ending", [False, True], ids=["over", "ending"])
def test_the_result_of_a_task_over_at_once_stays(
    task_app: _TaskApp, ending: bool
) -> None:
    """The result came before the progress window had opened, which then took its place."""
    app = task_app
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    if ending:
        app.end.clear()
    assert app.press(S.COMPACT_CONFIRM)
    app.frames()
    app.end.set()
    if app._bg_thread is not None:
        app._bg_thread.join(20)
    app.frames()
    assert app.stored == {1, 3}
    assert S.COMPACT_RESULT_TEXT in app.shown
    assert app.press(S.COMPACT_CLOSE)
    app.frames()
    assert not _popup_open()


def test_an_export_that_fails_at_once_says_so(task_app: _TaskApp) -> None:
    """As for the result of Compact Project: its worker ends the progress itself."""
    app = task_app
    app._begin_progress("Exporting")
    app._show_export_failure("house.knxproj", "the disk is full")
    app._progress_running = False
    # Drawn after the dialog that started the export, in the same frame.
    imgui.new_frame()
    imgui.begin("Window")
    app._render_export_failure_modal()
    imgui.end()
    imgui.end_frame()
    app.frames()
    assert "the disk is full" in app.shown


def test_cancel_in_the_window_changes_nothing(app: _CompactApp) -> None:
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    assert app.press(S.BTN_CANCEL)
    app.frames()
    assert not _popup_open()
    assert app.stored == {1, 2, 3}


def test_nothing_to_remove_is_said(app: _CompactApp) -> None:
    app._start_compact_analysis()
    app.frames()
    assert S.COMPACT_NOTHING_UNUSED in app.shown
    assert S.COMPACT_WARNING not in app.shown
    assert app.press(S.COMPACT_CONFIRM)
    assert app.stored == {1, 2, 3}


def test_it_asks_again_when_more_would_be_removed_than_shown(app: _CompactApp) -> None:
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    app.remove(3)
    assert app.press(S.COMPACT_CONFIRM)
    assert app.stored == {1, 2, 3}
    assert app.told == [S.COMPACT_CHANGED]
    app.frames()
    assert _count(app, S.COMPACT_APPLICATIONS) == "2"
    assert app.press(S.COMPACT_CONFIRM)
    assert app.stored == {1}


def test_a_device_brought_back_since_the_preview_keeps_its_data(
    app: _CompactApp,
) -> None:
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    project = app._project_service
    assert project.undo()
    assert app.press(S.COMPACT_CONFIRM)
    assert app.stored == {1, 2, 3}
    assert "device 2" in app.devices()


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)
def test_a_write_protected_project_says_so_and_does_not_ask(app: _CompactApp) -> None:
    app._project_service.close()
    app.file("A").chmod(0o444)
    app._project_service.open(app.file("A"))
    notice = app._project_service.read_only_notice
    assert notice is not None
    app._start_compact_analysis()
    app.frames()
    assert not _popup_open()
    assert notice in app.told


def test_a_project_that_could_not_be_written_is_told_like_an_edit(
    app: _CompactApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._start_compact_analysis()
    app.frames()

    def fail(*_a: Any, **_k: Any) -> None:
        raise ProjectWriteError(WriteProblem.FULL, "not saved: the disk is full")

    monkeypatch.setattr(app._project_service, "compact", fail)
    assert app.press(S.COMPACT_CONFIRM)
    app.frames()
    assert app.told == ["not saved: the disk is full"]
    assert not _popup_open()


def test_cancel_is_offered_until_the_data_is_written(
    app: _CompactApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    offered: list[tuple[str, bool]] = []
    progress = app._compact_progress

    def record(step: str, done: int, total: int, *, applying: bool) -> None:
        progress(step, done, total, applying=applying)
        offered.append((step, app._progress_cancel is not None))

    monkeypatch.setattr(app, "_compact_progress", record)
    assert app.press(S.COMPACT_CONFIRM)
    assert offered[0][1]
    stored = [step for step, _ in offered].index(STEP_STORE)
    assert all(cancel for _, cancel in offered[:stored])
    assert not any(cancel for _, cancel in offered[stored:])
    # Nor does the button come back once the task was started.
    assert app._progress_cancel is None


def test_canceled_while_it_runs_nothing_is_removed(
    app: _CompactApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.remove(2)
    app._start_compact_analysis()
    app.frames()
    monkeypatch.setattr(
        app, "_compact_progress", lambda *_a, **_k: app._request_compact_cancel()
    )
    assert app.press(S.COMPACT_CONFIRM)
    app.frames()
    assert app.told == [S.COMPACT_CANCELLED]
    assert not _popup_open()
    assert app.stored == {1, 2, 3}
    with sqlite3.connect(app.file("A")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    db.close()


def test_without_a_project_nothing_starts(app: _CompactApp) -> None:
    app._project_service.close()
    assert not app._can_compact()
    app._start_compact_analysis()
    app.frames()
    assert not _popup_open()


# --- Clear Cache -------------------------------------------------------------------------------


@pytest.fixture
def cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "cache"
    monkeypatch.setattr(cache, "cache_dir", lambda: folder)
    (folder / "docs").mkdir(parents=True)
    (folder / "docs" / "manual.pdf").write_bytes(b"x" * 3000)
    return folder


@pytest.mark.parametrize("confirm", [True, False])
def test_clear_cache_asks_with_the_size_and_tells_what_was_freed(
    app: _CompactApp, cached: Path, confirm: bool
) -> None:
    projects = {p: p.read_bytes() for p in app.folder.glob("*.xknx*")}
    app._clear_cache_size = cache.cache_size()
    app._clear_cache_requested = True
    app.frames()
    size = human_size(3000)
    assert S.CLEAR_CACHE_TEXT.format(size=size) in app.shown
    assert app.press(S.CLEAR_CACHE_CONFIRM if confirm else S.BTN_CANCEL)
    app.frames()
    assert not _popup_open()
    assert (cached / "docs" / "manual.pdf").exists() is not confirm
    assert app.told == ([S.CLEAR_CACHE_DONE.format(size=size)] if confirm else [])
    assert {p: p.read_bytes() for p in app.folder.glob("*.xknx*")} == projects
