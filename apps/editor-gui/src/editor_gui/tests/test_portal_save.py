"""The Linux desktop portal's save dialog: its response carries the file-type filter the user
confirmed, and the dialog itself is tried against a portal on a private session bus."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui import portal_save
from editor_gui.portal_save import PortalSaveDialog, parse_save_response
from xknxeditor.app.tests.waiting import until

_ETS5 = "ETS 5 Project (*.knxproj)"
_ETS6 = "ETS 6 Project (*.knxproj)"

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="the desktop portal")
private_bus = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("dbus-daemon") is None,
    reason="a private D-Bus session bus",
)


def test_parse_save_response_reads_path_and_filter() -> None:
    body = [
        0,
        {
            "uris": ["file:///home/steve/ETS%206.knxproj"],
            "current_filter": (_ETS5, [(0, "*.knxproj")]),
        },
    ]
    assert parse_save_response(body) == ("/home/steve/ETS 6.knxproj", _ETS5)


def test_parse_save_response_cancel() -> None:
    body: list[object] = [1, {}]
    assert parse_save_response(body) is None


def test_parse_save_response_without_filter() -> None:
    body = [0, {"uris": ["file:///tmp/project.knxproj"]}]
    assert parse_save_response(body) == ("/tmp/project.knxproj", "")


def test_parse_save_response_without_a_file() -> None:
    body: list[object] = [0, {"uris": []}]
    assert parse_save_response(body) is None


@pytest.mark.parametrize("body", [None, [], [0], [0, "uris"]])
def test_parse_save_response_refuses_another_body(body: object) -> None:
    with pytest.raises(ValueError, match="unexpected portal save"):
        parse_save_response(body)


# Knows no services to start, so the desktop portal of the computer running the tests stays out.
_BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


def _dialog() -> PortalSaveDialog:
    return PortalSaveDialog(
        "Export Project",
        "house.knxproj",
        [(_ETS6, "*.knxproj"), (_ETS5, "*.knxproj")],
        current=_ETS6,
    )


async def _finished(dialog: PortalSaveDialog) -> None:
    await until(dialog.ready, "the end of the dialog")


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        (
            ("/home/steve/House.knxproj", _ETS5),
            ("/home/steve/House.knxproj", _ETS5, ""),
        ),
        (None, ("", "", "")),
        (OSError("no bus"), ("", "", "OSError: no bus")),
    ],
    ids=["chosen", "canceled", "failed"],
)
def test_the_answer_is_there_once_the_dialog_is_over(
    monkeypatch: pytest.MonkeyPatch,
    answer: tuple[str, str] | Exception | None,
    shown: tuple[str, str, str],
) -> None:
    """Without a portal, so on every system."""
    go = threading.Event()

    async def save(*_args: object) -> tuple[str, str] | None:
        assert go.wait(60)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(portal_save, "_save", save)
    dialog = _dialog()
    assert not dialog.ready()
    assert (dialog.result(), dialog.selected_filter, dialog.error) == ("", "", "")
    go.set()
    asyncio.run(_finished(dialog))
    assert (dialog.result(), dialog.selected_filter, dialog.error) == shown


@linux_only
def test_without_a_bus_the_dialog_fails_at_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not before it: a missing D-Bus library would be an ImportError. Needs no D-Bus daemon, so
    it runs on every Linux."""
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/bus")
    dialog = _dialog()
    asyncio.run(_finished(dialog))
    assert dialog.error.startswith("FileNotFoundError")
    assert dialog.result() == ""


@pytest.fixture
def bus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[subprocess.Popen[str]]:
    """A session bus of its own, the one the dialog connects to."""
    config = tmp_path / "bus.conf"
    config.write_text(_BUS_CONFIG, encoding="utf-8")
    daemon = subprocess.Popen(
        ["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address=1"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert daemon.stdout is not None
        address = daemon.stdout.readline().strip()
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        yield daemon
    finally:
        daemon.terminate()
        daemon.wait(60)


async def _portal(answer: Any) -> tuple[Any, list[Any]]:
    """A desktop portal whose ``SaveFile`` is answered by ``answer(call)``, with the calls it
    got."""
    from dbus_fast import BusType, Message
    from dbus_fast.aio import MessageBus

    portal = await MessageBus(bus_type=BusType.SESSION).connect()
    calls: list[Any] = []

    def handle(msg: Message) -> Message | bool | None:
        if msg.member != "SaveFile":
            return None
        calls.append(msg)
        return answer(portal, msg)

    portal.add_message_handler(handle)
    await portal.request_name("org.freedesktop.portal.Desktop")
    return portal, calls


def _respond(code: int, results: dict[str, Any]) -> Any:
    """Answers ``SaveFile`` as a portal does: the request's path, then its ``Response``."""
    from dbus_fast import Message

    def answer(portal: Any, msg: Message) -> bool:
        sender = str(msg.sender)[1:].replace(".", "_")
        token = msg.body[2]["handle_token"].value
        path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        portal.send(Message.new_method_return(msg, "o", [path]))
        portal.send(
            Message(
                destination=msg.sender,
                path=path,
                interface="org.freedesktop.portal.Request",
                member="Response",
                message_type=_signal(),
                signature="ua{sv}",
                body=[code, results],
            )
        )
        return True  # answered here

    return answer


def _signal() -> Any:
    from dbus_fast import MessageType

    return MessageType.SIGNAL


@private_bus
def test_the_portal_returns_the_path_and_the_confirmed_type(
    bus: subprocess.Popen[str],
) -> None:
    from dbus_fast import Variant

    async def scenario() -> tuple[PortalSaveDialog, Any]:
        chosen = (_ETS5, [(0, "*.knxproj")])
        portal, calls = await _portal(
            _respond(
                0,
                {
                    "uris": Variant("as", ["file:///home/steve/My%20House.knxproj"]),
                    "current_filter": Variant("(sa(us))", chosen),
                },
            )
        )
        dialog = _dialog()
        await _finished(dialog)
        portal.disconnect()
        return dialog, calls[0]

    dialog, call = asyncio.run(scenario())
    assert dialog.error == ""
    assert dialog.result() == "/home/steve/My House.knxproj"
    assert dialog.selected_filter == _ETS5

    assert call.path == "/org/freedesktop/portal/desktop"
    assert call.interface == "org.freedesktop.portal.FileChooser"
    parent, title, options = call.body
    assert (parent, title) == ("", "Export Project")
    assert options["current_name"].value == "house.knxproj"
    assert options["current_folder"].value == os.fsencode(Path.cwd())
    assert options["filters"].signature == "a(sa(us))"
    assert options["filters"].value == [
        (_ETS6, [(0, "*.knxproj")]),
        (_ETS5, [(0, "*.knxproj")]),
    ]
    assert options["current_filter"].value == (_ETS6, [(0, "*.knxproj")])


@private_bus
def test_a_cancelled_portal_dialog_is_no_error(bus: subprocess.Popen[str]) -> None:
    async def scenario() -> PortalSaveDialog:
        portal, _calls = await _portal(_respond(1, {}))
        dialog = _dialog()
        await _finished(dialog)
        portal.disconnect()
        return dialog

    dialog = asyncio.run(scenario())
    assert (dialog.error, dialog.result(), dialog.selected_filter) == ("", "", "")


@private_bus
def test_a_portal_that_refuses_the_dialog_is_an_error(
    bus: subprocess.Popen[str],
) -> None:
    from dbus_fast import Message

    def refuse(_portal: Any, msg: Message) -> Message:
        return Message.new_error(
            msg, "org.freedesktop.DBus.Error.UnknownMethod", "no file chooser"
        )

    async def scenario() -> PortalSaveDialog:
        portal, _calls = await _portal(refuse)
        dialog = _dialog()
        await _finished(dialog)
        portal.disconnect()
        return dialog

    dialog = asyncio.run(scenario())
    assert "no file chooser" in dialog.error
    assert dialog.result() == ""


@private_bus
def test_without_a_portal_the_dialog_is_an_error(bus: subprocess.Popen[str]) -> None:
    dialog = _dialog()
    asyncio.run(_finished(dialog))
    assert "ServiceUnknown" in dialog.error
    assert dialog.result() == ""


@private_bus
def test_a_lost_bus_ends_an_open_dialog(bus: subprocess.Popen[str]) -> None:
    from dbus_fast import Message

    asked = threading.Event()

    def open_only(_portal: Any, msg: Message) -> Message:
        asked.set()
        return Message.new_method_return(msg, "o", ["/open"])

    async def scenario() -> PortalSaveDialog:
        await _portal(open_only)
        dialog = _dialog()
        await until(asked.is_set, "the question to the portal")
        await asyncio.sleep(0.1)
        assert not dialog.ready()
        bus.terminate()
        await _finished(dialog)
        return dialog

    dialog = asyncio.run(scenario())
    assert dialog.error.startswith("ConnectionError")
    assert dialog.result() == ""
