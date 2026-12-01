"""What starting the editor imports: the modules only some sessions use are imported when first
used, and the garbage collector runs again once the imports are done."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# Loaded when used: converting a .vd* product database, a VBScript calculation, the alternative
# catalog's connection.
_LATER = ("xknxeditor.prod.vd", "xknxeditor.prod.script.vbscript", "httpx")


def _imported(prelude: str = "") -> dict[str, object]:
    code = (
        "import gc, json, sys\n"
        f"{prelude}\n"
        "import editor_gui.main\n"
        f"print(json.dumps({{'collecting': gc.isenabled(), 'loaded': [m for m in {_LATER!r} if m in sys.modules]}}))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_rarely_used_modules_wait_and_the_collector_runs_again() -> None:
    imported = _imported()
    assert imported == {"collecting": True, "loaded": []}


def test_a_collector_turned_off_stays_off() -> None:
    assert _imported("gc.disable()")["collecting"] is False


def test_web_and_mcp_idle_start_defer_features(tmp_path: Path) -> None:
    deferred = (
        "dukpy",
        "mpmath",
        "xknxeditor.prod.script.compat.mathfn",
        "xknxproject",
        "xknxeditor.proj.core.knxproj_import",
        "xknxeditor.dali",
        "editor_gui.programming_dali",
        "editor_gui.programming_siemens_dali2",
        "editor_gui.plugins.project.ui.dali_commissioning",
        "editor_gui.plugins.project.ui.plugin_params_panel",
        "editor_gui.plugins.project.ui.siemens_dali",
        "editor_gui.plugins.project.ui.siemens_dali2",
    )
    code = f"""
import json
import socket
import sys

from imgui_bundle import imgui
from editor_gui import main as app, master_data
from editor_gui.settings import save_settings

master_requested = False

def load_master():
    global master_requested
    master_requested = True
    raise OSError("No master data in this test")

master_data.load_master = load_master
app.load_master = load_master
save_settings("app", {{"update_check_enabled": False}})

with socket.socket() as web, socket.socket() as mcp:
    for listener in (web, mcp):
        listener.bind(("127.0.0.1", 0))
    web_port = web.getsockname()[1]
    mcp_port = mcp.getsockname()[1]

enable_web_mode = app.enable_web_mode

def observe_start(runner, options):
    hub = enable_web_mode(runner, options)
    after_swap = runner.callbacks.after_swap

    def observe_frame():
        after_swap()
        if imgui.get_frame_count() < 5:
            return
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", mcp_port)) != 0:
                return
        print(json.dumps({{
            "loaded": [name for name in {deferred!r} if name in sys.modules],
            "master_requested": master_requested,
        }}), flush=True)
        runner.app_shall_exit = True

    runner.callbacks.after_swap = observe_frame
    return hub

app.enable_web_mode = observe_start
sys.argv = [
    "editor_gui.main", f"--web=127.0.0.1:{{web_port}}", f"--mcp=127.0.0.1:{{mcp_port}}",
    "--web-no-browser", "--web-no-tray", "--no-connect", "--new-instance",
]
app.main()
"""
    env = os.environ | {
        name: str(tmp_path / name)
        for name in (
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
        )
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    observations = [line for line in result.stdout.splitlines() if line.startswith("{")]
    assert len(observations) == 1, (result.stdout, result.stderr)
    assert json.loads(observations[0]) == {"loaded": [], "master_requested": False}
