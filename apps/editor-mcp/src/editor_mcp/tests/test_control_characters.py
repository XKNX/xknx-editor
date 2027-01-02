"""Characters a project file cannot hold: refused in what a client writes, named in an export."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from sqlalchemy import update
from sqlalchemy.orm import Session

from editor_mcp.context import (
    _check_characters,  # pyright: ignore[reportPrivateUsage]
)
from editor_mcp.tests.export_schema_support import (
    _export_offline,  # pyright: ignore[reportPrivateUsage]
)
from editor_mcp.tests.server_support import (
    _build,  # pyright: ignore[reportPrivateUsage]
    _data,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupAddress


@pytest.mark.parametrize("character", ["\x00", "\x0b", "\x1f", "\ufffe"])
async def test_a_text_with_one_is_refused(tmp_path: Path, character: str) -> None:
    server, project = _build(tmp_path)
    project.new(tmp_path / "p.xknx")
    project.create_group_address("1/0/1", "Licht")
    before = project.project_revision
    text = f"Licht{character}Küche"
    code = f"U+{ord(character):04X}"
    try:
        async with Client(server) as client:
            for tool, arguments, where in (
                ("project_set_name", {"name": text}, "name"),
                (
                    "project_set_parameter",
                    {
                        "node_id": 1,
                        "parameter_ref_id": "M-1_A-1_P-1_R-1",
                        "value": text,
                    },
                    "value",
                ),
                (
                    "project_batch",
                    {
                        "operations": [
                            {
                                "op": "rename_group_address",
                                "group_address": "1/0/1",
                                "name": text,
                            }
                        ]
                    },
                    "operations[0].name",
                ),
            ):
                with pytest.raises(ToolError) as raised:
                    await client.call_tool(tool, arguments)
                assert f"{where} contains the character {code}" in str(raised.value)
            # Only what is written is refused.
            await client.call_tool(
                "project_list_group_addresses", {"name_contains": text}
            )
        assert project.project_revision == before
    finally:
        project.close()


def test_line_breaks_tabs_and_other_values_pass() -> None:
    _check_characters({"a": ["x\ty\r\nz", 1, None, {"b": "ü😀"}]}, "operations")


def test_the_message_does_not_repeat_the_text() -> None:
    with pytest.raises(ToolError) as raised:
        _check_characters("secret\x00", "password")
    assert "secret" not in str(raised.value)


def _with_a_control_character(project: ProjectService, path: Path) -> None:
    """A project of an editor that still took them."""
    project.new(path)
    project.create_group_address("1/0/1", "Licht")
    project.close()
    with Session(make_engine(url_for(path))) as session:
        session.execute(update(GroupAddress).values(name="Licht\x0bKüche"))
        session.commit()
    project.open(path)


async def test_the_exports_name_the_texts_they_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, project = _build(tmp_path)
    _with_a_control_character(project, tmp_path / "p.xknx")
    monkeypatch.setattr(
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
    )
    results: list[dict[str, Any]] = []
    try:
        async with Client(server) as client:
            for tool, name in (
                ("project_export_knxproj", "p.knxproj"),
                ("project_export_group_addresses", "ga.xml"),
            ):
                results.append(await _data(client, tool, dest=str(tmp_path / name)))
    finally:
        project.close()
    for result in results:
        assert result["status"] == "exported"
        assert result["cleaned_texts"] == [
            {"element": "GroupAddress", "attribute": "Name", "text": "Licht Küche"}
        ]
