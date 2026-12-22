"""Save dialog through the XDG desktop portal.

The native file dialog's file-type list is the ETS 5 / ETS 6 choice. Zenity and
portable-file-dialogs draw that list but return only the path. The portal's
``SaveFile`` response includes the selected filter, so the exporter can tell the
two ``*.knxproj`` types apart.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import sys
import threading
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlparse

_BUS = "org.freedesktop.DBus"
_PORTAL = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"
_REQUEST = "org.freedesktop.portal.Request"
# Seconds the connection has to close.
_CLOSE_TIMEOUT = 5.0


def _file_uri_path(uri: str) -> str:
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return unquote(parsed.path)
    return uri


def parse_save_response(body: object) -> tuple[str, str] | None:
    """``(path, filter name)`` from a portal ``Response`` body with its variants
    unpacked, or ``None`` on cancel.

    ``filter name`` is empty when the portal omits ``current_filter``.
    """
    if not isinstance(body, list):
        raise ValueError("unexpected portal save response")
    items = cast(list[object], body)
    if len(items) < 2:
        raise ValueError("unexpected portal save response")
    code, results = items[0], items[1]
    if code != 0:
        return None
    if not isinstance(results, dict):
        raise ValueError("unexpected portal save results")
    fields = cast(dict[object, object], results)
    uris = fields.get("uris")
    if not isinstance(uris, list) or not uris:
        return None
    uri = cast(list[object], uris)[0]
    if not isinstance(uri, str):
        return None
    # A filter is a struct: its name and its patterns.
    chosen = fields.get("current_filter")
    name = ""
    if isinstance(chosen, tuple) and chosen:
        label = cast(tuple[object, ...], chosen)[0]
        name = label if isinstance(label, str) else ""
    return _file_uri_path(uri), name


class PortalSaveDialog:
    """A portal save dialog polled like ``portable_file_dialogs.save_file``.

    ``filters`` is ``(label, glob pattern)`` pairs. ``current`` is the label
    selected when the dialog opens. ``ready`` and ``result`` match the portable
    file dialog: ``result`` is the chosen path, or ``""`` when the user cancels
    or the portal call fails. ``selected_filter`` is the label they confirmed.
    """

    def __init__(
        self,
        title: str,
        default_name: str,
        filters: list[tuple[str, str]],
        *,
        current: str,
    ) -> None:
        self.title = title
        self.default_name = default_name
        self._filters = filters
        self._current = current
        self._path = ""
        self._selected_filter = ""
        self._error = ""
        self._done = threading.Event()
        threading.Thread(target=self._run, name="portal-save", daemon=True).start()

    @property
    def selected_filter(self) -> str:
        return self._selected_filter

    @property
    def error(self) -> str:
        return self._error

    def ready(self, timeout: int = 20) -> bool:
        del timeout  # the UI polls; blocking here would freeze the frame
        return self._done.is_set()

    def result(self) -> str:
        return self._path

    def _run(self) -> None:
        try:
            choice = asyncio.run(
                _save(self.title, self.default_name, self._filters, self._current)
            )
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
        else:
            if choice is not None:
                self._path, self._selected_filter = choice
        finally:
            self._done.set()


async def _save(
    title: str,
    default_name: str,
    filters: list[tuple[str, str]],
    current: str,
) -> tuple[str, str] | None:
    if sys.platform != "linux":
        raise OSError("the desktop portal is on Linux only")

    # Installed on Linux only. Plain imports, so that the type check on Linux and PyInstaller
    # notice when the library is missing.
    from dbus_fast import BusType, Message, MessageType, Variant, unpack_variants
    from dbus_fast.aio import MessageBus

    token = "xknx" + secrets.token_hex(8)
    patterns = [(label, [(0, pattern)]) for label, pattern in filters]
    selected = next((item for item in patterns if item[0] == current), patterns[0])
    options = {
        "handle_token": Variant("s", token),
        "current_name": Variant("s", default_name),
        "current_folder": Variant("ay", os.fsencode(Path.cwd())),
        "filters": Variant("a(sa(us))", patterns),
        "current_filter": Variant("(sa(us))", selected),
    }

    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    lost = asyncio.ensure_future(bus.wait_for_disconnect())
    try:
        sender = str(bus.unique_name)[1:].replace(".", "_")
        path = f"{_PORTAL_PATH}/request/{sender}/{token}"
        response: asyncio.Future[object] = asyncio.get_running_loop().create_future()

        def on_message(msg: Message) -> None:
            if (
                msg.message_type is MessageType.SIGNAL
                and msg.path == path
                and msg.interface == _REQUEST
                and msg.member == "Response"
                and not response.done()
            ):
                response.set_result(unpack_variants(msg.body))

        async def call(msg: Message) -> None:
            reply = await bus.call(msg)
            if reply.message_type is MessageType.ERROR:
                raise OSError(f"{reply.error_name}: {reply.body}")

        # Listening before the call: the response may come right after its reply.
        bus.add_message_handler(on_message)
        await call(
            Message(
                destination=_BUS,
                path="/org/freedesktop/DBus",
                interface=_BUS,
                member="AddMatch",
                signature="s",
                body=[
                    f"type='signal',sender='{_PORTAL}',interface='{_REQUEST}',"
                    f"member='Response',path='{path}'"
                ],
            )
        )
        await call(
            Message(
                destination=_PORTAL,
                path=_PORTAL_PATH,
                interface="org.freedesktop.portal.FileChooser",
                member="SaveFile",
                signature="ssa{sv}",
                body=["", title, options],
            )
        )
        # Open for as long as the user takes, unless the bus goes away.
        await asyncio.wait((response, lost), return_when=asyncio.FIRST_COMPLETED)
        if not response.done():
            raise ConnectionError("the session bus closed the connection")
        return parse_save_response(response.result())
    finally:
        bus.disconnect()
        # Closes the socket.
        with contextlib.suppress(Exception):
            async with asyncio.timeout(_CLOSE_TIMEOUT):
                await lost
