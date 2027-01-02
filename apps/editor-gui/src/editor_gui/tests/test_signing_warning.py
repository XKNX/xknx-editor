"""A placeholder signing key defers the .knxproj export behind a one-time warning."""

import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import NoDevices, patch_app_global, stub_app


def _app(*, acknowledged: bool) -> SimpleNamespace:
    service = SimpleNamespace(
        program_refs=Mock(return_value={}),
        product_refs=set,
        capture_model_snapshot=NoDevices,
        unloaded_devices=[],
        couplers_needing_download=frozenset,
        project_password=None,
        download_generation=1,
    )
    return stub_app(
        _project_service=service,
        _catalog_service=SimpleNamespace(io_lock=threading.RLock()),
        _log=Mock(),
        _show_export_failure=Mock(),
        _myknx_thread=None,
        _export_remove_unused=False,
        _export_schema="23",
        _export_for_editor=False,
        _signing_warning_acknowledged=acknowledged,
        _signing_warning_pending=None,
    )


def test_placeholder_key_defers_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: True)
    app = _app(acknowledged=False)
    dest = str(tmp_path / "export.knxproj")

    KnxGuiApp._do_export_knxproj(app, dest, 1, leave_out=["M-0001"])  # type: ignore[arg-type]

    # Deferred before any export work: the call is remembered, which opens the warning. Also what
    # to leave out, as the file would have it otherwise.
    assert app._signing_warning_pending == (dest, 1, None, ["M-0001"])
    app._project_service.program_refs.assert_not_called()


def test_acknowledged_warning_lets_export_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: True)
    app = _app(acknowledged=True)
    # Stop right after the gate so the worker setup is not exercised here.
    app._project_service.program_refs = Mock(side_effect=RuntimeError("past gate"))

    dest = str(tmp_path / "export.knxproj")
    KnxGuiApp._do_export_knxproj(app, dest, 1)  # type: ignore[arg-type]
    app._project_service.program_refs.assert_called_once()
    app._show_export_failure.assert_called_once_with(dest, "past gate")
    assert app._signing_warning_pending is None


def test_valid_key_does_not_warn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    app = _app(acknowledged=False)
    app._project_service.program_refs = Mock(side_effect=RuntimeError("past gate"))

    dest = str(tmp_path / "export.knxproj")
    KnxGuiApp._do_export_knxproj(app, dest, 1)  # type: ignore[arg-type]
    app._project_service.program_refs.assert_called_once()
    app._show_export_failure.assert_called_once_with(dest, "past gate")
    assert app._signing_warning_pending is None
