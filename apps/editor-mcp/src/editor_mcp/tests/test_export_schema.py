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

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.export_schema_support import _export_offline
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app import __version__, running_tasks
from xknxeditor.app.export_outcome import Reason
from xknxeditor.app.plugins.project.tests.newer_product_support import (
    NEW,
    NEW_NAME,
    newer_product_project,
)
from xknxeditor.proj import EtsAddResult, EtsExportError, export_knxproj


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
            certificate=False,
            unverifiable_folders=[],
            missing_references=[],
            missing_products=[],
            schema_incompatible_products=[],
            import_notes=[],
            long_texts=[],
            cleaned_texts=[],
        )
    )
    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", export)
    monkeypatch.setattr("editor_mcp.tools.project.export_schema", lambda: chosen)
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
        # The same as the window after an export says.
        ets = "ETS 5" if chosen == "20" else "ETS 6"
        assert result["ets_result"] == (
            {
                "ets": ets,
                "opens": "no",
                "reasons": ["no_signing_key"],
                "text": f"{ets} will reject the file. No signing key is set.",
            }
            if placeholder
            else {
                "ets": ets,
                "opens": "unknown",
                "reasons": ["no_certificate"],
                "text": f"It is not known whether {ets} can open the file. "
                f"{Reason.NO_CERTIFICATE.text}",
            }
        )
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
        return_value=SimpleNamespace(
            missing_references=[],
            missing_products=[],
            unverifiable_files=[],
            cleaned_texts=[],
            import_notes=[],
        )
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
    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", stage)
    monkeypatch.setattr("editor_mcp.tools.project.export_schema", lambda: chosen)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client, "project_export_via_ets", dest=str(tmp_path / "out 2.0")
            )
        assert result["status"] == "exported"
        assert result["dest"] == str(tmp_path / "out 2.0.knxproj")
        # Whatever the format was, the installed ETS writes the file.
        assert result["ets_result"]["ets"] == ("ETS 6" if version_6 else "ETS 5")
        assert result["ets_result"]["opens"] == "yes"
        signer.assert_called_once()
        assert stage.call_args.kwargs["schema"] == staged
        (label,) = asked
        assert "out 2.0.knxproj" in label
        assert stage.call_args.kwargs["outdated_couplers"] == {7}
    finally:
        project.close()


@pytest.mark.parametrize("replace", [False, True])
async def test_a_project_is_added_to_ets_instead_of_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace: bool
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    stage = Mock(
        return_value=SimpleNamespace(
            missing_references=[],
            missing_products=[],
            unverifiable_files=[],
            cleaned_texts=[],
            import_notes=[],
        )
    )
    added = EtsAddResult(
        project_id="P-02DF",
        project_path=r"C:\ProgramData\KNX\ETS6\ProjectStore\P-02DF",
        license_name="Owner",
        license_number="42",
        licensed_devices=255,
        replaced=replace,
    )
    add = Mock(return_value=added)
    sign = Mock()
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: True)
    monkeypatch.setattr("xknxeditor.proj.ets_local_add", add)
    monkeypatch.setattr("xknxeditor.proj.ets_local_sign", sign)
    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", stage)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_export_via_ets",
                dest=str(tmp_path / "ignored"),
                add_to_ets=True,
                replace_in_ets=replace,
            )
        assert result["status"] == "added_to_ets"
        assert result["replaced"] is replace
        assert add.call_args.kwargs["replace"] is replace
        assert result["project_id"] == "P-02DF"
        assert result["project_path"] == added.project_path
        assert result["license"] == "Owner"
        assert "dest" not in result
        assert "ets_result" not in result
        add.assert_called_once()
        sign.assert_not_called()
        assert not (tmp_path / "ignored.knxproj").exists()
    finally:
        project.close()


@pytest.mark.parametrize(
    ("ets6", "options", "message"),
    [
        (False, {"add_to_ets": True}, "installed ETS 6"),
        (True, {}, "dest is needed"),
        (True, {"dest": "out", "replace_in_ets": True}, "needs add_to_ets"),
    ],
)
async def test_adding_to_ets_needs_ets6_and_a_file_needs_a_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ets6: bool,
    options: dict[str, Any],
    message: str,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: ets6)
    monkeypatch.setattr("xknxeditor.proj.ets5_local_available", lambda: True)
    try:
        async with Client(build_server(ctx)) as client:
            with pytest.raises(ToolError, match=message):
                await client.call_tool("project_export_via_ets", options)
    finally:
        project.close()


@pytest.mark.parametrize("tool", ["project_export_knxproj", "project_export_via_ets"])
async def test_the_export_of_an_edited_project_names_the_editor_in_its_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(knxproj_fixture(), tmp_path / "project.xknx")

    def sign(staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(staged.read_bytes())
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: True)
    monkeypatch.setattr("xknxeditor.proj.ets_local_sign", sign)
    monkeypatch.setattr(
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
    )
    dest = tmp_path / "out.knxproj"
    entry = f'Text="Edited with XKNX Editor {__version__}"'.encode()
    try:
        async with Client(build_server(ctx)) as client:
            await _data(client, tool, dest=str(dest))
            assert _project_xml(dest).count(entry) == 0
            (device,) = project.devices
            project.set_device_name(device.node_id, device.name, "Edited")
            await _data(client, tool, dest=str(dest))
            assert _project_xml(dest).count(entry) == 1
    finally:
        project.close()


def _project_xml(archive: Path) -> bytes:
    with zipfile.ZipFile(archive) as file:
        (name,) = (n for n in file.namelist() if n.endswith("/project.xml"))
        return file.read(name)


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
    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", export)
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
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
    )
    monkeypatch.setattr("editor_mcp.tools.project.export_schema", lambda: chosen)
    dest = tmp_path / "out.knxproj"
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(client, "project_export_knxproj", dest=str(dest))
    finally:
        project.close()

    assert result["status"] == "exported"
    if readable:
        ets_result = result.pop("ets_result")
        assert (ets_result["opens"], ets_result["reasons"]) == (
            "no",
            ["no_signing_key"],
        )
        assert result == {"status": "exported", "dest": str(dest), "signed": False}
        return
    (incompatible,) = result["incompatible_devices"]
    assert incompatible["node_id"] == device.node_id
    assert device.name in incompatible["name"]
    assert "newer ETS" in result["warning"]
    assert "M-0002" in result["warning"]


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
        "xknxeditor.app.export_snapshot.export_knxproj",
        Mock(
            return_value=SimpleNamespace(
                missing_references=[],
                missing_products=[],
                unverifiable_files=["P-1/UserFiles/план.pdf"],
                cleaned_texts=[],
                import_notes=[],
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
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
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
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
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


@pytest.mark.parametrize("chosen", ["20", "23"])
async def test_an_export_leaves_devices_out_only_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chosen: str
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(
        newer_product_project(tmp_path / "in.knxproj"), tmp_path / "project.xknx"
    )
    newer = next(d.node_id for d in project.devices if d.name == NEW_NAME)
    monkeypatch.setattr(
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
    )
    monkeypatch.setattr("editor_mcp.tools.project.export_schema", lambda: chosen)
    dest = tmp_path / "out.knxproj"
    before = (project.state_key, project.history())
    try:
        async with Client(build_server(ctx)) as client:
            plain = await _data(client, "project_export_knxproj", dest=str(dest))
            assert _has_newer(dest)
            result = await _data(
                client,
                "project_export_knxproj",
                dest=str(dest),
                leave_out_incompatible=True,
            )
        assert (project.state_key, project.history()) == before
        assert len(project.devices) == 2
    finally:
        project.close()

    assert "left_out_devices" not in plain
    assert "incompatible_devices" not in result
    if chosen == "23":
        # That version reads all of them.
        assert result == plain
        assert _has_newer(dest)
        return
    assert [d["node_id"] for d in plain["incompatible_devices"]] == [newer]
    assert "leave_out_incompatible" in plain["warning"]
    assert result["left_out_devices"] == plain["incompatible_devices"]
    assert (result["status"], result.get("warning")) == ("exported", None)
    assert not _has_newer(dest)
    assert {p.name for p in tmp_path.glob("*.part")} == set()


async def test_a_failed_export_without_devices_keeps_the_file_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.import_knxproj(
        newer_product_project(tmp_path / "in.knxproj"), tmp_path / "project.xknx"
    )
    done: list[int] = []

    def export(*args: Any, **options: Any) -> Any:
        if done:
            raise OSError("disk full")
        done.append(1)
        return _export_offline(export_knxproj, *args, **options)

    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", export)
    monkeypatch.setattr("editor_mcp.tools.project.export_schema", lambda: "20")
    dest = tmp_path / "out.knxproj"
    dest.write_bytes(b"before")
    try:
        async with Client(build_server(ctx)) as client:
            with pytest.raises(ToolError, match="cannot write"):
                await client.call_tool(
                    "project_export_knxproj",
                    {"dest": str(dest), "leave_out_incompatible": True},
                )
        assert len(project.devices) == 2
    finally:
        project.close()
    assert done
    assert dest.read_bytes() == b"before"


def _has_newer(archive: Path) -> bool:
    with zipfile.ZipFile(archive) as file:
        return any(name.startswith(f"{NEW}/") for name in file.namelist())
