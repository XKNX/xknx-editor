"""MCP exports use the export format of the settings, as the GUI does."""

import io
import sqlite3
import zipfile
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui import running_tasks
from editor_gui.plugins.mcp.context import McpContext
from editor_gui.plugins.mcp.server import build_server
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.proj import EtsExportError, export_knxproj

from .test_server import _build_ctx, _data


@pytest.mark.parametrize(("chosen", "placeholder"), [("20", True), ("23", False)])
async def test_export_uses_the_export_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chosen: str, placeholder: bool
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "couplers_needing_download", lambda: frozenset({7}))
    export = Mock(
        return_value=SimpleNamespace(
            signed=True,
            placeholder_key=placeholder,
            unverifiable_folders=[],
            missing_references=[],
            schema_incompatible_products=[],
            import_notes=[],
            long_texts=[],
        )
    )
    monkeypatch.setattr("xknxeditor.proj.export_knxproj", export)
    monkeypatch.setattr(
        "editor_gui.plugins.mcp.tools.project.export_schema", lambda: chosen
    )
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client, "project_export_knxproj", dest=str(tmp_path / "out 2.0")
            )
        assert result["status"] == "exported"
        # The archive gets its extension, a dot in the name or not.
        assert result["dest"] == str(tmp_path / "out 2.0.knxproj")
        assert export.call_args.args[1] == tmp_path / "out 2.0.knxproj"
        # A file signed with the placeholder key is none ETS takes as signed.
        assert result["signed"] is not placeholder
        assert export.call_args.kwargs["schema"] == chosen
        # Couplers with an outdated filter table are exported as such, as from the menu.
        assert export.call_args.kwargs["outdated_couplers"] == {7}
    finally:
        project.close()


@pytest.mark.parametrize(
    ("version_6", "chosen", "staged"),
    [
        (True, "23", "23"),
        (True, "20", "20"),
        # version 5 only reads project/20
        (False, "23", "20"),
    ],
)
async def test_local_export_uses_the_export_format(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    version_6: bool,
    chosen: str,
    staged: str,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "couplers_needing_download", lambda: frozenset({7}))
    stage = Mock(
        return_value=SimpleNamespace(missing_references=[], unverifiable_files=[])
    )
    asked: list[str] = []

    def sign(*_args: Any, **_options: Any) -> SimpleNamespace:
        # Exiting the editor meanwhile asks first.
        asked.extend(task.label for task in running_tasks.tasks() if task.asks)
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    signer = Mock(side_effect=sign)
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: version_6)
    monkeypatch.setattr("xknxeditor.proj.ets5_local_available", lambda: True)
    monkeypatch.setattr(
        "xknxeditor.proj.ets_local_sign"
        if version_6
        else "xknxeditor.proj.ets5_local_sign",
        signer,
    )
    monkeypatch.setattr("xknxeditor.proj.export_knxproj", stage)
    monkeypatch.setattr(
        "editor_gui.plugins.mcp.tools.project.export_schema", lambda: chosen
    )
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client, "project_export_via_ets", dest=str(tmp_path / "out 2.0")
            )
        assert result["status"] == "exported"
        assert result["dest"] == str(tmp_path / "out 2.0.knxproj")
        signer.assert_called_once()
        assert stage.call_args.kwargs["schema"] == staged
        (label,) = asked
        assert "out 2.0.knxproj" in label
        assert stage.call_args.kwargs["outdated_couplers"] == {7}
    finally:
        project.close()


_NAMES = ("план.pdf", "схема.pdf")


def _attach_files_without_a_known_order(project: Any) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in (*_NAMES, "pla\u0308n.pdf"):
            archive.writestr(f"UserFiles/{name}", name)
    with closing(sqlite3.connect(project.working_path)) as connection, connection:
        connection.execute(
            "UPDATE projects SET imported_project_files = ?", (buffer.getvalue(),)
        )


async def test_export_names_files_without_a_reliable_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    _attach_files_without_a_known_order(project)
    # no download of the master data
    export = partial(_export_offline, export_knxproj)
    monkeypatch.setattr("xknxeditor.proj.export_knxproj", export)
    dest = tmp_path / "out.knxproj"
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(client, "project_export_knxproj", dest=str(dest))
    finally:
        project.close()

    assert result["status"] == "exported"
    unsigned = [path.rpartition("/")[2] for path in result["unsigned_files"]]
    assert unsigned == list(_NAMES)
    assert "unsigned_files" in result["warning"]
    with zipfile.ZipFile(dest) as archive:
        assert set(result["unsigned_files"]) <= set(archive.namelist())


@pytest.mark.parametrize(("chosen", "readable"), [("20", False), ("23", True)])
async def test_export_names_devices_whose_product_data_is_too_new(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chosen: str, readable: bool
) -> None:
    """The product data of the project's device exists for project/23 only."""
    source = tmp_path / "newer.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(source, "w") as copy,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.startswith("M-"):
                data = data.replace(
                    b"knx.org/xml/project/20", b"knx.org/xml/project/23"
                )
            copy.writestr(info, data)
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(source, tmp_path / "project.xknx")
    (device,) = project.devices
    monkeypatch.setattr(
        "xknxeditor.proj.export_knxproj", partial(_export_offline, export_knxproj)
    )
    monkeypatch.setattr(
        "editor_gui.plugins.mcp.tools.project.export_schema", lambda: chosen
    )
    dest = tmp_path / "out.knxproj"
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(client, "project_export_knxproj", dest=str(dest))
    finally:
        project.close()

    assert result["status"] == "exported"
    if readable:
        assert result == {"status": "exported", "dest": str(dest), "signed": False}
        return
    (incompatible,) = result["incompatible_devices"]
    assert incompatible["node_id"] == device.node_id
    assert device.name in incompatible["name"]
    assert "newer ETS" in result["warning"]
    assert "M-0002" in result["warning"]


def _export_offline(export: Any, *args: Any, **kwargs: Any) -> Any:
    return export(*args, **{**kwargs, "fetch_master": False})


async def test_a_failed_local_export_names_files_without_a_reliable_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: True)
    monkeypatch.setattr(
        "xknxeditor.proj.ets_local_sign", Mock(side_effect=EtsExportError("refused."))
    )
    monkeypatch.setattr(
        "xknxeditor.proj.export_knxproj",
        Mock(
            return_value=SimpleNamespace(
                missing_references=[], unverifiable_files=["P-1/UserFiles/план.pdf"]
            )
        ),
    )
    try:
        async with Client(build_server(ctx)) as client:
            with pytest.raises(ToolError, match=r"refused\..*P-1/UserFiles/план\.pdf"):
                await client.call_tool(
                    "project_export_via_ets", {"dest": str(tmp_path / "out.knxproj")}
                )
    finally:
        project.close()


@pytest.mark.parametrize("version_6", [True, False])
async def test_an_export_that_lacks_product_data_is_not_handed_to_ets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version_6: bool
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(knxproj_fixture(), tmp_path / "project.xknx")
    (missing,) = _lose_product_data(ctx)
    signer = Mock(
        return_value=SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )
    )
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: version_6)
    monkeypatch.setattr("xknxeditor.proj.ets5_local_available", lambda: True)
    monkeypatch.setattr("xknxeditor.proj.ets_local_sign", signer)
    monkeypatch.setattr("xknxeditor.proj.ets5_local_sign", signer)
    monkeypatch.setattr(
        "xknxeditor.proj.export_knxproj", partial(_export_offline, export_knxproj)
    )
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "temp"))
    dest = tmp_path / "out.knxproj"
    try:
        async with Client(build_server(ctx)) as client:
            with pytest.raises(ToolError) as error:
                await client.call_tool("project_export_via_ets", {"dest": str(dest)})
    finally:
        project.close()

    assert f"hardware2program {missing}" in str(error.value)
    assert "catalog" in str(error.value)
    signer.assert_not_called()
    assert not dest.exists()
    assert list((tmp_path / "temp").iterdir()) == []


async def test_an_export_that_lacks_product_data_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(knxproj_fixture(), tmp_path / "project.xknx")
    (missing,) = _lose_product_data(ctx)
    monkeypatch.setattr(
        "xknxeditor.proj.export_knxproj", partial(_export_offline, export_knxproj)
    )
    dest = tmp_path / "out.knxproj"
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(client, "project_export_knxproj", dest=str(dest))
    finally:
        project.close()

    assert result["status"] == "incomplete"
    assert f"hardware2program {missing}" in result["warning"]
    assert dest.exists()


def _lose_product_data(ctx: McpContext) -> set[str]:
    """Take the product data of the project's devices out of the catalog and the project."""
    project = ctx.api.project
    refs = set(project.program_refs())
    for ref in refs:
        source = ctx.api.catalog.get_program_source(ref)
        if source is not None:
            Path(source[0]).unlink(missing_ok=True)
    assert project.working_path is not None
    with closing(sqlite3.connect(project.working_path)) as connection, connection:
        connection.execute("UPDATE projects SET imported_product_members = NULL")
    return refs
