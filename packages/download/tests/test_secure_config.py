"""The KNX Data Secure configuration a secured download writes into the Security Interface Object."""

from __future__ import annotations

import contextlib
import importlib
from types import SimpleNamespace
from typing import cast

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    PropertyExtValueWriteCon,
    Restart,
)

from packages.download.tests.secure_config_support import (
    _KEY_A,
    _KEY_B,
    _application,
    _Manager,
    _SecurityDevice,
    _tables,
)
from xknxeditor.download.data_secure import SECURE_APDU_OVERHEAD, DeviceSecurity
from xknxeditor.download.errors import (
    InsufficientApduLength,
    ToolKeyNotTaken,
    TooManyEntries,
)
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.secure_config import (
    GroupSecurity,
    commissioning_controls,
    plain_controls,
    security_tables,
    table_controls,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.prod import Application

_TOOL_KEY = bytes(range(32, 48))
_FDSK = bytes(range(48, 64))


def test_tables_follow_the_address_table() -> None:
    tables = _tables()
    # Address table indices from 1, in index order; a key of an address the device does not
    # hold is left out.
    assert tables.group_keys == ((2, _KEY_A), (3, _KEY_B))
    assert tables.individual_addresses == ((0x1101, 0), (0x1105, 9))
    assert tables.go_flags == bytes([0, 0, 3, 0, 3, 3])


def test_go_security_flags_use_the_object_number_as_property_index() -> None:
    tables = security_tables(
        [0x2887, 0x3087],
        [(0x2887, 395), (0x3087, 396)],
        GroupSecurity(keys={0x3087: _KEY_A}),
        first_group_object_number=1,
    )
    assert tables is not None
    flags = {
        control.start_element + offset: flag
        for control in table_controls(tables)
        if isinstance(control, LdCtrlWriteProp)
        and control.prop_id == 61
        and control.start_element > 0
        for offset, flag in enumerate(control.inline_data or b"")
    }
    assert flags[395] == 0
    assert flags[396] == 3
    assert 397 not in flags


def test_no_tables_without_a_secured_group_address() -> None:
    security = GroupSecurity(keys={0x0A00: _KEY_A})
    assert security_tables([0x0801], [(0x0801, 0)], security) is None


def test_table_controls_order() -> None:
    controls = table_controls(_tables())
    kinds = [type(c).__name__ for c in controls]
    assert kinds[:2] == ["LdCtrlUnload", "LdCtrlLoad"]
    load_completed = kinds.index("LdCtrlLoadCompleted")
    writes = [c for c in controls if isinstance(c, LdCtrlWriteProp)]
    before = [
        c.prop_id for c in controls[:load_completed] if isinstance(c, LdCtrlWriteProp)
    ]
    assert before == [54, 54, 54, 53, 53, 53]
    assert all(c.obj_type == 17 and c.verify for c in writes)
    clears = [(c.prop_id, c.inline_data) for c in writes if c.start_element == 0]
    assert clears == [(54, b"\x00\x00"), (53, b"\x00\x00"), (61, b"\x00\x00")]
    keys = [c.inline_data for c in writes if c.prop_id == 53 and c.start_element]
    assert keys == [b"\x00\x02" + _KEY_A, b"\x00\x03" + _KEY_B]
    addresses = [c.inline_data for c in writes if c.prop_id == 54 and c.start_element]
    assert addresses == [
        bytes.fromhex("1101000000000000"),
        bytes.fromhex("1105000000000009"),
    ]
    assert all(
        isinstance(c, (LdCtrlUnload, LdCtrlLoad, LdCtrlLoadCompleted, LdCtrlWriteProp))
        for c in controls
    )


async def _run(
    active_key: bytes, device_sequence_number: int | None = None
) -> tuple[_SecurityDevice, _Manager]:
    device = _SecurityDevice()
    manager = _Manager(device, active_key, device_sequence_number)
    controls = [
        *commissioning_controls(_TOOL_KEY),
        *table_controls(_tables()),
        LdCtrlRestart(),
    ]
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=manager,
        max_apdu_length=50,
        controls=controls,
        object_types=device.object_types,
    )
    await runner.run()
    return device, manager


async def test_commissioning_writes_the_tool_key_with_the_factory_key() -> None:
    device, manager = await _run(_FDSK)
    assert device.commands[0] == (51, b"\x00\x00\x01")
    assert device.writes[0] == (17, 56, 1, 1, _TOOL_KEY)
    assert manager.changes == [_TOOL_KEY]
    group_keys = [w for w in device.writes if w[1] == 53]
    assert group_keys == [
        (17, 53, 0, 1, b"\x00\x00"),
        (17, 53, 1, 1, b"\x00\x02" + _KEY_A),
        (17, 53, 2, 1, b"\x00\x03" + _KEY_B),
    ]
    assert [w for w in device.writes if w[1] == 61] == [
        (17, 61, 0, 1, b"\x00\x00"),
        (17, 61, 1, 6, bytes([0, 0, 3, 0, 3, 3])),
    ]
    assert device.restarted


async def test_a_device_with_its_tool_key_gets_only_the_tables() -> None:
    device, manager = await _run(_TOOL_KEY)
    assert manager.changes == []
    assert all(w[1] != 56 for w in device.writes)
    assert any(w[1] == 53 for w in device.writes)


@pytest.mark.parametrize(
    ("active_key", "fails_at", "sent", "loaded"),
    [
        # The security mode comes before the Tool Key.
        (_FDSK, FunctionPropertyCommand, False, False),
        (_FDSK, PropertyExtValueWriteCon, True, False),
        (_FDSK, LdCtrlRestart, True, True),
        # Nothing to write.
        (_TOOL_KEY, LdCtrlRestart, False, True),
    ],
)
async def test_the_runner_knows_whether_the_device_took_the_tool_key(
    active_key: bytes, fails_at: type[object], sent: bool, loaded: bool
) -> None:
    """Also when the download ends before it is complete: the device needs that key then."""

    class Device(_SecurityDevice):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, fails_at):
                raise ManagementConnectionError("device gone")
            return await super().request(payload, expected)

        async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
            if isinstance(payload, Restart):
                raise ManagementConnectionError("device gone")
            await super().send_data(payload, wait_for_ack)

    device = Device()
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=_Manager(device, active_key),
        max_apdu_length=50,
        controls=[*commissioning_controls(_TOOL_KEY), LdCtrlRestart()],
        object_types=device.object_types,
    )
    with contextlib.suppress(ManagementConnectionError):
        await runner.run()
    assert (runner.tool_key_sent, runner.tool_key_loaded) == (sent, loaded)


@pytest.mark.parametrize(
    ("apdu", "active_key", "fits"),
    [
        (33, _FDSK, False),
        (34, _FDSK, True),
        # It has the key already: none is written.
        (33, _TOOL_KEY, True),
    ],
)
async def test_the_security_mode_stays_off_when_the_tool_key_does_not_fit(
    apdu: int, active_key: bytes, fits: bool
) -> None:
    """A device with the mode but without the key takes no plain access any more. The key needs
    34 octets: its 16, 5 of the service and 13 of the secured frame."""
    device = _SecurityDevice()
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=_Manager(device, active_key),
        max_apdu_length=apdu,
        apdu_overhead=SECURE_APDU_OVERHEAD,
        controls=[*commissioning_controls(_TOOL_KEY), LdCtrlRestart()],
        object_types=device.object_types,
    )
    if fits:
        await runner.run()
        assert runner.tool_key_loaded
        return
    with pytest.raises(InsufficientApduLength, match="required: 34"):
        await runner.run()
    assert device.commands == []
    assert device.writes == []
    # Nothing to tell the user to repair.
    assert not runner.state_mutated


# The standard service, whose answer carries no elements either way, and the extended one.
@pytest.mark.parametrize("apdu", [21, 50])
@pytest.mark.parametrize("active_key", [_FDSK, _KEY_A])
async def test_a_refused_tool_key_does_not_count_as_loaded(
    apdu: int, active_key: bytes
) -> None:
    """The device answers with the key it had: the project must not give that one up."""

    class Manager(_Manager):
        def change_tool_key(self, key: bytes) -> None:
            self.changes.append(key)

    device = _SecurityDevice()
    manager = Manager(device, active_key)
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=manager,
        max_apdu_length=apdu,
        controls=[
            *commissioning_controls(_TOOL_KEY),
            *table_controls(_tables()),
            LdCtrlRestart(),
        ],
        object_types=device.object_types,
    )
    with pytest.raises(ToolKeyNotTaken, match="did not take its new Tool Key"):
        await runner.run()
    assert manager.changes == [_TOOL_KEY]
    assert not runner.tool_key_loaded
    # Whether it did after all stays open: the new one is kept as well.
    assert runner.tool_key_sent
    assert all(w[1] == 56 for w in device.writes)
    assert not device.restarted


def test_p2p_partners_join_the_address_table() -> None:
    tables = security_tables(
        [0x0801, 0x0900],
        [(0x0801, 1), (0x0900, 3)],
        GroupSecurity(
            keys={0x0801: _KEY_A, 0x0900: _KEY_B},
            senders=[(0x1101, 5)],
            p2p=[(0x1109, _TOOL_KEY, 0)],
        ),
        first_group_object_number=1,
    )
    assert tables is not None
    # The IA table holds the sender and the P2P partner, sorted.
    assert tables.individual_addresses == ((0x1101, 5), (0x1109, 0))
    # The P2P key points at the partner's index in that table (1-based) with roles 0.
    assert tables.p2p_keys == ((2, _TOOL_KEY, 0),)
    # Every object on a secured group address gets authentication + confidentiality.
    assert tables.go_flags == bytes([0x03, 0x00, 0x03])


def test_zero_based_table_maps_object_zero_to_the_first_element() -> None:
    tables = security_tables(
        [0x0801],
        [(0x0801, 0)],
        GroupSecurity(keys={0x0801: _KEY_A}),
        first_group_object_number=0,
    )
    assert tables is not None
    assert tables.go_flags == bytes([0x03])


def test_a_secured_object_below_the_first_number_is_refused() -> None:
    from xknxeditor.download.errors import ImageError

    with pytest.raises(
        ImageError, match="secured group object 0 is below the first group object 1"
    ):
        security_tables(
            [0x0801],
            [(0x0801, 0)],
            GroupSecurity(keys={0x0801: _KEY_A}),
            first_group_object_number=1,
        )


def test_p2p_only_device_has_tables() -> None:
    tables = security_tables([], [], GroupSecurity(keys={}, p2p=[(0x1109, _KEY_A, 0)]))
    assert tables is not None
    assert tables.group_keys == ()
    assert tables.individual_addresses == ((0x1109, 0),)
    assert tables.p2p_keys == ((1, _KEY_A, 0),)
    controls = table_controls(tables)
    writes = [c for c in controls if isinstance(c, LdCtrlWriteProp)]
    p2p_writes = [c for c in writes if c.prop_id == 52]
    assert [c.inline_data for c in p2p_writes] == [
        b"\x00\x00",
        b"\x00\x01" + _KEY_A + b"\x00\x00",
    ]


def test_security_tables_must_fit_the_device() -> None:
    from xknxeditor.download.image import (
        _validate_security_capacity,  # pyright: ignore[reportPrivateUsage]
    )

    def application(group_keys: int) -> Application:
        return cast(
            "Application",
            SimpleNamespace(
                program=SimpleNamespace(
                    max_security_group_key_table_entries=group_keys,
                    max_security_individual_address_entries=0,
                    max_security_p2_pkey_table_entries=0,
                    max_security_proxy_group_key_table_entries=0,
                )
            ),
        )

    tables = _tables()  # two group keys
    _validate_security_capacity(application(2), tables)
    _validate_security_capacity(application(0), tables)  # not declared: not checked
    with pytest.raises(TooManyEntries, match="Group Key Table has 2 entries"):
        _validate_security_capacity(application(1), tables)


async def test_initial_configuration_sets_the_sequence_number() -> None:
    from xknxeditor.download.data_secure import sequence_number_timestamp

    # A factory-fresh device counts from a small value: the first configuration sets it to the
    # current timestamp, before the Tool Key (3/5/3 1.5.4.1).
    before = sequence_number_timestamp()
    device, _manager = await _run(_FDSK, device_sequence_number=5)
    sequence = [w for w in device.writes if w[1] == 59]
    assert len(sequence) == 1
    assert int.from_bytes(sequence[0][4], "big") >= before
    assert device.writes.index(sequence[0]) < next(
        i for i, w in enumerate(device.writes) if w[1] == 56
    )


async def test_a_current_sequence_number_is_kept() -> None:
    from xknxeditor.download.data_secure import sequence_number_timestamp

    device, _manager = await _run(
        _FDSK, device_sequence_number=sequence_number_timestamp() + 10_000
    )
    assert all(w[1] != 59 for w in device.writes)
    # Not on a device that already uses its Tool Key either.
    device, _manager = await _run(_TOOL_KEY, device_sequence_number=5)
    assert all(w[1] != 59 for w in device.writes)


async def test_switching_to_plain_empties_the_tables() -> None:
    device = _SecurityDevice()
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=_Manager(device, _TOOL_KEY),
        max_apdu_length=50,
        controls=[*plain_controls(p2p=True), LdCtrlRestart()],
        object_types=device.object_types,
    )
    await runner.run()
    cleared = {w[1] for w in device.writes if w[2] == 0 and w[4] == bytes(2)}
    assert cleared == {52, 53, 54, 61}
    assert device.commands == [(51, bytes(3))]
    # Without a Point-to-point Key Table, that one is left alone.
    assert all(getattr(c, "prop_id", None) != 52 for c in plain_controls(p2p=False))


@pytest.mark.parametrize("active", [_TOOL_KEY, _FDSK])
async def test_switching_to_plain_gives_the_device_its_factory_key_back(
    active: bytes,
) -> None:
    device = _SecurityDevice()
    manager = _Manager(device, active)
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        connection_manager=manager,
        max_apdu_length=50,
        controls=[*plain_controls(p2p=False, factory_key=_FDSK), LdCtrlRestart()],
        object_types=device.object_types,
    )
    await runner.run()
    assert manager.active_key == _FDSK
    assert device.commands == [(51, bytes(3))]
    # One that has it already, from a download that was interrupted after it, keeps it.
    keys = [w[4] for w in device.writes if w[1] == 56]
    assert keys == ([] if active == _FDSK else [_FDSK])


@pytest.mark.parametrize("p2p_entries", [0, 5])
@pytest.mark.parametrize(
    ("scope", "tool_key", "entries", "emptied"),
    [
        (DownloadScope.FULL, _TOOL_KEY, 10, True),
        (DownloadScope.APPLICATION, _TOOL_KEY, 10, True),
        (DownloadScope.GROUP_COMMUNICATION, _TOOL_KEY, 10, True),
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, _TOOL_KEY, 10, True),
        # The group addresses are not written, so the keys stay with them.
        (DownloadScope.PARAMETERS, _TOOL_KEY, 10, False),
        (DownloadScope.UNLOAD, _TOOL_KEY, 10, False),
        (DownloadScope.UNLOAD_ALL, _TOOL_KEY, 10, False),
        # Not commissioned securely, or without a Group Key Table (a coupler).
        (DownloadScope.FULL, None, 10, False),
        (DownloadScope.FULL, _TOOL_KEY, 0, False),
    ],
)
async def test_the_keys_go_with_the_last_secured_group_address(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    tool_key: bytes | None,
    entries: int,
    emptied: bool,
    p2p_entries: int,
) -> None:
    """The device would go on securing a group object whose partners now send in the clear."""
    download = importlib.import_module("xknxeditor.download.download")
    monkeypatch.setattr(
        download, "_resolve_procedure", lambda *_args: [LdCtrlRestart()]
    )
    application = _application()
    program = cast("SimpleNamespace", application.program)
    program.max_security_group_key_table_entries = entries
    program.max_security_p2_pkey_table_entries = p2p_entries
    image = DownloadImage(segments=(), properties=())
    controls = download._resolve_controls(
        application,
        None,
        image,
        scope,
        security=DeviceSecurity(IndividualAddress("1.1.5"), _TOOL_KEY),
        tool_key=tool_key,
    )
    device = _SecurityDevice()
    runner = LoadProcedureRunner(
        application,
        image,
        connection_manager=_Manager(device, _TOOL_KEY),
        max_apdu_length=50,
        controls=controls,
        object_types=device.object_types,
        scope=scope,
    )
    await runner.run()
    cleared = {w[1] for w in device.writes if w[2] == 0 and w[4] == bytes(2)}
    tables = {53, 54, 61} | ({52} if p2p_entries else set())
    assert cleared == (tables if emptied else set())
    # Loaded again, else it would have no secured communication at all.
    assert device.load_states.get(7) == (LoadState.LOADED if emptied else None)
    assert device.restarted


def test_routing_control_on_both_sides() -> None:
    from xknxeditor.download.secure_config import routing_control_controls
    from xknxeditor.namespaces.intermediate import LdCtrlWriteProp

    controls = routing_control_controls(block=True)
    writes = [
        (c.obj_type, c.occurrence, c.prop_id, c.inline_data)
        for c in controls
        if isinstance(c, LdCtrlWriteProp)
    ]
    assert writes == [
        (6, 0, 80, b"\x00"),
        (6, 0, 82, b"\x00"),
        (6, 1, 80, b"\x00"),
        (6, 1, 82, b"\x00"),
    ]
    assert {
        c.inline_data
        for c in routing_control_controls(block=False)
        if isinstance(c, LdCtrlWriteProp)
    } == {b"\x01"}
