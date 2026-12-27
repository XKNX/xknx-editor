from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    PropertyExtValueWriteCon,
    PropertyValueWrite,
)

from xknxeditor.download.secure_config import GroupSecurity, security_tables
from xknxeditor.prod import Application

from .extended_properties_support import ExtendedDevice

_KEY_A = bytes(range(16))
_KEY_B = bytes(range(16, 32))


def _tables():
    tables = security_tables(
        [0x0801, 0x0802, 0x0900],
        [(0x0801, 0), (0x0802, 3), (0x0900, 5), (0x0900, 6)],
        GroupSecurity(
            keys={0x0900: _KEY_B, 0x0802: _KEY_A, 0x0A00: _KEY_A},
            senders=[(0x1105, 7), (0x1101, 0), (0x1105, 9)],
        ),
        first_group_object_number=1,
    )
    assert tables is not None
    return tables


class _SecurityDevice(ExtendedDevice):
    """Records the property writes (by object type, extended or not) and function property
    commands in order."""

    def __init__(self) -> None:
        super().__init__()
        self.object_types[7] = 17
        self.writes: list[tuple[int, int, int, int, bytes]] = []
        self.commands: list[tuple[int, bytes]] = []

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyExtValueWriteCon):
            self.writes.append(
                (
                    payload.interface_object_type,
                    payload.property_id,
                    payload.start_index,
                    payload.nr_of_elem,
                    payload.data,
                )
            )
        if isinstance(payload, PropertyValueWrite) and payload.property_id != 5:
            self.writes.append(
                (
                    self.object_types[payload.object_index],
                    payload.property_id,
                    payload.start_index,
                    payload.count,
                    payload.data,
                )
            )
        if isinstance(payload, FunctionPropertyCommand):
            self.commands.append((payload.property_id, payload.data))
        return await super().request(payload, expected)


class _Manager:
    """A secured connection manager: tells which key the device uses and takes the change."""

    def __init__(
        self,
        device: _SecurityDevice,
        active_key: bytes,
        device_sequence_number: int | None = None,
    ) -> None:
        self.device = device
        self.active_key = active_key
        self.device_sequence_number = device_sequence_number
        self.changes: list[bytes] = []

    async def open(self) -> _SecurityDevice:
        return self.device

    async def close(self) -> None:
        pass

    def change_tool_key(self, key: bytes) -> None:
        self.changes.append(key)
        self.active_key = key


def _application() -> Application:
    return cast(
        "Application",
        SimpleNamespace(
            manufacturer_id="M-00FA",
            program=SimpleNamespace(
                mask_version="MV-07B0",
                pei_type=0,
                application_number=0xA502,
                application_version=0x13,
                is_secure_enabled=True,
                static=SimpleNamespace(
                    options=SimpleNamespace(supports_extended_property_services=True)
                ),
            ),
        ),
    )
