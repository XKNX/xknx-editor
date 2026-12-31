"""Device certificates of a project from ETS, which has the key itself in base64 where the editor
stores the code of the label. All keys here are made up."""

from __future__ import annotations

import base64
import logging
import re
import shutil
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from xknxproject.zip import extract

from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core import import_notes
from xknxeditor.proj.core.fdsk import Fdsk, InvalidFdskError, parse_certificate
from xknxeditor.proj.core.import_notes import UNUSABLE_CERTIFICATES, ImportLoss
from xknxeditor.proj.core.project_secrets import ProjectCipher, recrypt
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

_PASSWORD = "Projekt-Passwort-9"
_ONE = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(0xA0, 0xB0)))
_TWO = Fdsk(bytes.fromhex("00FA87654321"), bytes(range(0xC0, 0xD0)))
_NEW = Fdsk(_TWO.serial_number, bytes(range(0xE0, 0xF0)))


def _base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _serial(fdsk: Fdsk) -> str:
    return _base64(fdsk.serial_number)


def _source(folder: Path, *entries: tuple[str, str]) -> Path:
    """The fixture project with these ``SerialNumber`` and ``FDSK``."""
    path = folder / "source.knxproj"
    certificates = "".join(
        f'<DeviceCertificate SerialNumber="{serial}" FDSK="{code}" />'
        for serial, code in entries
    )
    with zipfile.ZipFile(knxproj_fixture()) as source, zipfile.ZipFile(path, "w") as z:
        for name in source.namelist():
            data = source.read(name)
            if name.lower().endswith("/project.xml"):
                text = data.decode("utf-8")
                assert "<DeviceCertificates" not in text
                new = f"<DeviceCertificates>{certificates}</DeviceCertificates>"
                text, count = re.subn(
                    r"(<ProjectInformation\b[^>]*?)/>",
                    rf"\1>{new}</ProjectInformation>",
                    text,
                )
                if not count:
                    text = text.replace(
                        "</ProjectInformation>", f"{new}</ProjectInformation>"
                    )
                assert new in text
                data = text.encode("utf-8")
            z.writestr(name, data)
    return path


def _entries(path: Path) -> list[tuple[str, str]]:
    """The certificates of a protected .knxproj, as they are written."""
    with extract(path, _PASSWORD) as contents, contents.open_project_meta() as file:
        text = file.read().decode("utf-8")
    return [
        (
            re.findall(r'SerialNumber="([^"]*)"', entry)[0],
            re.findall(r'FDSK="([^"]*)"', entry)[0],
        )
        for entry in re.findall(r"<(?:\w+:)?DeviceCertificate\b[^>]*>", text)
    ]


def _without_password(path: Path) -> None:
    """The project file as from before the import asked for a password."""
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            project = session.query(Project).one()
            assert project.password_salt
            cipher = ProjectCipher.derive(_PASSWORD, project.password_salt)
            recrypt(session, cipher, None)
            project = session.query(Project).one()
            project.password_salt = project.password_check = None
            session.commit()
    finally:
        engine.dispose()


class _Opened:
    def __init__(self, folder: Path, password: str | None, *entries: tuple[str, str]):
        self.path = folder / "p.xknx"
        self.password = password
        import_knxproj(_source(folder, *entries), self.path, project_password=_PASSWORD)
        if password is None:
            _without_password(self.path)
        self.svc = ProjectService()
        self.pid = self.svc.open(self.path, password)

    def session(self):
        return self.svc._state(self.pid).session  # pyright: ignore[reportPrivateUsage]

    def keys(self) -> dict[str, bytes]:
        found = self.svc.device_certificates(self.pid)
        return {serial: fdsk.key for serial, fdsk in found.items()}

    def stored(self) -> str:
        subtrees = self.session().query(Project).one().info_subtrees or {}
        return subtrees.get("DeviceCertificates", "")

    def notes(self) -> list[ImportLoss]:
        return import_notes.loads(self.session().query(Project).one().import_notes)


@pytest.fixture(params=[None, _PASSWORD], ids=["in the clear", "with a password"])
def opened(request: pytest.FixtureRequest, tmp_path: Path):
    made: list[_Opened] = []

    def make(*entries: tuple[str, str]) -> _Opened:
        made.append(_Opened(tmp_path, request.param, *entries))
        return made[-1]

    yield make
    for project in made:
        for pid in project.svc.list():
            project.svc.close(pid)


_Open = Callable[..., _Opened]


def test_both_forms_are_read(opened: _Open) -> None:
    project = opened((_serial(_ONE), _base64(_ONE.key)), (_serial(_TWO), _TWO.label))
    assert project.keys() == {_serial(_ONE): _ONE.key, _serial(_TWO): _TWO.key}
    assert UNUSABLE_CERTIFICATES not in [note.code for note in project.notes()]


@pytest.mark.parametrize(
    ("serial", "code", "named"),
    [
        (_serial(_ONE), _base64(_ONE.key[:15]), "00FA:12345678"),
        (_serial(_ONE), _base64(_ONE.key + b"\x01"), "00FA:12345678"),
        (_serial(_ONE), "", "00FA:12345678"),
        (_serial(_ONE), "no key", "00FA:12345678"),
        # The code of another device.
        (_serial(_ONE), _NEW.label, "00FA:12345678"),
        (_serial(_ONE), _ONE.label[:-1], "00FA:12345678"),
        (_base64(bytes(5)), _base64(_ONE.key), _base64(bytes(5))),
        ("00FA12345678", _base64(_ONE.key), "00FA12345678"),
        ("", _base64(_ONE.key), "?"),
        # The key in the wrong place is not told.
        (_base64(_ONE.key), _serial(_ONE), "?"),
        (_ONE.label, _serial(_ONE), "?"),
    ],
)
def test_one_that_cannot_be_used_is_named_without_its_key(
    opened: _Open,
    caplog: pytest.LogCaptureFixture,
    serial: str,
    code: str,
    named: str,
) -> None:
    with caplog.at_level(logging.DEBUG):
        project = opened((serial, code), (_serial(_TWO), _base64(_TWO.key)))
        assert project.keys() == {_serial(_TWO): _TWO.key}
    (note,) = [n for n in project.notes() if n.code == UNUSABLE_CERTIFICATES]
    assert note == ImportLoss(UNUSABLE_CERTIFICATES, 1, named)
    for secret in (_ONE, _TWO, _NEW):
        for text in (secret.label, _base64(secret.key), secret.key.hex()):
            assert text not in caplog.text
    with pytest.raises(InvalidFdskError) as error:
        parse_certificate(serial, code)
    assert not code or code not in str(error.value)


def test_all_of_them_are_counted(opened: _Open) -> None:
    project = opened((_serial(_ONE), "x"), (_serial(_TWO), "y"))
    note = ImportLoss(UNUSABLE_CERTIFICATES, 2, "00FA:12345678, 00FA:87654321")
    assert note in project.notes() and project.keys() == {}


def test_a_certificate_shows_no_key_as_text() -> None:
    assert repr(_ONE.key) not in repr(_ONE) and "key" not in str(_ONE)


def test_the_same_certificate_added_again_changes_nothing(tmp_path: Path) -> None:
    project = _Opened(tmp_path, _PASSWORD, (_serial(_ONE), _base64(_ONE.key)))
    before = project.stored()
    assert project.svc.add_device_certificate(project.pid, _ONE.label) == _ONE
    assert project.stored() == before
    # Another key for the serial number takes its place.
    other = Fdsk(_ONE.serial_number, _TWO.key)
    project.svc.add_device_certificate(project.pid, other.label)
    assert project.keys() == {_serial(_ONE): _TWO.key}
    assert project.stored().count("<DeviceCertificate ") == 1
    assert project.svc.undo(project.pid)
    assert project.stored() == before and project.keys() == {_serial(_ONE): _ONE.key}
    project.svc.close(project.pid)


def test_adding_it_puts_one_that_cannot_be_used_right(tmp_path: Path) -> None:
    project = _Opened(tmp_path, _PASSWORD, (_serial(_ONE), "damaged"))
    project.svc.add_device_certificate(project.pid, _ONE.label)
    assert project.keys() == {_serial(_ONE): _ONE.key}
    assert project.stored().count("<DeviceCertificate ") == 1
    project.svc.close(project.pid)


def test_it_is_encrypted_with_the_project_password(tmp_path: Path) -> None:
    entries = ((_serial(_ONE), _base64(_ONE.key)), (_serial(_TWO), _TWO.label))
    project = _Opened(tmp_path, None, *entries)
    assert project.svc.needs_password(project.pid)
    project.svc.set_project_password(project.pid, _PASSWORD)
    assert not project.svc.needs_password(project.pid)
    assert _base64(_ONE.key) not in project.stored()
    assert _TWO.label not in project.stored()
    project.svc.close(project.pid)
    copy = tmp_path / "copy.xknx"
    shutil.copy(project.path, copy)
    project.pid = project.svc.open(copy, _PASSWORD)
    assert project.keys() == {_serial(_ONE): _ONE.key, _serial(_TWO): _TWO.key}
    project.svc.close(project.pid)


def test_undo_and_redo_keep_the_form_of_ets(tmp_path: Path) -> None:
    project = _Opened(tmp_path, _PASSWORD, (_serial(_ONE), _base64(_ONE.key)))
    svc, pid = project.svc, project.pid
    both = {_serial(_ONE): _ONE.key, _serial(_TWO): _TWO.key}
    svc.add_device_certificate(pid, _TWO.label)
    svc.remove_device_certificate(pid, _ONE.serial_number)
    seen = [project.keys()]
    for step in (svc.undo, svc.undo, svc.redo, svc.redo):
        assert step(pid)
        seen.append(project.keys())
    first, second = {_serial(_ONE): _ONE.key}, {_serial(_TWO): _TWO.key}
    assert seen == [second, both, first, both, second]
    svc.close(pid)


def _restore(project: _Opened, backup: Path) -> None:
    """Restores the backup as the editor does it."""
    svc = project.svc
    lost = svc.keys_lost_by(project.pid, backup, project.password)
    carried = svc.carry_loaded_state(project.pid, backup, project.password)
    assert not lost and not carried.lost_keys
    svc.close(project.pid)
    project.pid = svc.open(backup, project.password)


def test_they_stay_when_a_backup_is_restored(tmp_path: Path) -> None:
    entries = ((_serial(_ONE), _base64(_ONE.key)), (_serial(_TWO), "damaged"))
    project = _Opened(tmp_path, _PASSWORD, *entries)
    svc = project.svc
    # Its steps have the list, too.
    third = Fdsk(bytes.fromhex("00FA00000003"), bytes(range(16)))
    svc.add_device_certificate(project.pid, third.label)
    backup = tmp_path / "backup.xknx"
    svc.copy_to(project.pid, backup)
    svc.add_device_certificate(project.pid, _TWO.label)
    _restore(project, backup)
    both = {_serial(_ONE): _ONE.key, _serial(_TWO): _TWO.key}
    every = {**both, _serial(third): third.key}
    # That of the open project in place of the one that cannot be used.
    assert project.keys() == every
    assert project.stored().count("<DeviceCertificate ") == 3
    assert svc.undo(project.pid) and project.keys() == both
    assert svc.redo(project.pid) and project.keys() == every
    svc.close(project.pid)


def test_one_from_ets_comes_into_a_backup_without_it(tmp_path: Path) -> None:
    entries = ((_serial(_ONE), _base64(_ONE.key)), (_serial(_TWO), "damaged"))
    project = _Opened(tmp_path, _PASSWORD, *entries)
    svc = project.svc
    svc.remove_device_certificate(project.pid, _ONE.serial_number)
    backup = tmp_path / "backup.xknx"
    svc.copy_to(project.pid, backup)
    assert svc.undo(project.pid)
    _restore(project, backup)
    assert project.keys() == {_serial(_ONE): _ONE.key}
    # The damaged one is in both and stays once.
    assert project.stored().count("<DeviceCertificate ") == 2
    svc.close(project.pid)


def test_an_export_writes_the_entries_of_the_import(tmp_path: Path) -> None:
    entries = [
        (_serial(_ONE), _base64(_ONE.key)),
        (_serial(_TWO), _TWO.label),
        ("00FA12345678", "damaged"),
    ]
    dest = tmp_path / "p.xknx"
    import_knxproj(_source(tmp_path, *entries), dest, project_password=_PASSWORD)
    export_knxproj(dest, tmp_path / "out.knxproj", password=_PASSWORD)
    assert _entries(tmp_path / "out.knxproj") == entries
