"""The helper processes that parse product data start without the user interface."""

import os
import subprocess
import sys
from pathlib import Path

# Starts the editor as ``python -m editor_gui.main`` does (Docker, Home Assistant), up to the first
# thing its main() does: there a helper process tells whether it loaded the user interface.
_START = """
import multiprocessing
import runpy

import probe
from editor_gui import cli


def ask_a_helper(_argv):
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        print("UI loaded:", pool.apply(probe.ui_loaded))
    raise SystemExit


if __name__ == "__main__":
    cli.wants_help = ask_a_helper
    runpy.run_module("editor_gui.main", run_name="__main__", alter_sys=True)
"""
_PROBE = """
import sys


def ui_loaded():
    return "imgui_bundle" in sys.modules
"""


def test_a_helper_process_does_not_load_the_user_interface(tmp_path: Path) -> None:
    (tmp_path / "start.py").write_text(_START, encoding="utf-8")
    (tmp_path / "probe.py").write_text(_PROBE, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(tmp_path / "start.py")],
        env=os.environ | {"HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert "UI loaded: False" in result.stdout, result.stdout + result.stderr
