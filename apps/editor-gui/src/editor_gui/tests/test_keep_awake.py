"""The Mac stays awake while bus operations run or wait, and only then."""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.keep_awake import KeepAwake


class _Process:
    """Stands in for ``NSProcessInfo``: the activities begun and not yet ended."""

    def __init__(self) -> None:
        self.held: list[tuple[int, str]] = []
        self.begun = 0

    def beginActivityWithOptions_reason_(self, options: int, reason: str) -> Any:
        self.begun += 1
        self.held.append((options, reason))
        return self.held[-1]

    def endActivity_(self, activity: Any) -> None:
        self.held.remove(activity)


def test_one_activity_is_held_while_wanted(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _Process()
    foundation = SimpleNamespace(
        NSProcessInfo=SimpleNamespace(processInfo=lambda: process),
        NSActivityUserInitiated=0xFFFFFF,
    )
    monkeypatch.setitem(sys.modules, "Foundation", foundation)  # type: ignore[arg-type]
    monkeypatch.setattr(sys, "platform", "darwin")
    keep_awake = KeepAwake()
    keep_awake.hold(False)
    assert process.begun == 0
    for _frame in range(3):
        keep_awake.hold(True)
    assert process.begun == 1
    assert process.held == [(0xFFFFFF, "KNX bus operation")]
    for _frame in range(3):
        keep_awake.hold(False)
    assert process.held == []
    keep_awake.hold(True)
    assert process.begun == 2


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_other_systems_import_nothing(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    # None makes an import of the module fail.
    monkeypatch.setitem(sys.modules, "Foundation", None)
    monkeypatch.setattr(sys, "platform", platform)
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    keep_awake.hold(False)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS power assertions")
def test_macos_lists_the_assertion_while_held() -> None:
    def assertions() -> list[str]:
        listed = subprocess.run(
            ["/usr/bin/pmset", "-g", "assertions"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return [line for line in listed.splitlines() if f"pid {os.getpid()}(" in line]

    keep_awake = KeepAwake()
    keep_awake.hold(True)
    try:
        (line,) = assertions()
        assert "PreventUserIdleSystemSleep" in line and "KNX bus operation" in line
    finally:
        keep_awake.hold(False)
    assert assertions() == []
