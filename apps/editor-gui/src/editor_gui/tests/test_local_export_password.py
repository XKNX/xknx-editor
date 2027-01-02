"""The staged archive and local signer use the same project password."""

import shutil
import sqlite3
import threading
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import NoDevices, patch_app_global, stub_app
from xknxeditor.app import export_snapshot
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.import_note_texts import note_text
from xknxeditor.proj import EtsExportError
from xknxeditor.proj.core.import_notes import MULTI_SEGMENT, ImportLoss


@pytest.mark.parametrize("password", [None, "", "project-password"])
@pytest.mark.parametrize("fails", [False, True])
def test_local_export_forwards_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, password: str | None, fails: bool
) -> None:
    with closing(sqlite3.connect(tmp_path / "project.xknx")) as connection:
        connection.execute("CREATE TABLE source (value TEXT)")
    service = SimpleNamespace(
        copy_to=partial(shutil.copyfile, tmp_path / "project.xknx"),
        download_generation=1,
        project_password=password,
        program_refs=lambda: {},
        product_refs=set,
        capture_model_snapshot=NoDevices,
        unloaded_devices=[],
        couplers_needing_download=frozenset,
    )
    app = stub_app(
        _project_service=service,
        _catalog_service=SimpleNamespace(io_lock=threading.RLock()),
        _myknx_thread=None,
        _ui_executor=MainThreadExecutor(),
        _export_remove_unused=False,
        _export_schema="23",
        _export_for_editor=False,
        _ets_is5=False,
        _log=Mock(),
        _begin_progress=Mock(),
        set_progress=Mock(),
        _show_ets_result=Mock(),
        _show_export_failure=Mock(),
    )
    stage = Mock(
        return_value=SimpleNamespace(
            missing_references=[],
            missing_products=[],
            unverifiable_files=[],
            cleaned_texts=[],
            import_notes=[ImportLoss(MULTI_SEGMENT, 2)],
        )
    )
    signer = Mock(
        return_value=SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )
    )
    message = (
        "The saved MyKNX session could not restore a signing licence without interaction. "
        "Start ETS, sign in to MyKNX, close ETS, then try again."
    )
    if fails:
        signer.side_effect = EtsExportError(message)
    monkeypatch.setattr(export_snapshot, "export_knxproj", stage)
    patch_app_global(monkeypatch, "ets_local_sign", signer)
    dest = str(tmp_path / "export.knxproj")

    KnxGuiApp._do_export_via_ets(app, dest, 1, accept_untested=True)  # type: ignore[arg-type]
    assert app._myknx_thread is not None
    app._myknx_thread.join(timeout=60)
    assert not app._myknx_thread.is_alive()

    stage.assert_called_once()
    signer.assert_called_once()
    assert stage.call_args.kwargs["password"] == password
    assert signer.call_args.kwargs["password"] == (password or None)
    assert signer.call_args.args == (stage.call_args.args[1], dest)
    assert not stage.call_args.args[1].exists()
    if fails:
        app._show_export_failure.assert_called_once_with(dest, message)
        app._show_ets_result.assert_not_called()
    else:
        app._show_export_failure.assert_not_called()
        app._show_ets_result.assert_called_once()
        (shown,) = app._show_ets_result.call_args.args
        assert shown.endswith(f"\n\n- {note_text(ImportLoss(MULTI_SEGMENT, 2))}")


def test_a_failed_local_export_names_the_files_without_a_reliable_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(sqlite3.connect(tmp_path / "project.xknx")) as connection:
        connection.execute("CREATE TABLE source (value TEXT)")
    app = stub_app(
        _project_service=SimpleNamespace(
            copy_to=partial(shutil.copyfile, tmp_path / "project.xknx"),
            download_generation=1,
            project_password=None,
            program_refs=lambda: {},
            product_refs=set,
            capture_model_snapshot=NoDevices,
            unloaded_devices=[],
            couplers_needing_download=frozenset,
        ),
        _catalog_service=SimpleNamespace(io_lock=threading.RLock()),
        _myknx_thread=None,
        _ui_executor=MainThreadExecutor(),
        _export_remove_unused=False,
        _export_schema="23",
        _export_for_editor=False,
        _ets_is5=False,
        _log=Mock(),
        _begin_progress=Mock(),
        set_progress=Mock(),
        _show_ets_result=Mock(),
        _show_export_failure=Mock(),
    )
    monkeypatch.setattr(
        export_snapshot,
        "export_knxproj",
        Mock(
            return_value=SimpleNamespace(
                missing_references=[],
                missing_products=[],
                unverifiable_files=["P-1/UserFiles/план.pdf"],
            )
        ),
    )
    patch_app_global(
        monkeypatch, "ets_local_sign", Mock(side_effect=EtsExportError("refused"))
    )

    KnxGuiApp._do_export_via_ets(
        app,  # type: ignore[arg-type]
        str(tmp_path / "export.knxproj"),
        1,
        accept_untested=True,
    )
    assert app._myknx_thread is not None
    app._myknx_thread.join(timeout=60)

    _dest, reason = app._show_export_failure.call_args.args
    assert reason.startswith("refused")
    assert S.EXPORT_SUMMARY_UNSIGNED in reason
    assert "P-1/UserFiles/план.pdf" in reason
