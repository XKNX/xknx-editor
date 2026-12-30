"""Update an installed XKNX Editor in place (Windows installer, macOS app, Linux AppImage).

The release asset for this system and architecture is downloaded and checked against the SHA-256
digest GitHub publishes for it:

- Windows installer: run silently; it keeps the folder and options and starts the app again with
  the open project (see ``packaging/windows/xknx-editor.iss``).
- macOS ``.app`` bundle: extracted with ``/usr/bin/ditto`` into a hidden staging folder beside the
  bundle, checked with ``/usr/bin/codesign`` and ``Info.plist``, then swapped by a detached
  ``/bin/sh`` helper after this process ends and started again with ``/usr/bin/open -n``.
- Linux AppImage: copied into a hidden temporary file beside the resolved AppImage (keeping its
  mode plus the executable bit), then swapped atomically by the same detached helper after this
  process ends and started again.

Portable ZIPs, Linux ``tar.gz``, source runs, the browser UI, read-only or translocated bundles,
unsupported architectures and assets without a digest open the release page instead.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlparse

from xknxeditor.app.update_check import ReleaseAsset, parse_version

# The Windows installer's AppId (never changes); its uninstall key tells a per-user from an
# all-users installation.
APP_ID = "{F249E002-17F2-4361-B61D-033E8DADE666}"
_UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"
INSTALLER_ASSET = "XKNX-Editor-windows-installer-{arch}.exe"
MACOS_ASSET = "XKNX-Editor-macos.zip"
LINUX_APPIMAGE_ASSET = "XKNX-Editor-x86_64.AppImage"
MACOS_APP_NAME = "XKNX-Editor.app"
MACOS_BUNDLE_ID = "org.xknx.editor"

_DOWNLOAD_PREFIX = "xknx-update-"
_STAGING_PREFIX = ".xknx-update-"
# Name inside a macOS staging folder holding the old bundle while swapping. Any staging folder
# that still contains it is skipped by cleanup so an interrupted swap never loses the working app.
_MACOS_BACKUP_NAME = "old"
# Far longer than a download and the installation after it take.
_DOWNLOAD_KEPT_SECONDS = 24 * 60 * 60

_DITTO = "/usr/bin/ditto"
_CODESIGN = "/usr/bin/codesign"
_MACOS_OPEN = "/usr/bin/open"

# Variables set by the old AppImage runtime that must not be inherited by the restarted app.
_DROP_ENV = ("APPIMAGE", "APPDIR", "ARGV0", "OWD")
# Protection flags forwarded to the restarted editor on macOS and Linux, before the project path.
_FORWARDED_OPTIONS = ("--no-bus-writes", "--no-connect")

# How long the detached swap helper waits for the editor process to end before giving up:
# _TASK_END_SECONDS (60 s, see editor_gui/app/instances.py) for ending tasks, plus up to 600 s for
# BackupsPlugin.shutdown() to write a close backup of a large project, plus margin (12 minutes
# total). Waiting longer harms nobody, whereas giving up too early leaves the user with neither
# the update nor a running editor.
_WAIT_TIMEOUT_SECONDS = 12 * 60
_WAIT_POLL_SECONDS = 0.2
_WAIT_MAX_TRIES = int(_WAIT_TIMEOUT_SECONDS / _WAIT_POLL_SECONDS)

# Positional arguments:
#   $1 mode ("macos" or "linux"), $2 editor pid, $3 max wait iterations,
#   $4 target path, $5 staged path, $6 cleanup path,
#   $7 optional first flag, $8 optional second flag, $9 open project (or ""),
#   $10.. optional start command prefix (e.g. "/usr/bin/open" "-n" on macOS).
# All paths and flags come from positional arguments so spaces, quotes, umlauts, "$" and leading
# dashes never need escaping.
_SWAP_SCRIPT = """
mode=$1; pid=$2; max_tries=$3; target=$4; staged=$5; cleanup=$6
opt1=$7; opt2=$8; project=$9
shift 9

i=0
while kill -0 "$pid" 2>/dev/null; do
    if [ "$i" -ge "$max_tries" ]; then
        rm -rf -- "$cleanup"
        exit 1
    fi
    i=$((i + 1))
    LC_NUMERIC=C sleep 0.2 2>/dev/null || sleep 1
done

start_app() {
    set -- "$@" "$target"
    if [ "$mode" = "macos" ] && [ -n "$opt1$opt2$project" ]; then
        set -- "$@" --args
    fi
    [ -n "$opt1" ] && set -- "$@" "$opt1"
    [ -n "$opt2" ] && set -- "$@" "$opt2"
    [ -n "$project" ] && set -- "$@" "$project"
    if [ "$mode" = "macos" ]; then
        "$@"
    else
        exec "$@"
    fi
}

if [ "$mode" = "macos" ]; then
    backup="$cleanup/old"
    if mv -- "$target" "$backup" && mv -- "$staged" "$target"; then
        if start_app "$@"; then
            rm -rf -- "$cleanup"
            exit 0
        fi
        mv -- "$target" "$cleanup/failed" || exit 1
    fi
    if [ -e "$backup" ]; then
        mv -- "$backup" "$target" || exit 1
    fi
    start_app "$@" || true
    rm -rf -- "$cleanup"
    exit 1
else
    mv -f -- "$staged" "$target" || rm -f -- "$staged"
    start_app "$@"
fi
"""

InstallationKind = Literal["windows", "macos", "linux"]


@dataclass(frozen=True)
class Installation:
    """An installation that can update itself in place.

    - ``kind == "windows"``: Windows installer installation (``scope`` is ``"user"`` or
      ``"machine"``).
    - ``kind == "macos"``: writable ``.app`` bundle at ``target``.
    - ``kind == "linux"``: writable AppImage file (symlinks resolved) at ``target``.
    """

    kind: InstallationKind
    scope: str | None = None
    target: Path | None = None

    @property
    def label(self) -> str:
        """Short label for the startup log."""
        if self.kind == "windows" and self.scope:
            return self.scope
        return self.kind

    @property
    def staging_dir(self) -> Path | None:
        """Folder beside the app where staged updates live, or None on Windows."""
        return self.target.parent if self.target is not None else None


@dataclass(frozen=True)
class PreparedUpdate:
    """A downloaded (and on macOS/Linux staged and verified) update ready to apply on exit."""

    installation: Installation
    staged: Path
    cleanup_path: Path


def asset_name(kind: InstallationKind, machine: str) -> str | None:
    """The release asset name for ``kind`` and ``machine``, or ``None`` if unsupported."""
    if kind == "windows":
        arch = "arm64" if machine.upper() in ("ARM64", "AARCH64") else "x64"
        return INSTALLER_ASSET.format(arch=arch)
    if kind == "macos":
        return MACOS_ASSET if machine.upper() in ("ARM64", "AARCH64") else None
    return LINUX_APPIMAGE_ASSET if machine.lower() in ("x86_64", "amd64") else None


def pick_asset(
    assets: tuple[ReleaseAsset, ...], installation: Installation, machine: str
) -> ReleaseAsset | None:
    """The release's update asset for ``installation`` and ``machine``, if it has a SHA-256
    digest."""
    name = asset_name(installation.kind, machine)
    if name is None:
        return None
    return next(
        (asset for asset in assets if asset.name == name and asset.sha256), None
    )


def installed_scope() -> str | None:
    """``"user"`` or ``"machine"`` when this app runs from an installation of the Windows
    installer, else ``None`` (portable ZIP, source run, other operating systems)."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    app_dir = Path(sys.executable).parent
    if not (app_dir / "unins000.exe").exists():
        return None
    import winreg

    for scope, hive in (
        ("user", winreg.HKEY_CURRENT_USER),
        ("machine", winreg.HKEY_LOCAL_MACHINE),
    ):
        try:
            with winreg.OpenKey(hive, _UNINSTALL_KEY) as key:
                location, _kind = winreg.QueryValueEx(key, "InstallLocation")
        except OSError:
            continue
        if isinstance(location, str) and _same_dir(Path(location), app_dir):
            return scope
    return None


def _macos_bundle() -> Path | None:
    """The writable, non-translocated ``.app`` bundle this frozen macOS app runs from, or None."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    raw = Path(sys.executable)
    if "/AppTranslocation/" in str(raw):
        return None
    try:
        exe = raw.resolve()
    except OSError:
        return None
    if "/AppTranslocation/" in str(exe):
        return None
    if (
        len(exe.parents) < 3
        or exe.parent.name != "MacOS"
        or exe.parent.parent.name != "Contents"
        or exe.parent.parent.parent.suffix != ".app"
    ):
        return None
    bundle = exe.parent.parent.parent
    if not bundle.is_dir():
        return None
    if not (
        os.access(bundle, os.W_OK | os.X_OK)
        and os.access(bundle.parent, os.W_OK | os.X_OK)
    ):
        return None
    return bundle


def _linux_appimage() -> Path | None:
    """The writable AppImage file (with symlinks resolved) this frozen Linux app runs from, or
    None. Requires ``sys.executable`` inside ``APPDIR`` so an ``APPIMAGE`` inherited from another
    AppImage does not match."""
    if sys.platform != "linux" or not getattr(sys, "frozen", False):
        return None
    appimage = os.environ.get("APPIMAGE")
    appdir = os.environ.get("APPDIR")
    if not appimage or not appdir:
        return None
    try:
        exe = Path(sys.executable).resolve()
        appdir_path = Path(appdir).resolve()
        image_path = Path(appimage).resolve()
    except OSError:
        return None
    if not appdir_path.is_dir() or not exe.is_relative_to(appdir_path):
        return None
    if not image_path.is_file():
        return None
    if not (
        os.access(image_path, os.W_OK)
        and os.access(image_path.parent, os.W_OK | os.X_OK)
    ):
        return None
    return image_path


def current_installation() -> Installation | None:
    """The updatable installation this app runs from, or ``None`` when self-update does not apply."""
    if sys.platform == "win32":
        scope = installed_scope()
        return Installation("windows", scope=scope) if scope is not None else None
    if sys.platform == "darwin":
        bundle = _macos_bundle()
        return Installation("macos", target=bundle) if bundle is not None else None
    if sys.platform == "linux":
        image = _linux_appimage()
        return Installation("linux", target=image) if image is not None else None
    return None


def _same_dir(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def new_download_folder() -> Path:
    """A new temporary folder for an update download. On Windows the installer still runs from it
    when the app ends, so a later start removes it (:func:`remove_old_downloads`)."""
    return Path(tempfile.mkdtemp(prefix=_DOWNLOAD_PREFIX))


def _has_backup(folder: Path) -> bool:
    """Whether ``folder`` still contains the ``old`` backup from an interrupted macOS swap."""
    try:
        (folder / _MACOS_BACKUP_NAME).lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _remove_old_entries(
    folder: Path, prefix: str, *, oldest: float, keep_with_backup: bool = False
) -> None:
    """Remove files or folders in ``folder`` starting with ``prefix`` whose mtime is older than
    ``oldest``. When ``keep_with_backup`` is set, never delete a folder that still holds ``old``."""
    try:
        entries = list(folder.glob(f"{prefix}*"))
    except OSError:
        return
    for entry in entries:
        try:
            info = entry.lstat()
        except OSError:
            continue  # removed meanwhile, by another editor
        if info.st_mtime >= oldest:
            continue
        if stat.S_ISDIR(info.st_mode):
            if keep_with_backup and _has_backup(entry):
                continue
            shutil.rmtree(entry, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                entry.unlink()


def remove_old_downloads(staging_dir: Path | None = None) -> None:
    """Remove leftover downloads (and staging entries in ``staging_dir``) from earlier updates.
    Entries of the last day are kept: an update may still run, or another editor may still
    download it. A staging folder that still holds ``old`` (the only working copy after an
    interrupted macOS swap) is never removed."""
    oldest = time.time() - _DOWNLOAD_KEPT_SECONDS
    _remove_old_entries(Path(tempfile.gettempdir()), _DOWNLOAD_PREFIX, oldest=oldest)
    if staging_dir is not None:
        _remove_old_entries(
            staging_dir, _STAGING_PREFIX, oldest=oldest, keep_with_backup=True
        )


def cleanup_prepared(prepared: PreparedUpdate) -> None:
    """Remove staged files or downloaded installer of an aborted update."""
    path = prepared.cleanup_path
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def download(
    asset: ReleaseAsset,
    target: Path,
    progress: Callable[[int, int], None] | None = None,
    *,
    timeout: float = 60.0,
) -> None:
    """Download ``asset`` to ``target`` and check that it is complete, of the size the release names,
    and has the SHA-256 digest GitHub publishes. An asset without a digest is not downloaded.
    ``progress(done, total)`` is called while it runs; ``total`` is 0 when unknown. A failed
    download or digest leaves no file behind."""
    if urlparse(asset.url).scheme != "https":
        raise ValueError("only https downloads are supported")
    if not asset.sha256:
        raise ValueError("the release has no SHA-256 digest for the update")
    digest = hashlib.sha256()
    request = urllib.request.Request(asset.url, headers={"User-Agent": "xknx-editor"})
    try:
        with (
            urllib.request.urlopen(request, timeout=timeout) as response,
            target.open("wb") as out,
        ):
            total = int(response.headers.get("Content-Length") or asset.size or 0)
            done = 0
            while block := response.read(256 * 1024):
                out.write(block)
                digest.update(block)
                done += len(block)
                if progress is not None:
                    progress(done, total)
        # A connection that ends early looks like the end of the file.
        if total and done != total:
            raise ValueError(f"the download is incomplete ({done} of {total} bytes)")
        if asset.size and done != asset.size:
            raise ValueError("the downloaded update is not of the size of the release")
        if digest.hexdigest() != asset.sha256.lower():
            raise ValueError("the downloaded update does not match its SHA-256 digest")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _run_tool(cmd: Sequence[str], what: str) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        detail = (
            result.stderr or result.stdout
        ).strip() or f"exit status {result.returncode}"
        raise ValueError(f"{what}: {detail}")


def _verify_macos_bundle(bundle: Path, expected_version: str) -> None:
    """Verify the extracted macOS bundle's code signature, bundle identifier and version."""
    _run_tool(
        [_CODESIGN, "--verify", "--deep", "--strict", str(bundle)],
        "code signature check failed",
    )
    plist_path = bundle / "Contents" / "Info.plist"
    try:
        data: object = plistlib.loads(plist_path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError) as e:
        raise ValueError(f"could not read Info.plist: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("Info.plist is not a dictionary")
    plist = cast("dict[str, object]", data)
    bundle_id = plist.get("CFBundleIdentifier")
    if bundle_id != MACOS_BUNDLE_ID:
        raise ValueError(
            f"unexpected bundle identifier {bundle_id!r}, expected {MACOS_BUNDLE_ID!r}"
        )
    version = plist.get("CFBundleShortVersionString")
    expected = parse_version(expected_version)
    actual = parse_version(version) if isinstance(version, str) else None
    if expected is None or actual != expected:
        raise ValueError(
            f"unexpected app version {version!r}, expected {expected_version!r}"
        )


def _prepare_macos(
    installation: Installation, archive: Path, expected_version: str
) -> PreparedUpdate:
    if installation.target is None:
        raise ValueError("macOS installation has no target bundle")
    staging = Path(
        tempfile.mkdtemp(prefix=_STAGING_PREFIX, dir=installation.target.parent)
    )
    try:
        # Extract into a subfolder so "$staging/old" is guaranteed free for the backup rename.
        extract_dir = staging / "new"
        extract_dir.mkdir()
        _run_tool(
            [_DITTO, "-x", "-k", str(archive), str(extract_dir)],
            "could not extract update",
        )
        extracted = extract_dir / MACOS_APP_NAME
        if not extracted.is_dir() or extracted.is_symlink():
            raise ValueError(f"update archive does not contain {MACOS_APP_NAME}")
        _verify_macos_bundle(extracted, expected_version)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(archive.parent, ignore_errors=True)
    return PreparedUpdate(installation, staged=extracted, cleanup_path=staging)


def _prepare_linux(installation: Installation, downloaded: Path) -> PreparedUpdate:
    if installation.target is None:
        raise ValueError("Linux installation has no target AppImage")
    try:
        old_mode = stat.S_IMODE(installation.target.stat().st_mode)
        fd, raw = tempfile.mkstemp(
            prefix=_STAGING_PREFIX, dir=installation.target.parent
        )
        staged = Path(raw)
        try:
            with os.fdopen(fd, "wb") as dst, downloaded.open("rb") as src:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            os.chmod(staged, old_mode | stat.S_IXUSR)
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    finally:
        shutil.rmtree(downloaded.parent, ignore_errors=True)
    return PreparedUpdate(installation, staged=staged, cleanup_path=staged)


def prepare_update(
    installation: Installation, downloaded: Path, expected_version: str
) -> PreparedUpdate:
    """Prepare ``downloaded`` for ``installation`` on a background thread.

    Windows returns the downloaded installer as-is. macOS extracts into a hidden staging folder
    beside the bundle and verifies its signature and ``Info.plist`` against ``expected_version``.
    Linux copies into a hidden temporary file beside the AppImage with its mode plus the
    executable bit. On failure all staged and downloaded files are removed.
    """
    if installation.kind == "windows":
        return PreparedUpdate(
            installation, staged=downloaded, cleanup_path=downloaded.parent
        )
    if installation.kind == "macos":
        return _prepare_macos(installation, downloaded, expected_version)
    return _prepare_linux(installation, downloaded)


def installer_arguments(scope: str, open_project: str | None) -> list[str]:
    """Command line of a silent update of the Windows installation ``scope``, restarting the app
    with ``open_project`` when one is given."""
    args = [
        "/SILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/ALLUSERS" if scope == "machine" else "/CURRENTUSER",
        "/RELAUNCH=1",
    ]
    if open_project:
        args.append(f"/OPEN={open_project}")
    return args


def start_installer(installer: Path, args: list[str]) -> None:
    """Start the Windows installer detached from the app, which exits right after."""
    if sys.platform != "win32":
        raise OSError("the installer runs on Windows only")
    subprocess.Popen(
        [str(installer), *args],
        close_fds=True,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
    )


def restart_environment(
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Environment for the restarted app on macOS/Linux: resets PyInstaller's environment and
    drops the old AppImage's variables while keeping display settings and
    ``APPIMAGE_EXTRACT_AND_RUN``."""
    cleaned = dict(os.environ if env is None else env)
    for name in _DROP_ENV:
        cleaned.pop(name, None)
    cleaned["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return cleaned


def start_swap_helper(
    mode: Literal["macos", "linux"],
    target: Path,
    staged: Path,
    cleanup: Path,
    open_project: str | None = None,
    *,
    options: Sequence[str] = (),
    pid: int | None = None,
    max_tries: int = _WAIT_MAX_TRIES,
    start_command: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.Popen[bytes]:
    """Start the detached ``/bin/sh`` helper that waits for ``pid`` (default: this process) to
    exit, swaps ``staged`` into ``target``, cleans up and restarts the app with ``options``
    (``--no-bus-writes`` / ``--no-connect``) before ``open_project``."""
    if sys.platform == "win32":
        raise OSError("the swap helper runs on POSIX only")
    unknown = [opt for opt in options if opt not in _FORWARDED_OPTIONS]
    if unknown:
        raise ValueError(f"unsupported restart option(s): {', '.join(unknown)}")
    forwarded = [opt for opt in _FORWARDED_OPTIONS if opt in options]
    opt1 = forwarded[0] if len(forwarded) > 0 else ""
    opt2 = forwarded[1] if len(forwarded) > 1 else ""
    if start_command is None:
        launcher: list[str] = [_MACOS_OPEN, "-n"] if mode == "macos" else []
    else:
        launcher = list(start_command)
    wait_pid = os.getpid() if pid is None else pid
    return subprocess.Popen(
        [
            "/bin/sh",
            "-c",
            _SWAP_SCRIPT,
            "xknx-update",
            mode,
            str(wait_pid),
            str(max_tries),
            str(target),
            str(staged),
            str(cleanup),
            opt1,
            opt2,
            open_project or "",
            *launcher,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
        cwd="/",
        env=restart_environment(env),
    )


def start_update(
    prepared: PreparedUpdate,
    open_project: str | None,
    *,
    options: Sequence[str] = (),
) -> None:
    """Start the prepared update detached from the app, which exits right after."""
    installation = prepared.installation
    if installation.kind == "windows":
        if installation.scope is None:
            raise ValueError("Windows installation has no scope")
        start_installer(
            prepared.staged,
            installer_arguments(installation.scope, open_project),
        )
        return
    if installation.target is None:
        raise ValueError("installation has no target path")
    start_swap_helper(
        installation.kind,
        installation.target,
        prepared.staged,
        prepared.cleanup_path,
        open_project,
        options=options,
    )
