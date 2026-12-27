"""The copies made for downloads: deleted when the editor ends, and by a later start when it was
killed, but never those of an editor that runs, nor anything that may not be ours. The other editors
are real processes."""

from __future__ import annotations

import gc
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from editor_gui import download_copies, file_dialogs, web
from editor_gui.download_copies import DownloadCopies, remove_leftovers
from editor_gui.web.dialogs import WebDialog
from editor_gui.web.server import WebHub

# pyright: reportPrivateUsage=false

# Makes a copy, says where, and runs until its input ends.
_EDITOR = """
import sys
from editor_gui.download_copies import DownloadCopies
copies = DownloadCopies()
file = copies.new_folder() / "Project.xknx"
file.write_bytes(b"project")
print(file, flush=True)
sys.stdin.readline()
"""


class _Editor:
    """Another editor, with a copy of a project."""

    def __init__(self, temporary: Path) -> None:
        names = ("TMPDIR", "TEMP", "TMP")
        self.process = subprocess.Popen(
            [sys.executable, "-c", _EDITOR],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env={
                **os.environ,
                "PYTHONUTF8": "1",
                **dict.fromkeys(names, str(temporary)),
            },
        )
        assert self.process.stdout is not None
        self.copy = Path(self.process.stdout.readline().strip())
        assert self.copy.is_file()
        self.folder = self.copy.parent.parent
        assert self.folder.parent.samefile(temporary)

    def kill(self) -> None:
        self.process.kill()
        self.process.communicate()

    def end(self) -> None:
        self.process.communicate("\n")
        assert self.process.returncode == 0


@pytest.fixture
def temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def editor(temporary: Path) -> Iterator[Callable[[], _Editor]]:
    started: list[_Editor] = []

    def start() -> _Editor:
        started.append(_Editor(temporary))
        return started[-1]

    yield start
    for one in started:
        one.kill()


def _left(folder: Path, content: bytes | None = download_copies._MARK) -> Path:
    """A folder as a killed editor leaves it, with ``content`` in its lock file (None: without)."""
    (folder / "tmp1").mkdir(parents=True)
    (folder / "tmp1" / "Project.xknx").write_bytes(b"project")
    if content is not None:
        (folder / download_copies._LOCK_FILE).write_bytes(content)
    return folder


def test_a_start_removes_only_what_a_killed_editor_left(
    temporary: Path, editor: Callable[[], _Editor]
) -> None:
    killed, running = editor(), editor()
    killed.kill()
    assert killed.copy.is_file()
    remove_leftovers()
    assert list(temporary.iterdir()) == [temporary / running.folder.name]
    assert running.copy.read_bytes() == b"project"
    running.kill()
    remove_leftovers()
    assert list(temporary.iterdir()) == []


def test_an_editor_that_ends_deletes_its_copies(
    temporary: Path, editor: Callable[[], _Editor]
) -> None:
    editor().end()
    assert list(temporary.iterdir()) == []


def test_the_copies_of_this_editor_stay(temporary: Path) -> None:
    copies = DownloadCopies()
    first, second = copies.new_folder(), copies.new_folder()
    assert first != second and first.parent == second.parent
    remove_leftovers()
    assert first.is_dir() and second.is_dir()
    del copies
    gc.collect()
    assert list(temporary.iterdir()) == []


def test_first_copies_made_at_once_share_one_folder(temporary: Path) -> None:
    copies = DownloadCopies()
    made: list[Path] = []
    together = threading.Barrier(4)

    def make() -> None:
        together.wait()
        made.append(copies.new_folder())

    threads = [threading.Thread(target=make) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(made)) == 4
    assert len(list(temporary.iterdir())) == 1


@pytest.mark.parametrize(
    "content", [None, b"", b"something else", download_copies._MARK + b"x"]
)
def test_a_folder_not_known_to_be_ours_stays(
    temporary: Path, content: bytes | None
) -> None:
    """Also one being made right now: it gets its mark only once it is locked."""
    folder = _left(temporary / "xknx-web-abc", content)
    remove_leftovers()
    assert (folder / "tmp1" / "Project.xknx").is_file()


def test_other_names_and_files_stay(temporary: Path) -> None:
    other = _left(temporary / "xknx_export_abc")
    file = temporary / "xknx-web-file"
    file.write_bytes(b"x")
    remove_leftovers()
    assert file.is_file() and (other / "tmp1" / "Project.xknx").is_file()


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("links need a right here")


def test_links_are_not_followed(temporary: Path, tmp_path: Path) -> None:
    elsewhere = _left(tmp_path / "elsewhere")
    _link(temporary / "xknx-web-link", elsewhere)
    linked_mark = _left(temporary / "xknx-web-mark", None)
    _link(
        linked_mark / download_copies._LOCK_FILE, elsewhere / download_copies._LOCK_FILE
    )
    left = _left(temporary / "xknx-web-left")
    _link(left / "tmp1" / "inside", elsewhere)
    remove_leftovers()
    assert not left.exists()
    assert (elsewhere / "tmp1" / "Project.xknx").is_file()
    assert (linked_mark / "tmp1" / "Project.xknx").is_file()


@pytest.mark.skipif(
    sys.platform == "win32", reason="the folder is the user's own there"
)
def test_a_folder_of_another_user_stays(
    temporary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _left(temporary / "xknx-web-abc")
    own = folder.stat().st_uid
    monkeypatch.setattr(download_copies.os, "getuid", lambda: own + 1)
    remove_leftovers()
    assert folder.is_dir()


def test_what_cannot_be_deleted_is_tried_again_at_the_next_start(
    temporary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _left(temporary / "xknx-web-abc")
    with monkeypatch.context() as patch:
        patch.setattr(download_copies.shutil, "rmtree", lambda *_args, **_kwargs: None)
        remove_leftovers()
    assert (folder / "tmp1" / "Project.xknx").is_file()
    remove_leftovers()
    assert not folder.exists()


def test_without_a_lock_copies_are_made_and_never_taken_for_left(
    temporary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file system that knows no locks."""

    def refuse(_fd: int, *, wait: bool) -> None:
        raise OSError("no locks")

    copies = DownloadCopies()
    with monkeypatch.context() as patch:
        patch.setattr(download_copies, "_lock", refuse)
        folder = copies.new_folder()
    remove_leftovers()
    assert folder.is_dir()


def test_a_missing_temporary_folder_is_no_error(temporary: Path) -> None:
    temporary.rmdir()
    remove_leftovers()


def test_a_project_and_a_folder_downloaded_lie_in_the_editors_folder(
    temporary: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = WebHub(tmp_path / "files")
    monkeypatch.setattr(web, "active_hub", hub)
    dialog = file_dialogs.save_file("Save", "mine.xknx", ["All Files", "*"])
    assert isinstance(dialog, WebDialog)
    dialog.answer({"ok": True, "name": "mine.xknx", "filter": 0, "download": True})
    file_dialogs.saved(
        dialog.result(), copy=lambda target: target.write_bytes(b"project")
    )
    store = tmp_path / "Store"
    store.mkdir()
    (store / "a.txt").write_text("a")
    hub.offer_file(store)
    (folder,) = temporary.iterdir()
    assert sorted(f.name for f in folder.rglob("*.*") if f.parent != folder) == [
        "Store.zip",
        "mine.xknx",
    ]
