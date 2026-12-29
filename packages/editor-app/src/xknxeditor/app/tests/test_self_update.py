"""Updating an installation of the Windows installer in place (no network)."""

from __future__ import annotations

import hashlib
import io
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from xknxeditor.app import self_update
from xknxeditor.app.update_check import ReleaseAsset

_ISS = (
    Path(__file__).resolve().parents[6]
    / "apps/editor-gui"
    / "packaging"
    / "windows"
    / "xknx-editor.iss"
)
_PAYLOAD = b"installer bytes" * 1000


def _asset(sha256: str | None = None) -> ReleaseAsset:
    return ReleaseAsset(
        "XKNX-Editor-windows-installer-x64.exe",
        "https://example.org/XKNX-Editor-windows-installer-x64.exe",
        sha256,
        len(_PAYLOAD),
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


def test_the_app_id_is_the_one_of_the_installer():
    iss = _ISS.read_text(encoding="utf-8-sig")
    app_id = re.search(r"^AppId=\{(\{.+\})$", iss, re.M)
    assert app_id is not None
    assert app_id.group(1) == self_update.APP_ID


@pytest.mark.parametrize(
    ("machine", "name"),
    [
        ("AMD64", "XKNX-Editor-windows-installer-x64.exe"),
        ("x86_64", "XKNX-Editor-windows-installer-x64.exe"),
        ("ARM64", "XKNX-Editor-windows-installer-arm64.exe"),
    ],
)
def test_the_installer_matches_the_architecture(machine: str, name: str):
    assets = tuple(
        ReleaseAsset(asset, f"https://example.org/{asset}", "00" * 32)
        for asset in (
            "XKNX-Editor-windows-installer-arm64.exe",
            "XKNX-Editor-windows-installer-x64.exe",
            "XKNX-Editor-windows-portable-x64.zip",
        )
    )
    picked = self_update.pick_installer(assets, machine)
    assert picked is not None and picked.name == name


def test_a_release_without_installer_has_none():
    assets = (ReleaseAsset("XKNX-Editor-windows.zip", "https://example.org/z"),)
    assert self_update.pick_installer(assets, "AMD64") is None


@pytest.mark.parametrize("digest", [None, ""])
def test_an_installer_without_digest_is_not_picked(digest: str | None):
    assert self_update.pick_installer((_asset(digest),), "AMD64") is None


def test_a_source_run_is_not_an_installation():
    assert self_update.installed_scope() is None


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
def test_only_a_windows_installation_updates_itself(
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


def test_only_downloads_of_earlier_updates_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def folder(name: str, hours: float) -> Path:
        made = tmp_path / name
        made.mkdir()
        (made / "installer.exe").write_bytes(_PAYLOAD)
        then = time.time() - hours * 3600
        os.utime(made, (then, then))
        return made

    earlier = folder("xknx-update-earlier", 25)
    # Another editor may still download it, or its installer may still run.
    current = folder("xknx-update-current", 23)
    foreign = folder("another-program", 1000)
    self_update.remove_old_downloads()
    assert not earlier.exists()
    assert (current / "installer.exe").exists()
    assert (foreign / "installer.exe").exists()


def test_a_download_is_put_where_old_ones_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    made = self_update.new_download_folder()
    assert made.is_dir() and made.parent == tmp_path
    os.utime(made, (0, 0))
    self_update.remove_old_downloads()
    assert not made.exists()
