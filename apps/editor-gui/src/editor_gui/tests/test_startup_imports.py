"""What starting the editor imports: the modules only some sessions use are imported when first
used, and the garbage collector runs again once the imports are done."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# Top-level import names, including dependencies of the packages we import directly.
_STARTUP = {
    "Cryptodome",
    "PIL",
    "_cffi_backend",
    "attr",
    "cffi",
    "cryptography",
    "dnfile",
    "ifaddr",
    "imgui_bundle",
    "ordlookup",
    "pefile",
    "platformdirs",
    "psutil",
    "pycparser",
    "pygments",
    "pyzipper",
    "rich",
    "sqlalchemy",
    "structlog",
    "typing_extensions",
    "xknx",
    "xsdata",
}
_PLATFORM_STARTUP: dict[str, set[str]] = {
    "linux": set(),
    "win32": {"colorama"},  # structlog.dev
    "darwin": set(),
}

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
        *_LATER,
        "xknxeditor.namespaces.files",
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

before = set(sys.modules)
from editor_gui.main import KnxGuiApp

with patch("editor_gui.runtime.load_master", side_effect=OSError):
    app = KnxGuiApp(Path("catalog.xknxcatalog"))
assert app._master_loader is not None
assert app._connection_service.keyring is app._keyring_plugin.service
assert app._plugin_api.notify == app._flash_toast
assert app._plugin_api.warn == app._warn_toast

# Ignore interpreter startup hooks, synthetic modules (e.g. Cython's runtime)
# and the platform-dependent name of Python's build configuration.
packages = [
    name for name, module in sys.modules.items()
    if "." not in name and name not in before and getattr(module, "__spec__", None)
    and not name.startswith("_sysconfigdata_")
]
loaded = [name for name in {deferred!r} if name in sys.modules]
# A retry updates both the connection and the version shown in the status bar.
from editor_gui.master_data import MasterDataInfo
from xknxeditor.prod import MasterData

master = MasterData(None)
info = MasterDataInfo(308, "2026-01-01", "cached")
with patch("editor_gui.master_data.load_master", return_value=(master, info)):
    app._connection_service.load_master(True).result(timeout=10)
assert app._connection_service.master is master
assert app._master_info is info
print(json.dumps([loaded, packages]))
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
    loaded, packages = json.loads(result.stdout.strip().splitlines()[-1])
    third_party = set(packages) - sys.stdlib_module_names - {"editor_gui", "xknxeditor"}
    unexpected = third_party - _STARTUP - _PLATFORM_STARTUP.get(sys.platform, set())
    assert not unexpected, (
        f"Unexpected startup imports on {sys.platform}: {sorted(unexpected)}. "
        "If required at startup, add them to _STARTUP or _PLATFORM_STARTUP for this system. "
        "Otherwise load them on first use."
    )
    assert not loaded, f"Load these modules on first use: {loaded}"
