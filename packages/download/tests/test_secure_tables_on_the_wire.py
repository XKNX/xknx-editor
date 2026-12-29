"""The KNX Data Secure tables of a device, telegram by telegram.

Where the expected telegrams come from (KNX 3/5/1):

- the Security Interface Object is object type 17; its Load State Control is property 5, with 1
  start loading, 2 load completed and 4 unload in the first octet;
- the Security Individual Address Table is property 54: the address and its last valid Sequence
  Number, 6 octets (6.3.8). It is written first;
- the Group Key Table is property 53: the index of the group address in the address table and the
  key, 16 octets (6.3.7); the Point-to-point Key Table is property 52: the index in the table of
  individual addresses, the key and the roles (6.3.6);
- the Group Object Security Flags are property 61, one octet for each group object: 3 for
  authentication and confidentiality (6.3.15.2);
- element 0 of a table is the number of its elements: 0 empties it;
- the Security Mode is a function property, 51, switched on with ``00 00 01`` (6.3.5.1); the Tool
  Key is property 56 (6.3.10). The answer to its write is secured with the new key already
  (6.3.10.4), so the connection has to know the new key before the write is sent.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteConRes,
    PropertyValueRead,
    PropertyValueWrite,
    Restart,
    ReturnCode,
)

from xknxeditor.download.errors import DownloadError, ImageError
from xknxeditor.download.image import (
    DownloadImage,
    _validate_security_capacity,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.secure_config import (
    GroupSecurity,
    SecurityTables,
    commissioning_controls,
    security_tables,
    table_controls,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.prod import Application

from .secure_config_support import _application, _Manager, _SecurityDevice

_TOOL_KEY = bytes(range(32, 48))
_FDSK = bytes(range(48, 64))
#: The Security Interface Object of the device.
_INDEX = 7

_UNLOAD = "5[1] 04000000000000000000"
_LOAD = "5[1] 01000000000000000000"
_COMPLETED = "5[1] 02000000000000000000"


def _key(number: int) -> bytes:
    return bytes([number]) * 16


class _Device(_SecurityDevice):
    """Writes down what it gets as ``property[element] data``; refuses the write ``refused``."""

    def __init__(
        self, refused: str | None = None, code: ReturnCode = ReturnCode.E_DATA_VOID
    ) -> None:
        super().__init__()
        self.refused = refused
        self.code = code
        self.telegrams: list[str] = []

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        if isinstance(payload, Restart):
            self.telegrams.append("restart")
        elif isinstance(payload, PropertyValueWrite):
            self._write_down(payload)
        await super().send_data(payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, FunctionPropertyCommand):
            self.telegrams.append(f"{payload.property_id}() {payload.data.hex()}")
        elif isinstance(payload, PropertyValueWrite):
            self._write_down(payload)
        elif isinstance(payload, PropertyExtValueWriteCon):
            assert payload.interface_object_type == 17
            telegram = f"{payload.property_id}[{payload.start_index}]"
            self.telegrams.append(f"{telegram} {payload.data.hex()}")
            if telegram == self.refused:
                return self._telegram(
                    PropertyExtValueWriteConRes(
                        interface_object_type=payload.interface_object_type,
                        object_instance=payload.object_instance,
                        property_id=payload.property_id,
                        return_code=self.code,
                        nr_of_elem=payload.nr_of_elem,
                        start_index=payload.start_index,
                    )
                )
        else:
            assert isinstance(payload, PropertyValueRead), payload
        return await super().request(payload, expected)

    def _write_down(self, payload: PropertyValueWrite) -> None:
        assert payload.object_index == _INDEX
        self.telegrams.append(
            f"{payload.property_id}[{payload.start_index}] {payload.data.hex()}"
        )


class _Session(_Manager):
    """Notes the change of the key between the telegrams."""

    device: _Device

    def change_tool_key(self, key: bytes) -> None:
        self.device.telegrams.append("the connection takes the new key")
        super().change_tool_key(key)


def _runner(
    device: _Device, tables: SecurityTables, active_key: bytes = _TOOL_KEY
) -> LoadProcedureRunner:
    return LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=_Session(device, active_key),
        max_apdu_length=50,
        controls=[
            *commissioning_controls(_TOOL_KEY),
            *table_controls(tables),
            LdCtrlRestart(),
        ],
        object_types=device.object_types,
    )


def _tables(
    group_addresses: int, senders: int = 0, p2p: bool = False
) -> SecurityTables:
    """Tables of ``group_addresses`` secured group addresses, each on a group object of its
    own, from number 1."""
    addresses = [0x0801 + n for n in range(group_addresses)]
    tables = security_tables(
        addresses,
        [(address, n + 1) for n, address in enumerate(addresses)],
        GroupSecurity(
            keys={address: _key(n + 1) for n, address in enumerate(addresses)},
            senders=[(0x1101 + n, n) for n in range(senders)],
            p2p=[(0x1109, _key(0xAA), 1)] if p2p else [],
        ),
        first_group_object_number=1,
    )
    assert tables is not None
    return tables


async def test_empty_tables_are_only_emptied() -> None:
    device = _Device()
    await _runner(device, SecurityTables((), (), b"")).run()
    assert device.telegrams == [
        "51() 000001",
        _UNLOAD,
        _LOAD,
        "54[0] 0000",
        "53[0] 0000",
        _COMPLETED,
        "61[0] 0000",
        "restart",
    ]


async def test_tables_with_one_entry_and_the_moment_the_keys_count() -> None:
    device = _Device()
    await _runner(device, _tables(1, senders=1, p2p=True), _FDSK).run()
    assert device.telegrams == [
        # still secured with the key of the factory
        "51() 000001",
        # from the answer to this write on, the new Tool Key counts
        "the connection takes the new key",
        f"56[1] {_TOOL_KEY.hex()}",
        _UNLOAD,
        _LOAD,
        "54[0] 0000",
        "54[1] 1101000000000000",
        "54[2] 1109000000000000",
        "53[0] 0000",
        f"53[1] 0001{_key(1).hex()}",
        "52[0] 0000",
        f"52[1] 0002{_key(0xAA).hex()}0001",
        # the new group keys count from here on: the object is loaded
        _COMPLETED,
        "61[0] 0000",
        "61[1] 03",
        "restart",
    ]
    assert device.load_states[_INDEX] is LoadState.LOADED


async def test_a_device_with_its_tool_key_gets_the_same_tables() -> None:
    new, known = _Device(), _Device()
    await _runner(new, _tables(2), _FDSK).run()
    await _runner(known, _tables(2), _TOOL_KEY).run()
    # only the change of the key is missing
    assert known.telegrams == [new.telegrams[0], *new.telegrams[3:]]


def _capacity(entries: int) -> Application:
    return cast(
        "Application",
        SimpleNamespace(
            program=SimpleNamespace(
                max_security_group_key_table_entries=entries,
                max_security_individual_address_entries=entries,
                max_security_p2_pkey_table_entries=entries,
                max_security_proxy_group_key_table_entries=entries,
            )
        ),
    )


async def test_full_tables_are_written_element_by_element() -> None:
    tables = _tables(20, senders=20)
    _validate_security_capacity(_capacity(20), tables)
    device = _Device()
    await _runner(device, tables).run()
    assert device.telegrams == [
        "51() 000001",
        _UNLOAD,
        _LOAD,
        "54[0] 0000",
        *(f"54[{n}] {0x1100 + n:04x}{n - 1:012x}" for n in range(1, 21)),
        "53[0] 0000",
        *(f"53[{n}] {n:04x}{_key(n).hex()}" for n in range(1, 21)),
        _COMPLETED,
        "61[0] 0000",
        # eight flags in a telegram
        "61[1] " + "03" * 8,
        "61[9] " + "03" * 8,
        "61[17] " + "03" * 4,
        "restart",
    ]


@pytest.mark.parametrize(
    ("tables", "name"),
    [
        (_tables(3), "Group Key Table"),
        (_tables(1, senders=3), "Security Individual Address Table"),
        (
            SecurityTables((), (), b"", p2p_keys=((1, _key(1), 0),) * 3),
            "Point-to-point Key Table",
        ),
    ],
)
def test_one_entry_too_many_is_refused_before_anything_is_written(
    tables: SecurityTables, name: str
) -> None:
    _validate_security_capacity(_capacity(3), tables)
    with pytest.raises(ImageError, match=f"{name} has 3 entries; the device holds 2"):
        _validate_security_capacity(_capacity(2), tables)


@pytest.mark.parametrize(
    "refused", ["54[0]", "54[1]", "53[0]", "53[1]", "53[2]", "52[0]", "52[1]"]
)
async def test_a_refused_element_ends_the_download_before_the_keys_count(
    refused: str,
) -> None:
    device = _Device(refused)
    with pytest.raises(DownloadError):
        await _runner(device, _tables(2, senders=1, p2p=True)).run()
    # nothing after it: the object is not loaded, the device does not restart
    assert device.telegrams[-1].startswith(refused)
    assert device.load_states[_INDEX] is LoadState.LOADING


@pytest.mark.parametrize("refused", ["61[0]", "61[1]"])
async def test_refused_flags_end_the_download_before_the_restart(refused: str) -> None:
    device = _Device(refused)
    with pytest.raises(DownloadError):
        await _runner(device, _tables(1)).run()
    # the tables are complete already
    assert device.telegrams[-1].startswith(refused)
    assert device.load_states[_INDEX] is LoadState.LOADED


async def test_missing_individual_address_table_with_no_senders() -> None:
    device = _Device("54[0]", ReturnCode.E_ADDRESS_VOID)
    await _runner(device, _tables(1)).run()
    assert "53[1] 0001" + _key(1).hex() in device.telegrams
    assert device.telegrams[-1] == "restart"


@pytest.mark.parametrize(
    ("senders", "code"),
    [(1, ReturnCode.E_ADDRESS_VOID), (0, ReturnCode.E_ACCESS_DENIED)],
)
async def test_required_or_protected_individual_address_table(
    senders: int, code: ReturnCode
) -> None:
    device = _Device("54[0]", code)
    with pytest.raises(DownloadError):
        await _runner(device, _tables(1, senders)).run()
    assert device.telegrams[-1] == "54[0] 0000"
