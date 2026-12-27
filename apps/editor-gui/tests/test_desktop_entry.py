"""The built app writes uncaught errors and native crashes to the run's log file, wherever its
standard streams go: macOS points them at /dev/null for an app started from the Finder. It also
takes the language of the Mac before the editor starts."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_ENTRY = Path(__file__).resolve().parent.parent / "tools" / "desktop_entry.py"


def _start(
    tmp_path: Path,
    main: str,
    streams: str = "",
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the entry point like the built app, with ``main`` as the body of the editor's main
    function."""
    code = f"""
import os, runpy, sys, tempfile, types
from pathlib import Path
from xknxeditor.app import log_file
tempfile.tempdir = {str(tmp_path)!r}
log_file.log_dir = lambda: Path({str(tmp_path)!r})
def main():
    import threading
{main}
editor = types.ModuleType("editor_gui.main")
editor.main = main
sys.modules["editor_gui.main"] = editor
sys.frozen = True
{streams}
runpy.run_path({str(_ENTRY)!r}, run_name="__main__")
"""
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )


def _run(tmp_path: Path, main: str, streams: str = "") -> tuple[str, str]:
    """The stderr and the log file of such a run."""
    result = _start(tmp_path, main, streams)
    (log,) = tmp_path.glob("xknx-editor_*.log")
    return result.stderr, log.read_text(encoding="utf-8")


_THREAD = """
    def work():
        raise ValueError("in a thread")
    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
"""


@pytest.mark.parametrize(
    ("main", "error"),
    [
        ("    raise ValueError('at the top')", "ValueError: at the top"),
        (_THREAD, "ValueError: in a thread"),
    ],
)
def test_an_uncaught_error_is_logged_once(
    tmp_path: Path, main: str, error: str
) -> None:
    stderr, log = _run(tmp_path, main)
    for text in (stderr, log):
        assert text.count("Traceback (most recent call last)") == 1
        assert text.count(error) == 1


@pytest.mark.parametrize("missing", ["sys.stdout = sys.stderr", "sys.stdout"])
def test_without_a_console_everything_is_logged_once(
    tmp_path: Path, missing: str
) -> None:
    output = """
    print("printed", flush=True)
    os.write(2, b"native\\n")
"""
    _stderr, log = _run(tmp_path, output + _THREAD, f"{missing} = None")
    for text in ("printed", "native", "ValueError: in a thread"):
        assert log.count(text) == 1


def test_what_the_terminal_shows_stays_out_of_the_log(tmp_path: Path) -> None:
    """The log service writes its lines to the terminal and the file itself."""
    assert _run(tmp_path, "    print('printed')")[1] == ""


def test_a_closed_terminal_does_not_cut_the_error(tmp_path: Path) -> None:
    closed = """
read, write = os.pipe()
os.close(read)
os.dup2(write, 2)
"""
    _stderr, log = _run(tmp_path, _THREAD, closed)
    assert log.count("ValueError: in a thread") == 1


def test_help_starts_no_log(tmp_path: Path) -> None:
    """Each log started deletes the oldest one kept."""
    assert _start(tmp_path, "    pass", "", "--help").returncode == 0
    assert not list(tmp_path.glob("xknx-editor_*.log"))


@pytest.mark.skipif(
    sys.platform == "darwin", reason="macOS would keep a crash report of each run"
)
def test_a_native_crash_leaves_the_python_stack(tmp_path: Path) -> None:
    _stderr, log = _run(tmp_path, "    os.abort()")
    assert "Fatal Python error: Aborted" in log
    assert " in main" in log


@pytest.mark.skipif(sys.platform != "darwin", reason="reads the macOS settings")
def test_the_macs_language_is_set_before_the_editor_starts(tmp_path: Path) -> None:
    settings = ["-AppleLanguages", "(de-DE)", "-AppleLocale", "de_DE"]
    env = {"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin"}
    main = "    print(os.environ.get('LANG'))"
    assert _start(tmp_path, main, "", *settings, env=env).stdout == "de_DE.UTF-8\n"
