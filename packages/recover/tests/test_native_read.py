"""Native resource evidence supersedes placeholder catalog memory layouts."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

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
