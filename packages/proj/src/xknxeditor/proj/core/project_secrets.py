"""The project's secrets (KNX Secure keys, passwords) encrypted with the project password.

A password-protected project never stores a secret in the clear. Each secret value is replaced in
place by a token ``enc1:<base64(nonce | AES-256-GCM ciphertext)>``, wherever it is kept: in its own
column (the group-address key), as a value of a JSON attribute map (``BCUKey``,
``IPRoutingBackboneKey``, ``ProjectTracingPassword``), as an attribute value inside a stored XML
subtree (``<Security ToolKey=…>``, ``<P2PLink Key=…>``, ``<DeviceCertificate FDSK=…>``) and in the
undo history, which snapshots those values. The key is derived from the project password, which is
not stored: the project keeps only the salt and a check value to detect a wrong password.

A token holds the value as written in an XML attribute (entities escaped), so the export decrypts
every token of the serialized XML in one pass (:meth:`ProjectCipher.reveal`).
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from xml.sax.saxutils import escape, unescape

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import JSON, String, inspect, or_, select
from sqlalchemy.orm import Session

from xknxeditor.proj.core.loaded_keys import SECURITY_SUBTREES
from xknxeditor.proj.models import (
    Base,
    Device,
    Event,
    GroupAddress,
    Installation,
    Project,
)

#: Attributes whose values are secrets, on any element.
SECRET_ATTRIBUTES = frozenset(
    {
        "ToolKey",
        "LoadedToolKey",
        "LoadedIPRoutingBackboneKey",
        "DeviceAuthenticationCode",
        "DeviceManagementPassword",
        # The KNX IP Secure hashes are the keys a client authenticates with (3/8/9 2.3.1.3/4).
        "DeviceAuthenticationCodeHash",
        "LoadedDeviceAuthenticationCodeHash",
        "DeviceManagementPasswordHash",
        "LoadedDeviceManagementPasswordHash",
        # Only in project/13, which has the loaded values themselves instead of their hashes.
        "LoadedDeviceAuthenticationCode",
        "LoadedDeviceManagementPassword",
        "PasswordHash",
        "Key",
        "Password",
        "FDSK",
        "BCUKey",
        "IPRoutingBackboneKey",
        "ProjectTracingPassword",
    }
)
CONFIG_SECRET_ATTRIBUTES = SECRET_ATTRIBUTES | {"ProjectPassword"}
_NOT_SECURE = frozenset({"BCUKey", "ProjectTracingPassword"})
#: The secrets that make a project a KNX Secure project, which then needs a password.
SECURE_ATTRIBUTES = SECRET_ATTRIBUTES - _NOT_SECURE

# Columns holding a secret value on its own.
_SECRET_COLUMNS = frozenset({("group_addresses", "security_key")})
# A map in an undo step with the keys of group addresses, by their ids.
_KEYS = "keys"
# Keys of a JSON map (or of an undo-history snapshot) whose value is a secret.
_SECRET_FIELDS = SECRET_ATTRIBUTES | {
    "security_key",
    "old_security_key",
    "old_key",  # the same in steps of earlier versions
    "tool_key",
    "old_tool_key",
    _KEYS,
}

_PREFIX = "enc1:"
_TOKEN = re.compile(r"enc1:[A-Za-z0-9+/]+={0,2}")
_TOKEN_BYTES = re.compile(rb"enc1:[A-Za-z0-9+/]+={0,2}")
_NAMES = "|".join(sorted(SECRET_ATTRIBUTES))
_ATTRIBUTE = re.compile(rf'(?<=\s)({_NAMES})="([^"]*)"')
_SECURE_ATTRIBUTE = re.compile(
    rf'(?<=\s)({"|".join(sorted(SECURE_ATTRIBUTES))})="[^"]+"'
)
# The secrets an earlier version left in the clear in a project with a password.
_ADDED_LATER = ("LoadedDeviceAuthenticationCode", "LoadedDeviceManagementPassword")
# One of them with a value that is not encrypted, in XML or in XML inside JSON.
_LEFT_IN_THE_CLEAR = re.compile(rf'\b(?:{"|".join(_ADDED_LATER)})=\\?"(?!enc1:|\\?")')
# A value that is a secret itself and not encrypted.
_NO_TOKEN = re.compile(rf"\A(?!{_PREFIX}|\Z)")
# The names a step can keep the key of a group address under: up to 0.18.0, changing the password left
# some of them in the clear, and undo and redo of such a step wrote the key to the group address.
_GROUP_KEYS = ("security_key", "old_security_key", "old_key", _KEYS)
# One of them that is not encrypted, in a step's JSON: its own value or one of the map of keys.
_GROUP_KEY_IN_THE_CLEAR = re.compile(
    rf'"(?:{"|".join(_GROUP_KEYS)})":\s*(?:{{[^{{}}]*?:\s*)?"(?!enc1:|")'
)
# A cheap filter for the rows that can hold a secret or a token at all.
_CANDIDATES = (
    "%Key%",
    "%Password%",
    "%Authentication%",
    "%FDSK%",
    "%enc1:%",
    "%security_key%",
    "%tool_key%",
)

_KDF = "pbkdf2-sha256"
_ITERATIONS = 600_000
# More than any version has used, and still seconds, not minutes, on a slow computer.
_MAX_ITERATIONS = 10_000_000
_DAMAGED_SALT = "the project file is damaged: its password data cannot be read"
_AAD = b"xknx-editor/enc1"
_CHECK = "xknx-editor project password"
_ATTRIBUTE_ENTITIES = {'"': "&quot;"}
_ATTRIBUTE_UNENTITIES = {"&quot;": '"', "&apos;": "'"}


class ProjectPasswordRequired(ValueError):
    """The project is password-protected (or must become so) and no password was given."""


class InvalidProjectPassword(ValueError):
    """The given password is not the project's password."""


def is_token(value: str) -> bool:
    return value.startswith(_PREFIX)


@dataclass(frozen=True)
class ProjectCipher:
    """AES-256-GCM with the key derived from the project password."""

    key: bytes

    @classmethod
    def derive(cls, password: str, salt: str) -> ProjectCipher:
        """The cipher for ``password`` under a stored ``salt`` (see :func:`new_salt`). Raises
        :class:`ValueError` for a salt that is damaged, whatever the password."""
        try:
            kdf, _, rest = salt.partition(":")
        except TypeError as exc:
            # A binary value in the file, which SQLite hands over as bytes.
            raise ValueError(_DAMAGED_SALT) from exc
        if rest and kdf != _KDF:
            raise ValueError(f"unknown key derivation {kdf!r}")
        try:
            iterations_text, raw_text = rest.split(":")
            iterations = int(iterations_text)
            raw = base64.b64decode(raw_text)
        except ValueError as exc:
            raise ValueError(_DAMAGED_SALT) from exc
        if not 1 <= iterations <= _MAX_ITERATIONS:
            raise ValueError(_DAMAGED_SALT)
        key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw, iterations)
        return cls(key)

    def seal(self, text: str) -> str:
        nonce = os.urandom(12)
        data = AESGCM(self.key).encrypt(nonce, text.encode("utf-8"), _AAD)
        return _PREFIX + base64.b64encode(nonce + data).decode("ascii")

    def unseal(self, token: str) -> str:
        """The text of ``token``; raises :class:`InvalidProjectPassword` for a foreign key."""
        raw = base64.b64decode(token[len(_PREFIX) :])
        try:
            data = AESGCM(self.key).decrypt(raw[:12], raw[12:], _AAD)
        except InvalidTag as exc:
            raise InvalidProjectPassword("wrong project password") from exc
        return data.decode("utf-8")

    def check_value(self) -> str:
        return self.seal(_CHECK)

    def verify(self, check: str) -> bool:
        try:
            return self.unseal(check) == _CHECK
        except (InvalidProjectPassword, ValueError):
            return False

    def reveal(self, data: bytes) -> bytes:
        """``data`` (serialized XML) with every token replaced by its text."""
        return _TOKEN_BYTES.sub(
            lambda m: self.unseal(m.group().decode("ascii")).encode("utf-8"), data
        )

    def seal_attribute(self, text: str) -> str:
        """``text`` sealed as an XML attribute value (the inverse of :meth:`value`)."""
        return self.seal(escape(text, _ATTRIBUTE_ENTITIES))

    def value(self, stored: str | None) -> str | None:
        """A stored secret value in the clear (the inverse of sealing a single value)."""
        if stored is None or not is_token(stored):
            return stored
        return unescape(self.unseal(stored), _ATTRIBUTE_UNENTITIES)


def check_project_password(path: Path, password: str | None) -> None:
    """Raise :class:`ProjectPasswordRequired`/:class:`InvalidProjectPassword` unless ``password``
    opens the project file at ``path`` (always fine for an unprotected one). Reads the file only."""
    try:
        with closing(
            sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        ) as db:
            row = db.execute(
                "SELECT password_salt, password_check FROM projects"
            ).fetchone()
    except sqlite3.Error:
        return  # not (yet) a protected project file; opening it reports any other problem
    if row is None or not row[0]:
        return
    if not password:
        raise ProjectPasswordRequired("the project is password-protected")
    if not ProjectCipher.derive(password, row[0]).verify(row[1] or ""):
        raise InvalidProjectPassword("wrong project password")


def new_salt() -> str:
    return f"{_KDF}:{_ITERATIONS}:{base64.b64encode(os.urandom(16)).decode('ascii')}"


def _sealer(cipher: ProjectCipher) -> tuple[Callable[[str], str], Callable[[str], str]]:
    def value(text: str) -> str:
        if not text or is_token(text):
            return text
        return cipher.seal(escape(text, _ATTRIBUTE_ENTITIES))

    def xml(text: str) -> str:
        if not text.lstrip().startswith("<"):
            # A text of the user (a name, a description) that only looks like an attribute.
            return text
        return _ATTRIBUTE.sub(
            lambda m: (
                m.group()
                if not m.group(2) or is_token(m.group(2))
                else f'{m.group(1)}="{cipher.seal(m.group(2))}"'
            ),
            text,
        )

    return value, xml


def _unsealer(
    cipher: ProjectCipher,
) -> tuple[Callable[[str], str], Callable[[str], str]]:
    def value(text: str) -> str:
        return cipher.value(text) or ""

    def xml(text: str) -> str:
        return _TOKEN.sub(lambda m: cipher.unseal(m.group()), text)

    return value, xml


def _resealer(
    old: ProjectCipher, new: ProjectCipher
) -> tuple[Callable[[str], str], Callable[[str], str]]:
    """Encrypts every token again, wherever it is, so that none is left in the clear."""

    def every_token(text: str) -> str:
        return _TOKEN.sub(lambda m: new.seal(old.unseal(m.group())), text)

    return every_token, every_token


def _walk(
    obj: Any, value: Callable[[str], str], xml: Callable[[str], str], key: object = None
) -> Any:
    if isinstance(obj, str):
        return value(obj) if key in _SECRET_FIELDS else xml(obj)
    if isinstance(obj, dict):
        items = cast(dict[str, Any], obj)
        return {
            k: _walk(v, value, xml, key if key == _KEYS else k)
            for k, v in items.items()
        }
    if isinstance(obj, list):
        return [_walk(v, value, xml) for v in cast(list[Any], obj)]
    return obj


def recrypt(
    session: Session, old: ProjectCipher | None, new: ProjectCipher | None
) -> None:
    """Re-encrypt every secret of the project in ``session`` from ``old`` to ``new``: ``old=None``
    seals the secrets stored in the clear, ``new=None`` stores them in the clear again. Runs inside
    the session's transaction (the caller commits) and covers every table, the undo history too."""
    session.flush()
    steps: list[tuple[Callable[[str], str], Callable[[str], str]]] = []
    if old is not None:
        steps.append(_unsealer(old) if new is None else _resealer(old, new))
    if new is not None:
        steps.append(_sealer(new))
    if not steps:
        return
    present = set(inspect(session.connection()).get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name not in present:
            # A table created by its first write (see DeviceExportInputSnapshot).
            continue
        columns = [c for c in table.columns if isinstance(c.type, (String, JSON))]
        keys = list(table.primary_key.columns)
        if not columns or not keys:
            continue
        candidates = or_(
            *(
                c.is_not(None)
                if (table.name, c.name) in _SECRET_COLUMNS
                else or_(*(c.cast(String).like(p) for p in _CANDIDATES))
                for c in columns
            )
        )
        rows = session.execute(select(*keys, *columns).where(candidates)).all()
        for row in rows:
            changes: dict[str, Any] = {}
            for index, column in enumerate(columns):
                current = row[len(keys) + index]
                if current is None:
                    continue
                updated = current
                for value, xml in steps:
                    if (table.name, column.name) in _SECRET_COLUMNS:
                        updated = value(updated)
                    elif isinstance(column.type, JSON):
                        updated = _walk(updated, value, xml)
                    else:
                        updated = xml(updated)
                if updated != current:
                    changes[column.name] = updated
            if changes:
                condition = [k == row[i] for i, k in enumerate(keys)]
                session.execute(table.update().where(*condition).values(**changes))
    session.expire_all()


def seal_left_in_the_clear(session: Session, cipher: ProjectCipher) -> bool:
    """Encrypt what an earlier version left in the clear in a project with a password. Whether
    there was any (the caller commits then); without, nothing but a search is done."""
    attributes = [f"{name}=" for name in _ADDED_LATER]
    group_keys = [f'"{name}"' for name in _GROUP_KEYS]
    for column, parts, in_the_clear in (
        (Device.extra_subtrees, attributes, _LEFT_IN_THE_CLEAR),
        (Installation.unassigned_devices_xml, attributes, _LEFT_IN_THE_CLEAR),
        (Event.data, attributes, _LEFT_IN_THE_CLEAR),
        (Event.data, group_keys, _GROUP_KEY_IN_THE_CLEAR),
        # The key itself.
        (GroupAddress.security_key, [""], _NO_TOKEN),
    ):
        text = column.cast(String)
        rows = session.execute(
            select(text).where(
                or_(*(text.contains(part, autoescape=True) for part in parts))
            )
        ).scalars()
        if any(in_the_clear.search(row) for row in rows):
            recrypt(session, None, cipher)
            return True
    return False


def _has_secure(text: str | None) -> bool:
    return bool(text) and _SECURE_ATTRIBUTE.search(text or "") is not None


def has_secure_data(session: Session) -> bool:
    """Whether the project holds KNX Secure data: secured group addresses or their keys, a device's
    keys (also those of one it replaced), authentication code or management password, a bus
    interface password, a point-to-point link key, a device certificate, or the IP backbone key.
    Such a project needs a password."""
    secure_group_address = session.query(GroupAddress.id).filter(
        (GroupAddress.data_secure.is_(True)) | (GroupAddress.security_key.is_not(None))
    )
    if session.query(secure_group_address.exists()).scalar():
        return True
    for installation in session.query(Installation):
        attrs = installation.extra_attributes or {}
        if attrs.get("IPRoutingBackboneKey") or _has_secure(installation.p2p_links_xml):
            return True
        if any(_has_secure(xml) for xml in installation.unassigned_devices_xml or []):
            return True
    for project in session.query(Project):
        if _has_secure((project.info_subtrees or {}).get("DeviceCertificates")):
            return True
    return any(
        _has_secure(xml)
        for (subtrees,) in session.query(Device.extra_subtrees)
        if subtrees
        for name, xml in subtrees.items()
        if name in SECURITY_SUBTREES
    )


def history_has_secure_data(session: Session) -> bool:
    """Whether a step of the undo history of a project with a password holds a KNX Secure secret:
    of a device that was removed, whose adding was undone, or that is not commissioned securely
    any more. Without the password it would be in the project file in the clear."""
    text = Event.data.cast(String)
    steps = session.execute(
        select(Event.data).where(
            # An earlier version left the last two in the clear when the password was changed.
            or_(
                *(
                    text.contains(part, autoescape=True)
                    for part in (_PREFIX, f'"{_KEYS}"', '"old_key"')
                )
            )
        )
    ).scalars()
    return any(_holds_secure(data) for data in steps)


def _holds_secure(obj: Any, key: object = None) -> bool:
    if isinstance(obj, str):
        if key in _NOT_SECURE:
            return False
        return bool(obj) and (key in _SECRET_FIELDS or _TOKEN.search(obj) is not None)
    if isinstance(obj, dict):
        items = cast(dict[str, Any], obj)
        return any(
            _holds_secure(value, key if key == _KEYS else name)
            for name, value in items.items()
        )
    if isinstance(obj, list):
        return any(_holds_secure(value) for value in cast(list[Any], obj))
    return False
