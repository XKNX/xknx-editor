"""Local export stages the project for the selected ETS version."""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.export_snapshot import ExportSnapshot
from xknxeditor.proj import EtsExportError
from xknxeditor.proj.core.import_notes import MULTI_SEGMENT, ImportLoss


@pytest.mark.parametrize("password", [None, "project-password"])
@pytest.mark.parametrize("change_after_staging", [False, True])
@pytest.mark.parametrize("ets6", [False, True])
@pytest.mark.parametrize("fails", [False, True])
async def test_local_export_forwards_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    password: str | None,
    change_after_staging: bool,
    ets6: bool,
    fails: bool,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    if password:
        project.set_project_password(password)
    run_locked = ctx.run_locked

    def stage_then_change(fn: Callable[[], Any], *, timeout: float) -> Any:
        result = run_locked(fn, timeout=timeout)
        if change_after_staging and isinstance(result, ExportSnapshot):
            project.set_project_password("changed-password")
        return result

    monkeypatch.setattr(ctx, "run_locked", stage_then_change)
    stage = Mock(
        return_value=SimpleNamespace(
            missing_references=[],
            missing_products=[],
            unverifiable_files=[],
            cleaned_texts=[],
            import_notes=[] if ets6 else [ImportLoss(MULTI_SEGMENT, 2)],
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
        if ets6
        else "No signing licence was found. ETS 5 needs a licensed physical dongle."
    )
    if fails:
        signer.side_effect = EtsExportError(message)
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: ets6)
    monkeypatch.setattr("xknxeditor.proj.ets5_local_available", lambda: True)
    monkeypatch.setattr(
        "xknxeditor.proj.ets_local_sign" if ets6 else "xknxeditor.proj.ets5_local_sign",
        signer,
    )
    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", stage)
    dest = str(tmp_path / "export.knxproj")
    try:
        async with Client(build_server(ctx)) as client:
            if fails:
                error = await client.call_tool(
                    "project_export_via_ets", {"dest": dest}, raise_on_error=False
                )
                assert error.is_error
                assert message in str(error.content[0])
            else:
                result = await _data(client, "project_export_via_ets", dest=dest)
                assert result["status"] == "exported"
                notes = result.get("import_notes", [])
                assert [(note["code"], note["count"]) for note in notes] == (
                    [] if ets6 else [("multi_segment", 2)]
                )
        stage.assert_called_once()
        signer.assert_called_once()
        assert stage.call_args.kwargs["schema"] == ("23" if ets6 else "20")
        assert stage.call_args.kwargs["password"] == password
        assert signer.call_args.kwargs["password"] == password
        assert signer.call_args.args == (stage.call_args.args[1], dest)
        assert not stage.call_args.args[1].exists()
    finally:
        project.close()
