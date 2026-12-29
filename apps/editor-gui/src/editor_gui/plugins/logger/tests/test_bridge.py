"""The stdlib->LogService bridge that surfaces the ``xknxeditor.*`` packages' logging (programming,
download, myknx, export, import) in the in-app Logger panel."""

from __future__ import annotations

import io
import logging
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

from xknxeditor.app import log_file
from xknxeditor.app.log_file import session_log, set_session_log
from xknxeditor.app.plugins.logger import service
from xknxeditor.app.plugins.logger.service import LogService


def test_bridge_forwards_package_logs_with_level_and_plugin():
    svc = LogService()
    logging.getLogger("xknxeditor.download.procedure").debug(
        "execute load control: %s", "LdCtrlWriteMem"
    )
    recs = svc.get_records()
    hit = next((r for r in recs if r.plugin == "download"), None)
    assert hit is not None
    assert hit.level == "debug"
    assert hit.event == "execute load control: LdCtrlWriteMem"  # %-args formatted


def test_bridge_surfaces_extra_fields_as_payload():
    svc = LogService()
    logging.getLogger("xknxeditor.proj.core.myknx_cert").info(
        "cert obtained", extra={"product_id": "X-1"}
    )
    hit = next((r for r in svc.get_records() if r.plugin == "project"), None)
    assert hit is not None
    assert hit.payload.get("product_id") == "X-1"


def test_an_exception_shows_on_its_line_and_its_traceback_in_the_copy():
    """Test an error logged with its exception (as xknx's failing background tasks are)
    names it on its line and keeps the traceback for the copied log."""
    from editor_gui.plugins.logger.ui import LogPanel

    svc = LogService()
    try:
        raise TimeoutError("L_DATA_CON timed out")
    except TimeoutError as err:
        logging.getLogger("xknx.core").error("Unexpected error in task", exc_info=err)
    hit = next(r for r in svc.get_records() if r.event == "Unexpected error in task")
    assert hit.payload["exception"] == "TimeoutError: L_DATA_CON timed out"
    assert hit.traceback.startswith("Traceback (most recent call last):")
    assert "test_bridge.py" in hit.traceback
    panel = LogPanel(lambda: [hit], lambda: 1, lambda: None)
    text = panel._record_as_text(hit)
    assert text.splitlines()[0].endswith("exception=TimeoutError: L_DATA_CON timed out")
    assert hit.traceback in text
    logging.getLogger("xknx.core").error("Plain error")
    plain = next(r for r in svc.get_records() if r.event == "Plain error")
    assert not plain.traceback and "exception" not in plain.payload
    assert len(panel._record_as_text(plain).splitlines()) == 1


def test_bridge_is_idempotent_across_instances():
    # Re-creating the service must not stack duplicate handlers on the shared package logger.
    LogService()
    LogService()
    pkg = logging.getLogger("xknxeditor")
    from xknxeditor.app.plugins.logger.service import _StdlibBridgeHandler

    for name in ("xknxeditor", "xknx.management", "xknx.log", "xknx"):
        bridges = [
            h
            for h in logging.getLogger(name).handlers
            if isinstance(h, _StdlibBridgeHandler)
        ]
        assert len(bridges) == 1, name
    assert pkg.propagate is False


def test_xknx_point_to_point_messages_are_logged_from_debug_on():
    # A telegram the device did not acknowledge, and its repetitions, show in a reported log.
    svc = LogService()
    logging.getLogger("xknx.management").info(
        "%s: timeout while waiting for ACK. Resending Telegram (%s/%s).", "1.1.16", 1, 3
    )
    logging.getLogger("xknx.management").debug("Received repeated sequence number 2")
    events = [(r.plugin, r.level, r.event) for r in svc.get_records()]
    assert (
        "xknx",
        "info",
        "1.1.16: timeout while waiting for ACK. Resending Telegram (1/3).",
    ) in events
    assert ("xknx", "debug", "Received repeated sequence number 2") in events


def test_other_xknx_messages_are_logged_from_warnings_on():
    svc = LogService()
    logging.getLogger("xknx.cemi").debug("Outgoing CEMI: every frame")
    logging.getLogger("xknx.log").debug("Sending: every frame")
    logging.getLogger("xknx.raw_socket").debug("Sending to USB: 0113")
    logging.getLogger("xknx.cemi").warning("Could not send CEMI frame")
    events = [r.event for r in svc.get_records() if r.plugin == "xknx"]
    assert events == ["Could not send CEMI frame"]


def test_the_connection_steps_are_logged_from_info_on():
    # e.g. how a KNX USB interface takes reports, or the address it turned out to have
    svc = LogService()
    logging.getLogger("xknx.log").info("Sending them over the control pipe")
    events = [(r.plugin, r.level, r.event) for r in svc.get_records()]
    assert ("xknx", "info", "Sending them over the control pipe") in events


def test_only_errors_of_the_app_itself_are_logged() -> None:
    """Its other messages are for developers."""
    svc = LogService()
    for name in (
        "editor_gui.app.background",
        "xknxeditor.app.concurrency",
        "xknxeditor.app.plugins.project.operations_service",
    ):
        logging.getLogger(name).warning("for developers")
        logging.getLogger(name).error("failed")
    logging.getLogger("xknxeditor.app.programming").error("for developers")
    assert [(r.plugin, r.event) for r in svc.get_records()] == [("app", "failed")] * 3


def test_the_same_warning_of_xknx_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: now[0])
    svc = LogService()
    cemi = logging.getLogger("xknx.cemi")
    for number in range(1000):
        cemi.warning("CEMI Frame failed to parse: %s", number)
        if number == 500:
            cemi.warning("Could not send CEMI frame")
            cemi.error("CEMI Frame failed to parse: %s", "an error")
    events = [r.event for r in svc.get_records()]
    assert events == [
        *(f"CEMI Frame failed to parse: {number}" for number in range(10)),
        "Could not send CEMI frame",
        "CEMI Frame failed to parse: an error",
    ]
    assert "repeats" in svc.get_records()[9].payload
    # Told once their time is over, also when nothing else is logged.
    svc.take_new()
    now[0] += 60
    (told,) = svc.take_new()
    assert (told.plugin, told.level) == ("xknx", "warning")
    assert told.payload == {
        "warning": "CEMI Frame failed to parse: %s",
        "not_logged": "990",
    }
    # Then the next ones are logged again.
    cemi.warning("CEMI Frame failed to parse: %s", "later")
    assert [r.event for r in svc.take_new()] == ["CEMI Frame failed to parse: later"]


def test_a_cleared_log_shows_a_repeated_warning_again() -> None:
    svc = LogService()
    cemi = logging.getLogger("xknx.cemi")
    for _ in range(30):
        cemi.warning("Could not send CEMI frame")
    svc.clear()
    assert svc.get_records() == []
    cemi.warning("Could not send CEMI frame")
    assert [r.event for r in svc.get_records()] == ["Could not send CEMI frame"]


def test_the_steps_of_an_operation_are_all_logged() -> None:
    svc = LogService()
    for _ in range(30):
        logging.getLogger("xknxeditor.download.procedure").warning("written again")
        logging.getLogger("xknx.management").info("Resending Telegram")
    assert len(svc.get_records()) == 60


def test_frames_are_logged_with_log_frames(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(log_file, "_max_size", log_file._max_size)  # pyright: ignore[reportPrivateUsage]
    frames = logging.getLogger("xknx.raw_socket")
    level, propagate = frames.level, frames.propagate
    try:
        svc = LogService()
        svc.log_frames()
        frames.debug("Sending to USB: %s", "0113")
        events = [(r.plugin, r.level, r.event) for r in svc.get_records()]
        assert ("xknx", "debug", "Sending to USB: 0113") in events
    finally:
        frames.handlers.clear()
        frames.setLevel(level)
        frames.propagate = propagate


def test_structlog_is_written_to_console_and_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    console = io.StringIO()
    monkeypatch.setattr(sys, "stdout", console)
    disk = io.StringIO()
    previous = session_log()
    set_session_log(disk)
    try:
        svc = LogService()
        svc.info("tee test", "app", value=42)
    finally:
        set_session_log(previous)

    assert "tee test" in console.getvalue()
    assert "tee test" in disk.getvalue()


def test_a_full_log_file_does_not_grow_by_what_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(log_file, "_max_size", 1000)
    path = tmp_path / "run.log"
    previous = session_log()
    with path.open("a", encoding="utf-8", buffering=1) as disk:
        set_session_log(disk)
        try:
            svc = LogService()
            for _ in range(100):
                svc.info("started", "app")
            size = path.stat().st_size
            for _ in range(100):
                svc.debug("again", "app")
                svc.info("again", "app")
                svc.warning("again", "app")
            assert path.stat().st_size == size
            svc.error("failed", "app")
        finally:
            set_session_log(previous)
            LogService()  # nothing goes on to the file closed here
    lines = path.read_text(encoding="utf-8").splitlines()
    assert "" not in lines and "failed" in lines[-1]
    assert "largest size" in lines[-2]


def test_the_frozen_app_console_is_the_log_file_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disk = io.StringIO()
    monkeypatch.setattr(sys, "stdout", disk)
    previous = session_log()
    set_session_log(disk)
    try:
        LogService().info("once", "app")
    finally:
        set_session_log(previous)

    assert disk.getvalue().count("once") == 1


def test_package_logs_reach_the_log_file() -> None:
    disk = io.StringIO()
    previous = session_log()
    set_session_log(disk)
    try:
        LogService()
        logging.getLogger("xknxeditor.proj.core.myknx_cert").error(
            "add product to workset failed: HTTP %s", 422
        )
    finally:
        set_session_log(previous)

    text = disk.getvalue()
    assert "add product to workset failed: HTTP 422" in text
    assert "plugin=project" in text


def test_every_line_of_the_log_file_has_its_local_date_and_time() -> None:
    disk = io.StringIO()
    previous = session_log()
    set_session_log(disk)
    before = datetime.now().replace(microsecond=0)
    try:
        service = LogService()
        service.info("opened", "app")
        logging.getLogger("xknxeditor.download").warning("repeated")
    finally:
        set_session_log(previous)
    after = datetime.now()

    lines = disk.getvalue().splitlines()
    assert len(lines) == 2
    for line in lines:
        time, _, rest = line.partition(" ")
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", time)
        assert before <= datetime.fromisoformat(time) <= after
        assert rest.startswith("[")


def test_editor_warnings_reach_stderr_but_not_the_panel(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Without a root handler Python writes warnings to stderr, captured by the packaged app.
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    LogService()
    service = LogService()
    logging.getLogger("xknxeditor.app.instances").warning("editor registry not written")
    assert capsys.readouterr().err == "editor registry not written\n"

    stream = io.StringIO()
    root.addHandler(logging.StreamHandler(stream))
    for name in ("xknxeditor.app.plugins.connection.ip_server", "editor_mcp.server"):
        logging.getLogger(name).warning("server warning")
    assert stream.getvalue() == "server warning\n" * 2
    assert not service.get_records()
