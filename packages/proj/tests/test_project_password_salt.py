"""The stored salt of the project password: what a damaged one leads to."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from xknxeditor.proj import InvalidProjectPassword, ProjectService
from xknxeditor.proj.core.project_secrets import (
    ProjectCipher,
    check_project_password,
    new_salt,
)


@pytest.mark.parametrize(
    "salt",
    [
        "pbkdf2-sha256:99999999999:c2FsdA==",
        "pbkdf2-sha256:2147483647:c2FsdA==",
        "pbkdf2-sha256:10000001:c2FsdA==",
        "pbkdf2-sha256:0:c2FsdA==",
        "pbkdf2-sha256:-1:c2FsdA==",
        "pbkdf2-sha256:many:c2FsdA==",
        "pbkdf2-sha256:1:c",
        "pbkdf2-sha256",
        "damaged",
        # Readable, but stored as a binary value instead of text.
        b"pbkdf2-sha256:600000:c2FsdA==",
    ],
)
def test_damaged_password_data_is_told_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, salt: str | bytes
) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-1234")
    svc.set_project_password(pid, "geheim")
    svc.close(pid)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE projects SET password_salt = ?", (salt,))

    def derived(*_args: object) -> bytes:
        raise AssertionError("a key was derived")

    monkeypatch.setattr("hashlib.pbkdf2_hmac", derived)
    for check in (check_project_password, svc.open):
        with pytest.raises(ValueError, match="damaged") as error:
            check(path, "geheim")
        # Asking for the password again would not help.
        assert not isinstance(error.value, InvalidProjectPassword)


def test_an_unknown_key_derivation_is_named() -> None:
    with pytest.raises(ValueError, match="unknown key derivation 'argon2id'"):
        ProjectCipher.derive("geheim", "argon2id:3:c2FsdA==")


def test_a_new_salt_is_taken() -> None:
    cipher = ProjectCipher.derive("geheim", new_salt())
    assert cipher.verify(cipher.check_value())
