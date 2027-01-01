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
    "xknxeditor.home_assistant.host_link",
    "starlette",
)


def _imported(prelude: str = "") -> dict[str, object]:
    code = (
        "import gc, json, sys\n"
        f"{prelude}\n"
        "import editor_gui.classic\n"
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
        "xknxeditor.gira_x1.gira_logic",
        "xknxeditor.gira_x1.mcp_tools",
        "xknxeditor.config_app_host.mcp_tools",
        "xknxeditor.dali.commissioning",
        "xknxeditor.dali.connection",
        "xknxeditor.dali.gira",
        "xknxeditor.dali.gira_codecs",
        "xknxeditor.dali.gira_commissioning",
        "xknxeditor.dali.gira_test",
        "xknxeditor.dali.siemens",
        "xknxeditor.dali.siemens_dali2",
        "xknxeditor.app.gira_dali",
        "xknxeditor.app.plugins.project.gira_dali.session",
        "xknxeditor.app.programming_dali",
        "xknxeditor.app.programming_gira_dali",
        "xknxeditor.app.programming_siemens_dali2",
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
from editor_gui.classic import KnxGuiApp

with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
    app = KnxGuiApp(Path("catalog.xknxcatalog"))
from xknxeditor.config_app_host.binary import binary
expected = ["gira_x1"] + (["config_app_host"] if binary() else [])
assert [i.name for i in app._integrations] == expected
assert app._mcp._context_args["integrations"] == app._runtime.integrations
assert [i.name for i in app._runtime.integrations] == expected
assert "fastmcp" not in sys.modules and "editor_mcp.tools" not in sys.modules
assert app._monitor_plugin.service is app._runtime.monitor
assert app._connection_plugin.session is app._runtime.connection_session
assert app._mcp._context_args["settings"] is app._settings_window.model
assert app._runtime.master_loader is not None
assert app._frame_work == app._runtime.frame_work()
assert app._master_info is None
assert app._connection_service.keyring is app._keyring_plugin.service
assert app._project_service.keyring is app._keyring_plugin.service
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
from editor_gui import classic
from types import SimpleNamespace
class Checked(Exception): pass
def verify_browser(instance, messages):
    assert [i.name for i in instance._runtime.integrations] == ["gira_x1", "config_app_host"]
    assert instance._runtime.integrations[-1].browser
    assert [i.name for i in instance._integrations] == ["gira_x1", "config_app_host"]
    assert instance._mcp._context_args["integrations"] == instance._runtime.integrations
    raise Checked
with patch("xknxeditor.app.runtime.load_master", side_effect=OSError), patch("editor_gui.app.integrations.binary", return_value=Path("host")), patch.object(KnxGuiApp,"tell_start_options",verify_browser):
    try:
        classic.start(SimpleNamespace(argv=["editor","--web","--web-no-browser"], messages=[]))
    except Checked:
        pass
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
        timeout=60,
        check=True,
    )
    loaded, packages = json.loads(result.stdout.strip().splitlines()[-1])
    third_party = (
        set(packages)
        - sys.stdlib_module_names
        - {"editor_gui", "editor_mcp", "xknxeditor"}
    )
    unexpected = third_party - _STARTUP - _PLATFORM_STARTUP.get(sys.platform, set())
    assert not unexpected, (
        f"Unexpected startup imports on {sys.platform}: {sorted(unexpected)}. "
        "If required at startup, add them to _STARTUP or _PLATFORM_STARTUP for this system. "
        "Otherwise load them on first use."
    )
    assert not loaded, f"Load these modules on first use: {loaded}"


def test_the_editor_does_not_import_fastmcp_to_start() -> None:
    code = (
        "import sys, editor_gui.classic; "
        "print(sorted(m for m in ('fastmcp', 'mcp', 'uvicorn') if m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]"
