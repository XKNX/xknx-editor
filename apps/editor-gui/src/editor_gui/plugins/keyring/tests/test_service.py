"""The keyring service: a keyring loaded, looked up and exported under another password."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from xml.etree.ElementTree import ParseError

import pytest
from xknx.telegram.address import IndividualAddress

from editor_gui.plugins.keyring.tests.rings import sign_file
from editor_gui.plugins.logger import LogService
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.keyring.service import KeyringIpSecrets, KeyringService
from xknxeditor.app.plugins.keyring.tests.rings import (
    AUTHENTICATION,
    BACKBONE,
    GROUP_ADDRESS,
    GROUP_KEY,
    MANAGEMENT,
    PASSWORD,
    PROJECT,
    ROUTER_KEY,
    TOOL_KEY,
    TUNNEL_PASSWORD,
    material,
    write_keyring,
)
from xknxeditor.datasecure import (
    KeyringDevice,
    KeyringSignatureError,
    KeyringTunnel,
    create_keyring,
    load_and_decrypt,
    load_keyring,
    reencrypt_keyring,
    serialize_keyring,
)


def _raw(address: str) -> int:
    return IndividualAddress(address).raw


def _service() -> KeyringService:
    service = KeyringService()
    service.set_logger(Logger(LogService(), "keyring"))
    return service


@pytest.fixture
def loaded(tmp_path: Path) -> KeyringService:
    service = _service()
    service.load(write_keyring(tmp_path / "house.knxkeys"), PASSWORD)
    return service


def _nothing_loaded(service: KeyringService) -> None:
    assert not service.is_loaded()
    assert (service.keyring, service.decrypted, service.path) == (None, None, None)
    assert (service.project_name, service.created_by) == ("", "")
    assert service.device_security("1.0.5") is None
    assert service.ip_secrets("1.0.0") is None
    assert service.backbone_key() is None
    assert service.data_secure_tables() is None


def test_a_keyring_is_loaded(loaded: KeyringService, tmp_path: Path) -> None:
    assert loaded.is_loaded()
    assert loaded.path == tmp_path / "house.knxkeys"
    assert (loaded.project_name, loaded.created_by) == (PROJECT, "XKNX Editor")


def test_nothing_is_known_without_a_keyring(loaded: KeyringService) -> None:
    _nothing_loaded(_service())
    loaded.clear()
    _nothing_loaded(loaded)


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("1.0.5", TOOL_KEY),
        ("1.0.0", ROUTER_KEY),
        ("1.0.6", None),  # in the keyring, but without a Tool Key
        ("1.0.1", None),  # a tunnel, no device
        ("1.0.99", None),
        ("", None),
        ("no address", None),
    ],
)
def test_the_tool_key_of_a_device(
    loaded: KeyringService, address: str, key: bytes | None
) -> None:
    security = loaded.device_security(address)
    if key is None:
        assert security is None
    else:
        assert security is not None
        assert (str(security.address), security.tool_key) == (address, key)


def test_the_passwords_of_an_ip_device(loaded: KeyringService) -> None:
    assert loaded.ip_secrets("1.0.0") == KeyringIpSecrets(
        AUTHENTICATION,
        MANAGEMENT,
        [(2, "1.0.1", TUNNEL_PASSWORD), (3, "1.0.2", TUNNEL_PASSWORD)],
    )
    # A device without IP passwords or tunnels.
    assert loaded.ip_secrets("1.0.5") == KeyringIpSecrets(None, None, [])
    for unknown in ("1.0.1", "1.0.99", "", "no address"):
        assert loaded.ip_secrets(unknown) is None


@pytest.mark.parametrize("host_listed", [False, True])
def test_the_authentication_code_of_a_tunnel(tmp_path: Path, host_listed: bool) -> None:
    """The code is with the tunnel also when the keyring has none with the interface."""
    path = tmp_path / "tunnel.knxkeys"
    devices = [KeyringDevice("1.0.0", management_password=MANAGEMENT)]
    keyring = create_keyring(
        PROJECT,
        PASSWORD,
        "2026-09-04T12:00:00",
        tunnels=[
            KeyringTunnel("1.0.0", "1.0.1", 2, TUNNEL_PASSWORD),
            KeyringTunnel("1.0.0", "1.0.2", 3, TUNNEL_PASSWORD, AUTHENTICATION),
        ],
        devices=devices if host_listed else [],
    )
    path.write_bytes(serialize_keyring(keyring))
    service = _service()
    service.load(path, PASSWORD)
    secrets = service.ip_secrets("1.0.0")
    assert secrets is not None
    assert secrets.device_authentication_code == AUTHENTICATION
    assert secrets.management_password == (MANAGEMENT if host_listed else None)
    assert len(secrets.tunnels) == 2


def test_the_keys_of_the_backbone_and_the_group_addresses(
    loaded: KeyringService,
) -> None:
    assert loaded.backbone_key() == BACKBONE
    # The last valid Sequence Number is the one before the stored, next one.
    assert loaded.data_secure_tables() == (
        {GROUP_ADDRESS: GROUP_KEY},
        {_raw("1.0.0"): 0, _raw("1.0.5"): 41, _raw("1.0.6"): 0},
    )


def test_a_keyring_of_a_device_alone(tmp_path: Path) -> None:
    path = tmp_path / "small.knxkeys"
    keyring = create_keyring(
        "P", "pw", "2026-01-01T00:00:00", devices=[KeyringDevice("1.1.1", TOOL_KEY)]
    )
    path.write_bytes(serialize_keyring(keyring))
    service = _service()
    service.load(path, "pw")
    assert service.device_security("1.1.1") is not None
    assert service.backbone_key() is None
    assert service.data_secure_tables() is None


def _wrong_password(path: Path) -> str:
    return "wrong"


def _damaged(path: Path) -> str:
    path.write_bytes(path.read_bytes()[:-40])
    return PASSWORD


def _changed(path: Path) -> str:
    path.write_bytes(path.read_bytes().replace(b'"1.0.5"', b'"1.0.7"'))
    return PASSWORD


def _missing(path: Path) -> str:
    path.unlink()
    return PASSWORD


@pytest.mark.parametrize(
    ("spoil", "error"),
    [
        (_wrong_password, KeyringSignatureError),
        (_damaged, ParseError),
        (_changed, KeyringSignatureError),
        (_missing, FileNotFoundError),
    ],
)
def test_a_keyring_that_cannot_be_loaded_leaves_the_loaded_one(
    loaded: KeyringService,
    tmp_path: Path,
    spoil: Callable[[Path], str],
    error: type[Exception],
) -> None:
    other = write_keyring(tmp_path / "other.knxkeys")
    password = spoil(other)
    before = loaded.keyring, loaded.decrypted

    with pytest.raises(error):
        loaded.load(other, password)
    assert (loaded.keyring, loaded.decrypted) == before
    assert loaded.path == tmp_path / "house.knxkeys"
    # Still with the password it was loaded with.
    loaded.export(tmp_path / "again.knxkeys", "new")
    assert _opened(tmp_path / "again.knxkeys", "new") == _opened(
        tmp_path / "house.knxkeys", PASSWORD
    )

    fresh = _service()
    with pytest.raises(error):
        fresh.load(other, password)
    _nothing_loaded(fresh)


def _opened(path: Path, password: str) -> tuple[object, ...]:
    return material(load_and_decrypt(path, password))


def test_an_export_has_the_same_keys_under_the_new_password(
    loaded: KeyringService, tmp_path: Path
) -> None:
    out = tmp_path / "converted.knxkeys"
    loaded.export(out, "new-password")
    assert _opened(out, "new-password") == _opened(tmp_path / "house.knxkeys", PASSWORD)
    with pytest.raises(KeyringSignatureError):
        load_and_decrypt(out, PASSWORD)
    # The keyring in memory stays the one that was loaded.
    assert loaded.path == tmp_path / "house.knxkeys"


def test_the_export_of_a_keyring_with_another_form_of_its_date(tmp_path: Path) -> None:
    """The secrets are encrypted with the date as the file has it: "+00:00" and "Z" are the same
    time, but do not decrypt the same."""
    path = write_keyring(tmp_path / "utc.knxkeys", created="2026-09-04T12:00:00Z")
    plain = _opened(path, PASSWORD)
    # The same keyring from a program that writes "+00:00".
    raw = "2026-09-04T12:00:00+00:00"
    _with_raw_date(path, raw)
    assert _opened(path, PASSWORD) == plain

    service = _service()
    service.load(path, PASSWORD)
    out = tmp_path / "converted.knxkeys"
    service.export(out, "new-password")
    assert _opened(out, "new-password") == plain


def _with_raw_date(path: Path, raw: str) -> None:
    """Encrypt the keyring at ``path`` with its date written as ``raw``, and write that date."""
    keyring = reencrypt_keyring(load_keyring(path), PASSWORD, PASSWORD, new_created=raw)
    data = serialize_keyring(keyring)
    written = b'Created="2026-09-04T12:00:00Z"'
    assert written in data
    path.write_bytes(data.replace(written, f'Created="{raw}"'.encode()))
    sign_file(path, PASSWORD)


def test_only_a_loaded_keyring_can_be_exported(tmp_path: Path) -> None:
    out = tmp_path / "none.knxkeys"
    with pytest.raises(KeyringSignatureError, match="no keyring loaded"):
        _service().export(out, "new-password")
    assert not out.exists()
