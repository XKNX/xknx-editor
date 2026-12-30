"""Updating an installed XKNX Editor in place on Windows, macOS and Linux (no network)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from xknxeditor.app import self_update
from xknxeditor.app.update_check import ReleaseAsset

# pyright: reportPrivateUsage=false

_POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")

_ISS = (
    Path(__file__).resolve().parents[6]
    / "apps/editor-gui"
    / "packaging"
    / "windows"
    / "xknx-editor.iss"
)
_PAYLOAD = b"installer bytes" * 1000


def _asset(
    sha256: str | None = None,
    name: str = "XKNX-Editor-windows-installer-x64.exe",
    payload: bytes = _PAYLOAD,
) -> ReleaseAsset:
    return ReleaseAsset(
        name,
        f"https://example.org/{name}",
        sha256,
        len(payload),
    )


class _Response(io.BytesIO):
    headers: ClassVar[dict[str, str]] = {"Content-Length": str(len(_PAYLOAD))}

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> None:
    def urlopen(request: Any, timeout: float) -> _Response:
        return _Response(_PAYLOAD)

    monkeypatch.setattr(self_update.urllib.request, "urlopen", urlopen)


def _write_sh_python(path: Path, body: str) -> Path:
    """Create a small executable script running ``body`` with the current Python interpreter."""
    script = path.with_suffix(".py")
    script.write_text(body, encoding="utf-8")
    path.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
        encoding="utf-8",
    )
    os.chmod(path, 0o755)
    return path


def _make_macos_zip(
    zip_path: Path,
    *,
    bundle_name: str = self_update.MACOS_APP_NAME,
    bundle_id: str = self_update.MACOS_BUNDLE_ID,
    version: str = "2.0.0",
    include_plist: bool = True,
    marker: str = "new-version",
) -> Path:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(f"{bundle_name}/Contents/MacOS/XKNX-Editor", marker)
        if include_plist:
            plist = plistlib.dumps(
                {
                    "CFBundleIdentifier": bundle_id,
                    "CFBundleShortVersionString": version,
                    "CFBundleVersion": version,
                }
            )
            zf.writestr(f"{bundle_name}/Contents/Info.plist", plist)
    return zip_path


def _install_fake_macos_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    codesign_ok: bool = True,
    ditto_ok: bool = True,
) -> Path:
    """Patch ``ditto`` and ``codesign`` to portable scripts so tests also run on Linux CI."""
    tools = tmp_path / "tools"
    tools.mkdir(exist_ok=True)
    log_path = tools / "calls.jsonl"
    fake_ditto = _write_sh_python(
        tools / "fake-ditto",
        f"""
import json, sys, zipfile
from pathlib import Path
with open({str(log_path)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"tool": "ditto", "argv": sys.argv[1:]}}) + "\\n")
if not {ditto_ok!r}:
    sys.stderr.write("ditto failed\\n")
    sys.exit(1)
assert sys.argv[1:3] == ["-x", "-k"], sys.argv
archive, dest = sys.argv[3], sys.argv[4]
with zipfile.ZipFile(archive, "r") as zf:
    zf.extractall(dest)
""",
    )
    fake_codesign = _write_sh_python(
        tools / "fake-codesign",
        f"""
import json, sys
with open({str(log_path)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"tool": "codesign", "argv": sys.argv[1:]}}) + "\\n")
assert sys.argv[1:4] == ["--verify", "--deep", "--strict"], sys.argv
if not {codesign_ok!r}:
    sys.stderr.write("code object is not signed at all\\n")
    sys.exit(1)
""",
    )
    monkeypatch.setattr(self_update, "_DITTO", str(fake_ditto))
    monkeypatch.setattr(self_update, "_CODESIGN", str(fake_codesign))
    return log_path


def _make_recorder(tmp_path: Path) -> tuple[list[str], Path]:
    """A fake launcher command that records argv, target content and environment to a JSON file."""
    record = tmp_path / "recorded.json"
    script = tmp_path / "record.py"
    script.write_text(
        f"""
import json, os, sys
from pathlib import Path
target = Path(sys.argv[1])
marker = ""
if target.is_dir():
    m = target / "Contents" / "MacOS" / "XKNX-Editor"
    marker = m.read_text("utf-8") if m.is_file() else ""
elif target.is_file():
    marker = target.read_text("utf-8")
Path({str(record)!r}).write_text(
    json.dumps({{
        "argv": sys.argv[1:],
        "marker": marker,
        "cwd": os.getcwd(),
        "env": dict(os.environ),
    }}),
    encoding="utf-8",
)
""",
        encoding="utf-8",
    )
    return [sys.executable, str(script)], record


# --- Windows installer & assets -----------------------------------------------


def test_the_app_id_is_the_one_of_the_installer():
    iss = _ISS.read_text(encoding="utf-8-sig")
    app_id = re.search(r"^AppId=\{(\{.+\})$", iss, re.M)
    assert app_id is not None
    assert app_id.group(1) == self_update.APP_ID


def test_the_wait_limit_covers_task_shutdown_and_close_backup():
    assert self_update._WAIT_TIMEOUT_SECONDS > 600 + 60


@pytest.mark.parametrize(
    ("installation", "machine", "expected"),
    [
        (
            self_update.Installation("windows", scope="user"),
            "AMD64",
            "XKNX-Editor-windows-installer-x64.exe",
        ),
        (
            self_update.Installation("windows", scope="user"),
            "x86_64",
            "XKNX-Editor-windows-installer-x64.exe",
        ),
        (
            self_update.Installation("windows", scope="machine"),
            "ARM64",
            "XKNX-Editor-windows-installer-arm64.exe",
        ),
        (
            self_update.Installation("macos", target=Path("/Applications/X.app")),
            "arm64",
            "XKNX-Editor-macos.zip",
        ),
        (
            self_update.Installation("macos", target=Path("/Applications/X.app")),
            "ARM64",
            "XKNX-Editor-macos.zip",
        ),
        (
            self_update.Installation("macos", target=Path("/Applications/X.app")),
            "x86_64",
            None,
        ),
        (
            self_update.Installation("linux", target=Path("/opt/X.AppImage")),
            "x86_64",
            "XKNX-Editor-x86_64.AppImage",
        ),
        (
            self_update.Installation("linux", target=Path("/opt/X.AppImage")),
            "aarch64",
            None,
        ),
        (
            self_update.Installation("linux", target=Path("/opt/X.AppImage")),
            "arm64",
            None,
        ),
        (
            self_update.Installation("linux", target=Path("/opt/X.AppImage")),
            "i686",
            None,
        ),
    ],
)
def test_asset_choice_per_system_and_architecture(
    installation: self_update.Installation,
    machine: str,
    expected: str | None,
):
    assets = tuple(
        ReleaseAsset(asset, f"https://example.org/{asset}", "00" * 32)
        for asset in (
            "XKNX-Editor-windows-installer-arm64.exe",
            "XKNX-Editor-windows-installer-x64.exe",
            "XKNX-Editor-windows-portable-x64.zip",
            "XKNX-Editor-macos.zip",
            "XKNX-Editor-x86_64.AppImage",
            "XKNX-Editor-linux.tar.gz",
        )
    )
    picked = self_update.pick_asset(assets, installation, machine)
    assert (picked.name if picked is not None else None) == expected


def test_a_release_without_matching_asset_has_none():
    assets = (
        ReleaseAsset("XKNX-Editor-windows.zip", "https://example.org/z", "00" * 32),
    )
    inst = self_update.Installation("windows", scope="user")
    assert self_update.pick_asset(assets, inst, "AMD64") is None


@pytest.mark.parametrize("digest", [None, ""])
@pytest.mark.parametrize(
    ("installation", "machine", "asset_name"),
    [
        (
            self_update.Installation("windows", scope="user"),
            "AMD64",
            "XKNX-Editor-windows-installer-x64.exe",
        ),
        (
            self_update.Installation("macos", target=Path("/Applications/X.app")),
            "arm64",
            "XKNX-Editor-macos.zip",
        ),
        (
            self_update.Installation("linux", target=Path("/opt/X.AppImage")),
            "x86_64",
            "XKNX-Editor-x86_64.AppImage",
        ),
    ],
)
def test_an_asset_without_digest_is_not_picked(
    digest: str | None,
    installation: self_update.Installation,
    machine: str,
    asset_name: str,
):
    assert (
        self_update.pick_asset(
            (_asset(digest, name=asset_name),), installation, machine
        )
        is None
    )


def test_a_source_run_is_not_an_installation():
    assert self_update.installed_scope() is None
    assert self_update.current_installation() is None


def test_the_update_runs_silently_in_the_same_scope_and_reopens_the_project():
    assert self_update.installer_arguments("user", r"C:\Projekte\Haus.xknx") == [
        "/SILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/CURRENTUSER",
        "/RELAUNCH=1",
        r"/OPEN=C:\Projekte\Haus.xknx",
    ]
    args = self_update.installer_arguments("machine", None)
    assert "/ALLUSERS" in args and not any(a.startswith("/OPEN=") for a in args)


# --- downloads ----------------------------------------------------------------


@pytest.mark.usefixtures("served")
def test_the_download_is_checked_against_its_digest(tmp_path: Path):
    target = tmp_path / "setup.exe"
    seen: list[tuple[int, int]] = []
    digest = hashlib.sha256(_PAYLOAD).hexdigest().upper()
    self_update.download(
        _asset(digest), target, lambda done, total: seen.append((done, total))
    )
    assert target.read_bytes() == _PAYLOAD
    assert seen[-1] == (len(_PAYLOAD), len(_PAYLOAD))


@pytest.mark.usefixtures("served")
def test_a_wrong_digest_leaves_no_file(tmp_path: Path):
    target = tmp_path / "setup.exe"
    with pytest.raises(ValueError, match="SHA-256"):
        self_update.download(_asset("00" * 32), target)
    assert not target.exists()


@pytest.mark.usefixtures("served")
@pytest.mark.parametrize("digest", [None, ""])
def test_nothing_is_downloaded_without_a_digest(tmp_path: Path, digest: str | None):
    target = tmp_path / "setup.exe"
    seen: list[int] = []
    with pytest.raises(ValueError, match="SHA-256"):
        self_update.download(
            _asset(digest), target, lambda done, _total: seen.append(done)
        )
    assert seen == [] and not target.exists()


def test_only_https_is_downloaded(tmp_path: Path):
    asset = ReleaseAsset("x.exe", "http://example.org/x.exe", "00" * 32)
    with pytest.raises(ValueError, match="https"):
        self_update.download(asset, tmp_path / "x.exe")


# --- installation detection ---------------------------------------------------


_USER, _MACHINE = "HKCU", "HKLM"


def _windows(
    monkeypatch: pytest.MonkeyPatch,
    folder: Path,
    installed: dict[str, object],
    *,
    platform: str = "win32",
    frozen: bool = True,
) -> None:
    """The app in ``folder``, with what each registry hive says about an installation."""

    class Key:
        def __init__(self, hive: str) -> None:
            self.hive = hive

        def __enter__(self) -> str:
            return self.hive

        def __exit__(self, *args: object) -> None: ...

    def open_key(hive: str, path: str) -> Key:
        assert path.endswith(f"{self_update.APP_ID}_is1")
        if hive not in installed:
            raise FileNotFoundError
        return Key(hive)

    def query(hive: str, name: str) -> tuple[object, int]:
        assert name == "InstallLocation"
        return installed[hive], 1

    registry = SimpleNamespace(
        HKEY_CURRENT_USER=_USER,
        HKEY_LOCAL_MACHINE=_MACHINE,
        OpenKey=open_key,
        QueryValueEx=query,
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    executable = str(folder / "XKNX-Editor.exe")
    fake = SimpleNamespace(platform=platform, frozen=frozen, executable=executable)
    monkeypatch.setattr(self_update, "sys", fake)


@pytest.mark.parametrize(
    ("hives", "scope"),
    [
        ([_USER], "user"),
        ([_MACHINE], "machine"),
        ([], None),
    ],
)
def test_an_installation_is_told_by_its_registry_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    hives: list[str],
    scope: str | None,
):
    (tmp_path / "unins000.exe").touch()
    _windows(monkeypatch, tmp_path, dict.fromkeys(hives, f"{tmp_path}/"))
    assert self_update.installed_scope() == scope
    detected = self_update.current_installation()
    assert detected == (
        self_update.Installation("windows", scope=scope) if scope is not None else None
    )


def test_a_key_of_another_folder_is_not_this_installation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    (tmp_path / "unins000.exe").touch()
    other = str(tmp_path / "other")
    _windows(monkeypatch, tmp_path, {_USER: other, _MACHINE: str(tmp_path)})
    assert self_update.installed_scope() == "machine"
    _windows(monkeypatch, tmp_path, {_USER: other, _MACHINE: 1})
    assert self_update.installed_scope() is None


@pytest.mark.parametrize(
    ("platform", "frozen", "uninstaller"),
    [
        ("darwin", True, True),
        ("linux", True, True),
        ("win32", False, True),
        ("win32", True, False),
    ],
    ids=["macOS", "Linux", "source run", "portable"],
)
def test_only_a_windows_installation_has_a_windows_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    platform: str,
    frozen: bool,
    uninstaller: bool,
):
    if uninstaller:
        (tmp_path / "unins000.exe").touch()
    _windows(
        monkeypatch,
        tmp_path,
        {_USER: str(tmp_path)},
        platform=platform,
        frozen=frozen,
    )
    assert self_update.installed_scope() is None


@_POSIX_ONLY
def test_macos_bundle_detection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    bundle = tmp_path / "My XKNX Editor.app"
    exe = bundle / "Contents" / "MacOS" / "XKNX-Editor"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="darwin", frozen=True, executable=str(exe)),
    )
    assert self_update.current_installation() == self_update.Installation(
        "macos", target=bundle.resolve()
    )

    # Source run (not frozen) does not qualify.
    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="darwin", frozen=False, executable=str(exe)),
    )
    assert self_update.current_installation() is None

    # Executable outside a .app bundle does not qualify.
    loose = tmp_path / "XKNX-Editor"
    loose.touch()
    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="darwin", frozen=True, executable=str(loose)),
    )
    assert self_update.current_installation() is None


@_POSIX_ONLY
def test_macos_translocated_bundle_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    bundle = tmp_path / "AppTranslocation" / "1234-ABCD" / "d" / "XKNX-Editor.app"
    exe = bundle / "Contents" / "MacOS" / "XKNX-Editor"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="darwin", frozen=True, executable=str(exe)),
    )
    assert self_update.current_installation() is None


@_POSIX_ONLY
@pytest.mark.parametrize("readonly", ["bundle", "parent"])
def test_macos_non_writable_bundle_or_parent_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, readonly: str
):
    parent = tmp_path / "Apps"
    bundle = parent / "XKNX-Editor.app"
    exe = bundle / "Contents" / "MacOS" / "XKNX-Editor"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="darwin", frozen=True, executable=str(exe)),
    )
    locked = bundle if readonly == "bundle" else parent
    if os.geteuid() == 0:
        real_access = os.access
        monkeypatch.setattr(
            os,
            "access",
            lambda p, mode: (
                False if Path(p).resolve() == locked.resolve() else real_access(p, mode)
            ),
        )
        assert self_update.current_installation() is None
    else:
        os.chmod(locked, 0o555)
        try:
            assert self_update.current_installation() is None
        finally:
            os.chmod(locked, 0o755)


@_POSIX_ONLY
def test_linux_appimage_detection_and_symlink_resolution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    mount = tmp_path / "mount"
    exe = mount / "usr" / "bin" / "XKNX-Editor"
    exe.parent.mkdir(parents=True)
    exe.touch()
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real_image = real_dir / "XKNX-Editor-x86_64.AppImage"
    real_image.write_bytes(b"appimage")
    os.chmod(real_image, 0o755)
    link_dir = tmp_path / "bin"
    link_dir.mkdir()
    link = link_dir / "xknx-editor"
    link.symlink_to(real_image)

    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="linux", frozen=True, executable=str(exe)),
    )
    monkeypatch.setenv("APPDIR", str(mount))
    monkeypatch.setenv("APPIMAGE", str(link))

    # Resolves the symlink to the real AppImage so the link stays a link.
    assert self_update.current_installation() == self_update.Installation(
        "linux", target=real_image.resolve()
    )

    # Inherited APPIMAGE from another AppImage: sys.executable lies outside APPDIR.
    other_exe = tmp_path / "tar-install" / "XKNX-Editor"
    other_exe.parent.mkdir()
    other_exe.touch()
    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="linux", frozen=True, executable=str(other_exe)),
    )
    assert self_update.current_installation() is None

    # tar.gz build (no APPIMAGE / APPDIR).
    monkeypatch.delenv("APPIMAGE")
    monkeypatch.delenv("APPDIR")
    assert self_update.current_installation() is None

    # APPIMAGE without APPDIR is also rejected.
    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="linux", frozen=True, executable=str(exe)),
    )
    monkeypatch.setenv("APPIMAGE", str(real_image))
    assert self_update.current_installation() is None

    # Missing APPIMAGE file is rejected.
    monkeypatch.setenv("APPDIR", str(mount))
    monkeypatch.setenv("APPIMAGE", str(tmp_path / "gone.AppImage"))
    assert self_update.current_installation() is None


@_POSIX_ONLY
@pytest.mark.parametrize("readonly", ["file", "parent"])
def test_linux_non_writable_appimage_or_parent_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, readonly: str
):
    mount = tmp_path / "mount"
    exe = mount / "usr" / "bin" / "XKNX-Editor"
    exe.parent.mkdir(parents=True)
    exe.touch()
    parent = tmp_path / "apps"
    parent.mkdir()
    image = parent / "XKNX-Editor-x86_64.AppImage"
    image.write_bytes(b"appimage")
    os.chmod(image, 0o755)

    monkeypatch.setattr(
        self_update,
        "sys",
        SimpleNamespace(platform="linux", frozen=True, executable=str(exe)),
    )
    monkeypatch.setenv("APPDIR", str(mount))
    monkeypatch.setenv("APPIMAGE", str(image))

    locked = image if readonly == "file" else parent
    if os.geteuid() == 0:
        real_access = os.access
        monkeypatch.setattr(
            os,
            "access",
            lambda p, mode: (
                False if Path(p).resolve() == locked.resolve() else real_access(p, mode)
            ),
        )
        assert self_update.current_installation() is None
    else:
        os.chmod(locked, 0o555)
        try:
            assert self_update.current_installation() is None
        finally:
            os.chmod(locked, 0o755)


# --- macOS & Linux preparation ------------------------------------------------


@_POSIX_ONLY
def test_macos_prepare_extracts_and_verifies_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    installed = apps_dir / "Custom Name.app"
    (installed / "Contents" / "MacOS").mkdir(parents=True)
    (installed / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")

    dl_dir = tmp_path / "dl"
    dl_dir.mkdir()
    archive = _make_macos_zip(dl_dir / "XKNX-Editor-macos.zip", version="2.0.0")
    log_path = _install_fake_macos_tools(tmp_path, monkeypatch)

    inst = self_update.Installation("macos", target=installed)
    prepared = self_update.prepare_update(inst, archive, expected_version="2.0.0")

    # Staged in a hidden folder in the SAME folder as the installed app.
    assert prepared.cleanup_path.parent == apps_dir
    assert prepared.cleanup_path.name.startswith(self_update._STAGING_PREFIX)
    assert prepared.staged.is_dir()
    assert (prepared.staged / "Contents" / "MacOS" / "XKNX-Editor").read_text(
        "utf-8"
    ) == "new-version"
    # Download folder removed once extracted; installed app untouched.
    assert not dl_dir.exists()
    assert (installed / "Contents" / "MacOS" / "XKNX-Editor").read_text(
        "utf-8"
    ) == "old"
    calls = [json.loads(line) for line in log_path.read_text("utf-8").splitlines()]
    assert [c["tool"] for c in calls] == ["ditto", "codesign"]


@_POSIX_ONLY
@pytest.mark.parametrize(
    ("kwargs", "tools_kwargs", "match"),
    [
        ({}, {"codesign_ok": False}, "signature"),
        ({}, {"ditto_ok": False}, "extract"),
        ({"bundle_id": "com.example.other"}, {}, "bundle identifier"),
        ({"version": "1.9.0"}, {}, "version"),
        ({"include_plist": False}, {}, "Info.plist"),
        ({"bundle_name": "Wrong.app"}, {}, "XKNX-Editor.app"),
    ],
    ids=[
        "bad signature",
        "bad archive",
        "wrong bundle id",
        "wrong version",
        "missing plist",
        "missing app",
    ],
)
def test_macos_verification_failure_cleans_up_and_leaves_app_untouched(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kwargs: dict[str, Any],
    tools_kwargs: dict[str, Any],
    match: str,
):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    installed = apps_dir / "XKNX-Editor.app"
    (installed / "Contents" / "MacOS").mkdir(parents=True)
    (installed / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")

    dl_dir = tmp_path / "dl"
    dl_dir.mkdir()
    archive = _make_macos_zip(dl_dir / "XKNX-Editor-macos.zip", **kwargs)
    _install_fake_macos_tools(tmp_path, monkeypatch, **tools_kwargs)

    inst = self_update.Installation("macos", target=installed)
    with pytest.raises(ValueError, match=match):
        self_update.prepare_update(inst, archive, expected_version="2.0.0")

    # Installed app untouched; no staging or download leftovers.
    assert (installed / "Contents" / "MacOS" / "XKNX-Editor").read_text(
        "utf-8"
    ) == "old"
    assert list(apps_dir.iterdir()) == [installed]
    assert not dl_dir.exists()


@_POSIX_ONLY
@pytest.mark.parametrize(
    ("old_mode", "expected_mode"), [(0o755, 0o755), (0o640, 0o740)]
)
def test_linux_prepare_stages_beside_appimage_with_mode_and_exec_bit(
    tmp_path: Path, old_mode: int, expected_mode: int
):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    target = apps_dir / "XKNX-Editor-x86_64.AppImage"
    target.write_bytes(b"old-image")
    os.chmod(target, old_mode)

    dl_dir = tmp_path / "dl"
    dl_dir.mkdir()
    downloaded = dl_dir / "XKNX-Editor-x86_64.AppImage"
    downloaded.write_bytes(b"new-image")

    inst = self_update.Installation("linux", target=target)
    prepared = self_update.prepare_update(inst, downloaded, expected_version="2.0.0")

    assert prepared.staged.parent == apps_dir
    assert prepared.staged.name.startswith(self_update._STAGING_PREFIX)
    assert prepared.staged == prepared.cleanup_path
    assert prepared.staged.read_bytes() == b"new-image"
    assert stat.S_IMODE(prepared.staged.stat().st_mode) == expected_mode
    assert target.read_bytes() == b"old-image"
    assert not dl_dir.exists()


# --- restart environment & detached /bin/sh swap helper -----------------------


def test_restart_environment_resets_pyinstaller_and_drops_appimage_vars():
    env = self_update.restart_environment(
        {
            "PATH": "/usr/bin",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "APPIMAGE_EXTRACT_AND_RUN": "1",
            "APPIMAGE": "/old/X.AppImage",
            "APPDIR": "/tmp/.mount_X",
            "ARGV0": "./X.AppImage",
            "OWD": "/home/user",
        }
    )
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert env["DISPLAY"] == ":0"
    assert env["WAYLAND_DISPLAY"] == "wayland-0"
    assert env["APPIMAGE_EXTRACT_AND_RUN"] == "1"
    for dropped in ("APPIMAGE", "APPDIR", "ARGV0", "OWD"):
        assert dropped not in env


@_POSIX_ONLY
@pytest.mark.parametrize("project", ["/tmp/my project.xknx", None])
def test_real_helper_swaps_macos_bundle_after_exit(tmp_path: Path, project: str | None):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    # Keep the custom name the user gave the bundle.
    target = apps_dir / "My Editor.app"
    (target / "Contents" / "MacOS").mkdir(parents=True)
    (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")

    staging = apps_dir / ".xknx-update-test"
    staged = staging / "new" / "XKNX-Editor.app"
    (staged / "Contents" / "MacOS").mkdir(parents=True)
    (staged / "Contents" / "MacOS" / "XKNX-Editor").write_text("new", "utf-8")

    launcher, record = _make_recorder(tmp_path)
    # Short-lived process held open via stdin until we release it.
    dummy = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE,
    )
    try:
        helper = self_update.start_swap_helper(
            "macos",
            target,
            staged,
            staging,
            project,
            pid=dummy.pid,
            max_tries=50,
            start_command=launcher,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "DISPLAY": ":1",
                "APPIMAGE": "/old",
                "APPDIR": "/tmp/.mount_old",
                "ARGV0": "old",
                "OWD": "/old",
                "APPIMAGE_EXTRACT_AND_RUN": "1",
            },
        )
        # While the old editor still runs, nothing is swapped yet.
        time.sleep(0.35)
        assert (target / "Contents" / "MacOS" / "XKNX-Editor").read_text(
            "utf-8"
        ) == "old"
        assert not record.exists()

        assert dummy.stdin is not None
        dummy.stdin.close()
        dummy.wait(timeout=10)
        assert helper.wait(timeout=10) == 0
    finally:
        if dummy.poll() is None:
            dummy.kill()
            dummy.wait(timeout=5)

    assert (target / "Contents" / "MacOS" / "XKNX-Editor").read_text("utf-8") == "new"
    assert not staging.exists()
    data = json.loads(record.read_text("utf-8"))
    expected_argv = (
        [str(target), "--args", project] if project is not None else [str(target)]
    )
    assert data["argv"] == expected_argv
    assert data["marker"] == "new"
    assert data["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert data["env"]["DISPLAY"] == ":1"
    assert data["env"]["APPIMAGE_EXTRACT_AND_RUN"] == "1"
    for dropped in ("APPIMAGE", "APPDIR", "ARGV0", "OWD"):
        assert dropped not in data["env"]


@_POSIX_ONLY
def test_real_helper_restores_old_macos_bundle_when_move_fails(tmp_path: Path):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    target = apps_dir / "XKNX-Editor.app"
    (target / "Contents" / "MacOS").mkdir(parents=True)
    (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old-safe", "utf-8")

    staging = apps_dir / ".xknx-update-fail"
    staging.mkdir()
    # Staged bundle does not exist -> moving old aside succeeds, moving new in fails.
    missing_staged = staging / "new" / "XKNX-Editor.app"

    launcher, record = _make_recorder(tmp_path)
    dummy = subprocess.Popen([sys.executable, "-c", "pass"])
    dummy.wait(timeout=10)

    helper = self_update.start_swap_helper(
        "macos",
        target,
        missing_staged,
        staging,
        "/tmp/Haus.xknx",
        pid=dummy.pid,
        max_tries=20,
        start_command=launcher,
    )
    assert helper.wait(timeout=10) != 0

    # Old bundle is back in place and restarted; staging folder is cleaned up.
    assert (target / "Contents" / "MacOS" / "XKNX-Editor").read_text(
        "utf-8"
    ) == "old-safe"
    assert not staging.exists()
    data = json.loads(record.read_text("utf-8"))
    assert data["argv"] == [str(target), "--args", "/tmp/Haus.xknx"]
    assert data["marker"] == "old-safe"


@_POSIX_ONLY
def test_real_helper_rolls_back_macos_bundle_when_start_fails(tmp_path: Path):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    target = apps_dir / "XKNX-Editor.app"
    (target / "Contents" / "MacOS").mkdir(parents=True)
    (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old-safe", "utf-8")

    staging = apps_dir / ".xknx-update-start-fail"
    staged = staging / "new" / "XKNX-Editor.app"
    (staged / "Contents" / "MacOS").mkdir(parents=True)
    (staged / "Contents" / "MacOS" / "XKNX-Editor").write_text("broken-new", "utf-8")

    # Fails when asked to start the new bundle; succeeds and records when starting the restored old one.
    record = tmp_path / "attempts.jsonl"
    flaky = tmp_path / "flaky-open.py"
    flaky.write_text(
        f"""
import json, sys
from pathlib import Path
target = Path(sys.argv[1])
marker = (target / "Contents" / "MacOS" / "XKNX-Editor").read_text("utf-8")
with open({str(record)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "marker": marker}}) + "\\n")
if marker == "broken-new":
    sys.exit(1)
""",
        encoding="utf-8",
    )

    dummy = subprocess.Popen([sys.executable, "-c", "pass"])
    dummy.wait(timeout=10)

    helper = self_update.start_swap_helper(
        "macos",
        target,
        staged,
        staging,
        "/tmp/Haus.xknx",
        options=("--no-bus-writes",),
        pid=dummy.pid,
        max_tries=20,
        start_command=[sys.executable, str(flaky)],
    )
    assert helper.wait(timeout=10) != 0

    # New bundle moved away, old bundle restored and restarted, staging cleaned up.
    assert (target / "Contents" / "MacOS" / "XKNX-Editor").read_text(
        "utf-8"
    ) == "old-safe"
    assert not staging.exists()
    attempts = [json.loads(line) for line in record.read_text("utf-8").splitlines()]
    assert attempts == [
        {
            "argv": [str(target), "--args", "--no-bus-writes", "/tmp/Haus.xknx"],
            "marker": "broken-new",
        },
        {
            "argv": [str(target), "--args", "--no-bus-writes", "/tmp/Haus.xknx"],
            "marker": "old-safe",
        },
    ]


@_POSIX_ONLY
@pytest.mark.parametrize("mode", ["macos", "linux"])
@pytest.mark.parametrize(
    "options",
    [
        (),
        ("--no-bus-writes",),
        ("--no-connect",),
        ("--no-bus-writes", "--no-connect"),
    ],
)
@pytest.mark.parametrize("project", [None, "/tmp/Haus.xknx"])
def test_real_helper_passes_restart_options_before_project(
    tmp_path: Path,
    mode: str,
    options: tuple[str, ...],
    project: str | None,
):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    if mode == "macos":
        target = apps_dir / "XKNX-Editor.app"
        (target / "Contents" / "MacOS").mkdir(parents=True)
        (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")
        cleanup = apps_dir / ".xknx-update-opts"
        staged = cleanup / "new" / "XKNX-Editor.app"
        (staged / "Contents" / "MacOS").mkdir(parents=True)
        (staged / "Contents" / "MacOS" / "XKNX-Editor").write_text("new", "utf-8")
    else:
        target = apps_dir / "XKNX-Editor-x86_64.AppImage"
        target.write_text("old", encoding="utf-8")
        staged = cleanup = apps_dir / ".xknx-update-opts"
        staged.write_text("new", encoding="utf-8")

    launcher, record = _make_recorder(tmp_path)
    dummy = subprocess.Popen([sys.executable, "-c", "pass"])
    dummy.wait(timeout=10)

    helper = self_update.start_swap_helper(
        "macos" if mode == "macos" else "linux",
        target,
        staged,
        cleanup,
        project,
        options=options,
        pid=dummy.pid,
        max_tries=20,
        start_command=launcher,
    )
    assert helper.wait(timeout=10) == 0

    data = json.loads(record.read_text("utf-8"))
    app_args = [*options, *([project] if project is not None else [])]
    if mode == "macos":
        expected = [str(target), *(("--args", *app_args) if app_args else ())]
    else:
        expected = [str(target), *app_args]
    assert data["argv"] == expected


@_POSIX_ONLY
def test_helper_rejects_unknown_restart_options(tmp_path: Path):
    with pytest.raises(ValueError, match="unsupported restart option"):
        self_update.start_swap_helper(
            "linux",
            tmp_path / "app",
            tmp_path / "staged",
            tmp_path / "staged",
            options=("--log-frames",),
        )


@_POSIX_ONLY
def test_real_helper_atomically_replaces_linux_appimage_keeping_symlink(tmp_path: Path):
    real_dir = tmp_path / "apps"
    real_dir.mkdir()
    target = real_dir / "XKNX-Editor-x86_64.AppImage"
    target.write_text("#!/bin/sh\necho old\n", encoding="utf-8")
    os.chmod(target, 0o755)
    link = tmp_path / "xknx-link"
    link.symlink_to(target)

    record = tmp_path / "linux-launched.json"
    runner = tmp_path / "linux-runner.py"
    runner.write_text(
        f"""
import json, os, sys
from pathlib import Path
Path({str(record)!r}).write_text(
    json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd()}}),
    encoding="utf-8",
)
""",
        encoding="utf-8",
    )
    new_script = f'#!/bin/sh\nexec "{sys.executable}" "{runner}" "$0" "$@"\n'
    dl_dir = tmp_path / "dl"
    dl_dir.mkdir()
    downloaded = dl_dir / "XKNX-Editor-x86_64.AppImage"
    downloaded.write_text(new_script, encoding="utf-8")

    inst = self_update.Installation("linux", target=target)
    prepared = self_update.prepare_update(inst, downloaded, "2.0.0")

    dummy = subprocess.Popen([sys.executable, "-c", "pass"])
    dummy.wait(timeout=10)

    # start_command=None: the helper executes the swapped AppImage directly.
    helper = self_update.start_swap_helper(
        "linux",
        target,
        prepared.staged,
        prepared.cleanup_path,
        "/tmp/Projekt.xknx",
        pid=dummy.pid,
        max_tries=20,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "DISPLAY": ":0",
            "APPIMAGE_EXTRACT_AND_RUN": "1",
            "APPIMAGE": str(link),
            "APPDIR": "/tmp/.mount_old",
            "ARGV0": str(link),
            "OWD": "/home/me",
        },
    )
    assert helper.wait(timeout=10) == 0

    assert link.is_symlink() and link.resolve() == target.resolve()
    assert not prepared.staged.exists()
    data = json.loads(record.read_text("utf-8"))
    assert data["argv"] == [str(target), "/tmp/Projekt.xknx"]
    assert data["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert data["env"]["DISPLAY"] == ":0"
    assert data["env"]["APPIMAGE_EXTRACT_AND_RUN"] == "1"
    for dropped in ("APPIMAGE", "APPDIR", "ARGV0", "OWD"):
        assert dropped not in data["env"]


@_POSIX_ONLY
@pytest.mark.parametrize("mode", ["macos", "linux"])
def test_real_helper_aborts_and_cleans_up_if_process_does_not_end(
    tmp_path: Path, mode: str
):
    apps_dir = tmp_path / "Apps"
    apps_dir.mkdir()
    if mode == "macos":
        target = apps_dir / "XKNX-Editor.app"
        (target / "Contents" / "MacOS").mkdir(parents=True)
        (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")
        cleanup = apps_dir / ".xknx-update-hang"
        staged = cleanup / "new" / "XKNX-Editor.app"
        (staged / "Contents" / "MacOS").mkdir(parents=True)
        (staged / "Contents" / "MacOS" / "XKNX-Editor").write_text("new", "utf-8")
    else:
        target = apps_dir / "XKNX-Editor-x86_64.AppImage"
        target.write_text("old", encoding="utf-8")
        staged = cleanup = apps_dir / ".xknx-update-hang"
        staged.write_text("new", encoding="utf-8")

    launcher, record = _make_recorder(tmp_path)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        helper = self_update.start_swap_helper(
            "macos" if mode == "macos" else "linux",
            target,
            staged,
            cleanup,
            "/tmp/Haus.xknx",
            pid=sleeper.pid,
            max_tries=2,
            start_command=launcher,
        )
        assert helper.wait(timeout=10) != 0
    finally:
        sleeper.terminate()
        sleeper.wait(timeout=5)

    # Installed app untouched, staged files removed, nothing started.
    if mode == "macos":
        assert (target / "Contents" / "MacOS" / "XKNX-Editor").read_text(
            "utf-8"
        ) == "old"
    else:
        assert target.read_text("utf-8") == "old"
    assert not cleanup.exists()
    assert not record.exists()


@_POSIX_ONLY
@pytest.mark.parametrize("mode", ["macos", "linux"])
def test_real_helper_handles_spaces_quotes_umlauts_dollar_and_leading_dash(
    tmp_path: Path, mode: str
):
    tricky_dir = tmp_path / "Dir 'with' \"quotes\" $HOME äöü"
    tricky_dir.mkdir()
    tricky_project = str(tricky_dir / "-Haus '1' \"2\" $HOME äöü.xknx")

    if mode == "macos":
        target = tricky_dir / "-XKNX 'Editor' \"App\" $HOME äöü.app"
        (target / "Contents" / "MacOS").mkdir(parents=True)
        (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")
        cleanup = tricky_dir / ".xknx-update-$HOME 'äöü'"
        staged = cleanup / "new" / "XKNX-Editor.app"
        (staged / "Contents" / "MacOS").mkdir(parents=True)
        (staged / "Contents" / "MacOS" / "XKNX-Editor").write_text("new", "utf-8")
    else:
        target = tricky_dir / "-XKNX 'Editor' \"Img\" $HOME äöü.AppImage"
        target.write_text("old", encoding="utf-8")
        staged = cleanup = tricky_dir / ".xknx-update-$HOME 'äöü'"
        staged.write_text("new", encoding="utf-8")

    launcher, record = _make_recorder(tmp_path)
    dummy = subprocess.Popen([sys.executable, "-c", "pass"])
    dummy.wait(timeout=10)

    helper = self_update.start_swap_helper(
        "macos" if mode == "macos" else "linux",
        target,
        staged,
        cleanup,
        tricky_project,
        pid=dummy.pid,
        max_tries=20,
        start_command=launcher,
    )
    assert helper.wait(timeout=10) == 0

    assert not cleanup.exists()
    data = json.loads(record.read_text("utf-8"))
    if mode == "macos":
        assert (target / "Contents" / "MacOS" / "XKNX-Editor").read_text(
            "utf-8"
        ) == "new"
        assert data["argv"] == [str(target), "--args", tricky_project]
    else:
        assert target.read_text("utf-8") == "new"
        assert data["argv"] == [str(target), tricky_project]
    assert "$HOME" in data["argv"][0] and "$HOME" in data["argv"][-1]


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_installer_is_started_on_windows_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str
):
    runs: list[list[str]] = []

    def popen(command: list[str], **_options: object) -> None:
        runs.append(command)

    fake = SimpleNamespace(
        Popen=popen, DETACHED_PROCESS=8, CREATE_NEW_PROCESS_GROUP=512
    )
    monkeypatch.setattr(self_update, "subprocess", fake)
    monkeypatch.setattr(self_update, "sys", SimpleNamespace(platform=platform))
    setup = tmp_path / "setup.exe"
    if platform == "win32":
        self_update.start_installer(setup, ["/SILENT"])
        assert runs == [[str(setup), "/SILENT"]]
    else:
        with pytest.raises(OSError):
            self_update.start_installer(setup, ["/SILENT"])
        assert runs == []


# --- cleanup ------------------------------------------------------------------


def test_only_downloads_and_staging_of_earlier_updates_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    staging_dir = tmp_path / "apps"
    staging_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp_dir))

    def make_dir(parent: Path, name: str, hours: float) -> Path:
        made = parent / name
        made.mkdir()
        (made / "payload").write_bytes(_PAYLOAD)
        then = time.time() - hours * 3600
        os.utime(made, (then, then))
        return made

    def make_file(parent: Path, name: str, hours: float) -> Path:
        made = parent / name
        made.write_bytes(_PAYLOAD)
        then = time.time() - hours * 3600
        os.utime(made, (then, then))
        return made

    earlier_dl = make_dir(temp_dir, "xknx-update-earlier", 25)
    current_dl = make_dir(temp_dir, "xknx-update-current", 23)
    foreign_dl = make_dir(temp_dir, "another-program", 1000)

    old_mac_staging = make_dir(staging_dir, ".xknx-update-old-dir", 25)
    # A staging folder that still holds "old" may be the only working copy after an interrupted
    # macOS swap and must never be deleted automatically.
    old_with_backup = make_dir(staging_dir, ".xknx-update-interrupted", 48)
    backup_exe = old_with_backup / "old" / "Contents" / "MacOS" / "XKNX-Editor"
    backup_exe.parent.mkdir(parents=True)
    backup_exe.write_text("only-working-copy", encoding="utf-8")
    then = time.time() - 48 * 3600
    os.utime(old_with_backup, (then, then))

    old_linux_staging = make_file(staging_dir, ".xknx-update-old-file", 25)
    recent_staging = make_dir(staging_dir, ".xknx-update-recent", 23)
    foreign_hidden = make_file(staging_dir, ".DS_Store", 1000)
    app_bundle = make_dir(staging_dir, "XKNX-Editor.app", 1000)

    self_update.remove_old_downloads(staging_dir)

    assert not earlier_dl.exists()
    assert (current_dl / "payload").exists()
    assert (foreign_dl / "payload").exists()

    assert not old_mac_staging.exists()
    assert backup_exe.read_text(encoding="utf-8") == "only-working-copy"
    assert not old_linux_staging.exists()
    assert (recent_staging / "payload").exists()
    assert foreign_hidden.exists()
    assert app_bundle.exists()


def test_a_download_is_put_where_old_ones_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    made = self_update.new_download_folder()
    assert made.is_dir() and made.parent == tmp_path
    os.utime(made, (0, 0))
    self_update.remove_old_downloads()
    assert not made.exists()


def test_cleanup_prepared_removes_file_or_folder(tmp_path: Path):
    folder = tmp_path / ".xknx-update-dir"
    folder.mkdir()
    (folder / "inner").write_text("x", "utf-8")
    self_update.cleanup_prepared(
        self_update.PreparedUpdate(
            self_update.Installation("macos", target=tmp_path / "X.app"),
            staged=folder / "X.app",
            cleanup_path=folder,
        )
    )
    assert not folder.exists()

    file = tmp_path / ".xknx-update-file"
    file.write_text("x", "utf-8")
    self_update.cleanup_prepared(
        self_update.PreparedUpdate(
            self_update.Installation("linux", target=tmp_path / "X.AppImage"),
            staged=file,
            cleanup_path=file,
        )
    )
    assert not file.exists()
