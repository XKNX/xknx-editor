from __future__ import annotations

from collections.abc import Callable
from typing import Any

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionState
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.identification_stop_support import _Editor


def _ecg(short_address: int, active: bool, function: int = 2) -> bytes:
    """The telegram that starts or stops an identification: function, bitmap, state."""
    return bytes([function]) + (1 << short_address).to_bytes(8, "big") + bytes([active])


def _quit(editor: _Editor) -> None:
    """The editor ends: the connection closes first, then the project."""
    plugin: Any = ConnectionSession.__new__(ConnectionSession)
    plugin._api = editor.api
    plugin._busmonitor = plugin._interface = plugin._async_loop = None
    plugin._state = ConnectionState.CONNECTED
    plugin._session = 0
    plugin.shutdown()
    editor.connection.set_connection(None, None)
    editor.project.close()


def _open_another(editor: _Editor) -> None:
    other = ProjectService(CatalogService(editor.folder / "other.xknxcatalog"))
    other.set_logger(Logger(editor.log, "project"))
    other.new(editor.folder / "another.xknx")
    other.close()
    editor.project.open(editor.folder / "another.xknx")


_CLOSINGS: dict[str, Callable[[_Editor], object]] = {
    "close": lambda editor: editor.project.close(),
    "open": _open_another,
    "new": lambda editor: editor.project.new(editor.folder / "new.xknx"),
    "save as": lambda editor: editor.project.save_as(editor.folder / "copy.xknx"),
    "quit": _quit,
}
