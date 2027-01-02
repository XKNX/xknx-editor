"""Native resource evidence supersedes placeholder catalog memory layouts."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from xknxeditor.recover import (
    RecoveredDevice,
    RecoveredParameters,
    RecoveryEffort,
    search_again,
)
from xknxeditor.recover.dossier import DeviceDossier
from xknxeditor.recover.native import NativeReadResult
from xknxeditor.recover.read_config import RawGroupCommunication
from xknxeditor.recover.snapshot import devices_from_snapshot, snapshots_json


@pytest.mark.asyncio
async def test_native_tables_and_evidence_bypass_placeholder_reads(monkeypatch):
    import importlib

    module = importlib.import_module("xknxeditor.recover.recover")
    monkeypatch.setattr(module, "read_dossier", AsyncMock(return_value=DeviceDossier()))
    placeholder = AsyncMock(side_effect=AssertionError("Placeholder layout was read"))
    for name in (
        "read_group_communication",
        "read_parameter_memory",
        "read_property_values",
    ):
        monkeypatch.setattr(module, name, placeholder)
    communication = RawGroupCommunication(None, [1], [], {})
    result = NativeReadResult(
        b"image", communication, ("Unknown slot identities",), b"evidence"
    )
    native = AsyncMock(return_value=result)
    done = AsyncMock()
    recovered = await module.recover_device(
        SimpleNamespace(read_device_descriptor=AsyncMock(return_value=0x07B0)),
        SimpleNamespace(id="M-0007_A-6136-30-0000"),
        address="1.1.1",
        native_read=native,
        reads_done=done,
    )
    assert recovered.group_addresses == [1]
    assert recovered.native_image == b"image"
    assert recovered.native_data == b"evidence"
    assert not recovered.parameters.values
    assert recovered.parameters.unrecoverable == ["Unknown slot identities"]
    assert native.await_count == done.await_count == 1
    assert placeholder.await_count == 0
    restored = devices_from_snapshot(snapshots_json([recovered]))[0]
    assert restored.native_data == b"evidence"
    assert restored.parameters == recovered.parameters


def _native_device(**changes: Any) -> RecoveredDevice:
    """A device as a native read gives it."""
    device = RecoveredDevice(
        address="1.1.1",
        application_id="M-0007_A-6136-30-0000",
        device_address=None,
        group_addresses=[1],
        links=[],
        group_objects={},
        parameters=RecoveredParameters({}, ["Lost names"], lossy=["Lost names"]),
        parameter_segments={},
        property_values={},
        com_object_refs={},
        native_image=b"image",
        native_data=b"evidence",
    )
    return replace(device, **changes)


@pytest.mark.parametrize("held", ["read", "snapshot", "no snapshot data"])
def test_search_again_keeps_what_a_native_read_lost(
    monkeypatch: pytest.MonkeyPatch, held: str
) -> None:
    import importlib

    def decode(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Searched in the placeholder layout")

    module = importlib.import_module("xknxeditor.recover.recover")
    monkeypatch.setattr(module, "_decode_configuration", decode)
    device = _native_device()
    if held == "snapshot":
        (device,) = devices_from_snapshot(snapshots_json([device]))
    elif held == "no snapshot data":
        device = _native_device(native_data=None)
    application: Any = SimpleNamespace(id=device.application_id)
    again = search_again(device, application, RecoveryEffort.MAXIMUM)
    assert again == replace(device, effort=RecoveryEffort.MAXIMUM)
    assert again.parameters.unrecoverable == ["Lost names"]


@pytest.mark.parametrize(
    "changes",
    [
        {"native_image": None, "native_data": None},
        {"native_data": None, "parameter_segments": {"S": b"\x01"}},
        {"native_data": None, "property_values": {(4, None, 54, 0): b"\x01"}},
        {"native_data": None, "parameters": RecoveredParameters({"R-1": "1"}, [])},
    ],
)
def test_a_device_with_parameters_of_its_own_is_not_read_natively(
    changes: dict[str, Any],
) -> None:
    # A plug-in's configuration can be read beside the parameters (ParameterReadResult or
    # an image of its own): these are still searched.
    assert _native_device().read_natively
    assert not _native_device(**changes).read_natively
