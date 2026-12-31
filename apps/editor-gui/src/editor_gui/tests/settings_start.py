"""Run by ``test_settings_start.py`` in a process of its own: the editor, without its window, started
again and again in a data folder of its own. Prints what each start came to as JSON."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from imgui_bundle import hello_imgui, imgui

from editor_gui import classic as main
from editor_gui import theme
from xknxeditor.app import settings, signing_key, trace_key
from xknxeditor.app.plugins.catalog.alternative import AlternativeSettings
from xknxeditor.app.settings import load_settings, save_settings, take_problems

# What each file holds before one of them is damaged: nothing of it is a default.
FILES: dict[str, dict[str, Any]] = {
    "app": {
        "font_scale": 1.5,
        "recent_files": ["/a.xknx"],
        "memory_use": "low",
        "open_last_project": True,
        "description_first": True,
        "update_check_enabled": False,
        "export_schema": "20",
        "export_method": "ets",
        "export_method_ets5": "none",
        "highlight_changes": False,
        "show_context_help": False,
        "bottom_expanded": True,
        "project_log_hidden": True,
        "table_generation": 3,
        "extended_copy": {"devices": {}},
        "ga_export": {"format": "csv"},
        "help_height": 200.0,
    },
    "mcp": {"host": "0.0.0.0", "port": "8799", "token": "s3cret", "running": False},
    "mcp_tools": {"discovery": "search", "read_only": True},
    "connection": {
        "controller_ip": "192.0.2.1",
        "multicast_group": "239.1.2.3",
        "connection_type": "tunneling_tcp",
        "last_interface": "192.0.2.2:3700",
        "preferred_gateway_ip": "192.0.2.2",
        "usb_interface": None,
        "usb_interface_addresses": {"0681:0014:": "1.1.250"},
        "usb_local_device": False,
        "ip_server": {"enabled": False, "port": 3700},
        "serial_number_downloads": False,
        "connect_at_startup": False,
        "use_project_bus_connection": True,
        "configured_connections": ["Type=IpTunneling;HostAddress=192.0.2.9;Name=Home"],
        "block_bus_writes": False,
        "protected_group_addresses": "1/2/3",
        "confirmation_timeout": 4.0,
        "acknowledgement_timeout": 5.0,
        "response_timeout": 6.0,
    },
    "monitor": {"max_records": {"group": 500}, "persist": True, "max_file_mb": 7},
    "health": {"hidden_checks": {"guid": ["unlinked"]}},
    "catalog": {
        "vd_passwords": ["pw"],
        "market": "DE",
        "only_product_language": True,
    },
    "alternative_catalog": {
        "base_url": "https://catalog.example",
        "user": "u",
        "password": "s3cret",
    },
    "web": {"download_choices": {"Save": True}},
    "backups": {"folder": "/backups", "on_close": True, "interval_minutes": 30},
    "home_assistant": {"auto_update": False},
    "security": {"ask_certificate_on_add": False},
    "memory_caps": {"M-0083_A-1": {"IpTunneling": {"cap": 40, "since": 1}}},
    "myknx_oauth": {"client_id": "id", "client_secret": "s3cret"},
    "trace_key": {"key": "00" * 32, "iv": "00" * 16, "marker": "x"},
    "signing_key": {"modulus": "ff", "private_exponent": "3", "public_exponent": "5"},
}
WRONG: list[Any] = [
    None,
    "x",
    -1,
    float("inf"),
    float("nan"),
    10**400,
    True,
    [],
    [1],
    {},
    {"a": 1},
    {"group": 10**400, "port": [1]},
]
DAMAGED = {
    "empty": b"",
    "cut off": b'{"a": 1, "b',
    "no text": b"\xff\xfe\x00",
    "a list": b"[1]",
    "nested": b"[" * 100_000,
}


class Editor:
    """An editor that has started, as far as it goes without a window."""

    def __init__(self) -> None:
        with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
            self.app: Any = main.KnxGuiApp(Path("catalog.xknxcatalog"))
        # Read by the running editor.
        trace_key.apply_cached_key()
        signing_key.apply_cached_key()
        theme.apply_start_style()
        self.app._apply_memory_use()
        self.app._recent_files()
        self.app._last_project_to_reopen()
        self.app._project_plugin.extended_copy_options()
        self.app._project_plugin.ga_name_template()
        AlternativeSettings.load()
        self.settings = {
            s.key: s for p in self.app._settings_pages() for s in p.settings
        }

    def values(self) -> dict[str, Any]:
        """What the Settings window shows, as text."""
        return {
            key: json.dumps(s.get(), default=str)
            for key, s in self.settings.items()
            if s.get is not None
        }


def reset(folder: Path) -> None:
    settings._lost.clear()  # pyright: ignore[reportPrivateUsage]
    for old in folder.glob("*.json*"):
        old.unlink()
    for name, data in FILES.items():
        save_settings(name, data)


def start(folder: Path, name: str) -> dict[str, Any]:
    settings._told.clear()  # pyright: ignore[reportPrivateUsage]
    # On Windows each start wraps them once more, for the colours of the console.
    streams = sys.stdout, sys.stderr
    try:
        editor = Editor()
        values = editor.values()
        # Some files are read only once they are needed.
        load_settings(name)
    except Exception as error:
        return {"error": repr(error)[:300]}
    finally:
        sys.stdout, sys.stderr = streams
    return {
        "values": values,
        "problems": [
            [p.kind, p.path.name, p.kept.name if p.kept else None]
            for p in take_problems()
        ],
        "others": [n for n in FILES if n != name and load_settings(n) != FILES[n]],
        "connect": editor.app._connection_session.connect_at_startup,
        "protected": json.loads(values["protected_group_addresses"]),
        "blocked": editor.app._connection_service.block_bus_writes,
    }


def damaged_files(folder: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, data in FILES.items():
        path = folder / f"{name}.json"
        for what, raw in DAMAGED.items():
            reset(folder)
            path.write_bytes(raw)
            out[f"{name}: {what}"] = start(folder, name)
        for index, value in enumerate(WRONG):
            reset(folder)
            path.write_text(json.dumps(dict.fromkeys(data, value)), encoding="utf-8")
            out[f"{name}: wrong {index}"] = start(folder, name)
        reset(folder)
        path.write_text(json.dumps({**data, "from_later": {"a": 1}}), encoding="utf-8")
        out[f"{name}: newer"] = start(folder, name)
        reset(folder)
        real = settings._read  # pyright: ignore[reportPrivateUsage]

        def read(asked: Path, *, patient: bool = True) -> bytes | None:
            if asked == path:  # noqa: B023 - used in this round only
                raise PermissionError
            return real(asked, patient=patient)  # noqa: B023

        with patch.object(settings, "_read", read):
            out[f"{name}: unreadable"] = start(folder, name)
    return out


# Each setting that is stored, and another value than it starts with.
CHANGES: dict[str, Any] = {
    "language": "de",
    "product_language": "fr-FR",
    "font_scale": 130,
    "update_check": False,
    "memory_use": "low",
    "open_last_project": True,
    "description_first": True,
    "export_format": "20",
    "export_method": "myknx",
    "export_method_ets5": "ets",
    "connection_type": "tunneling_tcp",
    "gateway_ip": "192.0.2.7",
    "use_project_bus_connection": True,
    "connect_at_startup": True,
    "block_bus_writes": True,
    "protected_group_addresses": "1/2/3 7/",
    "use_serial_number": False,
    "confirmation_timeout": 9,
    "acknowledgement_timeout": 8,
    "response_timeout": 7,
    "backup_folder": "/somewhere",
    "backup_on_close": True,
    "backup_interval": True,
    "backup_interval_minutes": 45,
    "backup_expire_days": 12,
    "backup_keep_newest": 4,
    # Last: the two before are off without it.
    "backup_expire": False,
    "mcp_host": "localhost",
    "mcp_port": "8801",
    "mcp_token": "t0ken",
    "mcp_read_only": True,
    "mcp_tool_discovery": "catalog",
    "max_telegrams": 700,
    "max_bus_telegrams": 800,
    "max_activity_telegrams": 900,
    "persist_telegrams": True,
    "max_telegram_file_mb": 21,
}


def changed_settings(folder: Path, by: str) -> dict[str, Any]:
    """Every setting changed over MCP or as the window does, and read after a restart."""
    for old in folder.glob("*.json*"):
        old.unlink()
    editor = Editor()
    before = editor.values()
    writable = sorted(k for k, s in editor.settings.items() if s.set is not None)
    if by == "mcp":
        from editor_mcp.server import build_server
        from editor_mcp.tests.server_support import _build_ctx
        from fastmcp import Client

        from xknxeditor.app.settings_model import SettingsModel

        ctx = _build_ctx(Path(tempfile.mkdtemp(dir=folder)))
        ctx.settings = SettingsModel(editor.app._settings_pages)

        async def change() -> str:
            async with Client(build_server(ctx)) as client:
                for key, value in CHANGES.items():
                    await client.call_tool("settings_set", {"key": key, "value": value})
                return str(await client.call_tool("settings_get", {}))

        told = asyncio.run(change())
    else:
        told = ""
        for key, value in CHANGES.items():
            editor.settings[key].set(value)
    changed = editor.values()
    settings._known.clear()  # pyright: ignore[reportPrivateUsage]
    from editor_gui.strings import set_locale

    stored = load_settings("app")
    set_locale(str(stored.get("locale")))
    from xknxeditor.app.languages import set_product_language

    set_product_language(stored.get("product_language"))
    return {
        "before": before,
        "changed": changed,
        "restarted": Editor().values(),
        "writable": writable,
        "told": told,
    }


def run() -> None:
    imgui.create_context()
    folder = settings.config_dir()
    # Never the user's own.
    assert folder.resolve().is_relative_to(Path.cwd().resolve()), folder
    params = hello_imgui.RunnerParams()
    with patch.object(hello_imgui, "get_runner_params", lambda: params):
        result = (
            damaged_files(folder)
            if sys.argv[1] == "damaged"
            else changed_settings(folder, sys.argv[1])
        )
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    run()
