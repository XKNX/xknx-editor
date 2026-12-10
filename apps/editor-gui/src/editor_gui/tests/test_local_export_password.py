"""The staged archive and local signer use the same project password."""

import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from editor_gui.main import KnxGuiApp
from xknxeditor.proj import EtsExportError


@pytest.mark.parametrize("password", [None, "", "project-password"])
@pytest.mark.parametrize("fails", [False, True])
def test_local_export_forwards_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, password: str | None, fails: bool
) -> None:
    with closing(sqlite3.connect(tmp_path / "project.xknx")) as connection:
        connection.execute("CREATE TABLE source (value TEXT)")
    service = SimpleNamespace(
        working_path=tmp_path / "project.xknx",
        project_password=password,
        program_refs=lambda: {},
        module_arguments=lambda: {},
        group_object_trees=lambda: {},
    )
    app = SimpleNamespace(
        _project_service=service,
        _catalog_service=SimpleNamespace(io_lock=threading.RLock()),
        _myknx_thread=None,
        _export_remove_unused=False,
        _export_schema="23",
        _ets_is5=False,
        _log=Mock(),
        _begin_progress=Mock(),
        set_progress=Mock(),
        _show_ets_result=Mock(),
        _show_export_failure=Mock(),
    )
    stage = Mock(return_value=SimpleNamespace(missing_references=[]))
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
    monkeypatch.setattr("editor_gui.main.export_knxproj", stage)
    monkeypatch.setattr("editor_gui.main.ets_local_sign", signer)
    dest = str(tmp_path / "export.knxproj")

    KnxGuiApp._do_export_via_ets(app, dest, accept_untested=True)  # type: ignore[arg-type]
    assert app._myknx_thread is not None
    app._myknx_thread.join(timeout=10)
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
