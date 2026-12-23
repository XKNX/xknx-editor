"""Keyrings made up for the tests, and a search for their secrets in a text."""

from __future__ import annotations

import base64
from pathlib import Path

from xknxeditor.datasecure import (
    DecryptedKeyring,
    KeyringDevice,
    KeyringTunnel,
    create_keyring,
    serialize_keyring,
)
from xknxeditor.datasecure.crypto import compute_signature

PASSWORD = "ring-Password"
PROJECT = "Made-up House"
BACKBONE = bytes.fromhex("00112233445566778899aabbccddeeff")
TOOL_KEY = bytes.fromhex("a0a1a2a3a4a5a6a7a8a9aaabacadaeaf")
ROUTER_KEY = bytes.fromhex("b0b1b2b3b4b5b6b7b8b9babbbcbdbebf")
GROUP_KEY = bytes.fromhex("c0c1c2c3c4c5c6c7c8c9cacbcccdcecf")
GROUP_ADDRESS = 0x0801  # 1/0/1
TUNNEL_PASSWORD = "tunnel-Password"
AUTHENTICATION = "router-Code"
MANAGEMENT = "router-Management"
KEYS = (BACKBONE, TOOL_KEY, ROUTER_KEY, GROUP_KEY)
PASSWORDS = (PASSWORD, TUNNEL_PASSWORD, AUTHENTICATION, MANAGEMENT)


def write_keyring(path: Path, *, created: str = "2026-09-04T12:00:00") -> Path:
    """A keyring with a backbone, the router 1.0.0 with the tunnels 1.0.1 and 1.0.2, the
    actuator 1.0.5, a device without an address and the key of 1/0/1. ``created`` is an
    ``xs:dateTime`` as the parser writes it."""
    keyring = create_keyring(
        PROJECT,
        PASSWORD,
        created,
        backbone_key=BACKBONE,
        tunnels=[
            KeyringTunnel("1.0.0", "1.0.1", 2, TUNNEL_PASSWORD, AUTHENTICATION),
            KeyringTunnel("1.0.0", "1.0.2", 3, TUNNEL_PASSWORD, AUTHENTICATION),
        ],
        devices=[
            KeyringDevice(
                "1.0.0",
                tool_key=ROUTER_KEY,
                management_password=MANAGEMENT,
                authentication=AUTHENTICATION,
            ),
            KeyringDevice("", tool_key=TOOL_KEY),
            KeyringDevice("1.0.5", tool_key=TOOL_KEY, sequence_number=42),
            KeyringDevice("1.0.6"),
        ],
        group_keys={GROUP_ADDRESS: GROUP_KEY},
    )
    path.write_bytes(serialize_keyring(keyring))
    return path


def sign_file(path: Path, password: str) -> None:
    """Sign the file at ``path`` as it is, after a test changed its text."""
    data = path.read_bytes()
    start = data.index(b'Signature="') + len(b'Signature="')
    end = data.index(b'"', start)
    signature = base64.b64encode(compute_signature(data, password))
    path.write_bytes(data[:start] + signature + data[end:])


def secrets_in(
    text: str, *more: str | bytes, keys: tuple[bytes, ...] = KEYS
) -> list[str]:
    """What of the made-up keyring, and of ``more``, ``text`` gives away: a password, or a key in
    one of the ways it can be written."""
    found: list[str] = []
    for secret in (*PASSWORDS, *keys, *more):
        if isinstance(secret, str):
            forms = [secret]
        else:
            forms = [
                secret.hex(),
                secret.hex(" "),
                repr(secret)[2:-1],
                base64.b64encode(secret).decode(),
                str(list(secret)),
            ]
        found += [form for form in forms if form.lower() in text.lower()]
    return found


def material(keyring: DecryptedKeyring) -> tuple[object, ...]:
    """All that a keyring protects, to compare two of them."""
    return (
        keyring.backbone_key,
        keyring.interfaces,
        keyring.devices,
        keyring.group_keys,
    )
