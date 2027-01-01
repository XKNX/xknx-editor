"""Export Without These Devices in the window after a .knxproj export for an older ETS: the file
lacks the devices that ETS cannot read, and the open project stays as it is."""

from __future__ import annotations

import zipfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import _App
from xknxeditor.app import export_snapshot
from xknxeditor.app.plugins.project.tests.newer_product_support import (
    NEW,
    NEW_NAME,
    newer_product_project,
)
from xknxeditor.proj import ExportCancelled, MyKnxError
from xknxeditor.proj.core.knxproj_export import export_knxproj

# pyright: reportPrivateUsage=false


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    """A project with a device whose product only exists for project/23 was exported for
    project/20: the window after the export is about to open."""
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def export(*args: Any, **options: Any) -> Any:
        return export_knxproj(*args, **{**options, "fetch_master": False})

    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    made = _App(tmp_path, Clicks(monkeypatch, main))
    patch_app_global(monkeypatch, "dialog_buttons", main.dialog_buttons)
    made._show_export_failure = MagicMock()
    project = made._project_service
    project.import_knxproj(
        newer_product_project(tmp_path / "in.knxproj"), tmp_path / "p.xknx"
    )
    assert project.create_group_address("5/0/1", "Undone") is not None
    assert project.undo()
    made._do_export_knxproj(str(tmp_path / "out.knxproj"), project.download_generation)
    made.wait_for_export()
    yield made
    project.close()
    imgui.destroy_context(context)


def _state(app: _App) -> tuple[object, ...]:
    project = app._project_service
    return project.state_key, project.can_redo(), project.history(), app.devices()


def _folders(file: Path) -> set[str]:
    with zipfile.ZipFile(file) as archive:
        return {name.split("/")[0] for name in archive.namelist()}


def test_the_file_lacks_the_device_and_the_project_stays_as_it_is(
    app: _App, tmp_path: Path
) -> None:
    before = _state(app)
    assert before[1] is True
    assert NEW_NAME in app.devices()
    first = app._export_summary
    assert first is not None and first.result.schema_incompatible_products == [NEW]
    assert first.left_out == ()

    assert app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    app.wait_for_export()

    summary = app._export_summary
    assert summary is not None and summary is not first
    assert summary.result.schema_incompatible_products == []
    assert (first.result.device_count, summary.result.device_count) == (2, 1)
    assert NEW not in _folders(tmp_path / "out.knxproj")
    (label,) = summary.left_out
    assert NEW_NAME in label
    assert _state(app) == before
    # The window tells it, and offers nothing more.
    assert not app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))


def _raise(error: Exception) -> Callable[..., Any]:
    def export(*_args: Any, **_options: Any) -> Any:
        raise error

    return export


@pytest.mark.parametrize(
    "error", [ExportCancelled(), OSError("disk full"), MyKnxError("refused")]
)
def test_a_second_export_that_fails_changes_neither_the_project_nor_the_file(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    file = tmp_path / "out.knxproj"
    before, content = _state(app), file.read_bytes()
    monkeypatch.setattr(export_snapshot, "export_knxproj", _raise(error))
    assert app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    app.wait_for_export()
    assert _state(app) == before
    assert file.read_bytes() == content
    assert app._show_export_failure.called is not isinstance(error, ExportCancelled)


def test_what_was_left_out_before_stays_out_of_the_next_file(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second export can name another product: one added to the project meanwhile."""
    asked: list[list[str]] = []
    monkeypatch.setattr(
        app, "_do_export_knxproj", lambda *args: asked.append(list(args[3]))
    )
    assert app._export_summary is not None
    app._export_summary = replace(app._export_summary, leave_out=("M-00F2", NEW))
    assert app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    assert asked == [["M-00F2", NEW]]
