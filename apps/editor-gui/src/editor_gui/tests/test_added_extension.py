"""An export adds its extension to the name after the save dialog, which asked about the name as
it was typed: it never replaces the file the longer name belongs to."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.backups.plugin import BackupsPlugin
from editor_gui.plugins.connection.configured_ui import ConfiguredConnectionsDialog
from editor_gui.plugins.health.ui import HealthPanel
from editor_gui.plugins.keyring.ui import KeyringPanel
from editor_gui.plugins.monitor.table import TelegramView
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from editor_gui.plugins.project.ui.preflight_result import PreflightResultWindow
from editor_gui.plugins.project.ui.tools import ToolsPanel


def _closed(path: Path) -> Any:
    """A save dialog the user has closed with ``path``."""
    return SimpleNamespace(ready=lambda *_args: True, result=lambda: str(path))


def _ignore(*_args: object, **_kwargs: object) -> None:
    return None


def _keyring(path: Path) -> Path:
    panel: Any = SimpleNamespace(_save_dialog=_closed(path))
    KeyringPanel._poll_save_dialog(panel)
    return Path(panel._pending_export_path)


def _backup(path: Path) -> Path:
    exported: list[Path] = []
    plugin: Any = SimpleNamespace(
        _folder_dialog=None,
        _export_dialog=_closed(path),
        _exporting=object(),
        _export=lambda _backup, dest: exported.append(dest),
    )
    BackupsPlugin._poll_dialogs(plugin)
    return exported[0]


def _written(path: Path) -> Path:
    """The file an export wrote for the typed name ``path``."""
    new = [p for p in path.parent.iterdir() if p.read_bytes() != b"old"]
    assert len(new) == 1
    return new[0]


def _connections(path: Path) -> Path:
    dialog: Any = SimpleNamespace(
        _import_dialog=None,
        _export_dialog=_closed(path),
        export_data=lambda: b"new",
        _notify=_ignore,
        _warn=pytest.fail,
    )
    ConfiguredConnectionsDialog._poll_file_dialogs(dialog)
    return _written(path)


def _health(path: Path) -> Path:
    panel: Any = SimpleNamespace(_save=_closed(path), _export=("new", 1))
    HealthPanel._poll_save(panel)
    return _written(path)


def _monitor(path: Path) -> Path:
    view: Any = SimpleNamespace(_pending_export=[], _pending_state=None, _message=None)
    TelegramView._write_export(view, str(path))
    return _written(path)


def _memory(path: Path) -> Path:
    window: Any = SimpleNamespace(
        _save_dialog=_closed(path),
        _save_seg_id="RS-04",
        _save_data=b"new",
        _ref_dialog=None,
    )
    MemoryPreviewWindow._poll_dialogs(window)
    return _written(path)


def _preflight(path: Path) -> Path:
    window: Any = SimpleNamespace(
        _save_dialog=_closed(path),
        _save_text="new",
    )
    PreflightResultWindow._poll_export(window)
    return _written(path)


def _labels(path: Path) -> Path:
    panel: Any = SimpleNamespace(
        _label_dialog=_closed(path),
        _label_open_after=False,
        _label_prints_sheet=False,
        _label_content="new",
    )
    ToolsPanel._poll_label_dialog(panel)
    return _written(path)


@pytest.mark.parametrize(
    ("export", "extension"),
    [
        (_keyring, ".knxkeys"),
        (_connections, ".xml"),
        (_health, ".csv"),
        (_monitor, ".xml"),
        (_memory, ".bin"),
        (_preflight, ".txt"),
        (_labels, ".csv"),
    ],
)
def test_an_export_replaces_no_file_the_dialog_did_not_ask_about(
    tmp_path: Path, export: Callable[[Path], Path], extension: str
) -> None:
    old = tmp_path / f"Haus{extension}"
    old.write_bytes(b"old")
    assert export(tmp_path / "Garage") == tmp_path / f"Garage{extension}"
    (tmp_path / f"Garage{extension}").unlink(missing_ok=True)
    assert export(tmp_path / "Haus") == tmp_path / "Haus"
    assert old.read_bytes() == b"old"


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("Garage", "Garage.xknx"),
        ("Haus 2.1", "Haus 2.1.xknx"),
        ("Neu.XKNX", "Neu.XKNX"),
        # The dialog asked about replacing this one.
        ("Haus 2.0.xknx", "Haus 2.0.xknx"),
        # Not about these.
        ("Haus 2.0", "Haus 2.0 (2).xknx"),
        ("Haus", "Haus (3).xknx"),
    ],
)
def test_an_exported_backup_is_a_project_file_and_replaces_none_unasked(
    tmp_path: Path, typed: str, expected: str
) -> None:
    for name in ("Haus 2.0", "Haus", "Haus (2)"):
        (tmp_path / f"{name}.xknx").write_bytes(b"old")
    assert _backup(tmp_path / typed) == tmp_path / expected
