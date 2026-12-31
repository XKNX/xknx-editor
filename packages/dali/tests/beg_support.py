"""Fixtures of the B.E.G. DALI gateway tests: the checked-in samples, the optional real
blobs and a small synthetic project."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.dali.beg.blob import (
    BOM,
    DaliDevice,
    Gateway,
    Project,
    parse_blob,
    parse_device_file,
)

# Written by B.E.G.'s app: one device of each kind, cut out of real configurations as they
# were stored and numbered again, and a device file of a lamp. The app writes compact JSON,
# so the samples keep them readable: a device per file, its table a row per line, and the
# scenes every device has once.
SAMPLES = Path(__file__).parent / "samples" / "beg"
SAMPLE_FILES = ("gateway.json", "lamp.dali")
_SCENES = "scene_items.json"
FIXTURES = Path(__file__).parent / "fixtures" / "beg"
BLOBS = (
    "gateway.json",
    "gateway_7401_10.json",
    "gateway_7405_10.json",
    "gateway_7405_12.json",
)
DEVICE_FILE = "lamp.dali"


def fixture(name: str) -> bytes:
    """A checked-in sample, or a local fixture file; the test is skipped when a local one
    is missing."""
    if name in SAMPLE_FILES:
        return _sample(name)
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"local fixture {name} is missing")
    return path.read_bytes()


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _read(name: str) -> Any:
    return json.loads((SAMPLES / name).read_text("utf-8"))


def _device(name: str) -> dict[str, Any]:
    """A device as the app stores it: the table as text, the scenes in place."""
    device: dict[str, Any] = _read(name)
    if device["parameters"] is not None:
        device["parameters"] = _compact(device["parameters"])
    if device["SceneItems"] == _SCENES:
        device["SceneItems"] = _read(_SCENES)
    return device


def _sample(name: str) -> bytes:
    """The sample file as the app wrote it, put together from its parts."""
    if name == DEVICE_FILE:
        # A lamp like the one of the configuration, with a few other values.
        exported = _read("device_file.json")
        device = _device(exported["device"]) | exported["changed"]
        return (BOM + _compact(device)).encode()
    project = _read("project.json")
    for gateway in project["Project"][0]["Devices"]:
        gateway["devices"] = [_device(part) for part in gateway["devices"]]
    return _compact(project).encode()


def real_devices() -> list[tuple[str, DaliDevice]]:
    """Every device of the samples and of the local blobs there are, with its file name."""
    found: list[tuple[str, DaliDevice]] = []
    for name in BLOBS:
        if name not in SAMPLE_FILES and not (FIXTURES / name).is_file():
            continue
        for gateway in parse_blob(fixture(name)).gateways:
            found.extend((name, device) for device in gateway.devices)
    found.append((DEVICE_FILE, parse_device_file(fixture(DEVICE_FILE))))
    return found


def empty_project(hw_version: str = "1.2", main_type: int = 2) -> Project:
    """A project with one gateway and no devices."""
    gateway = Gateway(name="Gateway", main_type=main_type, hw_version=hw_version)
    return Project(name="Test", gateways=(gateway,))
