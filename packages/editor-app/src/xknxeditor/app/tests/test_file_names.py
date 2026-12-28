"""Paths a user or an MCP client gives: ``~`` for the home folder, and their full path."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.file_names import full_path, in_home, with_ending


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    return folder


@pytest.fixture
def here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder the editor was started from."""
    folder = tmp_path / "here"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("~", ()),
        ("~/", ()),
        ("~/Backups", ("Backups",)),
        ("~/a/b.xknx", ("a", "b.xknx")),
        # Not the folder "/etc" of the system.
        ("~//etc", ("etc",)),
        ("~/~", ("~",)),
    ],
)
def test_a_tilde_is_the_home_folder(
    home: Path, text: str, parts: tuple[str, ...]
) -> None:
    assert in_home(text) == home.joinpath(*parts)
    assert full_path(text) == str(home.joinpath(*parts))


@pytest.mark.parametrize("text", ["~old", "~old/x", "a/~/b", "./~/x", "~.xknx"])
def test_a_tilde_in_a_name_is_part_of_it(home: Path, here: Path, text: str) -> None:
    assert in_home(text) == Path(text)
    assert full_path(text) == str(here / text)


@pytest.mark.usefixtures("home")
def test_a_full_path_stays_as_it_is(tmp_path: Path) -> None:
    for path in (tmp_path / "~old" / "x", tmp_path / "~", tmp_path / "~" / "x"):
        assert full_path(str(path)) == str(path)


@pytest.mark.parametrize("text", ["", "."])
def test_a_text_without_a_name_names_no_file(here: Path, text: str) -> None:
    """Else a project "" would be written beside the folder the editor was started from."""
    assert full_path(text) == text
    with pytest.raises(ValueError, match="empty name"):
        with_ending(full_path(text), ".xknx")


def test_an_unknown_home_folder_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    def unknown() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", unknown)
    with pytest.raises(ValueError, match=r"home folder is not known.*~/x"):
        full_path("~/x")
