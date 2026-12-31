"""Re-export a ``.knxproj`` through a locally installed, licensed ETS (6 or 5).

The installed tool imports the project and writes it again with its own exporter, so the licence
certificate (which lifts the import device cap) uses the user's dongle, or with ETS 6.4 also the
saved MyKNX cloud session. Other ETS 6 versions and ETS 5 require a physical dongle. Keep ETS closed
throughout the export. For a cloud licence, sign in once in ETS first; restoration needs network
access and never opens a login dialog. :func:`ets_local_add` puts the project into the project
store of ETS 6 instead of writing a file.

Windows only: the helper needs the .NET Framework. Off Windows, :func:`ets_local_available` /
:func:`ets5_local_available` are ``False`` and the caller keeps the existing export paths.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from xknxeditor.proj.core.key_extract import (
    build_ets5_export_exe,
    build_ets_export_exe,
    ets5_export_backend_available,
    ets_export_backend_available,
)

logger = logging.getLogger(__name__)

#: A line of the helper's protocol: ``KEY=value``.
_FIELD = re.compile(r"^([A-Z_]+)=(.*)$")
_PRIVATE_FIELD = re.compile(
    r"\b((?:license|licence)[ _-]?(?:number|no)|customer|company|user[ _-]?name|"
    r"password|(?:access[ _-]?|refresh[ _-]?|one[ _-]?time[ _-]?)?token|session[ _-]?id)"
    r"\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^,;\r\n}]+)",
    re.IGNORECASE,
)
_PROFILE_PATH = re.compile(
    r"([A-Z]:\\Users\\|/Users/|/home/)[^\\/\r\n]+", re.IGNORECASE
)
_MAIL_ADDRESS = re.compile(r"[^\s@<>\"'()]+@[^\s@<>\"'()]+\.[A-Za-z]{2,}")
_TOKEN_LIKE = re.compile(r"[A-Za-z0-9+/_=-]{20,}")

#: Files an ETS 6 installation must carry to drive an import/export run.
_REQUIRED_FILES = (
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

#: Files an ETS 5 installation must carry (its main host is ``ets5n.exe``, there is no Common.dll).
_ETS5_REQUIRED_FILES = (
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

#: The host executable + its config define an installation; the other files above are runtime
#: dependencies the helper needs (reported separately), so a missing one does not hide the install.
_ETS6_SIGNATURE = ("ETS6N.exe", "ETS6N.exe.config")
_ETS5_SIGNATURE = ("ets5n.exe", "ETS5N.exe.config")

#: The versions each helper is known to match; others need ``accept_untested``.
_TESTED_PREFIX = "6.4."
_ETS5_TESTED_PREFIX = "5.7.1428"


def _ets_roots() -> list[str]:
    """Candidate ETS 6/5 install directories, derived from the real Program Files locations.

    Covers non-``C:`` system drives and 64/32-bit Program Files via the environment, with the
    documented fixed paths as a fallback. Order prefers the environment-derived locations.
    """
    bases: list[str] = []
    for var in ("ProgramW6432", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        value = os.environ.get(var)
        if value:
            bases.append(value)
    bases += [r"C:\Program Files", r"C:\Program Files (x86)"]
    roots: list[str] = []
    seen: set[str] = set()
    for base in bases:
        for name in ("ETS6", "ETS5"):
            path = str(Path(base) / name)
            if path.lower() not in seen:
                seen.add(path.lower())
                roots.append(path)
    return roots


#: A run can take minutes (the licence manager alone waits up to 30 s).
_RUN_TIMEOUT = 1800.0


class EtsExportError(RuntimeError):
    """Raised when the local export fails or no installation is usable."""


@dataclass(frozen=True)
class EtsInstall:
    """A detected installation able to re-export a project."""

    directory: str
    version: str
    tested: bool


@dataclass(frozen=True)
class EtsSignResult:
    """Outcome of a successful local re-export."""

    output_path: str
    license_name: str
    license_number: str
    licensed_devices: int
    certificate_written: bool
    validation_ok: bool
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class EtsAddResult:
    """Outcome of adding a project to the project store of the installed ETS 6."""

    project_id: str
    project_path: str
    license_name: str
    license_number: str
    licensed_devices: int
    notes: tuple[str, ...] = field(default_factory=tuple)
    #: Whether an earlier state of the same project was replaced.
    replaced: bool = False


class _FixedFileInfo(ctypes.Structure):
    _fields_ = (
        ("signature", ctypes.c_uint32),
        ("struct_version", ctypes.c_uint32),
        ("ms", ctypes.c_uint32),  # FileVersionMS
        ("ls", ctypes.c_uint32),  # FileVersionLS
        ("product_ms", ctypes.c_uint32),
        ("product_ls", ctypes.c_uint32),
        ("flags_mask", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("os", ctypes.c_uint32),
        ("type", ctypes.c_uint32),
        ("subtype", ctypes.c_uint32),
        ("date_ms", ctypes.c_uint32),
        ("date_ls", ctypes.c_uint32),
    )


def _file_version(exe: Path) -> str:
    """Read a Windows file version string, or ``""`` off Windows / on failure."""
    if sys.platform != "win32":
        return ""
    try:
        # getattr keeps the win32-only attribute off the type checker on other platforms.
        version_dll: Any = getattr(ctypes, "windll").version  # noqa: B009
        path = str(exe)
        size = version_dll.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        version_dll.GetFileVersionInfoW(path, 0, size, buf)
        value = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not version_dll.VerQueryValueW(
            buf, "\\", ctypes.byref(value), ctypes.byref(length)
        ):
            return ""
        info = ctypes.cast(value, ctypes.POINTER(_FixedFileInfo)).contents
        return f"{info.ms >> 16}.{info.ms & 0xFFFF}.{info.ls >> 16}.{info.ls & 0xFFFF}"
    except Exception:
        return ""


def _detect(
    signature: tuple[str, ...], main_exe: str, tested_prefix: str, ets_dir: str | None
) -> EtsInstall | None:
    roots = [ets_dir] if ets_dir else _ets_roots()
    for root in roots:
        if not root:
            continue
        directory = Path(root)
        if not all((directory / name).is_file() for name in signature):
            continue
        version = _file_version(directory / main_exe)
        return EtsInstall(str(directory), version, version.startswith(tested_prefix))
    return None


def detect_ets(ets_dir: str | None = None) -> EtsInstall | None:
    """Return the first ETS 6 installation (optionally forced to ``ets_dir``), or ``None``.

    Keys off the host executable + config; the helper re-checks the runtime dependencies at run time.
    """
    return _detect(_ETS6_SIGNATURE, "ETS6N.exe", _TESTED_PREFIX, ets_dir)


def detect_ets5(ets_dir: str | None = None) -> EtsInstall | None:
    """Return the first ETS 5 installation (optionally forced to ``ets_dir``), or ``None``."""
    return _detect(_ETS5_SIGNATURE, "ets5n.exe", _ETS5_TESTED_PREFIX, ets_dir)


def ets_local_available() -> bool:
    """Whether a local ETS 6 re-export can run here (dotnet/prebuilt + a detected install)."""
    return ets_export_backend_available() and detect_ets() is not None


def ets5_local_available() -> bool:
    """Whether a local ETS 5 re-export can run here (dotnet/prebuilt + a detected install)."""
    return ets5_export_backend_available() and detect_ets5() is not None


@dataclass(frozen=True)
class EtsDetection:
    """Diagnostic outcome of local-ETS detection, for the UI and the log."""

    is_windows: bool
    ets6: EtsInstall | None
    ets5: EtsInstall | None
    ets6_backend: bool
    ets5_backend: bool
    probed: tuple[str, ...]  # human-readable lines explaining each probed location

    @property
    def install(self) -> EtsInstall | None:
        """The installation to use (ETS 6 preferred), independent of the build backend."""
        return self.ets6 or self.ets5

    @property
    def is_ets5(self) -> bool:
        return self.ets6 is None and self.ets5 is not None

    @property
    def backend_available(self) -> bool:
        """Whether the helper for the chosen installation can actually be built/run."""
        return self.ets6_backend if self.ets6 is not None else self.ets5_backend


def detect_local_ets() -> EtsDetection:
    """Probe the known install locations and report the outcome with diagnostics.

    Unlike :func:`ets_local_available`, this reports an installation even when the build backend is
    missing, so the UI can tell "no ETS found" apart from "ETS found but no .NET SDK" and "not
    Windows", and log exactly which location failed and why.
    """
    probed: list[str] = []
    is_windows = sys.platform == "win32"
    if not is_windows:
        probed.append(
            f"platform is {sys.platform!r}, not Windows (the export is Windows-only)"
        )
    ets6: EtsInstall | None = None
    ets5: EtsInstall | None = None
    for root in _ets_roots():
        directory = Path(root)
        if not directory.is_dir():
            probed.append(f"{root}: directory not present")
            continue
        has6 = all((directory / n).is_file() for n in _ETS6_SIGNATURE)
        has5 = all((directory / n).is_file() for n in _ETS5_SIGNATURE)
        if has6:
            v = _file_version(directory / "ETS6N.exe")
            missing = [n for n in _REQUIRED_FILES if not (directory / n).is_file()]
            note = f" (missing dependencies: {', '.join(missing)})" if missing else ""
            probed.append(f"{root}: ETS 6 detected (version {v or 'unknown'}){note}")
            if ets6 is None:
                ets6 = EtsInstall(str(directory), v, v.startswith(_TESTED_PREFIX))
        elif has5:
            v = _file_version(directory / "ets5n.exe")
            missing = [n for n in _ETS5_REQUIRED_FILES if not (directory / n).is_file()]
            note = f" (missing dependencies: {', '.join(missing)})" if missing else ""
            probed.append(f"{root}: ETS 5 detected (version {v or 'unknown'}){note}")
            if ets5 is None:
                ets5 = EtsInstall(str(directory), v, v.startswith(_ETS5_TESTED_PREFIX))
        else:
            probed.append(f"{root}: no ETS host (ETS6N.exe/ets5n.exe absent)")
    ets6_backend = ets_export_backend_available()
    ets5_backend = ets5_export_backend_available()
    if not (ets6_backend or ets5_backend):
        probed.append(
            "build backend missing: no dotnet SDK on PATH and no prebuilt helper set"
        )
    return EtsDetection(
        is_windows, ets6, ets5, ets6_backend, ets5_backend, tuple(probed)
    )


def _helper_fields(
    stdout: str, returncode: int
) -> tuple[dict[str, str], tuple[str, ...]]:
    fields: dict[str, str] = {}
    notes: list[str] = []
    for line in stdout.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key == "NOTE":
            notes.append(value)
        elif key != "LOG":
            fields[key] = value
    # The contract: success is STATUS=ok AND a zero exit (a crash after printing the fields must
    # not read as success).
    if fields.get("STATUS") != "ok" or returncode != 0:
        if fields.get("ERROR"):
            detail = fields["ERROR"]
        elif returncode != 0:
            detail = f"the helper exited with code {returncode}"
        else:
            detail = stdout.strip() or "the helper did not report success"
        raise EtsExportError(detail)
    return fields, tuple(notes)


def _licensed_devices(fields: dict[str, str]) -> int:
    try:
        return int(fields.get("LICENSED_DEVICES", "0") or "0")
    except ValueError:
        return 0


def _signed(
    output_path: str, fields: dict[str, str], notes: tuple[str, ...]
) -> EtsSignResult:
    if not Path(output_path).is_file():
        raise EtsExportError("the helper reported success but wrote no output file")
    if fields.get("CERT") != "true" or fields.get("VALIDATION") != "true":
        raise EtsExportError(
            fields.get("ERROR")
            or "the helper did not confirm a validated certificate; "
            "choose 'Without a certificate' to export without one"
        )
    return EtsSignResult(
        output_path=output_path,
        license_name=fields.get("LICENSE_NAME", ""),
        license_number=fields.get("LICENSE_NUMBER", ""),
        licensed_devices=_licensed_devices(fields),
        certificate_written=True,
        validation_ok=True,
        notes=notes,
    )


def _added(fields: dict[str, str], notes: tuple[str, ...]) -> EtsAddResult:
    if (
        fields.get("KEPT_IN_ETS") != "true"
        or not fields.get("PROJECT_ID")
        or not fields.get("PROJECT_PATH")
    ):
        raise EtsExportError("the helper did not confirm that ETS has the project")
    return EtsAddResult(
        project_id=fields["PROJECT_ID"],
        project_path=fields["PROJECT_PATH"],
        license_name=fields.get("LICENSE_NAME", ""),
        license_number=fields.get("LICENSE_NUMBER", ""),
        licensed_devices=_licensed_devices(fields),
        notes=notes,
        replaced=fields.get("REPLACED") == "true",
    )


def _scrub_helper_log(text: str, password: str | None = None) -> str:
    if password:
        text = text.replace(password, "<redacted>")
    text = _PROFILE_PATH.sub(r"\1<user>", text)
    text = _PRIVATE_FIELD.sub(r"\1=<redacted>", text)
    text = _MAIL_ADDRESS.sub("<e-mail>", text)
    text = re.sub(r"(https?://[^/\s{}]+)(/[^\s{}]*)?", r"\1/<redacted>", text)
    return _TOKEN_LIKE.sub(
        lambda match: (
            "<redacted>"
            if any(c.isdigit() or c in "+/_=-" for c in match[0])
            else match[0]
        ),
        text,
    )


def _log_helper_line(line: str, password: str | None = None) -> None:
    """Write one line of the helper's output to the log: its own diagnostics and result fields at
    debug level, stages and notes as info, errors and anything outside the protocol (such as a .NET
    crash report) as warnings."""
    match = _FIELD.match(line)
    if match is None:
        if line.strip():
            logger.warning(
                "ETS export helper output: %s", _scrub_helper_log(line, password)
            )
        return
    key, value = match.groups()
    if key not in {
        "ERROR",
        "NOTE",
        "STAGE",
        "LOG",
        "STATUS",
        "CERT",
        "VALIDATION",
        "LICENSED_DEVICES",
    }:
        value = "<redacted>" if value else "<empty>"
    value = _scrub_helper_log(value, password)
    if key == "ERROR":
        logger.warning("ETS export helper error: %s", value)
    elif key == "NOTE":
        logger.info("ETS export helper note: %s", value)
    elif key == "STAGE":
        logger.info("ETS export stage: %s", value)
    elif key == "LOG":
        logger.debug("ETS export helper: %s", value)
    else:
        logger.debug("ETS export helper result: %s=%s", key, value)


def _run_helper(
    exe: Path,
    ets_dir: str,
    source: Path,
    output: Path | None,
    password: str | None,
    accept_untested: bool,
    progress: Callable[[str], None] | None,
    *,
    replace: bool = False,
) -> tuple[dict[str, str], tuple[str, ...]]:
    # Without an output the project goes into the project store.
    store = "--replace-in-ets" if replace else "--keep-in-ets"
    target = [str(output)] if output is not None else [store]
    cmd = [str(exe), ets_dir, str(source), *target]
    if password:
        # The helper reads it as one line from the standard input.
        cmd.append("--password-stdin")
    if accept_untested:
        cmd.append("--accept-untested")
    logger.info(
        "ETS export helper started: %s",
        exe.name
        + (
            " <ets-dir> <input> <output>"
            if output is not None
            else f" <ets-dir> <input> {store}"
        )
        + (" --password-stdin" if password else "")
        + (" --accept-untested" if accept_untested else ""),
    )
    started = time.monotonic()
    # The helper is a console app; without this flag Windows pops up an empty console window next
    # to the GUI (the GUI's own progress dialog already shows the stage). CREATE_NO_WINDOW exists
    # only on Windows, which is the only place the helper runs.
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if password else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=ets_dir,
            creationflags=creationflags,
        )
    except OSError as exc:
        logger.warning(
            "ETS export helper could not be started: %s",
            _scrub_helper_log(str(exc), password),
        )
        raise EtsExportError(str(exc)) from exc
    if password and proc.stdin is not None:
        # A helper that has ended already tells why in its output.
        with contextlib.suppress(OSError), proc.stdin:
            proc.stdin.write(f"{password}\n")

    # Read stdout on a thread so a helper that hangs with its pipe open cannot block us forever:
    # the deadline runs from launch, and on expiry we kill the process and raise.
    collected: list[str] = []

    def _read() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            collected.append(line)
            _log_helper_line(line, password)
            if progress is not None and line.startswith("STAGE="):
                progress(line[len("STAGE=") :])

    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    reader.join(_RUN_TIMEOUT)
    if reader.is_alive():
        proc.kill()
        reader.join(5)
        if collected and collected[-1] == "STATUS=ok":
            # Its work was done; only its cleanup did not finish.
            logger.warning(
                "ETS export helper did not exit after finishing and was stopped"
            )
            return _helper_fields("\n".join(collected), 0)
        logger.error(
            "ETS export helper timed out after %.0f s and was stopped", _RUN_TIMEOUT
        )
        message = "The local export timed out and the helper was stopped. "
        if output is None:
            # Stopped while it put the project into the store, it can leave the project of
            # before in its work folder.
            message += (
                "Before you start ETS, look into its project store: a folder ending in .xknxtmp "
                "with a folder old in it holds the project of before. Move old back in place of "
                "the project if that place is empty; otherwise keep a copy of old. "
            )
        message += (
            "Its licence session may not have been saved. Check the licence in ETS before retrying. "
            "For a cloud licence, start ETS, sign in to MyKNX, close ETS, then try again. "
            "If it is locked, open my.knx.org > Account > Products > Cloud License, "
            "deactivate the active session, then press Refresh in ETS's licence screen."
        )
        raise EtsExportError(message)
    returncode = proc.wait()
    logger.info(
        "ETS export helper finished with exit code %d after %.1f s",
        returncode,
        time.monotonic() - started,
    )
    return _helper_fields("\n".join(collected), returncode)


def _local_run(
    input_knxproj: str | Path,
    output: Path | None,
    *,
    password: str | None,
    accept_untested: bool,
    progress: Callable[[str], None] | None,
    install: EtsInstall | None,
    build_exe: Callable[[str | Path], Path],
    build_dir: str | Path,
    replace: bool = False,
) -> tuple[dict[str, str], tuple[str, ...]]:
    # Resolve to absolute paths: the helper runs with cwd set to the install directory, so a
    # relative input/output would otherwise be read/written there instead of the caller's location.
    source = Path(input_knxproj).resolve()
    if not source.is_file():
        raise EtsExportError(f"project not found: {source}")
    if install is None:
        raise EtsExportError("no usable ETS installation was found")
    if install.version and not install.tested and not accept_untested:
        raise EtsExportError(
            f"ETS {install.version} is untested; pass accept_untested to proceed"
        )
    try:
        exe = build_exe(build_dir)
    except (
        Exception
    ) as exc:  # KeyExtractionError, build timeout, OSError -> the documented error
        raise EtsExportError(f"could not build the export helper: {exc}") from exc
    return _run_helper(
        exe,
        install.directory,
        source,
        output,
        password,
        accept_untested,
        progress,
        replace=replace,
    )


def ets_local_sign(
    input_knxproj: str | Path,
    output_knxproj: str | Path,
    *,
    build_dir: str | Path,
    password: str | None = None,
    ets_dir: str | None = None,
    accept_untested: bool = False,
    progress: Callable[[str], None] | None = None,
) -> EtsSignResult:
    """Re-export ``input_knxproj`` to ``output_knxproj`` through the installed ETS 6.

    A helper that is not prebuilt is compiled in ``build_dir``, which is made accessible to the
    user only. ``progress`` is called with a short stage name as the run advances. Raises
    :class:`EtsExportError` on any failure (nothing is written to ``output_knxproj`` then).
    """
    output = Path(output_knxproj).resolve()
    return _signed(
        str(output),
        *_local_run(
            input_knxproj,
            output,
            password=password,
            accept_untested=accept_untested,
            progress=progress,
            install=detect_ets(ets_dir),
            build_exe=build_ets_export_exe,
            build_dir=build_dir,
        ),
    )


def ets_local_add(
    input_knxproj: str | Path,
    *,
    build_dir: str | Path,
    password: str | None = None,
    ets_dir: str | None = None,
    accept_untested: bool = False,
    progress: Callable[[str], None] | None = None,
    replace: bool = False,
) -> EtsAddResult:
    """Import ``input_knxproj`` into the project store of the installed ETS 6, through ETS itself.

    The licence is checked as for :func:`ets_local_sign`, but no file is exported: the project is
    in ETS when it starts next. A project with the same ID already there is never replaced; the run
    fails then. With ``replace``, an earlier state of the same project (the same ID and GUID) is
    replaced as a whole, and what was changed in ETS since is lost; another project with the ID
    still stops it. Other arguments as for :func:`ets_local_sign`. Raises :class:`EtsExportError` on
    any failure; nothing is changed in ETS then, unless the run timed out or the project of before
    could not be put back in its place, whose errors tell where it is.
    """
    return _added(
        *_local_run(
            input_knxproj,
            None,
            password=password,
            accept_untested=accept_untested,
            progress=progress,
            install=detect_ets(ets_dir),
            build_exe=build_ets_export_exe,
            build_dir=build_dir,
            replace=replace,
        )
    )


def ets5_local_sign(
    input_knxproj: str | Path,
    output_knxproj: str | Path,
    *,
    build_dir: str | Path,
    password: str | None = None,
    ets_dir: str | None = None,
    accept_untested: bool = False,
    progress: Callable[[str], None] | None = None,
) -> EtsSignResult:
    """Re-export ``input_knxproj`` to ``output_knxproj`` through the installed ETS 5.

    Requires a local dongle licence and a validated certificate. ``build_dir`` and ``progress`` as
    for :func:`ets_local_sign`. Raises :class:`EtsExportError` on any failure.
    """
    output = Path(output_knxproj).resolve()
    return _signed(
        str(output),
        *_local_run(
            input_knxproj,
            output,
            password=password,
            accept_untested=accept_untested,
            progress=progress,
            install=detect_ets5(ets_dir),
            build_exe=build_ets5_export_exe,
            build_dir=build_dir,
        ),
    )
