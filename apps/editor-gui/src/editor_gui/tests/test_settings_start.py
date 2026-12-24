"""The editor starts with any settings folder: a damaged file gives only its own settings their
defaults, and the user is told. And every setting is there again after a restart.

The editor starts in processes of its own (``settings_start.py``)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from editor_gui.tests.settings_start import CHANGES, DAMAGED, FILES, WRONG

# Not stored: they last until the editor ends.
_NOT_STORED = {"idling", "status_fps"}
# Kept in the layout's file, by the window.
_ELSEWHERE = {"theme"}
# Shown only with a USB interface.
_USB = {"usb_interface", "usb_local_device"}


def _run(folder: Path, part: str) -> dict[str, Any]:
    names = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
    names += ("WIN_PD_OVERRIDE_LOCAL_APPDATA",)
    names += tuple(f"XDG_{n}_HOME" for n in ("DATA", "CONFIG", "CACHE", "STATE"))
    done = subprocess.run(
        [sys.executable, "-m", "editor_gui.tests.settings_start", part],
        cwd=folder,
        env=os.environ | {name: str(folder / name) for name in names},
        capture_output=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-3000:]
    return json.loads((folder / "result.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def starts(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return _run(tmp_path_factory.mktemp("damaged"), "damaged")


@pytest.mark.parametrize("name", FILES)
def test_the_editor_starts_with_any_file(starts: dict[str, Any], name: str) -> None:
    found = {key: start for key, start in starts.items() if key.startswith(f"{name}: ")}
    assert len(found) == len(DAMAGED) + len(WRONG) + 2
    for key, start in found.items():
        assert "error" not in start, key
        # The other files keep their settings.
        assert start["others"] == [], key


@pytest.mark.parametrize("name", FILES)
def test_the_user_is_told_of_a_file_that_cannot_be_used(
    starts: dict[str, Any], name: str
) -> None:
    file = f"{name}.json"
    # The other kinds of problems have tests of their own.
    told = {
        key: [p for p in starts[f"{name}: {key}"]["problems"] if p[0] != "protection"]
        for key in (*DAMAGED, "unreadable", "newer")
    }
    # There is nothing to keep of an empty file.
    assert told.pop("empty") == [["damaged", file, None]]
    assert told.pop("unreadable") == [["unreadable", file, None]]
    assert told.pop("newer") == []
    for problems in told.values():
        assert problems == [["damaged", file, f"{file}.damaged"]]


def test_what_protects_the_bus_is_careful_when_it_is_not_known(
    starts: dict[str, Any],
) -> None:
    protection = ["protection", "connection.json", None]
    for key in (*DAMAGED, "unreadable", *(f"wrong {i}" for i in range(len(WRONG)))):
        start = starts[f"connection: {key}"]
        assert start["blocked"] is True, key
        assert protection in start["problems"], key
        # Asked before anything connects, unless the file says so clearly.
        assert start["connect"] is (True if key == "wrong 6" else None), key
    for key in ("connection: newer", "app: cut off"):
        start = starts[key]
        assert (start["blocked"], start["connect"]) == (False, False)
        assert start["protected"] == "1/2/3"
        assert protection not in start["problems"]


@pytest.mark.parametrize("by", ["window", "mcp"])
def test_every_setting_is_there_after_a_restart(tmp_path: Path, by: str) -> None:
    result = _run(tmp_path, by)
    before, changed = result["before"], result["changed"]
    # A new setting needs a line in ``CHANGES``.
    assert set(result["writable"]) == {*CHANGES, *_NOT_STORED, *_ELSEWHERE, *_USB}
    for key, value in CHANGES.items():
        assert json.loads(changed[key]) == value, key
        assert changed[key] != before[key], key
    assert result["restarted"] == changed
    # What MCP reads of all of them holds no secret.
    assert ("mcp_token" in result["told"]) == (by == "mcp")
    assert "t0ken" not in result["told"]
