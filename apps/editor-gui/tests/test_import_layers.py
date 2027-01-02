"""Keep libraries, the application and MCP independent of their callers."""

import ast
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from textwrap import dedent

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_APP = _ROOT / "packages/editor-app/src/xknxeditor/app"
_MCP = _ROOT / "apps/editor-mcp/src/editor_mcp"
_HA = _ROOT / "packages/home-assistant/src/xknxeditor/home_assistant"
_CONFIG = _ROOT / "packages/config-app-host/src/xknxeditor/config_app_host"
_GIRA = _ROOT / "packages/gira-x1/src/xknxeditor/gira_x1"
_INTEGRATIONS = (
    "xknxeditor.home_assistant",
    "xknxeditor.gira_x1",
    "xknxeditor.config_app_host",
)
_GUI = _ROOT / "apps/editor-gui/src/editor_gui"
_WEB = _GUI / "web"


def _sources(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*.py")
        if "tests" not in path.parts and path.name != "conftest.py"
    )


def _imports(tree: ast.AST) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                yield node.lineno, f"{node.module or ''}.{alias.name}"
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "import " in node.value
        ):
            # Some tests pass a Python script to a separate interpreter.
            try:
                script = ast.parse(dedent(node.value))
            except SyntaxError:
                continue
            for _, name in _imports(script):
                yield node.lineno, name


def _blocked(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)


@pytest.mark.parametrize(
    ("root", "blocked"),
    [
        (_APP, ("editor_gui", "editor_mcp", "imgui_bundle", *_INTEGRATIONS)),
        (_MCP, ("editor_gui", "imgui_bundle", *_INTEGRATIONS)),
        (_HA, ("editor_gui", "imgui_bundle")),
        (_CONFIG, ("editor_gui", "imgui_bundle")),
        (_GIRA, ("editor_gui", "imgui_bundle")),
        (
            _WEB,
            (
                *_INTEGRATIONS,
                "editor_gui.plugins.home_assistant",
                "editor_gui.plugins.gira_x1",
                "editor_gui.plugins.config_app_host",
                "editor_gui.app.integrations",
            ),
        ),
    ],
)
def test_editor_imports(root: Path, blocked: tuple[str, ...]) -> None:
    """Check the same boundaries in tests, type annotations and runtime imports."""
    modules: list[str] = []
    src = root.parent if root == _MCP else root.parents[1]
    for path in sorted((root if root == _WEB else src.parent).rglob("*.py")):
        for line, name in _imports(ast.parse(path.read_bytes())):
            assert not _blocked(name, blocked), f"{path}:{line}: {name}"
    # The web package also contains platform-specific tray and console modules.
    sources = [_WEB / "server.py"] if root == _WEB else _sources(root)
    for path in sources:
        modules.append(
            ".".join(path.relative_to(src).with_suffix("").parts).removesuffix(
                ".__init__"
            )
        )
    code = """
import sys
from importlib import import_module

for name in sys.argv[1:]:
    sys.modules[name] = None
for name in sys.stdin.read().splitlines():
    import_module(name)
"""
    subprocess.run(
        [sys.executable, "-I", "-c", code, *blocked],
        input="\n".join(modules),
        text=True,
        check=True,
        timeout=300,
    )


def _check_test_imports() -> None:
    # Helpers belong in support modules so pytest only collects tests in their own file.
    for tree in (_ROOT / "packages", _ROOT / "apps"):
        for path in tree.rglob("*.py"):
            if "tests" not in path.parts and path.name != "conftest.py":
                continue
            # An app packaged here ("build", "dist") contains the tests of other projects.
            if path.relative_to(tree).parts[1] in ("build", "dist"):
                continue
            source = path.read_bytes()
            if b"test_" not in source:
                continue
            for line, name in _imports(ast.parse(source)):
                assert not any(part.startswith("test_") for part in name.split(".")), (
                    f"{path}:{line}: import helpers from a support module instead of {name}"
                )


def test_core_imports() -> None:
    _check_test_imports()
    forbidden = (
        "editor_gui",
        "editor_mcp",
        "imgui_bundle",
        "xknxeditor.app",
        *_INTEGRATIONS,
    )
    tokens = (
        *(prefix.encode() for prefix in forbidden),
        b"from xknxeditor import",
        b"home_assistant",
    )
    for package in (_ROOT / "packages").glob("*/src/xknxeditor"):
        if package in (_APP.parent, _HA.parent, _GIRA.parent, _CONFIG.parent):
            continue
        for path in package.parents[1].rglob("*.py"):
            source = path.read_bytes()
            if not any(token in source for token in tokens):
                continue
            for line, name in _imports(ast.parse(source)):
                assert not _blocked(name, forbidden), f"{path}:{line}: {name}"


def test_services_import_without_imgui() -> None:
    """The browser wake hook can be used before the first window opens."""
    code = """
import sys

sys.modules["imgui_bundle"] = None
sys.modules["editor_gui.strings"] = None
from xknxeditor.app.concurrency import MainThreadExecutor
from editor_gui import main
from editor_gui.web import wake_frame

wake_frame()
"""
    subprocess.run([sys.executable, "-I", "-c", code], check=True, timeout=60)


# The files of the GUI that still import our libraries for manufacturers' tools directly
# (xknxeditor.vendor and xknxeditor.dali). Do not add any: take one off the list when its rules,
# state and texts have moved to the services.
_IMPORT_TOOL_LIBRARIES = {
    "plugins/project/plugin.py",
    "plugins/project/ui/beg_dali.py",
    "plugins/project/ui/carel.py",
    "plugins/project/ui/configure.py",
    "plugins/project/ui/dali_commissioning.py",
    "plugins/project/ui/e64pro.py",
    "plugins/project/ui/e64pro_bus.py",
    "plugins/project/ui/e64pro_report.py",
    "plugins/project/ui/generic_plugin_panel.py",
    "plugins/project/ui/gira_dali.py",
    "plugins/project/ui/gira_gateway.py",
    "plugins/project/ui/griesser_jax.py",
    "plugins/project/ui/mdt_dca.py",
    "plugins/project/ui/mdt_firmware.py",
    "plugins/project/ui/plugin_params_panel.py",
    "plugins/project/ui/siemens_dali.py",
    "plugins/project/ui/siemens_dali2.py",
    "plugins/project/ui/smarttouch.py",
    "widgets/mdt_display_text.py",
}


def test_windows_do_not_import_the_tool_libraries() -> None:
    """A manufacturer's tool works in every user interface: its rules, state, questions and
    texts are in ``xknxeditor.app``, and a window only draws them. See the packages ``griesser``
    and, with access to the bus, ``abb_ibus`` in ``xknxeditor/app/plugins/project``."""
    found: dict[str, str] = {}
    for path in _sources(_GUI):
        for line, name in _imports(ast.parse(path.read_bytes())):
            if _blocked(name, ("xknxeditor.vendor", "xknxeditor.dali")):
                found.setdefault(path.relative_to(_GUI).as_posix(), f"{line}: {name}")
    new = {f"{f}:{found[f]}" for f in found.keys() - _IMPORT_TOOL_LIBRARIES}
    assert not new, f"take this from a service in xknxeditor.app instead: {new}"
    done = _IMPORT_TOOL_LIBRARIES - found.keys()
    assert not done, f"take these off the list, they no longer import them: {done}"


def test_translation_imports() -> None:
    """Shared messages only need the standard library and the translator."""
    for path in (_APP / "i18n.py", _APP / "messages.py", _APP / "widgets/messages.py"):
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert not node.level
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                assert module.partition(".")[0] in sys.stdlib_module_names or (
                    path.name == "messages.py" and module == "xknxeditor.app.i18n"
                ), f"{path}:{node.lineno}: unexpected translation dependency {module}"


def test_plugin_packages_defer_panels() -> None:
    """Importing a service runs its package initializer before the service module."""
    code = """
import sys
from importlib import import_module

for name in sys.argv[1:]:
    package = f"editor_gui.plugins.{name}"
    import_module(package)
    assert package + ".plugin" not in sys.modules, package
"""
    subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            *sorted(
                path.parent.name for path in (_GUI / "plugins").glob("*/plugin.py")
            ),
        ],
        check=True,
        timeout=60,
    )


def test_runtime_edits_project_without_ui(tmp_path: Path) -> None:
    code = """
import os
import sys
from pathlib import Path

os.environ["XDG_DATA_HOME"] = os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = os.getcwd()

sys.modules["imgui_bundle"] = None
sys.modules["editor_gui"] = None
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.settings import save_settings
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.app.runtime.projects import ProjectFiles
from xknxeditor.prod import MasterData
from xknxeditor.proj.core.addressing import GroupAddressStyle

master = MasterData(None)
save_settings("monitor", {"persist": True})
runtime = build_runtime(
    Path("catalog.xknxcatalog"),
    RuntimeHooks(),
    master=master,
)
try:
    assert not any(m.startswith("xknxeditor.home_assistant") for m in sys.modules)
    assert "editor_mcp" not in sys.modules
    from editor_mcp import McpServerPlugin
    from editor_mcp.settings import McpSettings
    config = McpSettings(managed_endpoint=("localhost", 41000))
    mcp = McpServerPlugin.attach(runtime, config)
    assert config.host == "localhost"
    assert config.port == "41000"
    ctx = mcp._context()
    assert ctx.live_connection is runtime.connection_session.controller
    assert ctx.api is runtime.api and ctx.run_on_ui == runtime.executor.run
    assert ctx.monitor is runtime.monitor and ctx.keyring is runtime.keyring
    assert ctx.backups is runtime.backups and ctx.recover is runtime.recover
    assert ctx.integrations == ()
    assert not any(m.startswith("xknxeditor.home_assistant") for m in sys.modules)
    config.set_discovery("search")
    assert ctx.tool_discovery() == "search"
    assert runtime.connection.master is master
    assert runtime.connection.load_master is None
    assert runtime.api.operations is runtime.operations
    assert runtime.api.main_thread is runtime.executor
    files = ProjectFiles(runtime.project)
    files.new(Path("home.xknx"), GroupAddressStyle.THREE_LEVEL)
    assert runtime.project.create_group_address("1/1/1", "Kitchen") is not None
    files.close()
    assert not runtime.project.is_open
    files.open(Path("home.xknx"))
    assert [ga.name for ga in runtime.project.group_addresses] == ["Kitchen"]
    assert runtime.connection.project_device("1.1.1") is None
    runtime.executor.submit(lambda: runtime.api.notify("Saved"))
    runtime.tick()
    raw = bytes.fromhex("2900BCE0102F1820010081")
    runtime.connection.dispatch_raw_cemi(raw)
    guid = runtime.project.ensure_guid()
    runtime.api.tell_refused("Busy")
    assert [r.event for r in runtime.log.get_records()][-2:] == ["Saved", "Busy"]
finally:
    runtime.close()
assert not runtime.project.is_open
records = persistence.load(persistence.group_file(guid, "home"))
assert [r.raw for r in records if r.raw] == [raw]
assert not [m for m in sys.modules if m.startswith("editor_gui.") and
            (m.startswith("editor_gui.widgets") or "ui" in m.split("."))]
"""
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, check=True, timeout=60)
