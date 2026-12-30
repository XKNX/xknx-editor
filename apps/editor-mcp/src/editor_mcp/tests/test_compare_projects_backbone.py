"""The project comparison names what differs in the IP routing of the backbone, never its key."""

from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from editor_mcp.tests.compare_projects_support import _Editor

_PASSWORD = "correct horse"


def _backbone(detail: str) -> list[dict[str, Any]]:
    return [
        {
            "key": "0",
            "kind": "changed",
            "only_in": None,
            # Area 0, the first of a new project.
            "id": 1,
            "name": "",
            "detail": detail,
            "type": "backbone",
        }
    ]


async def _open(editor: _Editor, password: str | None = None) -> None:
    await editor("project_new", path=str(editor.tmp_path / "p.xknx"))
    if password:
        editor.project.set_project_password(password)


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        (
            {"multicast_address": "239.0.0.9"},
            "multicast address '239.0.0.9' -> '224.0.23.12'",
        ),
        ({"latency_ms": 400}, "network latency in ms '400' -> '2000'"),
        ({"security": "Off"}, "security 'Off' -> 'Auto'"),
        (
            {"multicast_address": "239.0.0.9", "latency_ms": 400, "security": "Off"},
            "multicast address '239.0.0.9' -> '224.0.23.12', "
            "network latency in ms '400' -> '2000', security 'Off' -> 'Auto'",
        ),
    ],
)
async def test_the_ip_routing_of_the_backbone_is_compared(
    tmp_path: Path, change: dict[str, Any], detail: str
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await _open(editor)
        before = editor.copy("new.xknx")
        await editor("project_set_backbone", **change)
        result = await editor.compare(before)
        assert result.pop("topology") == _backbone(detail)
        assert not any(result.values())
        # An export has all of it.
        assert not any((await editor.compare(editor.export())).values())


async def test_a_default_equals_a_value_that_is_not_set(tmp_path: Path) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        await _open(editor)
        core, pid = editor.core
        before = editor.copy("new.xknx")
        core, pid = editor.core
        # Set and set back, the latency is stored although it is the default one.
        for latency in (400, 2000):
            core.set_ip_routing(pid, latency=latency)
        assert core.installation_attributes(pid) == {
            "IPRoutingLatencyTolerance": "2000"
        }
        assert not any((await editor.compare(before)).values())


async def test_a_file_of_an_older_version_is_compared(tmp_path: Path) -> None:
    """Early versions kept nothing of the installation."""
    editor = _Editor(tmp_path)
    async with editor.client:
        await _open(editor)
        before = editor.copy("new.xknx")
        with closing(sqlite3.connect(before)) as db, db:
            db.execute("UPDATE installations SET extra_attributes = NULL")
        assert not any((await editor.compare(before)).values())
        await editor("project_set_backbone", multicast_address="239.0.0.9")
        assert (await editor.compare(before))["topology"] == _backbone(
            "multicast address '239.0.0.9' -> '224.0.23.12'"
        )


async def test_a_backbone_key_is_only_said_to_differ(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    keys: list[str] = []
    files: list[Path] = []
    result: Any = None
    for name in ("a", "b"):
        folder = tmp_path / name
        folder.mkdir()
        editor = _Editor(folder)
        async with editor.client:
            await _open(editor, _PASSWORD)
            await editor("project_set_backbone", security="On")
            core, pid = editor.core
            key = core.ip_backbone_key(pid)
            keys += [key.hex(), base64.b64encode(key).decode()]
            files.append(editor.export())
            capfd.readouterr()
            assert not any((await editor.compare(files[-1], _PASSWORD)).values())
            if name == "b":
                result = await editor.compare(files[0], _PASSWORD)
    assert result["topology"] == _backbone("security key differs")
    captured = capfd.readouterr()
    shown = json.dumps(result) + captured.out + captured.err
    assert not any(key in shown for key in keys)


async def test_a_backbone_only_one_project_secures_is_named(tmp_path: Path) -> None:
    """With "Auto" the backbone is secured once it has a key, which a download gives it."""
    editor = _Editor(tmp_path)
    async with editor.client:
        await _open(editor, _PASSWORD)
        before = editor.copy("new.xknx")
        core, pid = editor.core
        core.ensure_backbone_key(pid)
        assert (await editor.compare(before, _PASSWORD))["topology"] == _backbone(
            "security key differs"
        )
        # Switched off in both, a key left from before is not used.
        core.set_backbone_security(pid, "Off")
        without = editor.copy("later.xknx")
        with closing(sqlite3.connect(without)) as db, db:
            db.execute(
                "UPDATE installations SET extra_attributes = "
                """'{"IPRoutingBackboneSecurity": "Off"}'"""
            )
        assert not any((await editor.compare(without, _PASSWORD)).values())
