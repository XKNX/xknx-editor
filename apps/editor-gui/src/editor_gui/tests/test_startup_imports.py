"""What starting the editor imports: the modules only some sessions use are imported when first
used, and the garbage collector runs again once the imports are done."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# Loaded when used: converting a .vd* product database, a VBScript calculation, the alternative
# catalog's connection, the system's light or dark preference (asked on the very first start).
_LATER = (
    "xknxeditor.prod.vd",
    "xknxeditor.prod.script.vbscript",
    "httpx",
    "darkdetect",
)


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


def test_app_construction_defers_features(tmp_path: Path) -> None:
    deferred = (
        "dukpy",
        "mpmath",
        "xknxeditor.prod.script.compat.mathfn",
        "xknxproject",
        "xknxeditor.proj.core.knxproj_import",
        "xknxeditor.dali.commissioning",
        "xknxeditor.dali.connection",
        "xknxeditor.dali.gira",
        "xknxeditor.dali.gira_codecs",
        "xknxeditor.dali.gira_commissioning",
        "xknxeditor.dali.gira_test",
        "xknxeditor.dali.siemens",
        "xknxeditor.dali.siemens_dali2",
        "editor_gui.gira_dali",
        "editor_gui.programming_dali",
        "editor_gui.programming_siemens_dali2",
        "editor_gui.plugins.project.ui.dali_commissioning",
        "editor_gui.plugins.project.ui.gira_dali",
        "editor_gui.plugins.project.ui.plugin_params_panel",
        "editor_gui.plugins.project.ui.siemens_dali",
        "editor_gui.plugins.project.ui.siemens_dali2",
    )
    code = f"""
import json
import sys
from pathlib import Path
from unittest.mock import patch

from editor_gui.main import KnxGuiApp

with patch("editor_gui.main.load_master", side_effect=OSError):
    KnxGuiApp(Path("catalog.xknxcatalog"))
print(json.dumps([name for name in {deferred!r} if name in sys.modules]))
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
        timeout=30,
        check=True,
    )
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []
