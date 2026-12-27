"""``project_compare_projects`` names the project each difference is in, whichever is newer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from editor_mcp.tests.compare_projects_support import (
    _Editor,  # pyright: ignore[reportPrivateUsage]
)
from editor_mcp.tests.diff_sides_support import (
    CREATED,
    DELETED,
    changed_since_backup,
)
from editor_mcp.tests.server_support import _FIXTURE
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.backups import settings as backup_settings

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


@pytest.fixture(autouse=True)
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    monkeypatch.setattr(backup_settings, "config_dir", lambda: folder)


def _on_side(result: Any, side: str | None) -> set[tuple[str, str]]:
    return {
        (section, entry["key"])
        for section, entries in result.items()
        for entry in entries
        if entry["only_in"] == side
    }


def _kinds(result: Any) -> set[tuple[str, str | None]]:
    """Each kind with the side that goes with it, of the entries and their rows."""
    found: set[tuple[str, str | None]] = set()
    for entry in (entry for entries in result.values() for entry in entries):
        rows = [
            row
            for name in ("parameters", "group_objects", "group_addresses", "devices")
            for row in entry.get(name, ())
        ]
        found |= {(e["kind"], e["only_in"]) for e in (entry, *rows)}
        for row in rows:
            # A row is only in the project it has a value in.
            side = {(True, False): "open_project", (False, True): "other_project"}
            assert row["only_in"] == side.get(
                (bool(row["current"]), bool(row["other"]))
            )
    return found


async def test_the_side_is_right_against_a_backup_and_a_newer_file(
    tmp_path: Path,
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        changed = await changed_since_backup(editor)
        result = await editor.compare(changed.backup)
        assert _on_side(result, "open_project") == CREATED
        assert _on_side(result, "other_project") == DELETED
        # The meaning of the kinds stays: how the other project differs from the open one.
        sides = {
            ("added", "other_project"),
            ("removed", "open_project"),
            ("changed", None),
        }
        assert _kinds(result) == sides
        details = {e["key"]: e["detail"] for e in result["group_addresses"]}
        assert details["1/1/1"] == "name 'Hall light' -> 'Light'"
        device = next(d for d in result["devices"] if d["key"] == "1.1.5")
        assert device["detail"].startswith("name 'Hall switch' -> ")
        (parameter,) = [
            p for p in device["parameters"] if p["current"] == changed.after
        ]
        assert parameter["other"] == changed.before
        (linked,) = [o for o in device["group_objects"] if "1/1/9" in o["current"]]
        assert "1/1/9" not in linked["other"]
        # What is in the changed function and trade.
        (function,) = [f for f in result["functions"] if f["kind"] == "changed"]
        assert [r["only_in"] for r in function["group_addresses"]] == ["open_project"]
        (trade,) = [t for t in result["trades"] if "devices" in t]
        assert {r["only_in"] for r in trade["devices"]} == {"other_project"}

        # The other way round: the older one is open, the chosen file is the newer one.
        newer = editor.project.working_path
        assert newer is not None
        copy = tmp_path / "older.xknx"
        await editor("backup_export", path=str(changed.backup), dest=str(copy))
        await editor("project_open", path=str(copy))
        result = await editor.compare(newer)
        assert _on_side(result, "open_project") == DELETED
        assert _on_side(result, "other_project") == CREATED
        assert _kinds(result) == sides
        details = {e["key"]: e["detail"] for e in result["group_addresses"]}
        assert details["1/1/1"] == "name 'Light' -> 'Hall light'"
