"""The Linux install scripts replace and remove the program and leave the user's data alone."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from platformdirs.unix import Unix

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the scripts need a POSIX shell"
)

TOOLS = Path(__file__).parents[1] / "tools"

USER_DATA = (
    "app.json",
    "catalog.xknxcatalog",
    "files/House.xknx",
    "untitled/draft.xknx",
    "mirrors/copy.xknx",
    "backups/House/House.zip",
)


@pytest.fixture
def share(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    share = tmp_path / "share"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(share))
    # The computer's own tools would leave cache files between the files compared here.
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("update-desktop-database", "gtk-update-icon-cache"):
        tool = tools / name
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
    return share


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    """The extracted release archive, with a stand-in for the program."""
    folder = tmp_path / "download" / "XKNX-Editor"
    icon = folder / "_internal/editor_gui/assets/app_settings/icon.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"icon")
    (folder / "_internal/version").write_text("new")
    program = folder / "XKNX-Editor"
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    for script in ("install.sh", "uninstall.sh"):
        shutil.copy(TOOLS / script, folder / script)
    return folder


def _run(archive: Path, script: str) -> str:
    return subprocess.run(
        ["/bin/sh", str(archive / script)],
        capture_output=True,
        text=True,
        check=True,
        env=dict(os.environ),
    ).stdout


def _add_user_data(folder: Path) -> None:
    for name in USER_DATA:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)


def _files(folder: Path) -> set[str]:
    return {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_file()
    }


def test_installing_and_uninstalling_keep_the_users_data(
    share: Path, archive: Path
) -> None:
    data = share / "xknx-editor"
    _add_user_data(data)

    _run(archive, "install.sh")
    assert _files(data) == set(USER_DATA)

    output = _run(archive, "uninstall.sh")
    assert _files(share) == {f"xknx-editor/{name}" for name in USER_DATA}
    assert str(data) in output


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
def test_a_program_installed_between_the_data_is_removed_alone(
    share: Path, archive: Path, script: str
) -> None:
    data = share / "xknx-editor"
    _add_user_data(data)
    (data / "_internal").mkdir()
    (data / "_internal/version").write_text("old")
    (data / "XKNX-Editor").write_text("old")

    _run(archive, script)

    assert _files(data) == set(USER_DATA)


def test_the_launcher_starts_the_program_outside_the_data_folder(
    share: Path, archive: Path
) -> None:
    _run(archive, "install.sh")

    entry = (share / "applications/xknx-editor.desktop").read_text()
    program = Path(entry.split("Exec=", 1)[1].splitlines()[0])
    assert os.access(program, os.X_OK)
    data = Path(Unix("xknx-editor").user_data_dir)
    assert data.parent == share
    assert data != program.parent
    assert data not in program.parents
    assert _files(program.parent) == {
        "XKNX-Editor",
        "_internal/version",
        "_internal/editor_gui/assets/app_settings/icon.png",
    }


def test_installing_again_replaces_the_program(share: Path, archive: Path) -> None:
    _run(archive, "install.sh")
    (archive / "_internal/version").rename(archive / "_internal/version2")

    _run(archive, "install.sh")

    program = share / "xknx-editor-app"
    assert not (program / "_internal/version").exists()
    assert (program / "_internal/version2").exists()


def test_uninstalling_without_data_names_no_folder(share: Path, archive: Path) -> None:
    _run(archive, "install.sh")

    output = _run(archive, "uninstall.sh")

    assert _files(share) == set()
    assert "XKNX-Editor wurde entfernt." in output
    assert str(share) not in output
