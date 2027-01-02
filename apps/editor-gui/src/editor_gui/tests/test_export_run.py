"""The three exports of the main window (a .knxproj, into the project store of ETS, through the
installed ETS) from their start to their end: when Cancel stops them, and what is left and told
when one fails at a step."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call
from xml.etree import ElementTree as ET

import pytest

from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.export_run_support import (
    _GUID,
    MODES,
    _App,
    _close,
    _Evaluation,
    _stored_evaluations,
    _switch,
    app,
    evaluation,
    folders,
)
from xknxeditor.app import export_snapshot, running_tasks
from xknxeditor.app.export_snapshot import ExportSnapshot
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.knxproj_export import ExportResult

# pyright: reportPrivateUsage=false

__all__ = ["app", "evaluation", "folders"]  # the fixtures


def _dest(written: Path, mode: str) -> str:
    """How the messages name where the export goes: the store, not the folder of the project."""
    return str(written.parent if mode == "store" else written)


def _cancel_at(
    app: _App, monkeypatch: pytest.MonkeyPatch, reached: Callable[[str], bool]
) -> list[str]:
    """Press Cancel as soon as the window shows a step that is ``reached``, if it has the button.
    Gives the steps shown when it was missing."""
    shown = app.set_progress
    missing: list[str] = []

    def cancel_at_step(fraction: float | None, stage: str = "") -> None:
        shown(fraction, stage)
        if not reached(stage):
            return
        if app._progress_cancel is None:
            missing.append(stage)
        else:
            app._progress_cancel()

    monkeypatch.setattr(app, "set_progress", cancel_at_step)
    return missing


def _assert_cancelled(app: _App, written: Path, folders: list[Path]) -> None:
    app._flash_toast.assert_called_once_with(S.EXPORT_CANCELLED)
    app._show_export_failure.assert_not_called()
    app._show_ets_result.assert_not_called()
    assert app.errors() == []
    assert not written.exists()
    _assert_over(app, folders)


def _assert_over(app: _App, folders: list[Path]) -> None:
    """Nothing is left of the export."""
    assert not app._progress_running
    assert running_tasks.tasks() == []
    assert not any(folder.exists() for folder in folders)


@pytest.mark.parametrize("mode", MODES)
def test_cancel_after_the_last_device_stops_the_export(
    app: _App, monkeypatch: pytest.MonkeyPatch, folders: list[Path], mode: str
) -> None:
    count = len(app._project_service.devices)
    last = S.PROGRESS_DEVICES.format(done=count, total=count)
    assert _cancel_at(app, monkeypatch, lambda stage: stage == last) == []
    written = app.export(mode)
    app.finish()

    _assert_cancelled(app, written, folders)
    path = _dest(written, mode)
    assert call("export cancelled", path=path) in app._log.info.call_args_list


def test_the_store_is_written_to_its_end_once_the_devices_are_evaluated(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = _cancel_at(app, monkeypatch, lambda stage: stage == S.EXPORT_STAGE_BUNDLE)
    written = app.export("store")
    app.finish()

    assert missing == [S.EXPORT_STAGE_BUNDLE]
    assert app.errors() == []
    assert written.exists()


def test_cancel_stops_the_export_before_the_installed_ets_starts(
    app: _App, monkeypatch: pytest.MonkeyPatch, folders: list[Path]
) -> None:
    """The ETS itself cannot be stopped: a Cancel while the file for it was written counts."""
    write = export_snapshot.export_knxproj

    def write_then_cancel(*args: Any, **options: Any) -> Any:
        result = write(*args, **options)
        assert app._progress_cancel is not None
        app._progress_cancel()
        return result

    sign = MagicMock()
    monkeypatch.setattr(export_snapshot, "export_knxproj", write_then_cancel)
    patch_app_global(monkeypatch, "ets_local_sign", sign)
    written = app.export("ets")
    app.finish()

    sign.assert_not_called()
    _assert_cancelled(app, written, folders)


def test_cancel_is_not_offered_while_the_installed_ets_runs(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered: list[bool] = []

    def sign(*_args: Any, progress: Callable[[str], None], **_options: Any) -> Any:
        progress("ETS starts")
        offered.append(app._progress_cancel is not None)
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    patch_app_global(monkeypatch, "ets_local_sign", sign)
    app.export("ets")
    app.finish()

    assert offered == [False]
    # What the ETS tells is the last step of the window.
    assert app.stages[-1] == (None, "ETS starts")
    assert app.errors() == []


def _failing_to_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ProjectService, "copy_to", MagicMock(side_effect=OSError("disk full"))
    )


def _failing_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    thread = SimpleNamespace(start=MagicMock(side_effect=RuntimeError("disk full")))
    monkeypatch.setattr(running_tasks.threading, "Thread", lambda **_: thread)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("step", "fail"),
    [("preparation", _failing_to_copy), ("start", _failing_to_start)],
)
def test_an_export_that_does_not_get_to_run_is_reported(
    app: _App,
    monkeypatch: pytest.MonkeyPatch,
    folders: list[Path],
    mode: str,
    step: str,
    fail: Callable[[pytest.MonkeyPatch], None],
) -> None:
    fail(monkeypatch)
    written = app.export(mode)

    path = _dest(written, mode)
    assert app.errors() == [
        call(f"ProjectStore export {step} failed", error="disk full", shown="dialog")
        if mode == "store"
        else call(f"export {step} failed", path=path, error="disk full")
    ]
    app._show_export_failure.assert_called_once_with(path, "disk full")
    assert app._myknx_thread is None
    assert app.stages == []
    assert not written.exists()
    _assert_over(app, folders)


def _failing_to_write(monkeypatch: pytest.MonkeyPatch) -> None:
    def write(*_args: Any, **_options: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(export_snapshot, "export_knxproj", write)
    monkeypatch.setattr(export_snapshot, "write_project_store", write)


@pytest.mark.parametrize("mode", MODES)
def test_an_export_that_fails_while_writing_is_reported(
    app: _App, monkeypatch: pytest.MonkeyPatch, folders: list[Path], mode: str
) -> None:
    _failing_to_write(monkeypatch)
    written = app.export(mode)
    app.finish()

    path = _dest(written, mode)
    error = "OSError: disk full"
    assert app.errors() == [
        call("ProjectStore export failed", error=error, shown="dialog")
        if mode == "store"
        else call("export failed", path=path, error=error, shown="dialog")
    ]
    app._show_export_failure.assert_called_once_with(path, "disk full")
    app._flash_toast.assert_not_called()
    assert not written.exists()
    _assert_over(app, folders)
    # The devices are not evaluated again by the next one.
    assert _stored_evaluations(app) == 2


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("change", [_switch, _close])
def test_a_project_that_is_not_open_any_more_is_not_exported(
    app: _App,
    monkeypatch: pytest.MonkeyPatch,
    folders: list[Path],
    mode: str,
    change: Callable[[_App], None],
) -> None:
    """The place was asked for while the project was open, another may be open by now."""
    app._warn_toast = MagicMock()
    asked_in = app._project_service.download_generation
    dest = app.folder / "late"
    change(app)
    if mode == "store":
        app._export_to_ets6_projectstore(dest, _GUID, asked_in, create_copy=False)
    elif mode == "ets":
        app._do_export_via_ets(str(dest), asked_in, accept_untested=True)
    else:
        app._do_export_knxproj(str(dest), asked_in)

    text = S.EXPORT_OTHER_PROJECT.format(path=dest)
    app._warn_toast.assert_called_once_with(text)
    app._show_export_failure.assert_not_called()
    assert app.errors() == []
    assert app._myknx_thread is None
    assert folders == []
    assert not dest.exists()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("second", MODES)
def test_a_second_export_does_not_start_while_one_runs(
    app: _App,
    evaluation: _Evaluation,
    monkeypatch: pytest.MonkeyPatch,
    folders: list[Path],
    mode: str,
    second: str,
) -> None:
    written = app.export(mode, "first")
    assert evaluation.started.wait(60)
    running = app._myknx_thread
    # Nor is the question about the missing signing key asked for it.
    app._signing_warning_acknowledged = False
    app._signing_warning_pending = None
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: True)
    ignored = app.export(second, "second")

    assert app._myknx_thread is running
    assert app._signing_warning_pending is None
    assert len(folders) == 1
    evaluation.go.set()
    app.finish()
    assert app.errors() == []
    assert written.exists()
    assert not ignored.exists()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("fails", [False, True])
def test_the_window_closes_before_the_copy_is_removed(
    app: _App, monkeypatch: pytest.MonkeyPatch, mode: str, fails: bool
) -> None:
    """Removing the copy of a large project takes a while, and nothing is left to wait for."""
    if fails:
        _failing_to_write(monkeypatch)
    seen: list[tuple[bool, bool, bool]] = []
    finish = ExportSnapshot.finish

    def look_then_finish(prepared: ExportSnapshot, *args: Any) -> None:
        told = app._show_export_failure if fails else app._log.info
        seen.append((told.called, app._progress_running, prepared.source.exists()))
        finish(prepared, *args)

    monkeypatch.setattr(ExportSnapshot, "finish", look_then_finish)
    app.export(mode)
    app.finish()
    assert seen == [(True, False, True)]


@pytest.mark.parametrize("mode", ["archive", "ets"])
def test_an_export_to_a_file_takes_the_progress_window_over(
    app: _App, evaluation: _Evaluation, mode: str
) -> None:
    """Unlike the one into the project store, which leaves it to a running task."""
    cancel = MagicMock()
    app._begin_progress("Downloading")
    app._progress_cancel = cancel
    written = app.export(mode)
    assert evaluation.started.wait(60)
    assert app._progress_text == S.EXPORT_PROGRESS_TEXT.format(name=written.name)
    assert app._progress_cancel not in (None, cancel)
    evaluation.go.set()
    app.finish()
    assert not app._progress_running


def test_a_separate_copy_in_the_store_has_an_id_and_a_name_of_its_own(
    app: _App,
) -> None:
    project = app._project_service
    first = app.export("store")
    app.finish()
    store = first.parent
    app._export_to_ets6_projectstore(
        store, _GUID, project.download_generation, create_copy=True
    )
    app.finish()

    assert app.errors() == []
    (copy,) = (f for f in store.iterdir() if f.name.startswith("P-") and f != first)

    def name(folder: Path) -> str | None:
        root = ET.fromstring((folder / "P").read_text("utf-8-sig"))
        return root.find("ProjInfo").get("Name")  # type: ignore[union-attr]

    assert name(copy) == f"{name(first)} ({S.MYKNX_DONGLE_COPY_SUFFIX})"


@pytest.mark.parametrize(
    ("missing", "incompatible", "summary"),
    [
        ([], [], True),
        ([], ["M-0001"], True),
        # The Export Failed window alone says that no ETS can import the file.
        (["M-0001_A-1"], [], False),
        (["M-0001_A-1"], ["M-0001"], True),
    ],
)
def test_the_windows_after_an_export_depend_on_what_the_file_lacks(
    app: _App,
    monkeypatch: pytest.MonkeyPatch,
    missing: list[str],
    incompatible: list[str],
    summary: bool,
) -> None:
    result = ExportResult(
        schema="23",
        missing_references=missing,
        schema_incompatible_products=incompatible,
    )
    monkeypatch.setattr(export_snapshot, "export_knxproj", lambda *_, **__: result)
    app._export_summary_requested = False
    app.export()
    app.finish()

    assert app._export_summary_requested is summary
    assert app._show_export_failure.called is bool(missing)
