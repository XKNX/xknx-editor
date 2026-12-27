"""Project name and password: the name is an undoable edit, the password protects the project and
the project folder of an export."""

import base64
import io
import json
import re
import sqlite3
import zipfile
import zlib
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
import pyzipper
from xknxproject.exceptions import InvalidPasswordException

from xknxeditor.proj import (
    InvalidProjectPassword,
    ProjectPasswordRequired,
    ProjectService,
    export_knxproj,
    import_knxproj,
)
from xknxeditor.proj.core.knxproj_protect import (
    ets6_zip_password,
    is_password_protected,
    protected_folder_zip,
)
from xknxeditor.proj.core.knxproj_signing import verify_directory_signature
from xknxeditor.proj.models import Event, GroupRange

_FILES = {"project.xml": b"<KNX/>", "0.xml": b"<KNX>" + b"x" * 5000 + b"</KNX>"}


def _project(tmp_path: Path, password: str | None) -> Path:
    path = tmp_path / "src.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-1234", name="Haus")
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    svc.create_line(pid, area_id, 1, "Line 1")
    svc.create_group_address(pid, 0, 0x0801, "GA One")
    if password is not None:
        svc.set_project_password(pid, password)
    svc.close(pid)
    return path


def test_zipcrypto_folder() -> None:
    data = protected_folder_zip(_FILES, "Pässwort", schema=20)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert all(info.flag_bits & 0x1 for info in archive.infolist())
        # ZipCrypto checks a password against one byte of a random header: about one wrong
        # password in 256 passes that check and fails only while decompressing.
        with pytest.raises((RuntimeError, zlib.error, zipfile.BadZipFile)):
            archive.read("0.xml", pwd=b"wrong")
        archive.setpassword("Pässwort".encode())
        assert {name: archive.read(name) for name in archive.namelist()} == _FILES


def test_aes_folder() -> None:
    data = protected_folder_zip(_FILES, "Pässwort", schema=23)
    with pyzipper.AESZipFile(io.BytesIO(data)) as archive:
        archive.setpassword(ets6_zip_password("Pässwort"))
        assert {name: archive.read(name) for name in archive.namelist()} == _FILES
    with zipfile.ZipFile(io.BytesIO(data)) as raw:
        # WinZip AES (method 99) with a 256-bit key.
        assert {info.compress_type for info in raw.infolist()} == {99}


@pytest.mark.parametrize("schema", ["20", "23"])
def test_protected_export_round_trip(tmp_path: Path, schema: str) -> None:
    out = tmp_path / "out.knxproj"
    export_knxproj(_project(tmp_path, "geheim"), out, schema=schema, password="geheim")

    assert is_password_protected(out)
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        assert not any(name.startswith("P-1234/") for name in names)
        assert archive.getinfo("P-1234.zip").compress_type == zipfile.ZIP_STORED
        info = json.loads(archive.read("P-1234.info").decode("utf-8-sig"))
        signature = archive.read("P-1234.signature")
        inner = archive.read("P-1234.zip")
    assert info["IsPasswordProtected"] is True
    assert info["ProjectName"] == "Haus"
    if int(schema) >= 21:
        folder = pyzipper.AESZipFile(io.BytesIO(inner))
        folder.setpassword(ets6_zip_password("geheim"))
    else:
        folder = zipfile.ZipFile(io.BytesIO(inner))
        folder.setpassword(b"geheim")
    files = {name: folder.read(name) for name in folder.namelist()}
    # The signature covers the decrypted folder.
    assert verify_directory_signature(files, signature)

    for wrong in ("wrong", None):
        with pytest.raises(InvalidPasswordException):
            import_knxproj(out, tmp_path / "wrong.xknx", password=wrong)
    again = tmp_path / "again.xknx"
    pid = import_knxproj(out, again, password="geheim")
    svc = ProjectService()
    with pytest.raises(ProjectPasswordRequired):
        svc.open(again)
    # The import keeps the password, so the next export is protected again.
    svc.open(again, "geheim")
    assert svc.project_password(pid) == "geheim"
    assert svc.project(pid).name == "Haus"
    svc.close(pid)


def test_a_wrong_password_that_passes_the_check_byte_is_told_as_wrong(
    tmp_path: Path,
) -> None:
    """ETS 5 archives check one byte of the password only: one wrong password in 256 passes and
    fails later, when the data is unpacked."""
    out = tmp_path / "out.knxproj"
    export_knxproj(_project(tmp_path, "geheim"), out, schema="20", password="geheim")
    with zipfile.ZipFile(out) as archive:
        inner = archive.read("P-1234.zip")

    def passes(password: str) -> bool:
        with zipfile.ZipFile(io.BytesIO(inner)) as folder:
            try:
                folder.open("project.xml", pwd=password.encode()).close()
            except RuntimeError:
                return False
        return True

    wrong = next(p for p in (f"wrong{i}" for i in range(100_000)) if passes(p))
    with pytest.raises(InvalidPasswordException):
        import_knxproj(out, tmp_path / "wrong.xknx", password=wrong)


def test_unprotected_export(tmp_path: Path) -> None:
    out = tmp_path / "out.knxproj"
    export_knxproj(_project(tmp_path, None), out)
    assert not is_password_protected(out)
    with zipfile.ZipFile(out) as archive:
        assert "P-1234/0.xml" in archive.namelist()
        info = json.loads(archive.read("P-1234.info").decode("utf-8-sig"))
    assert info["IsPasswordProtected"] is False
    pid = import_knxproj(out, tmp_path / "again.xknx")
    svc = ProjectService()
    svc.open(tmp_path / "again.xknx")
    assert not svc.is_password_protected(pid)
    svc.close(pid)


def test_name_is_undoable_and_password_is_not(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-1234", name="Haus")
    svc.set_project_name(pid, "Wohnung")
    svc.set_project_password(pid, "geheim")
    assert (svc.project(pid).name, svc.project_password(pid)) == ("Wohnung", "geheim")

    assert svc.undo(pid)
    assert svc.project(pid).name == "Haus"
    assert svc.project_password(pid) == "geheim"
    assert not svc.undo(pid)
    assert svc.redo(pid)
    assert svc.project(pid).name == "Wohnung"
    svc.set_project_password(pid, None)
    assert not svc.is_password_protected(pid)
    svc.close(pid)


def test_open_needs_the_password(tmp_path: Path) -> None:
    path = _project(tmp_path, "geheim")
    svc = ProjectService()
    with pytest.raises(ProjectPasswordRequired):
        svc.open(path)
    with pytest.raises(InvalidProjectPassword):
        svc.open(path, "falsch")
    pid = svc.open(path, "geheim")
    svc.set_project_password(pid, "anders")
    svc.close(pid)
    with pytest.raises(InvalidProjectPassword):
        svc.open(path, "geheim")
    pid = svc.open(path, "anders")
    assert svc.project_password(pid) == "anders"
    svc.close(pid)
    with pytest.raises(InvalidProjectPassword):
        export_knxproj(path, tmp_path / "out.knxproj", password="geheim")


def test_a_password_kept_in_the_clear_is_taken_over(tmp_path: Path) -> None:
    path = _project(tmp_path, None)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE projects ADD COLUMN password TEXT")
        db.execute("UPDATE projects SET password = 'geheim'")
        db.execute(
            "INSERT INTO events (type, data, timestamp, reverted) VALUES "
            "('SetProjectPassword', '{\"password\": \"geheim\"}', '2026-01-01', 0)"
        )
    svc = ProjectService()
    pid = svc.open(path)
    assert svc.project_password(pid) == "geheim"
    svc.close(pid)
    assert b"geheim" not in path.read_bytes()
    pid = svc.open(path, "geheim")
    svc.close(pid)


def test_has_secure_data(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-1234")
    svc.create_group_address(pid, 0, 0x0801, "GA One")
    assert not svc.has_secure_data(pid)
    svc.close(pid)

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE group_addresses SET data_secure = 1")
    pid = svc.open(path)
    assert svc.has_secure_data(pid)
    svc.close(pid)


def _nowhere_in_the_clear(path: Path, key: bytes) -> None:
    with closing(sqlite3.connect(path)) as db:
        text = "\n".join(db.iterdump())
    assert base64.b64encode(key).decode() not in text


def _secured(svc: ProjectService, pid: str) -> int:
    """A device commissioned securely, and downloaded."""
    segment = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    device = svc.add_device(
        pid, segment, "M-1_H-1_P-1", address=5, secure_commissioning=True
    )
    keys = svc.device_keys(pid, device)
    assert keys is not None and keys.tool_key is not None
    svc.set_tool_key_loaded(pid, device, keys.tool_key)
    return device


def _undone(svc: ProjectService, pid: str) -> None:
    _secured(svc, pid)
    while svc.undo(pid):
        pass


def _removed(svc: ProjectService, pid: str) -> None:
    svc.remove_device(pid, _secured(svc, pid))


def _switched_off(svc: ProjectService, pid: str) -> None:
    """The device never took its key: only the history has it."""
    device = _secured(svc, pid)
    svc.set_secure_commissioning(pid, device, False)
    svc.set_tool_key_unloaded(pid, device)


@pytest.mark.parametrize("past", [_undone, _removed, _switched_off])
def test_the_password_stays_while_the_history_holds_keys(
    tmp_path: Path, past: Callable[[ProjectService, str], None]
) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-1234")
    svc.set_project_password(pid, "geheim")
    past(svc, pid)
    # The project itself has none any more.
    assert not svc.has_secure_data(pid)
    assert svc.history_has_secure_data(pid)
    with pytest.raises(ValueError, match="history"):
        svc.set_project_password(pid, None)
    assert svc.project_password(pid) == "geheim"
    svc.set_project_password(pid, "anders")
    svc.close(pid)
    with closing(sqlite3.connect(path)) as db:
        text = "\n".join(db.iterdump())
    assert "enc1:" in text
    assert re.search(r'(ToolKey=\\?"|tool_key": ")(?!enc1:)', text) is None
    pid = svc.open(path, "anders")
    assert svc.history_has_secure_data(pid)
    svc.close(pid)


def test_a_password_change_leaves_no_key_in_the_clear(tmp_path: Path) -> None:
    """The keys of a whole main group are in its step by the ids of the group addresses."""
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-1234")
    svc.set_project_password(pid, "geheim")
    svc.create_group_address(pid, 0, 0x0801, "GA One")
    groups = svc._state(pid).session.query(GroupRange)
    group = groups.filter(GroupRange.parent_id.is_(None)).one().id
    svc.set_group_range_security(pid, group, "On")
    key = svc.group_keys(pid)[0x0801]
    for password in ("anders", "noch anders"):
        svc.set_project_password(pid, password)
        _nowhere_in_the_clear(path, key)
    # Undo and redo bring the same key back.
    assert svc.undo(pid) and svc.redo(pid)
    assert svc.group_keys(pid)[0x0801] == key
    _nowhere_in_the_clear(path, key)
    assert svc.undo(pid)
    with pytest.raises(ValueError):
        svc.set_project_password(pid, None)

    # What an earlier version left in the clear needs the password too, and is encrypted with
    # the next one.
    session = svc._state(pid).session
    step = session.query(Event).order_by(Event.id.desc()).first()
    assert step is not None and list(step.data["keys"]) != []
    text = base64.b64encode(key).decode()
    step.data = {**step.data, "keys": dict.fromkeys(step.data["keys"], text)}
    session.commit()
    assert svc.history_has_secure_data(pid)
    svc.set_project_password(pid, "geheim")
    _nowhere_in_the_clear(path, key)
    assert svc.redo(pid)
    assert svc.group_keys(pid)[0x0801] == key
    svc.close(pid)


def test_the_password_can_go_once_the_history_holds_no_key(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-1234")
    svc.set_project_password(pid, "geheim")
    _undone(svc, pid)
    # A new step drops the undone ones.
    svc.create_group_address(pid, 0, 0x0801, "GA One")
    assert not svc.history_has_secure_data(pid)
    svc.set_project_password(pid, None)
    assert not svc.is_password_protected(pid)
    svc.close(pid)


def test_the_access_key_in_the_history_does_not_need_the_password(
    tmp_path: Path,
) -> None:
    """As in the project itself: it is no KNX Secure key."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-1234")
    svc.create_group_address(pid, 0, 0x0801, "GA One")
    session = svc._state(pid).session
    (step,) = session.query(Event)
    step.data = {**step.data, "old": {"BCUKey": "1234", "note": "Key"}}
    session.commit()
    svc.set_project_password(pid, "geheim")
    assert "enc1:" in str(step.data)
    assert not svc.history_has_secure_data(pid)
    svc.set_project_password(pid, None)
    assert step.data["old"]["BCUKey"] == "1234"
    svc.close(pid)
