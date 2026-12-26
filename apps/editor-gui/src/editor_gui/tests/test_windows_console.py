"""Ctrl+C reaches a window program that attached itself to the terminal it was started from."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

# In a console of its own, so its Ctrl+C reaches nobody else.
_TERMINAL = """
import ctypes, subprocess, sys, time
from pathlib import Path
# A program that ignores Ctrl+C hands that on to those it starts, also to the tests.
ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
app = subprocess.Popen(sys.argv[1:4])
while not Path(sys.argv[3]).exists():
    time.sleep(0.05)
ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)
ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
sys.exit(app.wait(20))
"""
_APP = """
import ctypes, sys, threading
from pathlib import Path
from editor_gui.web.windows_console import on_console_stop
assert ctypes.windll.kernel32.AttachConsole(-1)
stopped = threading.Event()
on_console_stop(stopped.set)
Path(sys.argv[1]).touch()
sys.exit(7 if stopped.wait(15) else 1)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console")
def test_ctrl_c_calls_the_handler(tmp_path: Path) -> None:
    terminal, app = tmp_path / "terminal.py", tmp_path / "app.py"
    terminal.write_text(_TERMINAL, encoding="utf-8")
    app.write_text(_APP, encoding="utf-8")
    # Not the ones of the virtual environment: they start these as another process, which is then no
    # child of the terminal's.
    python = Path(getattr(sys, "_base_executable", sys.executable))
    windowless = python.with_name("pythonw.exe")
    done = subprocess.run(
        [python, terminal, windowless, app, tmp_path / "ready"],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        timeout=60,
        check=False,
    )
    assert done.returncode == 7
