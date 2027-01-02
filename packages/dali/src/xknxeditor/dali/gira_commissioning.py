"""Read-only bus scan, chunked property table I/O, and ``PID 209`` commissioning for Gira/Insta DALI."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import asynccontextmanager, nullcontext
from typing import Any

from xknx.exceptions import ManagementConnectionTimeout

from xknxeditor.dali.connection import (
    DaliCommissioningError,
    Programmer,
    read_property_table,
)
from xknxeditor.dali.gira_codecs import (
    decode_control_devices,
    decode_ecgs,
    decode_long_addresses,
    decode_project_id,
    encode_project_id,
    groups_with_ecg_of,
    misplaced_ecgs,
)
from xknxeditor.dali.gira_model import (
    DEVICE_TYPES_ENTRY_BYTES,
    GROUP_BITMAP_BYTES,
    LONG_ADDRESS_BYTES,
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    MAX_GROUPS_PER_LINE,
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    PID_COMMISSIONING,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_CONTROL_DEVICE_INSTANCE_SUBINFO,
    PID_CONTROL_DEVICE_INSTANCE_TYPES,
    PID_DEVICETYPES,
    PID_DEVICETYPES_SUBINFO,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    PROJECT_ID_LENGTH,
    UNASSIGNED_LONG_ADDRESS,
    UNUSED_TYPE_BYTE,
    GiraCommissioningCommand,
    GiraCommissioningState,
    GiraDaliBusLine,
    GiraDaliProgrammer,
    GiraFunctionState,
    GiraLockState,
    GiraProjectId,
    GiraSearchFlag,
    GiraSearchResult,
    object_index_for_line,
    validate_short_address,
)

_LOG = logging.getLogger(__name__)

# A_PropertyValue_Read/Write encode the element count in 4 bits (max 15 elements per telegram).
_MAX_PROPERTY_ELEMENTS = 15
# Live gateways cap A_PropertyValue_Read/Write payloads at 50 data octets (55-octet APDU).
_MAX_PROPERTY_PAYLOAD = 50


async def read_table(
    programmer: Programmer,
    object_index: int,
    property_id: int,
    element_size: int,
    count: int,
    *,
    start_index: int = 1,
) -> bytes:
    """Read ``count`` elements of ``element_size`` bytes within the gateway's 55-octet APDU limit."""
    return await read_property_table(
        programmer,
        object_index,
        property_id,
        element_size,
        count,
        start_index=start_index,
        max_payload=_MAX_PROPERTY_PAYLOAD,
        label="Gira property",
    )


async def write_table(
    programmer: GiraDaliProgrammer,
    object_index: int,
    property_id: int,
    element_size: int,
    data: bytes,
    *,
    start_index: int = 1,
    verify: bool = True,
) -> None:
    """Write ``data`` as ``element_size``-byte elements within the gateway's 55-octet APDU limit."""
    if element_size < 1 or start_index < 1 or not data or len(data) % element_size:
        raise ValueError("Invalid Gira property write dimensions")
    limit = min(
        _MAX_PROPERTY_ELEMENTS,
        programmer.property_chunk_size(element_size),
        max(1, _MAX_PROPERTY_PAYLOAD // element_size),
    )
    if limit < 1 or element_size > _MAX_PROPERTY_PAYLOAD:
        raise ValueError("Gira property element does not fit the APDU")

    total_elements = len(data) // element_size
    written = 0
    while written < total_elements:
        chunk_count = min(total_elements - written, limit)
        offset = written * element_size
        chunk = data[offset : offset + chunk_count * element_size]
        resp = await programmer.write_property(
            object_index,
            property_id,
            chunk,
            count=chunk_count,
            start_index=start_index + written,
            verify=verify,
        )
        if resp and len(resp) != len(chunk):
            raise DaliCommissioningError(
                f"Write to Gira property {object_index}/{property_id} "
                f"at element {start_index + written} returned {len(resp)} bytes, "
                f"expected {len(chunk)}"
            )
        written += chunk_count


async def read_long_addresses(
    programmer: Programmer, line: int = 0, *, include_sensors: bool = True
) -> frozenset[int]:
    """The long addresses of the ECGs (and sensors) the gateway knows on one DALI line.
    Strictly read-only, and much shorter than a scan."""
    odx = object_index_for_line(line)
    tables = [(PID_EVG_ADDRESSES, MAX_ECG_PER_LINE)]
    if include_sensors:
        tables.append((PID_CONTROL_DEVICE_ADDRESSES, MAX_CONTROL_DEVICES_PER_LINE))
    found: set[int] = set()
    for property_id, count in tables:
        raw = await read_table(programmer, odx, property_id, LONG_ADDRESS_BYTES, count)
        found.update(decode_long_addresses(raw))
    return frozenset(found - {UNASSIGNED_LONG_ADDRESS})


async def scan_gira_dali(
    programmer: Programmer,
    line: int = 0,
    *,
    include_sensors: bool = True,
) -> GiraDaliBusLine:
    """Perform a strictly read-only bus scan of one Gira/Insta DALI line (``line`` 0 or 1).

    Reads only property tables on interface object ``11 + line`` via ``A_PropertyValue_Read``
    and never triggers bus discovery, addressing, or commissioning writes.
    """
    odx = object_index_for_line(line)

    comm_raw = await read_table(programmer, odx, PID_COMMISSIONING, 4, 1)
    commissioning = GiraCommissioningState(
        command=comm_raw[0],
        arg1=comm_raw[1],
        arg2=comm_raw[2],
        state=comm_raw[3],
        raw=comm_raw,
    )
    project_id_raw = await read_table(programmer, odx, PID_PROJECT_DEVICE_ID, 6, 1)
    project_id = decode_project_id(project_id_raw)
    long_addresses_raw = await read_table(
        programmer, odx, PID_EVG_ADDRESSES, LONG_ADDRESS_BYTES, MAX_ECG_PER_LINE
    )
    groups_raw = await read_table(
        programmer,
        odx,
        PID_EVG_GROUP_ASSIGNMENTS,
        GROUP_BITMAP_BYTES,
        MAX_GROUPS_PER_LINE,
    )
    device_types_raw = await read_table(
        programmer, odx, PID_DEVICETYPES, DEVICE_TYPES_ENTRY_BYTES, MAX_ECG_PER_LINE
    )
    device_subinfo_raw = await read_table(
        programmer,
        odx,
        PID_DEVICETYPES_SUBINFO,
        DEVICE_TYPES_ENTRY_BYTES,
        MAX_ECG_PER_LINE,
    )

    control_addresses_raw = b""
    control_instance_types_raw = b""
    control_instance_subinfo_raw = b""
    if include_sensors:
        control_addresses_raw = await read_table(
            programmer,
            odx,
            PID_CONTROL_DEVICE_ADDRESSES,
            LONG_ADDRESS_BYTES,
            MAX_CONTROL_DEVICES_PER_LINE,
        )
        ctrl_addrs = decode_long_addresses(control_addresses_raw)
        inst_types_buf = bytearray(
            [UNUSED_TYPE_BYTE]
            * (MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE)
        )
        inst_sub_buf = bytearray(
            MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2
        )
        for slot, addr in enumerate(ctrl_addrs):
            if addr == UNASSIGNED_LONG_ADDRESS:
                continue
            inst_start = slot * MAX_INSTANCES_PER_CONTROL_DEVICE + 1
            slot_types = await read_table(
                programmer,
                odx,
                PID_CONTROL_DEVICE_INSTANCE_TYPES,
                1,
                MAX_INSTANCES_PER_CONTROL_DEVICE,
                start_index=inst_start,
            )
            slot_sub = await read_table(
                programmer,
                odx,
                PID_CONTROL_DEVICE_INSTANCE_SUBINFO,
                2,
                MAX_INSTANCES_PER_CONTROL_DEVICE,
                start_index=inst_start,
            )
            t_off = slot * MAX_INSTANCES_PER_CONTROL_DEVICE
            inst_types_buf[t_off : t_off + MAX_INSTANCES_PER_CONTROL_DEVICE] = (
                slot_types
            )
            s_off = t_off * 2
            inst_sub_buf[s_off : s_off + MAX_INSTANCES_PER_CONTROL_DEVICE * 2] = (
                slot_sub
            )
        control_instance_types_raw = bytes(inst_types_buf)
        control_instance_subinfo_raw = bytes(inst_sub_buf)

    ecgs, groups = decode_ecgs(
        long_addresses_raw,
        groups_raw,
        device_types_raw,
        device_subinfo_raw,
    )
    control_devices = decode_control_devices(
        control_addresses_raw,
        control_instance_types_raw,
        control_instance_subinfo_raw,
    )
    return GiraDaliBusLine(
        line=line,
        object_index=odx,
        commissioning=commissioning,
        project_id=project_id,
        long_addresses_raw=long_addresses_raw,
        groups_raw=groups_raw,
        device_types_raw=device_types_raw,
        device_subinfo_raw=device_subinfo_raw,
        control_addresses_raw=control_addresses_raw,
        control_instance_types_raw=control_instance_types_raw,
        control_instance_subinfo_raw=control_instance_subinfo_raw,
        ecgs=ecgs,
        groups=groups,
        control_devices=control_devices,
    )


async def read_commissioning_state(
    programmer: Programmer,
    *,
    line: int = 0,
) -> GiraCommissioningState:
    """Read and decode the 4-byte ``PID 209`` commissioning state for ``line``."""
    odx = object_index_for_line(line)
    raw = await read_table(programmer, odx, PID_COMMISSIONING, 4, 1)
    return GiraCommissioningState(
        command=raw[0],
        arg1=raw[1],
        arg2=raw[2],
        state=raw[3],
        raw=raw,
    )


async def _write_commissioning(
    programmer: GiraDaliProgrammer,
    object_index: int,
    payload: bytes,
    *,
    resend: bool = True,
) -> GiraCommissioningState:
    """Write a 4-byte ``PID 209`` command without echo verification and decode the response.

    The gateway immediately transitions the ``PID 209`` state byte in its
    ``A_PropertyValue_Response`` (for example ``06000001`` -> ``06000003`` ``REQUESTING``),
    so exact write-echo verification must be disabled while still requiring a 4-byte reply.
    """
    if len(payload) != 4:
        raise ValueError(f"Commissioning payload must be 4 bytes, got {len(payload)}")
    resp = await programmer.write_property(
        object_index,
        PID_COMMISSIONING,
        payload,
        count=1,
        start_index=1,
        verify=False,
        resend=resend,
    )
    if len(resp) != 4:
        raise DaliCommissioningError(
            f"Write to Gira commissioning register {object_index}/{PID_COMMISSIONING} "
            f"returned {len(resp)} bytes, expected 4"
        )
    return GiraCommissioningState(
        command=resp[0],
        arg1=resp[1],
        arg2=resp[2],
        state=resp[3],
        raw=resp,
    )


async def _release_lock(
    programmer: GiraDaliProgrammer,
    odx: int,
    *,
    line: int,
    timeout: float,
    poll_interval: float,
) -> None:
    """Release the commissioning lock and wait until the gateway shows it as free."""
    loop = asyncio.get_running_loop()
    await _write_commissioning(
        programmer,
        odx,
        bytes((int(GiraCommissioningCommand.LOCK), 0, 0, 0)),
    )
    deadline = loop.time() + timeout
    while True:
        st = await read_commissioning_state(programmer, line=line)
        if (
            st.command == GiraCommissioningCommand.LOCK
            and st.state == GiraLockState.FREE
        ) or st.command == GiraCommissioningCommand.IDLE:
            break
        if (
            st.command == GiraCommissioningCommand.LOCK
            and st.state == GiraLockState.ERROR
        ):
            raise DaliCommissioningError(
                f"Gira DALI line {line} failed releasing commissioning lock"
            )
        if loop.time() >= deadline:
            raise DaliCommissioningError(
                f"Timed out releasing Gira DALI line {line} commissioning lock"
            )
        await asyncio.sleep(poll_interval)


_LOCK_LEFT = "gira_line_may_be_locked"


def line_may_be_locked(error: BaseException) -> bool:
    """Whether ``error``, raised by a commissioning command, left the line possibly locked: the
    lock could not be released, or not for certain. ``error`` is what ended the command first, or
    was raised from that."""
    return getattr(error, _LOCK_LEFT, False) or (
        error.__cause__ is not None and line_may_be_locked(error.__cause__)
    )


async def _finish(work: Coroutine[Any, Any, None], failed: str) -> None:
    """Run the release ``work`` to its end also when canceled meanwhile, and pass the cancel on
    after it. An error of ``work`` is logged as ``failed`` then, and noted at the cancel."""
    task = asyncio.ensure_future(work)
    canceled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            canceled = exc
    if canceled is None:
        task.result()
        return
    if not task.cancelled() and (error := task.exception()) is not None:
        _LOG.warning(failed, exc_info=error)
        setattr(canceled, _LOCK_LEFT, True)
    raise canceled


@asynccontextmanager
async def commissioning_lock(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    timeout: float = 10.0,
    poll_interval: float = 0.1,
) -> AsyncGenerator[None]:
    """Acquire and release the gateway ``PID 209`` commissioning lock for ``line``.

    What is raised when the release fails is still the first error, see
    :func:`line_may_be_locked`."""
    odx = object_index_for_line(line)
    loop = asyncio.get_running_loop()
    first_error: BaseException | None = None
    try:
        await _write_commissioning(
            programmer,
            odx,
            bytes((int(GiraCommissioningCommand.LOCK), 0, 0, 1)),
        )
        deadline = loop.time() + timeout
        while True:
            st = await read_commissioning_state(programmer, line=line)
            if st.command == GiraCommissioningCommand.LOCK:
                if st.state == GiraLockState.ACTIVE:
                    break
                if st.state == GiraLockState.ERROR:
                    raise DaliCommissioningError(
                        f"Gira DALI line {line} rejected commissioning lock request"
                    )
            if loop.time() >= deadline:
                raise DaliCommissioningError(
                    f"Timed out acquiring Gira DALI line {line} commissioning lock"
                )
            await asyncio.sleep(poll_interval)
        yield
    except BaseException as exc:
        first_error = exc
        raise
    finally:
        try:
            # A cancel during the release (a second one, or one right at the end) must not leave
            # the line locked.
            await _finish(
                _release_lock(
                    programmer,
                    odx,
                    line=line,
                    timeout=timeout,
                    poll_interval=poll_interval,
                ),
                f"Failed to release Gira DALI line {line} commissioning lock after a cancel",
            )
        except Exception as exc:
            setattr(first_error or exc, _LOCK_LEFT, True)
            if first_error is None:
                raise
            _LOG.warning(
                "Failed to release Gira DALI line %d commissioning lock during cleanup",
                line,
                exc_info=True,
            )


async def _run_commissioning_command(
    programmer: GiraDaliProgrammer,
    object_index: int,
    payload: bytes,
    *,
    timeout: float,
    poll_interval: float = 0.2,
    check_ff_error: bool = False,
) -> GiraCommissioningState:
    """Write a 4-byte ``PID 209`` command and poll until that command completes or fails.

    The command is sent once, as a second one would start a search or a reset again. When its
    answer got lost, the register tells whether the gateway took it: before, it holds the lock or
    another command, as none is sent twice under one lock."""
    expected_cmd = payload[0]
    try:
        answer = await _write_commissioning(
            programmer, object_index, payload, resend=False
        )
        saw_command = answer.command == expected_cmd
    except ManagementConnectionTimeout:
        raw = await read_table(programmer, object_index, PID_COMMISSIONING, 4, 1)
        if raw[0] != expected_cmd:
            raise
        saw_command = True
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        raw = await read_table(programmer, object_index, PID_COMMISSIONING, 4, 1)
        state_obj = GiraCommissioningState(
            command=raw[0],
            arg1=raw[1],
            arg2=raw[2],
            state=raw[3],
            raw=raw,
        )
        if state_obj.command == expected_cmd:
            saw_command = True
            if check_ff_error and (
                state_obj.state == 0xFF
                or state_obj.arg2 == 0xFF
                or (state_obj.arg1 == 0xFF and payload[1] != 0xFF)
            ):
                raise DaliCommissioningError(
                    f"Gira commissioning command {expected_cmd} failed with 0xFF sentinel: {raw.hex()}"
                )
            if state_obj.state == GiraFunctionState.ERROR:
                raise DaliCommissioningError(
                    f"Gira commissioning command {expected_cmd} failed with ERROR state: {raw.hex()}"
                )
            if state_obj.state == GiraFunctionState.COMPLETE:
                return state_obj
            if state_obj.state != GiraFunctionState.ACTIVE:
                raise DaliCommissioningError(
                    f"Gira commissioning command {expected_cmd} failed with unknown state: {raw.hex()}"
                )
        elif saw_command and state_obj.command == GiraCommissioningCommand.IDLE:
            return state_obj
        if loop.time() >= deadline:
            raise DaliCommissioningError(
                f"Gira commissioning command {expected_cmd} timed out after {timeout:.1f}s"
            )
        await asyncio.sleep(poll_interval)


def _lock_ctx(
    programmer: GiraDaliProgrammer,
    *,
    line: int,
    acquire_lock: bool,
    poll_interval: float,
) -> Any:
    if acquire_lock:
        return commissioning_lock(programmer, line=line, poll_interval=poll_interval)
    return nullcontext()


def _search_result(line: int, state: GiraCommissioningState) -> GiraSearchResult:
    """The result of a search. A register that is idle again holds no numbers of it."""
    if state.command == GiraCommissioningCommand.IDLE:
        return GiraSearchResult(line, None, None, None, state.raw)
    return GiraSearchResult(
        line=line,
        total_found=state.arg1,
        new_found=state.arg2,
        state=GiraFunctionState(state.state),
        raw=state.raw,
    )


async def search_evgs(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    partial: bool = False,
    compatibility: bool = False,
    adapt_brightness: bool = False,
    timeout: float = 180.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraSearchResult:
    """Trigger EVG discovery on ``line`` via ``PID 209`` command ``1``."""
    odx = object_index_for_line(line)
    flags = (
        (GiraSearchFlag.COMPATIBILITY if compatibility else 0)
        | (GiraSearchFlag.PARTIAL if partial else 0)
        | (GiraSearchFlag.ADAPT_BRIGHTNESS if adapt_brightness else 0)
    )
    payload = bytes((int(GiraCommissioningCommand.SEARCH_DALI_EVGS), int(flags), 0, 0))
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        st = await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
            check_ff_error=True,
        )
    return _search_result(line, st)


async def delete_group_assignments(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    timeout: float = 60.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraCommissioningState:
    """Delete all DALI group assignments on ``line`` via ``PID 209`` command ``2``."""
    odx = object_index_for_line(line)
    payload = bytes((int(GiraCommissioningCommand.DELETE_GROUP_ASSIGNMENTS), 0, 0, 0))
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        return await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
            check_ff_error=True,
        )


async def update_group_assignments(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    short_address: int | None = None,
    timeout: float = 60.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraCommissioningState:
    """Push ``PID 211`` group assignments to one or all EVGs via ``PID 209`` command ``3``."""
    odx = object_index_for_line(line)
    evg_no = 255 if short_address is None else validate_short_address(short_address)
    payload = bytes(
        (int(GiraCommissioningCommand.UPDATE_GROUP_ASSIGNMENTS), evg_no, 0, 0)
    )
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        return await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
            check_ff_error=True,
        )


async def update_short_addresses(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    short_address: int | None = None,
    compatibility: bool = False,
    timeout: float = 120.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraCommissioningState:
    """Push ``PID 210`` short addresses to one or all EVGs via ``PID 209`` command ``4``."""
    odx = object_index_for_line(line)
    evg_no = 255 if short_address is None else validate_short_address(short_address)
    payload = bytes(
        (
            int(GiraCommissioningCommand.UPDATE_SHORT_ADDRESSES),
            evg_no,
            int(bool(compatibility)),
            0,
        )
    )
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        return await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
            check_ff_error=True,
        )


async def reset_evgs(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    timeout: float = 120.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraCommissioningState:
    """Factory-reset all EVGs on ``line`` via ``PID 209`` command ``5``."""
    odx = object_index_for_line(line)
    payload = bytes((int(GiraCommissioningCommand.RESET_DALI_EVGS), 0, 0, 0))
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        return await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
        )


async def search_control_devices(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    partial: bool = False,
    timeout: float = 180.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraSearchResult:
    """Trigger DALI-2 control-device discovery on ``line`` via ``PID 209`` command ``9``."""
    odx = object_index_for_line(line)
    payload = bytes(
        (
            int(GiraCommissioningCommand.SEARCH_DALI_CONTROL_DEVICES),
            int(bool(partial)),
            0,
            0,
        )
    )
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        st = await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    return _search_result(line, st)


async def reset_control_devices(
    programmer: GiraDaliProgrammer,
    *,
    line: int = 0,
    timeout: float = 120.0,
    acquire_lock: bool = True,
    poll_interval: float = 0.2,
) -> GiraCommissioningState:
    """Reset DALI-2 control devices on ``line`` via ``PID 209`` command ``11``."""
    odx = object_index_for_line(line)
    payload = bytes((int(GiraCommissioningCommand.RESET_DALI_CONTROL_DEVICES), 0, 0, 0))
    async with _lock_ctx(
        programmer, line=line, acquire_lock=acquire_lock, poll_interval=poll_interval
    ):
        return await _run_commissioning_command(
            programmer,
            odx,
            payload,
            timeout=timeout,
            poll_interval=poll_interval,
        )


async def write_evg_addresses(
    programmer: GiraDaliProgrammer,
    long_addresses_raw: bytes,
    *,
    line: int = 0,
) -> None:
    """Write the 192-byte ``PID 210`` (``EVG_ADDRESSES``) table to ``line``."""
    odx = object_index_for_line(line)
    expected = MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    if len(long_addresses_raw) != expected:
        raise ValueError(
            f"Expected {expected} bytes for EVG_ADDRESSES, got {len(long_addresses_raw)}"
        )
    await write_table(
        programmer, odx, PID_EVG_ADDRESSES, LONG_ADDRESS_BYTES, long_addresses_raw
    )


async def write_group_assignments(
    programmer: GiraDaliProgrammer,
    groups_raw: bytes,
    *,
    line: int = 0,
) -> None:
    """Write the 256-byte ``PID 211`` (``EVG_GROUPASSIGNMENTS``) table to ``line``."""
    odx = object_index_for_line(line)
    expected = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(groups_raw) != expected:
        raise ValueError(
            f"Expected {expected} bytes for EVG_GROUPASSIGNMENTS, got {len(groups_raw)}"
        )
    await write_table(
        programmer, odx, PID_EVG_GROUP_ASSIGNMENTS, GROUP_BITMAP_BYTES, groups_raw
    )


async def write_project_id(
    programmer: GiraDaliProgrammer,
    project_id: GiraProjectId | bytes,
    *,
    line: int = 0,
) -> None:
    """Write the 6-byte ``PID 212`` (``PROJECT_DEVICE_ID``) timestamp to ``line``."""
    odx = object_index_for_line(line)
    raw = encode_project_id(project_id)
    await write_table(programmer, odx, PID_PROJECT_DEVICE_ID, PROJECT_ID_LENGTH, raw)


class GiraMisplacedEcgsError(DaliCommissioningError):
    """Groups were not written, as the gateway would give them to other ECGs than the project:
    it has the ECGs ``moved`` at other short addresses, and does not know the ECGs ``unknown``.
    Both are the short addresses in the project."""

    def __init__(self, moved: tuple[int, ...], unknown: tuple[int, ...]) -> None:
        super().__init__(
            f"ECGs at other short addresses in the gateway: {moved}, not known: {unknown}"
        )
        self.moved = moved
        self.unknown = unknown


async def program_group_assignments(
    programmer: GiraDaliProgrammer,
    groups_raw: bytes,
    *,
    long_addresses_raw: bytes,
    line: int = 0,
    project_id: GiraProjectId | None = None,
    short_address: int | None = None,
    include_sensors: bool = False,
    timeout: float = 60.0,
    poll_interval: float = 0.2,
    on_write: Callable[[], object] = lambda: None,
) -> GiraDaliBusLine:
    """Write ``PID 211``, apply group assignments on the DALI bus, optionally stamp ``PID 212``, and rescan.

    The groups are by short address, so nothing is written (:class:`GiraMisplacedEcgsError`)
    when the gateway has other ECGs there than ``long_addresses_raw``, which the groups were
    made for. ``on_write`` is called before the first write otherwise. With ``short_address``,
    the gateway keeps the groups of all other ECGs."""
    odx = object_index_for_line(line)
    expected_groups = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(groups_raw) != expected_groups:
        raise ValueError(
            f"Expected {expected_groups} bytes for EVG_GROUPASSIGNMENTS, got {len(groups_raw)}"
        )
    expected_addrs = MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    if len(long_addresses_raw) != expected_addrs:
        raise ValueError(
            f"Expected {expected_addrs} bytes for EVG_ADDRESSES, got {len(long_addresses_raw)}"
        )
    if short_address is not None:
        validate_short_address(short_address)

    async with commissioning_lock(programmer, line=line, poll_interval=poll_interval):
        moved, unknown = misplaced_ecgs(
            await read_table(
                programmer, odx, PID_EVG_ADDRESSES, LONG_ADDRESS_BYTES, MAX_ECG_PER_LINE
            ),
            long_addresses_raw,
            groups_raw,
            short_address=short_address,
        )
        if moved or unknown:
            raise GiraMisplacedEcgsError(moved, unknown)
        if short_address is not None:
            held = await read_table(
                programmer,
                odx,
                PID_EVG_GROUP_ASSIGNMENTS,
                GROUP_BITMAP_BYTES,
                MAX_GROUPS_PER_LINE,
            )
            groups_raw = groups_with_ecg_of(held, groups_raw, short_address)
        on_write()
        await write_group_assignments(programmer, groups_raw, line=line)
        await update_group_assignments(
            programmer,
            line=line,
            short_address=short_address,
            timeout=timeout,
            acquire_lock=False,
            poll_interval=poll_interval,
        )
        if project_id is not None:
            await write_project_id(programmer, project_id, line=line)

    return await scan_gira_dali(programmer, line=line, include_sensors=include_sensors)


async def program_short_addresses(
    programmer: GiraDaliProgrammer,
    long_addresses_raw: bytes,
    *,
    line: int = 0,
    groups_raw: bytes | None = None,
    project_id: GiraProjectId | None = None,
    compatibility: bool = False,
    include_sensors: bool = False,
    timeout: float = 120.0,
    poll_interval: float = 0.2,
) -> GiraDaliBusLine:
    """Write ``PID 210``, apply short addresses (and optional ``PID 211`` groups), optionally stamp ``PID 212``, and rescan."""
    object_index_for_line(line)
    expected_addrs = MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    if len(long_addresses_raw) != expected_addrs:
        raise ValueError(
            f"Expected {expected_addrs} bytes for EVG_ADDRESSES, got {len(long_addresses_raw)}"
        )
    if groups_raw is not None:
        expected_groups = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
        if len(groups_raw) != expected_groups:
            raise ValueError(
                f"Expected {expected_groups} bytes for EVG_GROUPASSIGNMENTS, got {len(groups_raw)}"
            )

    async with commissioning_lock(programmer, line=line, poll_interval=poll_interval):
        await write_evg_addresses(programmer, long_addresses_raw, line=line)
        await update_short_addresses(
            programmer,
            line=line,
            compatibility=compatibility,
            timeout=timeout,
            acquire_lock=False,
            poll_interval=poll_interval,
        )
        if groups_raw is not None:
            await write_group_assignments(programmer, groups_raw, line=line)
            await update_group_assignments(
                programmer,
                line=line,
                timeout=timeout,
                acquire_lock=False,
                poll_interval=poll_interval,
            )
        if project_id is not None:
            await write_project_id(programmer, project_id, line=line)

    return await scan_gira_dali(programmer, line=line, include_sensors=include_sensors)
