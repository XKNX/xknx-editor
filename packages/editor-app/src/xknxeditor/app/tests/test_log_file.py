"""Each run logs to its own file in the log folder; only the newest runs' files are kept."""

from __future__ import annotations

import io
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app import log_file, settings
from xknxeditor.app.log_file import (
    LoggedStream,
    PlainTextFile,
    session_log,
    set_session_log,
)


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    logs = tmp_path / "Logs"
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(log_file, "log_dir", lambda: logs)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    previous = session_log()
    set_session_log(None)
    yield logs
    session_log().close()
    set_session_log(previous)


def test_a_run_logs_to_its_own_file(folder: Path) -> None:
    log = session_log()
    assert session_log() is log
    log.write("started\n")
    (path,) = folder.glob("xknx-editor_*.log")
    assert path.name.endswith(f"_{os.getpid()}.log")
    assert path.read_text(encoding="utf-8") == "started\n"


def test_only_the_newest_runs_are_kept(folder: Path) -> None:
    folder.mkdir()
    old = [
        folder / f"xknx-editor_2026-10-{day:02d}_10-00-00_1.log" for day in range(1, 13)
    ]
    for path in old:
        path.write_text("x", encoding="utf-8")
    legacy = Path(tempfile.gettempdir()) / "xknx-editor.log"
    legacy.write_text("x", encoding="utf-8")

    session_log()

    kept = sorted(folder.glob("xknx-editor_*.log"))
    assert len(kept) == 10
    assert kept[:9] == old[3:]
    assert not legacy.exists()


def test_the_file_gets_no_colour_codes() -> None:
    sink = io.StringIO()
    PlainTextFile(sink).write(
        "\x1b[2m14:56:26\x1b[0m [\x1b[32m\x1b[1mdebug    \x1b[0m] started\n"
    )
    assert sink.getvalue() == "14:56:26 [debug    ] started\n"


def _line(level: str, text: str) -> str:
    return f"\x1b[2m14:56:26\x1b[0m [\x1b[32m{level:<9}\x1b[0m] {text}\n"


def test_a_log_of_the_largest_size_takes_only_errors(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(log_file, "_max_size", 1000)
    log = session_log()
    file, other = PlainTextFile(log), PlainTextFile(log)
    for _ in range(100):
        file.write(_line("warning", "again"))
        other.write(_line("info", "again"))
    (path,) = folder.glob("xknx-editor_*.log")
    size = path.stat().st_size
    assert size < 1200
    file.write(_line("debug", "again"))
    assert path.stat().st_size == size
    file.write(_line("error", "failed"))
    file.write("Traceback (most recent call last):\n")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert sum("largest size" in line for line in lines) == 1
    assert lines[-2:] == [
        "14:56:26 [error    ] failed",
        "Traceback (most recent call last):",
    ]


def test_the_log_is_larger_with_every_frame(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(log_file, "_max_size", 10)
    log = session_log()
    log_file.keep_more()
    for _ in range(3):
        PlainTextFile(log).write(_line("debug", "frame"))
    (path,) = folder.glob("xknx-editor_*.log")
    assert path.read_text(encoding="utf-8").count("frame") == 3


def test_a_logged_stream_writes_to_both_and_stays_the_stream() -> None:
    class Terminal(io.StringIO):
        encoding = "cp1252"

        def isatty(self) -> bool:
            return True

    terminal, log = Terminal(), io.StringIO()
    stream = LoggedStream(terminal, log)
    print("\x1b[31mfailed\x1b[0m", file=stream, flush=True)
    assert terminal.getvalue() == "\x1b[31mfailed\x1b[0m\n"
    assert log.getvalue() == "failed\n"
    assert stream.isatty()
    assert stream.encoding == "cp1252"


def test_the_stream_gets_the_text_when_the_log_cannot_be_written() -> None:
    terminal, log = io.StringIO(), io.StringIO()
    log.close()
    print("failed", file=LoggedStream(terminal, log))
    assert terminal.getvalue() == "failed\n"


def test_a_name_that_is_no_utf8_is_logged(folder: Path) -> None:
    print("bad name \udcff", file=session_log())
    (path,) = folder.glob("xknx-editor_*.log")
    assert path.read_text(encoding="utf-8") == "bad name \\udcff\n"


def test_the_editor_runs_without_a_log_file_it_cannot_open(folder: Path) -> None:
    folder.write_text("no folder", encoding="utf-8")
    log = session_log()
    log.write("started\n")
    assert session_log() is log
    (problem,) = settings.take_problems()
    assert (problem.kind, problem.path) == ("no_log", folder)
    assert problem.detail


def test_a_full_disk_does_not_end_the_editor(folder: Path) -> None:
    class Full(io.StringIO):
        def write(self, _text: str) -> int:
            raise OSError(28, "disk full")

        def flush(self) -> None:
            raise OSError(28, "disk full")

    log = PlainTextFile(Full())
    for _ in range(2):
        print("started", file=log, flush=True)
    # Told once.
    assert [(p.kind, p.detail) for p in settings.take_problems()] == [
        ("no_log", "disk full")
    ]
