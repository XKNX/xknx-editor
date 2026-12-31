"""Local-ETS re-export wrapper: detection, output parsing and error handling with a mocked backend.

The real run needs Windows with a licensed ETS; here the subprocess is replaced with canned output.
"""

from __future__ import annotations

import io
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from xknxeditor.proj.core import ets_export
from xknxeditor.proj.core.ets_export import (
    EtsExportError,
    EtsInstall,
    detect_ets,
    detect_ets5,
    ets5_local_sign,
    ets_local_add,
    ets_local_sign,
)

_REQUIRED = (
    "ETS6N.exe",
    "ETS6N.exe.config",
    "Autofac.dll",
    "Knx.Ets.Sdk.dll",
    "Knx.Ets.ObjectModel.dll",
    "Knx.Ets.Xml.ObjectModel.dll",
    "Knx.Ets.ViewModel.dll",
    "Knx.Ets.HawkNET.dll",
    "Knx.Ets.ObjectModelWindowsBase.dll",
)

_ETS5_REQUIRED = (
    "ets5n.exe",
    "ETS5N.exe.config",
    "Autofac.dll",
    "Knx.Ets.Sdk.dll",
    "Knx.Ets.ObjectModel.dll",
    "Knx.Ets.Xml.ObjectModel.dll",
    "Knx.Ets.ViewModel.dll",
    "Knx.Ets.HawkNET.dll",
    "Knx.Ets.XmlSigning.dll",
)


@pytest.fixture
def helper_log() -> Iterator[list[logging.LogRecord]]:
    """The records of the export module's logger (attached directly: the editor's log service stops
    the ``xknxeditor`` loggers from propagating to the root, where ``caplog`` listens)."""
    records: list[logging.LogRecord] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _Collect(logging.DEBUG)
    logger = ets_export.logger
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)


def _fake_install(tmp_path: Path, name: str, files: tuple[str, ...]) -> Path:
    directory = tmp_path / name
    directory.mkdir()
    for member in files:
        (directory / member).write_bytes(b"")
    return directory


class _FakeInput(io.TextIOWrapper):
    """The standard input of the helper, keeping what was written when it is closed."""

    def __init__(self, encoding: str) -> None:
        super().__init__(io.BytesIO(), encoding=encoding, newline="")
        self.written = b""

    def close(self) -> None:
        if not self.closed:
            self.flush()
            assert isinstance(self.buffer, io.BytesIO)
            self.written = self.buffer.getvalue()
        super().close()


class _FakeProc:
    def __init__(
        self, lines: list[str], returncode: int, stdin: io.TextIOWrapper | None = None
    ) -> None:
        self.stdin = stdin
        self.stdout: Iterator[str] = iter(f"{line}\n" for line in lines)
        self.returncode = returncode

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode

    def kill(self) -> None:  # pragma: no cover - not reached in these tests
        pass


def _patch_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    lines: list[str],
    *,
    version: str = "6.4.1",
    tested: bool = True,
    returncode: int = 0,
    write_output: bool = True,
    detect_name: str = "detect_ets",
    build_name: str = "build_ets_export_exe",
) -> None:
    """Wire a fake install + fake subprocess (which writes the output file like the real helper)."""
    install = EtsInstall(str(tmp_path / "ETS"), version, tested)
    monkeypatch.setattr(ets_export, detect_name, lambda ets_dir=None: install)
    monkeypatch.setattr(
        ets_export, build_name, lambda build_dir: Path(build_dir) / "helper.exe"
    )

    def _popen(cmd: list[str], *a: object, **k: object) -> _FakeProc:
        if write_output:
            Path(cmd[3]).write_bytes(
                b"signed"
            )  # cmd = [exe, ets-dir, input, output, ...]
        return _FakeProc(lines, returncode)

    monkeypatch.setattr(ets_export.subprocess, "Popen", _popen)


def test_detect_keys_off_host_exe(tmp_path: Path) -> None:
    directory = _fake_install(tmp_path, "ETS6", _REQUIRED)
    assert detect_ets(str(directory)) is not None
    # A missing runtime dependency no longer hides the install (the helper verifies it at run time).
    (directory / "Autofac.dll").unlink()
    assert detect_ets(str(directory)) is not None
    # The host executable is the defining signal.
    (directory / "ETS6N.exe").unlink()
    assert detect_ets(str(directory)) is None


def test_detect_local_ets_reports_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = _fake_install(tmp_path, "ETS6", _REQUIRED)
    monkeypatch.setattr(ets_export, "_ets_roots", lambda: [str(directory)])
    report = ets_export.detect_local_ets()
    assert report.ets6 is not None
    assert report.install is report.ets6
    assert report.is_ets5 is False
    assert any("ETS 6 detected" in line for line in report.probed)
    # A missing dependency is reported but does not suppress detection.
    (directory / "Autofac.dll").unlink()
    report = ets_export.detect_local_ets()
    assert report.ets6 is not None
    assert any("missing dependencies" in line for line in report.probed)


def test_detect_ets5_requires_every_file(tmp_path: Path) -> None:
    directory = _fake_install(tmp_path, "ETS5", _ETS5_REQUIRED)
    assert detect_ets5(str(directory)) is not None
    # An ETS6-only file set is not an ETS5 install, and vice versa.
    assert detect_ets(str(directory)) is None
    (directory / "ets5n.exe").unlink()
    assert detect_ets5(str(directory)) is None


@pytest.mark.parametrize("ets5", [False, True])
@pytest.mark.parametrize(
    "message",
    [
        "No signing licence was found. Use 'Export Without Certificate'.",
        "Licence enumeration timed out. Check the dongle connection.",
        "ETS is running. Close ETS and try again.",
        "Another export through ETS is running. Wait for it to finish and try again.",
        "The saved MyKNX session could not restore a signing licence without interaction. "
        "Start ETS, sign in to MyKNX, close ETS, then try again.",
        "Closing and saving the MyKNX session failed; nothing was written.",
        "ETS wrote no certificate; nothing was written.",
        "The certificate was not validated; nothing was written.",
    ],
)
def test_sign_preserves_helper_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ets5: bool, message: str
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    dest = tmp_path / "out.knxproj"
    dest.write_bytes(b"previous export")
    _patch_run(
        monkeypatch,
        tmp_path,
        ["STAGE=licence", f"ERROR={message}"],
        version="5.7.1428" if ets5 else "6.4.1",
        detect_name="detect_ets5" if ets5 else "detect_ets",
        build_name="build_ets5_export_exe" if ets5 else "build_ets_export_exe",
        returncode=1,
        write_output=False,
    )
    sign = ets5_local_sign if ets5 else ets_local_sign
    with pytest.raises(EtsExportError) as exc:
        sign(source, dest, build_dir=tmp_path)
    assert str(exc.value) == message
    assert dest.read_bytes() == b"previous export"
    assert source.read_bytes() == b"zip"


@pytest.mark.parametrize("ets5", [False, True])
@pytest.mark.parametrize(
    "fields",
    [
        [],
        ["CERT=false", "VALIDATION=false"],
        ["CERT=true", "VALIDATION=false"],
        ["CERT=false", "VALIDATION=true"],
        ["CERT=true"],
        ["VALIDATION=true"],
    ],
)
def test_sign_rejects_success_without_validated_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ets5: bool, fields: list[str]
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(
        monkeypatch,
        tmp_path,
        [*fields, "STATUS=ok"],
        version="5.7.1428" if ets5 else "6.4.1",
        detect_name="detect_ets5" if ets5 else "detect_ets",
        build_name="build_ets5_export_exe" if ets5 else "build_ets_export_exe",
    )
    sign = ets5_local_sign if ets5 else ets_local_sign
    with pytest.raises(EtsExportError, match="validated certificate"):
        sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)


@pytest.mark.parametrize("ets5", [False, True])
def test_sign_parses_a_successful_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ets5: bool
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(
        monkeypatch,
        tmp_path,
        [
            "STAGE=importing",
            "STAGE=exporting",
            "LICENSE_NAME=Jane Doe",
            "LICENSE_NUMBER=12345",
            "LICENSED_DEVICES=20",
            "CERT=true",
            "VALIDATION=true",
            "NOTE=all good",
            "STATUS=ok",
        ],
        version="5.7.1428" if ets5 else "6.4.1",
        detect_name="detect_ets5" if ets5 else "detect_ets",
        build_name="build_ets5_export_exe" if ets5 else "build_ets_export_exe",
    )
    stages: list[str] = []
    sign = ets5_local_sign if ets5 else ets_local_sign
    result = sign(
        source, tmp_path / "out.knxproj", build_dir=tmp_path, progress=stages.append
    )
    assert result.license_name == "Jane Doe"
    assert result.license_number == "12345"
    assert result.licensed_devices == 20
    assert result.certificate_written is True
    assert result.validation_ok is True
    assert result.notes == ("all good",)
    assert stages == ["importing", "exporting"]


def test_sign_raises_on_error_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(monkeypatch, tmp_path, ["ERROR=ETS dropped 2 devices"])
    with pytest.raises(EtsExportError, match="dropped 2 devices"):
        ets_local_sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)


def test_sign_rejects_missing_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_run(monkeypatch, tmp_path, ["STATUS=ok"])
    with pytest.raises(EtsExportError, match="not found"):
        ets_local_sign(
            tmp_path / "missing.knxproj", tmp_path / "out.knxproj", build_dir=tmp_path
        )


def test_sign_rejects_untested_without_optin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(monkeypatch, tmp_path, ["STATUS=ok"], version="6.3.0", tested=False)
    with pytest.raises(EtsExportError, match="untested"):
        ets_local_sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)


def test_sign_rejects_nonzero_exit_despite_status_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(monkeypatch, tmp_path, ["STATUS=ok"], returncode=3)
    with pytest.raises(EtsExportError, match="code 3"):
        ets_local_sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)


def test_sign_rejects_success_without_output_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(monkeypatch, tmp_path, ["STATUS=ok"], write_output=False)
    with pytest.raises(EtsExportError, match="no output file"):
        ets_local_sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)


def test_timeout_reports_uncertain_session_and_preserves_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"input")
    dest = tmp_path / "out.knxproj"
    dest.write_bytes(b"previous export")
    stopped = Event()

    class BlockingProc:
        @property
        def stdout(self) -> Iterator[str]:
            yield "STAGE=licence\n"
            stopped.wait(60)

        def kill(self) -> None:
            stopped.set()

    _patch_run(monkeypatch, tmp_path, [], write_output=False)
    monkeypatch.setattr(ets_export.subprocess, "Popen", lambda *a, **k: BlockingProc())
    monkeypatch.setattr(ets_export, "_RUN_TIMEOUT", 0.02)
    with pytest.raises(EtsExportError, match="session may not have been saved") as exc:
        ets_local_sign(source, dest, build_dir=tmp_path)
    assert stopped.is_set()
    assert "deactivate the active session" in str(exc.value)
    assert ".xknxtmp" not in str(exc.value)
    assert dest.read_bytes() == b"previous export"
    assert source.read_bytes() == b"input"


def test_a_timeout_in_the_project_store_tells_what_to_look_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"input")
    stopped = Event()

    class BlockingProc:
        @property
        def stdout(self) -> Iterator[str]:
            yield "STAGE=export\n"
            stopped.wait(60)

        def kill(self) -> None:
            stopped.set()

    _patch_run(monkeypatch, tmp_path, [], write_output=False)
    monkeypatch.setattr(ets_export.subprocess, "Popen", lambda *a, **k: BlockingProc())
    monkeypatch.setattr(ets_export, "_RUN_TIMEOUT", 0.02)
    with pytest.raises(EtsExportError, match=r"ending in \.xknxtmp with a folder old"):
        ets_local_add(source, build_dir=tmp_path, replace=True)
    assert stopped.is_set()


def test_a_helper_that_hangs_after_finishing_still_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"input")
    stopped = Event()

    class HangingProc:
        @property
        def stdout(self) -> Iterator[str]:
            yield "LICENSE_NAME=Owner\n"
            yield "PROJECT_ID=P-02DF\n"
            yield "PROJECT_PATH=C:\\store\\P-02DF\n"
            yield "KEPT_IN_ETS=true\n"
            yield "STATUS=ok\n"
            stopped.wait(60)

        def kill(self) -> None:
            stopped.set()

    _patch_run(monkeypatch, tmp_path, [], write_output=False)
    monkeypatch.setattr(ets_export.subprocess, "Popen", lambda *a, **k: HangingProc())
    monkeypatch.setattr(ets_export, "_RUN_TIMEOUT", 0.05)
    added = ets_local_add(source, build_dir=tmp_path)
    assert stopped.is_set()
    assert (added.project_id, added.project_path) == ("P-02DF", "C:\\store\\P-02DF")


def test_run_is_logged_without_the_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    helper_log: list[logging.LogRecord],
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(
        monkeypatch,
        tmp_path,
        [
            "LOG=ETS assemblies: Knx.Ets.MyKnx 6.4.1",
            "STAGE=licence",
            "Unhandled Exception: System.InvalidOperationException",
            "LICENSE_NAME=Jane Doe",
            "LICENSE_NUMBER=1234567",
            "CERT=true",
            "VALIDATION=true",
            "NOTE=all good",
            "STATUS=ok",
        ],
    )
    result = ets_local_sign(
        source, tmp_path / "out.knxproj", build_dir=tmp_path, password="pw-1234"
    )
    assert result.notes == ("all good",)
    assert result.license_name == "Jane Doe"
    assert result.license_number == "1234567"
    logged = [(r.levelno, r.getMessage()) for r in helper_log]
    assert all(
        secret not in message
        for _, message in logged
        for secret in ("pw-1234", "Jane Doe", "1234567", str(tmp_path))
    )
    started = next(m for _, m in logged if m.startswith("ETS export helper started"))
    assert started.endswith("<output> --password-stdin")
    assert (
        logging.DEBUG,
        "ETS export helper: ETS assemblies: Knx.Ets.MyKnx 6.4.1",
    ) in logged
    assert (logging.INFO, "ETS export stage: licence") in logged
    assert (logging.INFO, "ETS export helper note: all good") in logged
    assert (
        logging.WARNING,
        "ETS export helper output: Unhandled Exception: System.InvalidOperationException",
    ) in logged
    assert (
        logging.DEBUG,
        "ETS export helper result: LICENSE_NAME=<redacted>",
    ) in logged
    assert any(
        level == logging.INFO
        and m.startswith("ETS export helper finished with exit code 0")
        for level, m in logged
    )


def test_helper_diagnostics_redact_personal_data_and_crash_passwords(
    helper_log: list[logging.LogRecord],
) -> None:
    for line in (
        r"LOG=session file C:\Users\Tom\AppData\Local\KNX\ETS6\user.myknx",
        "LOG=company='Private Firm'; licence number=1234567; session id=short-id",
        "NOTE=contact jane.doe@example.org",
        "ERROR=token=short-token",
        "LOG=HTTP-POST https://openapi.knx.org/v1/workset/123/product/456/certificate",
        "Unhandled Exception with pw-1234",
    ):
        ets_export._log_helper_line(line, "pw-1234")
    logged = "\n".join(record.getMessage() for record in helper_log)
    for secret in (
        "Tom",
        "Private Firm",
        "1234567",
        "short-id",
        "jane.doe",
        "short-token",
        "/123/",
        "pw-1234",
    ):
        assert secret not in logged
    assert "user.myknx" in logged
    assert "HTTP-POST" in logged
    assert "Unhandled Exception" in logged


def test_helper_error_and_timeout_are_logged_as_problems(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    helper_log: list[logging.LogRecord],
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(monkeypatch, tmp_path, ["ERROR=ETS dropped 2 devices"], returncode=1)
    with pytest.raises(EtsExportError):
        ets_local_sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)
    assert (logging.WARNING, "ETS export helper error: ETS dropped 2 devices") in [
        (r.levelno, r.getMessage()) for r in helper_log
    ]

    class SilentProc:
        @property
        def stdout(self) -> Iterator[str]:
            stopped.wait(60)
            yield from ()

        def kill(self) -> None:
            stopped.set()

    stopped = Event()
    monkeypatch.setattr(ets_export.subprocess, "Popen", lambda *a, **k: SilentProc())
    monkeypatch.setattr(ets_export, "_RUN_TIMEOUT", 0.02)
    with pytest.raises(EtsExportError):
        ets_local_sign(source, tmp_path / "out.knxproj", build_dir=tmp_path)
    assert any(
        r.levelno == logging.ERROR and "timed out" in r.getMessage() for r in helper_log
    )


@pytest.mark.parametrize("ets5", [False, True])
@pytest.mark.parametrize("password", ["Pässwort-€-1234", None])
def test_the_password_goes_through_the_standard_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ets5: bool, password: str | None
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(
        monkeypatch,
        tmp_path,
        [],
        version="5.7.1428" if ets5 else "6.4.1",
        detect_name="detect_ets5" if ets5 else "detect_ets",
        build_name="build_ets5_export_exe" if ets5 else "build_ets_export_exe",
    )
    commands: list[list[str]] = []
    inputs: list[_FakeInput] = []

    def popen(
        cmd: list[str], *, stdin: int | None, encoding: str, **_options: object
    ) -> _FakeProc:
        commands.append(cmd)
        if stdin == ets_export.subprocess.PIPE:
            inputs.append(_FakeInput(encoding))
        Path(cmd[3]).write_bytes(b"signed")
        return _FakeProc(
            ["CERT=true", "VALIDATION=true", "STATUS=ok"],
            0,
            inputs[-1] if inputs else None,
        )

    monkeypatch.setattr(ets_export.subprocess, "Popen", popen)
    sign = ets5_local_sign if ets5 else ets_local_sign
    sign(source, tmp_path / "out.knxproj", build_dir=tmp_path, password=password)
    (command,) = commands
    if password is None:
        assert len(command) == 4 and inputs == []
        return
    assert command[4:] == ["--password-stdin"]
    assert not any(password in part for part in command)
    (given,) = inputs
    assert given.closed
    assert given.written == f"{password}\n".encode()


def test_a_helper_that_ends_without_reading_the_password_tells_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    helper = tmp_path / "helper.py"
    helper.write_text(
        "import sys\nprint(\"ERROR=unknown argument '--password-stdin'\")\nsys.exit(2)\n"
    )
    popen = ets_export.subprocess.Popen

    def run(cmd: list[str], **options: Any) -> Any:
        return popen([sys.executable, str(helper), *cmd[1:]], **options)

    monkeypatch.setattr(ets_export.subprocess, "Popen", run)
    with pytest.raises(EtsExportError, match="unknown argument '--password-stdin'"):
        ets_export._run_helper(
            helper, str(tmp_path), source, tmp_path / "out", "pw", False, None
        )


@pytest.mark.parametrize("name", ["_ets_export.cs", "_ets5_export.cs"])
def test_the_helpers_take_no_password_on_the_command_line(name: str) -> None:
    source = Path(ets_export.__file__).with_name(name).read_text(encoding="utf-8")
    assert 'arg == "--password-stdin"' in source
    assert '"--password"' not in source


@pytest.mark.parametrize(
    ("replace", "option"), [(False, "--keep-in-ets"), (True, "--replace-in-ets")]
)
def test_a_project_is_added_to_ets_without_an_output_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace: bool, option: str
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    _patch_run(
        monkeypatch,
        tmp_path,
        [
            "STAGE=saving",
            "LICENSE_NAME=Owner",
            "LICENSE_NUMBER=42",
            "LICENSED_DEVICES=255",
            "PROJECT_ID=P-02DF",
            r"PROJECT_PATH=C:\ProgramData\KNX\ETS6\ProjectStore\P-02DF",
            "KEPT_IN_ETS=true",
            f"REPLACED={'true' if replace else 'false'}",
            "NOTE=done",
            "STATUS=ok",
        ],
        write_output=False,
    )
    commands: list[list[str]] = []
    popen = ets_export.subprocess.Popen

    def record(cmd: list[str], *args: Any, **options: Any) -> Any:
        commands.append(cmd)
        return popen(cmd, *args, **options)

    monkeypatch.setattr(ets_export.subprocess, "Popen", record)
    stages: list[str] = []
    result = ets_local_add(
        source, build_dir=tmp_path, progress=stages.append, replace=replace
    )
    assert result == ets_export.EtsAddResult(
        project_id="P-02DF",
        project_path=r"C:\ProgramData\KNX\ETS6\ProjectStore\P-02DF",
        license_name="Owner",
        license_number="42",
        licensed_devices=255,
        notes=("done",),
        replaced=replace,
    )
    (cmd,) = commands
    assert cmd[2:] == [str(source.resolve()), option]
    assert stages == ["saving"]


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (
            [
                "ERROR=ETS already has a project with the ID P-02DF; nothing was added.",
                "STATUS=failed",
            ],
            "ETS already has a project with the ID P-02DF",
        ),
        (
            ["LICENSE_NAME=Owner", "STATUS=ok"],
            "did not confirm that ETS has the project",
        ),
        (
            ["KEPT_IN_ETS=true", r"PROJECT_PATH=C:\store\P-02DF", "STATUS=ok"],
            "did not confirm that ETS has the project",
        ),
    ],
)
def test_adding_to_ets_fails_unless_the_helper_confirms_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lines: list[str],
    message: str,
) -> None:
    source = tmp_path / "in.knxproj"
    source.write_bytes(b"zip")
    failed = lines[-1] != "STATUS=ok"
    _patch_run(
        monkeypatch, tmp_path, lines, returncode=2 if failed else 0, write_output=False
    )
    with pytest.raises(EtsExportError, match=message):
        ets_local_add(source, build_dir=tmp_path)
