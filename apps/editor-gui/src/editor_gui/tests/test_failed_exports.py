"""An export that fails midway (a full disk, a network drive that is gone) leaves the folder as it
was and is told, wherever a window or an MCP tool writes a file the user or the client chose."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from editor_mcp.tests.server_support import _build_ctx
from editor_mcp.tools import (
    catalog,
    gira_smartsensor,
    keyring,
    project,
    project_tools,
    rcp,
    smarttouch,
)
from fastmcp.exceptions import ToolError
from imgui_bundle import imgui

from editor_gui.plugins.connection.configured_ui import ConfiguredConnectionsDialog
from editor_gui.plugins.health.ui import HealthPanel
from editor_gui.plugins.monitor.table import TelegramView
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui import gira_gateway
from editor_gui.plugins.project.ui.abb_ibus import AbbIbusPanel
from editor_gui.plugins.project.ui.e64pro import XmlExchange
from editor_gui.plugins.project.ui.e64pro_report import ReportView
from editor_gui.plugins.project.ui.filter_table import FilterTableDialog
from editor_gui.plugins.project.ui.insta_dgwd import Exchange
from editor_gui.plugins.project.ui.mdt_dca import MdtDcaPanel
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from editor_gui.plugins.project.ui.native_plugin import NativePluginPanel
from editor_gui.plugins.project.ui.plugin_files import PluginFilesPanel
from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel
from editor_gui.plugins.project.ui.preflight_result import PreflightResultWindow
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.plugins.recover.ui import RecoverPanel
from xknxeditor.app.plugins.catalog.export import ProductExport
from xknxeditor.app.plugins.keyring.service import KeyringService
from xknxeditor.app.plugins.keyring.tests.rings import PASSWORD, write_keyring
from xknxeditor.app.plugins.project.tests.abb_ibus_support import ibus_sessions

# pyright: reportPrivateUsage=false

OLD = b"an earlier export"
FULL = "the disk is full"
NODE = 7
GENERATION = 3

# Writes a file to the path and returns what the user or the client is told of a failure.
Export = Callable[[Path], str]


def _closed(path: Path) -> Any:
    """A save dialog the user has closed with ``path``."""
    return SimpleNamespace(ready=lambda *_args: True, result=lambda: str(path))


def _project(**methods: Any) -> Any:
    return SimpleNamespace(generation=GENERATION, **methods)


_DEVICE: Any = SimpleNamespace(
    node_id=NODE,
    name="Panel",
    display_name="Panel",
    individual_address="1.1.7",
    app=None,
    collections=(),
)


# --- windows ---


def _monitor(path: Path) -> str:
    view: Any = SimpleNamespace(_pending_export=[], _pending_state=None, _message=None)
    TelegramView._write_export(view, str(path))
    text, failed = view._message
    return text if failed else ""


def _connections(path: Path) -> str:
    told: list[str] = []
    dialog: Any = SimpleNamespace(
        _import_dialog=None,
        _export_dialog=_closed(path),
        export_data=lambda: b"new",
        _notify=lambda _text: None,
        _warn=told.append,
    )
    ConfiguredConnectionsDialog._poll_file_dialogs(dialog)
    return "".join(told)


def _health(path: Path) -> str:
    panel: Any = SimpleNamespace(_save=_closed(path), _export=("new", 1))
    HealthPanel._poll_save(panel)
    return panel.status if panel.status_error else ""


def _triton(path: Path) -> str:
    told: list[str] = []
    plugin: Any = SimpleNamespace(
        _triton_prj_save=_closed(path),
        _triton_prj_save_data=b"new",
        _api=SimpleNamespace(log=MagicMock(), tell_refused=told.append, notify=None),
    )
    ProjectPlugin._poll_triton_prj_save(plugin)
    return "".join(told)


def _smarttouch(path: Path) -> str:
    panel = SmartTouchPanel()
    panel._file_target = (GENERATION, NODE)
    panel._save, panel._export = _closed(path), b"new"
    panel._poll(_project())
    return panel._states[NODE].error


def _mdt(path: Path) -> str:
    panel: Any = MdtDcaPanel(MagicMock())
    panel._target = (GENERATION, NODE, 0)
    panel._save, panel._export = _closed(path), b"new"
    panel._poll(_project())
    state = panel._states.get(NODE)
    return state.error if state is not None else ""


def _labels(*, html: bool) -> Export:
    def export(path: Path) -> str:
        panel: Any = SimpleNamespace(
            _label_dialog=_closed(path),
            _label_open_after=html,
            _label_prints_sheet=False,
            _label_content="new",
            _status="",
        )
        ToolsPanel._poll_label_dialog(panel)
        return panel._status

    return export


def _filter_table(path: Path) -> str:
    dialog = FilterTableDialog(lambda _node: None)
    dialog._save = _closed(path)
    dialog._save_table = SimpleNamespace(entries=[])  # pyright: ignore[reportAttributeAccessIssue]
    dialog._poll_save()
    return dialog._error


def _e64_report(path: Path) -> str:
    view = ReportView(save=_closed(path), export_data=b"new")
    view.render(_DEVICE, _project(dali_report=lambda _device: None), MagicMock())
    return view.error


def _e64(path: Path) -> str:
    exchange = XmlExchange(save_dialog=_closed(path), export_data=b"new")
    exchange.render(_DEVICE, None, _project())
    return exchange.message


def _insta(path: Path) -> str:
    exchange = Exchange(save_dialog=_closed(path), export_data=b"new")
    exchange.render(_DEVICE, _project())
    return exchange.message


def _native_config(path: Path) -> str:
    panel = NativePluginPanel()
    panel._save_target = (GENERATION, NODE)
    panel._save, panel._data = _closed(path), b"new"
    panel._poll(_project())
    return panel._errors.get((GENERATION, NODE), "")


def _plugin_file(path: Path) -> str:
    panel = PluginFilesPanel()
    panel._save_target = (GENERATION, NODE)
    panel._save, panel._data = _closed(path), b"new"
    panel.poll(_project())
    return panel._errors.get((GENERATION, NODE), "")


def _plugin_action(path: Path) -> str:
    panel = PluginParamsPanel(MagicMock())
    panel._action_save = (_DEVICE, b"new", _closed(path))
    panel._save_generation = panel._generation()
    panel._poll_files()
    return panel._edit_errors.get(NODE, "")


def _memory(path: Path) -> str:
    window = MemoryPreviewWindow(lambda: [])
    window._save_dialog = _closed(path)
    window._save_seg_id, window._save_data = "RS-04", b"new"
    window._poll_dialogs()
    return window._file_error or ""


def _preflight(path: Path) -> str:
    window: Any = SimpleNamespace(
        _save_dialog=_closed(path),
        _save_text="new",
        _export_error="",
    )
    PreflightResultWindow._poll_export(window)
    return window._export_error


def _gira(kind: str) -> Export:
    def export(path: Path) -> str:
        panel = gira_gateway.GiraGatewayPanel(MagicMock(), _project())
        state = gira_gateway._State(profile=MagicMock())
        setattr(state, kind, _closed(path))
        panel._files(_DEVICE, state)
        return state.error

    return export


def _abb(path: Path) -> str:
    panel = AbbIbusPanel(ibus_sessions(MagicMock()))
    session = panel.sessions.of(_DEVICE)
    saving = panel.shown(session).saving
    saving.dialog, saving.text = _closed(path), "new"
    panel._save_report(session)
    return saving.message if saving.failed else ""


def _recover(path: Path) -> str:
    service: Any = SimpleNamespace(
        snapshot_text=lambda: "new", apply_status="", apply_error=""
    )
    panel: Any = SimpleNamespace(
        _save_dialog=None,
        _snapshot_dialog=_closed(path),
        _import_dialog=None,
        _service=service,
    )
    RecoverPanel._poll_save_dialog(panel)
    return service.apply_error


# --- MCP tools ---


def _tools(module: Any, ctx: Any) -> dict[str, Callable[..., Any]]:
    """The tools ``module`` registers, by name, called as the server does."""
    ctx.read_only = lambda: False
    found: dict[str, Callable[..., Any]] = {}
    mcp: Any = SimpleNamespace(
        resource=lambda *_args, **_kwargs: lambda fn: fn,  # pyright: ignore[reportUnknownLambdaType, reportUnknownVariableType]
        tool=lambda fn, **_kwargs: found.setdefault(fn.__name__, fn),  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType, reportUnknownMemberType]
    )
    module.register(mcp, ctx)
    return found


def _refusal(tool: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        tool(*args, **kwargs)
    except ToolError as exc:
        if FULL not in str(exc):
            raise
        return str(exc)
    return ""


def _tool(module: Any, name: str, *args: Any) -> Export:
    """The tool ``name`` with a project whose exports are ready bytes."""

    def export(path: Path) -> str:
        ctx = MagicMock()
        ctx.run_locked = lambda fn, **_kwargs: fn()  # pyright: ignore[reportUnknownLambdaType]
        service = ctx.api.project
        for method in (
            "export_plugin_image",
            "export_plugin_project",
            "smarttouch_export_project",
            "export_mdt_symbol_library",
            "export_mdt_visucontrol",
            "export_triton_prj",
        ):
            getattr(service, method).return_value = b"new"
        service.smarttouch_pid.return_value = ("010107.pid", b"new")
        service.mdt_symbols.return_value = {
            "symbols": [{"slot": 0, "grayscale_hex": bytes(64 * 64).hex()}],
            "defaults": [],
        }
        service.plugin_sections.return_value = [
            SimpleNamespace(
                key="picture:Haus",
                actions=[SimpleNamespace(save=("Haus.bmp", b"new"))],
            )
        ]
        tool = _tools(module, ctx)[name]
        return _refusal(
            tool, *(str(path) if a is _PATH else a for a in args), node_id=NODE
        )

    return export


_PATH = object()


def _product(path: Path) -> str:
    ctx = MagicMock()
    ctx.run_locked = lambda fn, **_kwargs: fn()  # pyright: ignore[reportUnknownLambdaType]
    export = ProductExport(b"new", frozenset())
    with patch(
        "xknxeditor.app.plugins.catalog.export.export_products", return_value=export
    ):
        tool = _tools(catalog, ctx)["catalog_export_knxprod"]
        return _refusal(tool, "H2P-1", str(path))


def _keyring_file(path: Path) -> str:
    """The keyring loaded, exported by the service the window and the tool share."""
    ctx = MagicMock()
    ctx.keyring = KeyringService()
    ctx.keyring.set_logger(MagicMock())
    ctx.keyring.load(_ring(path), PASSWORD)
    return _refusal(_tools(keyring, ctx)["keyring_export"], str(path), "new-password")


def _ring(path: Path) -> Path:
    folder = path.parent.parent
    return folder / "source.knxkeys"


def _project_file(name: str, **options: Any) -> Export:
    """The tool ``name`` with a real project."""

    def export(path: Path) -> str:
        ctx = _build_ctx(path.parent.parent)
        ctx.api.project.new(path.parent.parent / "house.xknx")
        try:
            ctx.api.project.create_group_address("1/0/1", "Kitchen")
            tool = _tools(project, ctx)[name]
            return _refusal(tool, str(path), **options)
        finally:
            ctx.api.project.close()

    return export


EXPORTS: dict[str, tuple[str, Export]] = {
    "monitor": (".xml", _monitor),
    "connections": (".xml", _connections),
    "health": (".csv", _health),
    "triton": (".prj", _triton),
    "smarttouch": (".stpl", _smarttouch),
    "mdt": (".zip", _mdt),
    "labels-csv": (".csv", _labels(html=False)),
    "labels-html": (".html", _labels(html=True)),
    "filter-table": (".csv", _filter_table),
    "e64-report": (".xml", _e64_report),
    "e64": (".xml", _e64),
    "insta": (".dgwd", _insta),
    "native-config": (".json", _native_config),
    "plugin-file": (".rcp", _plugin_file),
    "plugin-action": (".bmp", _plugin_action),
    "memory": (".bin", _memory),
    "preflight": (".txt", _preflight),
    "gira-xml": (".xml", _gira("save_file")),
    "gira-report": (".html", _gira("report_file")),
    "abb": (".txt", _abb),
    "recover": (".json", _recover),
    "mcp-smartsensor-picture": (
        ".bmp",
        _tool(
            gira_smartsensor, "project_gira_smartsensor_picture_export", "Haus", _PATH
        ),
    ),
    "mcp-smartsensor-image": (
        ".x19",
        _tool(gira_smartsensor, "project_gira_smartsensor_compile", _PATH),
    ),
    "mcp-smartsensor": (
        ".rbg",
        _tool(gira_smartsensor, "project_gira_smartsensor_export", _PATH),
    ),
    "mcp-rcp-image": (".bin", _tool(rcp, "project_rcp_compile", _PATH)),
    "mcp-rcp": (".rcp", _tool(rcp, "project_rcp_export", _PATH)),
    "mcp-smarttouch": (
        ".stpl",
        _tool(smarttouch, "project_smarttouch_export_project", _PATH),
    ),
    "mcp-smarttouch-pid": (
        ".pid",
        _tool(smarttouch, "project_smarttouch_export_pid", _PATH),
    ),
    "mcp-mdt-library": (
        ".zip",
        _tool(project_tools, "project_export_mdt_symbol_library", _PATH),
    ),
    "mcp-mdt-visucontrol": (
        ".etsvcp",
        _tool(project_tools, "project_export_mdt_visucontrol", _PATH),
    ),
    "mcp-mdt-symbol": (
        ".png",
        _tool(project_tools, "project_export_mdt_symbol", _PATH, 0),
    ),
    "mcp-triton": (".prj", _tool(project_tools, "project_export_triton_prj", _PATH)),
    "mcp-product": (".knxprod", _product),
    "mcp-keyring": (".knxkeys", _keyring_file),
    "mcp-project-keyring": (
        ".knxkeys",
        _project_file("project_export_keyring", password="new-password"),
    ),
    "mcp-ga-xml": (".xml", _project_file("project_export_group_addresses")),
    "mcp-ga-csv": (
        ".csv",
        _project_file("project_export_group_addresses", file_format="csv"),
    ),
}


@pytest.fixture(autouse=True)
def frame(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Inside a frame, for the windows that draw where they take the dialog's answer."""
    for module in (gira_smartsensor, rcp):
        monkeypatch.setattr(
            module, "provider_for", lambda _device, m=module: m.PROVIDER
        )
    monkeypatch.setattr(gira_gateway, "export_xml", lambda *_args: b"new")
    monkeypatch.setattr(gira_gateway, "export_report", lambda *_args, **_kwargs: "new")
    monkeypatch.setattr(
        "editor_gui.plugins.project.ui.tools.open_path", lambda _path: True
    )
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.delta_time = 1 / 60
    imgui.new_frame()
    imgui.begin("window")
    yield
    imgui.end()
    imgui.end_frame()
    imgui.destroy_context(context)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    write_keyring(tmp_path / "source.knxkeys")
    folder = tmp_path / "exports"
    folder.mkdir()
    return folder


def _half(path: Path, data: bytes) -> None:
    with path.open("wb") as file:
        file.write(data[: len(data) // 2])
    raise OSError(28, FULL)


def _full_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on a file gets only half of its content, then the disk is full."""

    def write_text(path: Path, text: str, *_args: object, **_kwargs: object) -> None:
        _half(path, text.encode())

    monkeypatch.setattr(Path, "write_bytes", _half)
    monkeypatch.setattr(Path, "write_text", write_text)


@pytest.mark.parametrize("name", EXPORTS)
def test_an_export_that_fails_midway_leaves_the_folder_as_it_was(
    name: str, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix, export = EXPORTS[name]
    old = folder / f"old{suffix}"
    old.write_bytes(OLD)
    with monkeypatch.context() as patch:
        _full_disk(patch)
        assert FULL in export(old)
        assert FULL in export(folder / f"new{suffix}")
    assert old.read_bytes() == OLD
    assert list(folder.iterdir()) == [old]


@pytest.mark.parametrize("name", EXPORTS)
def test_an_export_replaces_the_file_and_leaves_no_other(
    name: str, folder: Path
) -> None:
    suffix, export = EXPORTS[name]
    old = folder / f"old{suffix}"
    old.write_bytes(OLD)
    assert FULL not in export(old)
    assert old.read_bytes() not in (OLD, b"")
    assert list(folder.iterdir()) == [old]
