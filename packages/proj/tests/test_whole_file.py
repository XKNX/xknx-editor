"""A file is written completely or stays as it was, with its permissions, also behind a link; one
that cannot be written to is refused, not replaced."""

from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from xknxeditor.proj.core import whole_file as module
from xknxeditor.proj.core.myknx_cert import add_certificate_to_archive
from xknxeditor.proj.core.whole_file import whole_file, write_whole, write_whole_text

_posix = pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
_not_root = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="permissions do not stop this user from writing",
)


@pytest.fixture
def old(tmp_path: Path) -> Path:
    path = tmp_path / "export.xml"
    path.write_bytes(b"old")
    return path


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_bytes_and_text_replace_the_file(old: Path) -> None:
    write_whole(old, b"new")
    assert old.read_bytes() == b"new"
    write_whole_text(old, "Küche\r\n", encoding="utf-8-sig", newline="")
    assert old.read_bytes() == b"\xef\xbb\xbfK\xc3\xbcche\r\n"
    assert list(old.parent.iterdir()) == [old]


@pytest.mark.parametrize("error", [OSError(errno.ENOSPC, "full"), KeyboardInterrupt()])
def test_a_write_that_ends_midway_changes_nothing(
    old: Path, error: BaseException
) -> None:
    for path in (old, old.with_name("new.xml")):
        with pytest.raises(type(error)), whole_file(path) as partial:
            partial.write_bytes(b"ne")
            assert old.read_bytes() == b"old"
            raise error
    assert old.read_bytes() == b"old"
    assert list(old.parent.iterdir()) == [old]


def test_the_error_names_the_file_chosen(tmp_path: Path) -> None:
    path = tmp_path / "gone" / "export.xml"
    with pytest.raises(FileNotFoundError) as raised:
        write_whole(path, b"new")
    assert raised.value.filename == str(path)


def test_a_file_another_program_has_locked_is_refused(
    old: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses it for a file open in another program; elsewhere that is only made up."""

    def locked(source: Path, target: Path) -> None:
        raise PermissionError(errno.EACCES, "in use", str(source), None, str(target))

    with monkeypatch.context() as patch, old.open("rb"):
        if sys.platform != "win32":
            patch.setattr(module.os, "replace", locked)
        with pytest.raises(PermissionError) as raised:
            write_whole(old, b"new")
    assert raised.value.filename == str(old)
    assert raised.value.filename2 is None
    assert old.read_bytes() == b"old"
    assert list(old.parent.iterdir()) == [old]


@_not_root
def test_a_write_protected_file_is_refused(old: Path) -> None:
    before = old.stat()
    old.chmod(0o444)
    try:
        with pytest.raises(PermissionError) as raised:
            write_whole(old, b"new")
    finally:
        old.chmod(0o644)
    assert raised.value.filename is not None
    assert Path(raised.value.filename) == old
    assert old.read_bytes() == b"old"
    assert old.stat().st_mtime_ns == before.st_mtime_ns
    assert list(old.parent.iterdir()) == [old]


def test_a_folder_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    with pytest.raises(OSError):
        write_whole(folder, b"new")
    assert list(tmp_path.iterdir()) == [folder]
    assert not list(folder.iterdir())


@_posix
@pytest.mark.parametrize("mode", [0o600, 0o640, 0o664, 0o755])
def test_the_permissions_stay(old: Path, mode: int) -> None:
    old.chmod(mode)
    os.utime(old, (1, 1))
    with whole_file(old) as partial:
        # Until it is complete, nobody else reads a keyring from it.
        assert _mode(partial) == 0o600
        partial.write_bytes(b"new")
    assert _mode(old) == mode
    assert old.stat().st_mtime > 1


@_posix
def test_a_new_file_gets_the_usual_permissions(tmp_path: Path) -> None:
    usual = tmp_path / "usual"
    usual.write_bytes(b"")
    write_whole(tmp_path / "new.xml", b"new")
    assert _mode(tmp_path / "new.xml") == _mode(usual)


@_posix
def test_another_group_reads_no_more_than_everyone(
    old: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_args: object) -> None:
        raise PermissionError(errno.EPERM, "not allowed")

    old.chmod(0o640)
    monkeypatch.setattr(module.os, "chown", refused)
    write_whole(old, b"new")
    assert old.read_bytes() == b"new"
    assert _mode(old) == 0o600


@pytest.mark.skipif(sys.platform != "linux", reason="extended attributes of Linux")
def test_extended_attributes_stay(old: Path) -> None:
    """The access lists of Linux are such attributes."""
    try:
        os.setxattr(old, "user.note", b"kept")
    except OSError:
        pytest.skip("the file system has no extended attributes")
    write_whole(old, b"new")
    assert os.getxattr(old, "user.note") == b"kept"


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this user may not create links")


@pytest.mark.parametrize("exists", [True, False])
def test_behind_a_link_its_target_is_written(tmp_path: Path, exists: bool) -> None:
    (tmp_path / "share").mkdir()
    target = tmp_path / "share" / "export.xml"
    if exists:
        target.write_bytes(b"old")
    link = tmp_path / "export.xml"
    _link(link, target)
    write_whole(link, b"new")
    assert link.is_symlink()
    assert target.read_bytes() == b"new"
    assert list(target.parent.iterdir()) == [target]


def test_a_name_as_long_as_it_can_be(tmp_path: Path) -> None:
    path = tmp_path / ("x" * 251 + ".xml")
    try:
        path.write_bytes(b"old")
    except OSError:
        pytest.skip("the path is too long for this system")
    write_whole(path, b"new")
    assert path.read_bytes() == b"new"


@_posix
def test_a_device_is_written_to_and_stays() -> None:
    write_whole("/dev/null", b"new")
    assert stat.S_ISCHR(os.stat("/dev/null").st_mode)


def test_a_certificate_that_cannot_be_added_leaves_the_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "house.knxproj"
    with zipfile.ZipFile(export, "w") as archive:
        archive.writestr("P-0001.signature", b"signature")
        archive.writestr("P-0001/0.xml", b"<KNX />")
    before = export.read_bytes()

    def half(path: Path, data: bytes) -> int:
        with path.open("wb") as file:
            file.write(data[: len(data) // 2])
        raise OSError(errno.ENOSPC, "full")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", half)
        with pytest.raises(OSError):
            add_certificate_to_archive(export, b"certificate")
    assert export.read_bytes() == before
    assert list(tmp_path.iterdir()) == [export]
    add_certificate_to_archive(export, b"certificate")
    with zipfile.ZipFile(export) as archive:
        assert archive.read("P-0001.certificate") == b"certificate"


@pytest.mark.skipif(sys.platform != "win32", reason="access lists of Windows")
def test_the_access_list_of_a_file_is_kept_on_windows(tmp_path: Path) -> None:
    def access_list() -> str:
        return subprocess.run(
            ["icacls", str(target)], capture_output=True, check=True
        ).stdout.decode(errors="replace")

    target = tmp_path / "project.knxkeys"
    target.write_bytes(b"old")
    subprocess.run(
        ["icacls", str(target), "/inheritance:r", "/grant:r", "*S-1-3-4:F"],
        capture_output=True,
        check=True,
    )
    before = access_list()
    write_whole(target, b"new")
    assert target.read_bytes() == b"new"
    assert access_list() == before
    assert list(tmp_path.iterdir()) == [target]
