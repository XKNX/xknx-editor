"""Fixtures of the B.E.G. DALI gateway tests: the optional real blobs and a small
synthetic project."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.dali.beg.blob import (
    DaliDevice,
    Gateway,
    Project,
    parse_blob,
    parse_device_file,
)

FIXTURES = Path(__file__).parent / "fixtures" / "beg"
BLOBS = ("gateway_7401_10.json", "gateway_7405_10.json", "gateway_7405_12.json")
DEVICE_FILE = "lamp.dali"


def fixture(name: str) -> bytes:
    """A local fixture file; the test is skipped when it is missing."""
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"local fixture {name} is missing")
    return path.read_bytes()


def real_devices() -> list[tuple[str, DaliDevice]]:
    """Every device of the real blobs and the device file, with its file name."""
    found: list[tuple[str, DaliDevice]] = []
    for name in BLOBS:
        for gateway in parse_blob(fixture(name)).gateways:
            found.extend((name, device) for device in gateway.devices)
    found.append((DEVICE_FILE, parse_device_file(fixture(DEVICE_FILE))))
    return found


def empty_project(hw_version: str = "1.2", main_type: int = 2) -> Project:
    """A project with one gateway and no devices."""
    gateway = Gateway(name="Gateway", main_type=main_type, hw_version=hw_version)
    return Project(name="Test", gateways=(gateway,))
