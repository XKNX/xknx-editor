"""The backup folder: always a full path, also for one an earlier version stored without it."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.backups.settings import (
    BackupSettings,
    default_folder,
    load,
    save,
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.chdir(tmp_path)
    return folder


@pytest.mark.parametrize("text", ["~/Backups", "  ~/Backups "])
@pytest.mark.usefixtures("config_dir")
def test_a_folder_in_the_home_folder_is_kept_with_its_full_path(
    home: Path, text: str
) -> None:
    save(BackupSettings().with_folder(text))
    assert load().folder == str(home / "Backups")
    assert load().root == home / "Backups"
    assert not load().folder_notice


@pytest.mark.parametrize("text", ["Backups", "./Backups", "../Backups", "~old", "."])
def test_a_path_that_is_not_full_is_refused(home: Path, text: str) -> None:
    before = BackupSettings(folder=str(home / "good"))
    with pytest.raises(ValueError) as error:
        before.with_folder(text)
    assert text in str(error.value)
    assert str(home / "good") in str(error.value)


def test_a_full_path_with_a_tilde_in_a_name_stays(tmp_path: Path) -> None:
    folder = str(tmp_path / "~old")
    assert BackupSettings().with_folder(folder).folder == folder


@pytest.mark.usefixtures("config_dir")
def test_empty_is_the_default_folder(tmp_path: Path) -> None:
    kept = BackupSettings(folder=str(tmp_path)).with_folder("  ")
    assert kept.folder == ""
    assert kept.root == default_folder()
    assert not kept.folder_notice


def test_an_unknown_home_folder_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def unknown() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", unknown)
    with pytest.raises(ValueError, match="~/Backups"):
        BackupSettings().with_folder("~/Backups")
    # One stored earlier stays where it was, instead of failing in every frame.
    assert BackupSettings(folder="~/x").root == Path("~/x").absolute()


def test_a_relative_folder_of_an_earlier_version_stays_in_use(
    home: Path, tmp_path: Path
) -> None:
    stored = BackupSettings.from_dict({"folder": "Backups"})
    assert stored.root == tmp_path / "Backups"
    assert str(tmp_path / "Backups") in stored.folder_notice


def test_a_home_folder_of_an_earlier_version_tells_where_backups_were(
    home: Path, tmp_path: Path
) -> None:
    stored = BackupSettings.from_dict({"folder": "~/Backups"})
    assert stored.root == home / "Backups"
    assert str(home / "Backups") in stored.folder_notice
    assert str(tmp_path / "~" / "Backups") in stored.folder_notice
    # Another setting changed does not make the notice go away, choosing the folder does.
    assert stored.clamped().folder_notice
    assert not stored.with_folder("~/Backups").folder_notice
