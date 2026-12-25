"""Tests for the Load Procedure interpreter."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram.apci import (
    FunctionPropertyCommand,
    FunctionPropertyStateRead,
    MemoryRead,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueWrite,
)

from xknxeditor.download.errors import (
    ConnectionNotTaken,
    DownloadError,
    FrameNotSent,
    ImageError,
    InsufficientApduLength,
    LoadStateError,
    PropertyAccessRejected,
    TooManyEntries,
    UnexpectedAnswer,
)
from xknxeditor.download.image import (
    DownloadImage,
    MemorySegment,
    PropertyValue,
    RelativeSegment,
)
from xknxeditor.download.load_state import (
    PID_LOAD_STATE_CONTROL,
    LoadEvent,
    LoadState,
    SegmentType,
    alloc_absolute_segment,
    alloc_task_segment,
    data_relative_allocation,
    load_complete,
    start_loading,
    unload,
)
from xknxeditor.download.master_reset import UNCONFIRMED_MASTER_RESET_COOLDOWN
from xknxeditor.download.merge import resolve_download_controls
from xknxeditor.download.procedure import (
    LoadProcedureRunner,
)
from xknxeditor.download.programmer import ApduRestriction, DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_base_t_on_error import LdCtrlBaseOnError
from xknxeditor.namespaces.intermediate.ld_ctrl_clear_lcfilter_table_t import (
    LdCtrlClearLcfilterTable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_declare_prop_desc_t import (
    LdCtrlDeclarePropDesc,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_error_cause_t import LdCtrlErrorCause
from xknxeditor.namespaces.intermediate.ld_ctrl_invoke_function_prop_t import (
    LdCtrlInvokeFunctionProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_image_mem_t import (
    LdCtrlLoadImageMem,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_map_error_t import LdCtrlMapError
from xknxeditor.namespaces.intermediate.ld_ctrl_master_reset_t import LdCtrlMasterReset
from xknxeditor.namespaces.intermediate.ld_ctrl_merge_t import LdCtrlMerge
from xknxeditor.namespaces.intermediate.ld_ctrl_read_function_prop_t import (
    LdCtrlReadFunctionProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.namespaces.intermediate.ld_ctrl_task_segment_t import LdCtrlTaskSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)

from .conftest import FakeDevice
from .test_group_communication import MAPPING, mask_fixture

if True:  # keep import used for typing without a runtime dependency cycle
    from xknxeditor.prod import Application

# Interface object type of the address table object used in the fixtures below.
_ADDRESS_TABLE_TYPE = 1


def _application(*controls: object) -> Application:
    """Wrap Load Controls into a minimal application stand-in."""
    procedure = LoadProceduresLoadProcedure(choice=list(controls))  # type: ignore[arg-type]
    load_procedures = LoadProcedures(load_procedure=[procedure])
    fake = SimpleNamespace(
        load_procedures=load_procedures,
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
        manufacturer_id="M-0072",
        program=SimpleNamespace(
            pei_type=1,
            application_number=1,
            application_version=1,
            mask_version="MV-07B0",
        ),
    )
    return cast("Application", fake)


def _device(object_types: dict[int, int] | None = None) -> FakeDevice:
    """System B test device matching ``_application``'s MV-07B0 mask."""
    types = (
        object_types
        if object_types is not None
        else {0: 0x0000, 1: _ADDRESS_TABLE_TYPE}
    )
    return FakeDevice(object_types=types, descriptor=0x07B0)


def _runner(
    application: Application, image: DownloadImage
) -> tuple[LoadProcedureRunner, FakeDevice]:
    device = _device()
    programmer = DeviceProgrammer(device)
    return LoadProcedureRunner(application, image, programmer), device


async def test_full_property_based_sequence() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=bytes(range(8))),),
        properties=(),
    )
    application = _application(
        LdCtrlConnect(),
        LdCtrlUnload(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlWriteMem(
            address=0x4000, size=8, verify=False, inline_data=bytes(range(8))
        ),
        LdCtrlLoadCompleted(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlRestart(),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(application, image)

    await runner.run()

    # the data was written to memory
    assert bytes(device.memory[0x4000 + i] for i in range(8)) == bytes(range(8))
    # the load state machine ended up loaded and the device restarted
    assert device.load_states[1] == LoadState.LOADED
    assert device.restarted
    assert runner.restarted


async def test_load_stays_loaded_after_start_loading() -> None:
    # Present DIMinBOX object 1 accepts START_LOADING but keeps reporting LOADED;
    # this is separate from the optional, absent object 5 MapError tolerance.
    class StaysLoadedDevice(FakeDevice):
        def _handle_property_write(self, payload: PropertyValueWrite) -> None:
            if (
                payload.object_index == 1
                and payload.property_id == PID_LOAD_STATE_CONTROL
                and payload.data == start_loading()
            ):
                return
            super()._handle_property_write(payload)

    device = StaysLoadedDevice(object_types={0: 0, 1: _ADDRESS_TABLE_TYPE})
    device.load_states[1] = LoadState.LOADED
    application = _application(
        LdCtrlLoad(lsm_idx=1),
        LdCtrlWriteMem(address=0x4000, size=2, inline_data=b"\x11\x22", verify=True),
        LdCtrlLoadCompleted(lsm_idx=1),
    )
    programmer = DeviceProgrammer(device)
    runner = LoadProcedureRunner(application, _empty_image(), programmer)

    await runner.run()

    assert await programmer.read_load_state(1) == LoadState.LOADED
    assert bytes(device.memory[0x4000 + i] for i in range(2)) == b"\x11\x22"
    assert [
        p.data[0]
        for p in device.sent
        if isinstance(p, PropertyValueWrite)
        and p.object_index == 1
        and p.property_id == PID_LOAD_STATE_CONTROL
    ] == [LoadEvent.START_LOADING, LoadEvent.LOAD_COMPLETE]
    # The only state read is our explicit check above: no 30-second poll loop.
    assert (
        sum(
            isinstance(p, PropertyValueRead) and p.property_id == PID_LOAD_STATE_CONTROL
            for p in device.sent
        )
        == 1
    )


async def test_load_image_mem_reads_without_writing() -> None:
    application = _application(LdCtrlLoadImageMem(address=0x4000, size=4))
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    # LoadImageMem reads device memory into the image; it must not write.
    assert 0x4000 not in device.memory
    assert any(isinstance(p, MemoryRead) and p.address == 0x4000 for p in device.sent)


async def test_state_mutated_stays_false_for_read_only_run() -> None:
    application = _application(
        LdCtrlConnect(),
        LdCtrlLoadImageMem(address=0x4000, size=4),
        LdCtrlDisconnect(),
    )
    runner, _ = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert runner.state_mutated is False


async def test_state_mutated_set_once_a_write_runs() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=bytes(range(8))),),
        properties=(),
    )
    application = _application(
        LdCtrlConnect(),
        LdCtrlUnload(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlWriteMem(
            address=0x4000, size=8, verify=False, inline_data=bytes(range(8))
        ),
        LdCtrlLoadCompleted(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlDisconnect(),
    )
    runner, _ = _runner(application, image)

    await runner.run()

    assert runner.state_mutated is True

    application = _application(
        LdCtrlConnect(),
        LdCtrlMasterReset(erase_code=4, channel_number=0),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    # The Master Reset went out with its erase code / channel and marked a restart.
    assert device.master_reset == (4, 0)
    assert device.restarted
    assert runner.restarted


async def test_master_reset_error_code_raises() -> None:
    application = _application(LdCtrlMasterReset(erase_code=4, channel_number=0))
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))
    device.master_reset_error_code = 0x02

    with pytest.raises(DownloadError, match="refused master reset"):
        await runner.run()


async def test_invoke_function_property_sends_command() -> None:
    application = _application(
        LdCtrlInvokeFunctionProp(obj_idx=1, prop_id=52, inline_data=bytes([0x01, 0x02]))
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert device.function_properties[(1, 52)] == bytes([0x01, 0x02])
    assert any(
        isinstance(p, FunctionPropertyCommand)
        and p.object_index == 1
        and p.property_id == 52
        for p in device.sent
    )


async def test_invoke_function_property_error_code_raises() -> None:
    application = _application(
        LdCtrlInvokeFunctionProp(obj_idx=1, prop_id=52, inline_data=b"\x01")
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))
    device.function_property_return_code = 0x03

    with pytest.raises(DownloadError, match="returned error code"):
        await runner.run()


async def test_read_function_property_reads_without_writing() -> None:
    application = _application(LdCtrlReadFunctionProp(obj_idx=1, prop_id=52))
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert (1, 52) not in device.function_properties
    assert any(
        isinstance(p, FunctionPropertyStateRead) and p.property_id == 52
        for p in device.sent
    )


async def test_declare_prop_desc_is_client_side_noop() -> None:
    # DeclarePropDesc only declares a property description to the client object
    # model; it must not send any telegram.
    application = _application(
        LdCtrlDeclarePropDesc(
            obj_idx=1,
            prop_id=52,
            prop_type=1,
            max_elements=1,
            read_access=0,
            write_access=0,
            writable=True,
        )
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert device.sent == []


async def test_write_mem_inline_data() -> None:
    application = _application(
        LdCtrlWriteMem(address=0x100, size=3, verify=False, inline_data=b"\x01\x02\x03")
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert bytes(device.memory[0x100 + i] for i in range(3)) == b"\x01\x02\x03"


async def test_write_mem_image_backed() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x500, data=b"\xde\xad\xbe\xef"),),
        properties=(),
    )
    application = _application(
        LdCtrlWriteMem(address=0x500, size=4, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)

    await runner.run()

    assert bytes(device.memory[0x500 + i] for i in range(4)) == b"\xde\xad\xbe\xef"


async def test_write_mem_inline_data_wins_over_a_parameter_in_the_image() -> None:
    # A converted BCU 1 product with a parameter (00) at RunError 010Dh: the procedure's
    # stop and start writes still write 00, then FF, and the application runs.
    data = bytes(range(0x20, 0x30))
    image = DownloadImage(
        segments=(MemorySegment(address=0x100, data=data[:13] + b"\x00" + data[14:]),),
        properties=(),
    )
    application = _application(
        LdCtrlWriteMem(address=0x10D, size=1, verify=False, inline_data=b"\x00"),
        LdCtrlWriteMem(address=0x104, size=9, verify=False),
        LdCtrlWriteMem(address=0x10E, size=2, verify=False),
        LdCtrlWriteMem(address=0x10D, size=1, verify=False, inline_data=b"\xff"),
    )
    runner, device = _runner(application, image)

    await runner.run()

    assert device.memory[0x10D] == 0xFF
    assert [
        p.data for p in device.sent if isinstance(p, MemoryWrite) and p.address == 0x10D
    ] == [b"\x00", b"\xff"]
    assert bytes(device.memory[a] for a in range(0x104, 0x10D)) == data[4:13]


async def test_write_rel_mem_uses_table_reference() -> None:
    application = _application(
        LdCtrlWriteRelMem(
            obj_type=3,
            occurrence=0,
            offset=4,
            size=2,
            verify=False,
            inline_data=b"\x11\x22",
        )
    )
    device = _device({0: 0x0000, 1: 3})
    device.table_references[1] = 0x4000
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )

    await runner.run()

    # written at table base (0x4000) + offset (4)
    assert bytes(device.memory[0x4004 + i] for i in range(2)) == b"\x11\x22"


async def test_write_prop_of_no_elements_writes_nothing() -> None:
    # A Busch-Jaeger 6128 procedure writes object 1 PID 53 with Count 0 and no data.
    write = LdCtrlWriteProp(
        obj_idx=1, prop_id=53, start_element=1, count=0, verify=False
    )
    image = DownloadImage(segments=(), properties=())
    runner, device = _runner(_application(write), image)
    await runner.run()
    assert not [p for p in device.sent if isinstance(p, PropertyValueWrite)]
    runner, device = _runner(_application(write), image)
    report = await runner.preflight()
    assert not report.properties


async def test_write_rel_mem_of_no_octets_writes_nothing() -> None:
    # An application without parameter memory (an ABB 2CDG 110 192) writes 0 octets to its
    # application object; there is no image data for that, and none is needed.
    write = LdCtrlWriteRelMem(obj_type=3, occurrence=0, offset=0, size=0, verify=True)
    device = _device({0: 0x0000, 1: 3})
    device.table_references[1] = 0x4000
    image = DownloadImage(segments=(), properties=())
    runner = LoadProcedureRunner(_application(write), image, DeviceProgrammer(device))
    await runner.run()
    assert device.memory == {}
    runner = LoadProcedureRunner(_application(write), image, DeviceProgrammer(device))
    report = await runner.preflight()
    assert not report.segments


async def test_write_rel_mem_without_image_data_writes_nothing() -> None:
    # An application without parameter memory whose procedure allocates four octets of its
    # application object and writes them: no image segment holds them, so nothing is
    # written and the allocation keeps its fill; the preview has nothing to compare.
    allocate = LdCtrlRelSegment(lsm_idx=4, size=4, mode=0, fill=0)
    write = LdCtrlWriteRelMem(obj_idx=4, offset=0, size=4, verify=True)
    image = DownloadImage(segments=(), properties=())
    device = _device({0: 0x0000, 4: 3})
    device.table_references[4] = 0x4000
    runner = LoadProcedureRunner(
        _application(allocate, write), image, DeviceProgrammer(device)
    )
    await runner.run()
    assert not [p for p in device.sent if isinstance(p, MemoryWrite)]
    runner = LoadProcedureRunner(
        _application(allocate, write), image, DeviceProgrammer(device)
    )
    report = await runner.preflight()
    assert not report.segments


@pytest.mark.parametrize("preview", [False, True])
async def test_a_router_object_without_its_filter_table_fails_before_any_write(
    preview: bool,
) -> None:
    # A coupler's procedure writes the filter table into its Router object; without one
    # for its address the download fails before it writes anything.
    app = _application(
        LdCtrlConnect(),
        LdCtrlWriteRelMem(obj_type=6, occurrence=0, offset=0, size=8192, verify=True),
        LdCtrlDisconnect(),
    )
    device = _device({0: 0x0000, 1: _ADDRESS_TABLE_TYPE, 2: 6})
    runner = LoadProcedureRunner(
        app, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    with pytest.raises(ImageError, match="coupler address"):
        await (runner.preflight() if preview else runner.run())
    assert not [p for p in device.sent if isinstance(p, MemoryWrite)]


async def test_write_rel_mem_image_backed_uses_relative_lookup() -> None:
    # The image mirrors a relative segment in its own relative address space
    # (base 0x0); the device write adds the table base read at run time. Only the
    # masked bytes are written, at base + their relative offset.
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x0,
                data=b"\x00\x00\xab\xcd",
                mask=b"\x00\x00\xff\xff",
            ),
        ),
        properties=(),
    )
    application = _application(
        LdCtrlWriteRelMem(
            obj_type=3,
            occurrence=0,
            offset=0,
            size=4,
            verify=False,
            inline_data=None,
        )
    )
    device = _device({0: 0x0000, 1: 3})
    device.table_references[1] = 0x3804
    runner = LoadProcedureRunner(application, image, DeviceProgrammer(device))

    await runner.run()

    # relative offsets 2..3 written at table base 0x3804 + 2
    assert bytes(device.memory[0x3806 + i] for i in range(2)) == b"\xab\xcd"
    assert 0x3804 not in device.memory and 0x3805 not in device.memory


async def test_write_rel_mem_relative_segment_by_object_type() -> None:
    # A System B group communication table: the image holds it as a relative
    # segment keyed by object type, and the write lands at the table base.
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(
            RelativeSegment(
                object_type=_ADDRESS_TABLE_TYPE,
                data=b"\x00\x02\x0b\x08",
                mask=b"\xff\xff\xff\xff",
            ),
        ),
    )
    application = _application(
        LdCtrlLoad(obj_type=1),
        LdCtrlRelSegment(obj_type=1, size=2, mode=0, fill=0),
        LdCtrlWriteRelMem(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            offset=0,
            size=4,
            verify=False,
            inline_data=None,
        ),
        LdCtrlLoadCompleted(obj_type=1),
    )
    device = _device({0: 0x0000, 1: _ADDRESS_TABLE_TYPE})
    device.table_references[1] = 0x3400
    runner = LoadProcedureRunner(application, image, DeviceProgrammer(device))

    await runner.run()

    assert bytes(device.memory[0x3400 + i] for i in range(4)) == b"\x00\x02\x0b\x08"


async def test_preflight_reads_a_smaller_loaded_table_as_far_as_it_goes() -> None:
    # The device holds a 4-octet address table and answers no read past it; the download
    # would allocate and write a 6-octet one.
    planned = b"\x00\x02\x0b\x08\x0b\x09"
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(
            RelativeSegment(
                object_type=_ADDRESS_TABLE_TYPE, data=planned, mask=b"\xff" * 6
            ),
        ),
    )
    application = _application(
        LdCtrlLoad(obj_type=1),
        LdCtrlRelSegment(obj_type=1, size=2, mode=0, fill=0),
        LdCtrlWriteRelMem(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            offset=0,
            size=0x100000,
            verify=False,
            inline_data=None,
        ),
        LdCtrlLoadCompleted(obj_type=1),
    )
    device = _device({0: 0x0000, 1: _ADDRESS_TABLE_TYPE})
    device.table_references[1] = 0x3400
    for i, octet in enumerate(b"\x00\x01\x0b\x08"):
        device.memory[0x3400 + i] = octet
    device.readable_end = 0x3404
    runner = LoadProcedureRunner(application, image, DeviceProgrammer(device))

    report = await runner.preflight()

    (diff,) = report.segments
    assert diff.address == 0x3400
    assert diff.current == b"\x00\x01\x0b\x08"
    assert diff.planned == planned
    assert [(r.start, r.length) for r in diff.changed_ranges] == [(1, 1), (4, 2)]


async def test_coupler_filter_table_clear_and_write_lands() -> None:
    # A coupler load procedure clears the filter table (function property 56 of the Router
    # object, type 6) then writes the table into the object's relative memory, at its table
    # base. After the clear only the octets that are not zero are written.
    router = 6
    table = bytes([0b1000_0001, 0x00, 0xFF])
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(RelativeSegment(object_type=router, data=table),),
    )
    application = _application(
        LdCtrlConnect(),
        LdCtrlClearLcfilterTable(use_function_prop=True),
        LdCtrlWriteRelMem(
            obj_type=router,
            occurrence=0,
            offset=0,
            size=len(table),
            verify=False,
            inline_data=None,
        ),
        LdCtrlDisconnect(),
    )
    # Router object (type 6) at interface object index 2; its table base is where the write lands.
    device = _device({0: 0x0000, 1: _ADDRESS_TABLE_TYPE, 2: router})
    device.table_references[2] = 0x5000
    runner = LoadProcedureRunner(application, image, DeviceProgrammer(device))

    await runner.run()

    assert [
        (p.object_index, p.property_id, p.data)
        for p in device.sent
        if isinstance(p, FunctionPropertyCommand)
    ] == [(2, 56, bytes((0, 1)))]
    assert (device.memory[0x5000], device.memory[0x5002]) == (0b1000_0001, 0xFF)
    assert 0x5001 not in device.memory


async def test_bcu1_lcslave_write_is_absolute_and_lcfilter_is_the_filter_table() -> (
    None
):
    from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
        LdCtrlMemAddrSpace,
    )

    # BCU1 coupler: MV-0900 writes LcSlave config (e.g. @270) with a flat absolute
    # A_Memory_Write, then the LcFilter table (@512) with the A_FilterTable services.
    table = bytes([0b1010_1010, 0x00, 0xFF])
    app = _application(
        LdCtrlConnect(),
        LdCtrlWriteMem(
            address=270,
            size=1,
            verify=False,
            inline_data=b"\x01",
            address_space=LdCtrlMemAddrSpace.LC_SLAVE,
        ),
        LdCtrlWriteMem(
            address=512,
            size=len(table),
            verify=False,
            inline_data=table,
            address_space=LdCtrlMemAddrSpace.LC_FILTER,
        ),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    await runner.run()
    assert device.memory[270] == 0x01
    # The filter table is no memory: it takes the A_FilterTable services.
    assert bytes(device.filter_table[512 + i] for i in range(len(table))) == table
    assert 512 not in device.memory


async def test_filter_table_field_feeds_systemb_and_bcu1() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
        LdCtrlMemAddrSpace,
    )

    table = bytes([0b0000_1111, 0xAA, 0x00, 0x55])
    # System B: WriteRelMem on the Router object (type 6) pulls the image's filter_table field.
    image = DownloadImage(segments=(), properties=(), filter_table=table)
    app = _application(
        LdCtrlConnect(),
        LdCtrlClearLcfilterTable(use_function_prop=True),
        LdCtrlWriteRelMem(
            obj_type=6,
            occurrence=0,
            offset=0,
            size=len(table),
            verify=False,
            inline_data=None,
        ),
        LdCtrlDisconnect(),
    )
    device = _device({0: 0x0000, 1: _ADDRESS_TABLE_TYPE, 2: 6})
    device.table_references[2] = 0x4200
    await LoadProcedureRunner(app, image, DeviceProgrammer(device)).run()
    # Cleared first: the octet that is zero is left as the clear made it.
    assert 0x4202 not in device.memory
    assert bytes(device.memory.get(0x4200 + i, 0) for i in range(len(table))) == table

    # BCU1: WriteMem in the LcFilter absolute space also pulls the filter_table field.
    app2 = _application(
        LdCtrlConnect(),
        LdCtrlWriteMem(
            address=512,
            size=len(table),
            verify=False,
            inline_data=None,
            address_space=LdCtrlMemAddrSpace.LC_FILTER,
        ),
        LdCtrlDisconnect(),
    )
    runner2, device2 = _runner(app2, image)
    await runner2.run()
    assert bytes(device2.filter_table[512 + i] for i in range(len(table))) == table


@pytest.mark.parametrize("preview", [False, True])
async def test_a_coupler_without_its_filter_table_fails_before_any_write(
    preview: bool,
) -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
        LdCtrlMemAddrSpace,
    )

    # A KNX IP router of mask MV-091A at a device address: the project computes no filter
    # table for it, and its procedure writes the configuration before the filter table.
    app = _application(
        LdCtrlConnect(),
        LdCtrlWriteMem(address=269, size=1, verify=False, inline_data=b"\xff"),
        LdCtrlWriteMem(
            address=512,
            size=8192,
            verify=False,
            inline_data=None,
            address_space=LdCtrlMemAddrSpace.LC_FILTER,
        ),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    with pytest.raises(ImageError, match="coupler address"):
        await (runner.preflight() if preview else runner.run())
    assert device.sent == []


async def test_a_merge_point_left_in_the_procedure_does_nothing() -> None:
    application = _application(
        LdCtrlConnect(), LdCtrlMerge(merge_id=100), LdCtrlDisconnect()
    )
    image = DownloadImage(segments=(), properties=())
    runner, device = _runner(application, image)
    await runner.run()
    assert device.memory == {}
    runner, device = _runner(application, image)
    report = await runner.preflight()
    assert not report.segments and not report.properties


async def test_clear_lcfilter_table_alone_is_noop() -> None:
    # The clear control on its own must run without touching the bus (no unsupported-control error).
    application = _application(
        LdCtrlConnect(),
        LdCtrlClearLcfilterTable(use_function_prop=False),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))
    await runner.run()
    assert device.memory == {}


def _compare_mem_ctrl(
    address: int, inline_data: bytes, *, mask: bytes | None = None, **extra: object
):
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_mem_t import (
        LdCtrlCompareMem,
    )
    from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
        LdCtrlMemAddrSpace,
    )

    return LdCtrlCompareMem(
        address=address,
        size=len(inline_data),
        inline_data=inline_data,
        mask=mask,
        address_space=LdCtrlMemAddrSpace.STANDARD,
        **extra,
    )


async def test_read_memory_backs_off_on_zero_length_reply() -> None:
    # BIM M112 / mask 0701 quirk: a too-large A_Memory_Read answers with an empty MemoryResponse
    # while smaller counts serve data. read_memory must shrink the block and retry, not abort with
    # "no memory response". (Covers Test/preflight, verify read-backs and Compare controls.)
    device = FakeDevice()
    device.memory_read_zero_above = 8
    for i in range(40):
        device.memory[0x4808 + i] = i & 0xFF
    programmer = DeviceProgrammer(device)
    data = await programmer.read_memory(0x4808, 40)
    assert data == bytes(i & 0xFF for i in range(40))


async def test_compare_mem_equality() -> None:
    from xknxeditor.download.errors import VerificationError

    # Equal -> pass.
    app = _application(
        LdCtrlConnect(), _compare_mem_ctrl(0x100, b"\x12\x34"), LdCtrlDisconnect()
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    device.memory[0x100], device.memory[0x101] = 0x12, 0x34
    await runner.run()

    # Different -> VerificationError.
    app2 = _application(
        LdCtrlConnect(), _compare_mem_ctrl(0x100, b"\x12\xff"), LdCtrlDisconnect()
    )
    runner2, device2 = _runner(app2, DownloadImage(segments=(), properties=()))
    device2.memory[0x100], device2.memory[0x101] = 0x12, 0x34
    with pytest.raises(VerificationError):
        await runner2.run()


async def test_compare_mem_mask() -> None:
    from xknxeditor.download.errors import VerificationError

    # Only the high nibble is compared: a difference in the masked-out low nibble still passes.
    app = _application(
        LdCtrlConnect(),
        _compare_mem_ctrl(0x100, b"\xff", mask=b"\xf0"),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    device.memory[0x100] = 0xF7  # high nibble matches expected 0xF*, low nibble differs
    await runner.run()

    # A difference in a masked (compared) bit fails.
    app2 = _application(
        LdCtrlConnect(),
        _compare_mem_ctrl(0x100, b"\xff", mask=b"\xf0"),
        LdCtrlDisconnect(),
    )
    runner2, device2 = _runner(app2, DownloadImage(segments=(), properties=()))
    device2.memory[0x100] = 0x7F  # high nibble 0x7 != expected 0xF
    with pytest.raises(VerificationError):
        await runner2.run()


async def test_compare_mem_range_rejected_upfront() -> None:
    from xknxeditor.download.errors import UnsupportedProcedureError

    # A Range on a memory compare is not implemented; it must be rejected in prevalidation
    # (before any bus access), not silently mis-verified.
    app = _application(
        LdCtrlConnect(),
        _compare_mem_ctrl(0x100, b"\x00", range="[1,5]"),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    device.memory[0x100] = 0x00
    with pytest.raises(UnsupportedProcedureError, match="Range"):
        await runner.run()
    assert device.memory.get(0x100) == 0x00  # untouched; rejected up front


async def test_write_prop_inline_data() -> None:
    application = _application(
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=0x33,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\xaa\xbb",
        )
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    writes = [p for p in device.sent if isinstance(p, PropertyValueWrite)]
    assert writes and writes[0].object_index == 5
    assert device.properties[(5, 0x33)] == b"\xaa\xbb"


async def test_write_prop_image_backed() -> None:
    image = DownloadImage(
        segments=(),
        properties=(
            PropertyValue(
                object_index=5, property_id=0x33, occurrence=0, data=b"\xca\xfe"
            ),
        ),
    )
    application = _application(
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=0x33,
            start_element=1,
            count=1,
            verify=False,
            inline_data=None,
        )
    )
    runner, device = _runner(application, image)

    await runner.run()

    assert device.properties[(5, 0x33)] == b"\xca\xfe"


# A description with no maximum (0) leaves the write unchecked.
@pytest.mark.parametrize(("capacity", "written"), [(2, False), (3, True), (0, True)])
async def test_write_past_a_described_capacity_is_refused_before_anything_is_written(
    capacity: int, written: bool
) -> None:
    image = DownloadImage(
        segments=(),
        properties=(PropertyValue(1, 53, 0, b"\x01\x02\x03", element_size=1),),
        capacity_properties=frozenset({(1, 53)}),
    )
    application = _application(
        LdCtrlUnload(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlWriteProp(
            obj_idx=1,
            prop_id=53,
            start_element=1,
            count=3,
            verify=False,
            inline_data=b"\x01\x02\x03",
        ),
    )
    runner, device = _runner(application, image)
    device.property_element_sizes[1, 53] = 1
    device.property_max_counts[1, 53] = capacity

    if written:
        await runner.run()
        assert device.properties[1, 53] == b"\x01\x02\x03"
        return
    with pytest.raises(TooManyEntries, match="at most 2 elements"):
        await runner.run()
    assert not any(isinstance(p, PropertyValueWrite) for p in device.sent)


@pytest.mark.parametrize(
    ("scope", "held"),
    [
        (DownloadScope.PARAMETERS, b"\xca\xfe"),
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, b"\xca\xfe"),
        (DownloadScope.GROUP_COMMUNICATION, b"\x12\x34"),
    ],
)
async def test_a_group_communication_download_writes_no_parameter_property(
    scope: DownloadScope, held: bytes
) -> None:
    """The parameters are applied only for a download that loads them: one of the group
    communication alone leaves a parameter property as the device holds it."""
    image = DownloadImage(
        segments=(),
        properties=(
            PropertyValue(
                object_index=5, property_id=0x33, occurrence=0, data=b"\xca\xfe"
            ),
        ),
    )
    control = LdCtrlWriteProp(
        obj_idx=5,
        prop_id=0x33,
        start_element=1,
        count=1,
        verify=False,
        inline_data=None,
    )
    device = _device()
    device.properties[(5, 0x33)] = b"\x12\x34"
    runner = LoadProcedureRunner(
        _application(control),
        image,
        DeviceProgrammer(device),
        controls=[control],
        scope=scope,
    )

    await runner.run()

    assert device.properties[(5, 0x33)] == held


@pytest.mark.parametrize(
    ("scope", "writes"),
    [
        (DownloadScope.PARAMETERS, [(0, b"\x00\x00"), (1, b"\xca\xfe")]),
        (DownloadScope.GROUP_COMMUNICATION, []),
    ],
)
async def test_a_group_communication_download_keeps_a_parameter_property_with_inline_data(
    scope: DownloadScope, writes: list[tuple[int, bytes]]
) -> None:
    """Inline data that fills the write is the base the parameters are laid over (a
    Siemens System B room unit writes its parameter properties with zeros as inline data):
    a download of the group communication alone writes neither, so the device keeps its
    parameters instead of getting the zeros."""
    image = DownloadImage(
        segments=(),
        properties=(
            PropertyValue(
                object_index=5, property_id=0x33, occurrence=0, data=b"\xca\xfe"
            ),
        ),
    )
    controls = [
        # Element 0 of the array: its number of elements, cleared first.
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=0x33,
            start_element=0,
            count=1,
            verify=False,
            inline_data=b"\x00\x00",
        ),
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=0x33,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\x00\x00",
        ),
    ]
    device = _device()
    device.properties[(5, 0x33)] = b"\x12\x34"
    runner = LoadProcedureRunner(
        _application(*controls),
        image,
        DeviceProgrammer(device),
        controls=controls,
        scope=scope,
    )

    await runner.run()

    assert [
        (p.start_index, p.data)
        for p in device.sent
        if isinstance(p, PropertyValueWrite) and p.property_id == 0x33
    ] == writes
    if not writes:
        assert device.properties[(5, 0x33)] == b"\x12\x34"


async def test_compare_prop_tolerates_trailing_padding() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    device = FakeDevice()
    device.properties[(0, 78)] = (
        b"\x00\x00\x00\x00\x02\x27"  # 6 bytes, as a real device reports
    )
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=78,
            start_element=1,
            count=1,
            inline_data=b"\x00\x00\x00\x00\x02\x27\x00\x00\x00\x00",  # padded to 10
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    await runner.run()  # must not raise: the 6 significant bytes match


async def test_compare_prop_detects_real_mismatch() -> None:
    from xknxeditor.download.errors import VerificationError
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    device = FakeDevice()
    device.properties[(0, 78)] = b"\x00\x00\x00\x00\x09\x99"
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=78,
            start_element=1,
            count=1,
            inline_data=b"\x00\x00\x00\x00\x02\x27",
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    with pytest.raises(VerificationError, match="compare failed"):
        await runner.run()


async def test_compare_prop_compares_the_elements_of_the_property_only() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    # A hardware type compare with 9 octets of inline data ("CM-46XX" and padding) for the
    # 6-octet PID 78: the octets past the property's element are not compared.
    device = FakeDevice()
    device.properties[(0, 78)] = b"CM-46X"
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=78,
            start_element=1,
            count=1,
            inline_data=b"CM-46XX\x00\x00",
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    await runner.run()


async def test_compare_prop_mask_ignores_unmarked_octets() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    device = FakeDevice()
    # application id: manufacturer 0x0002, app number 0xa062, version 0x14
    device.properties[(0, 13)] = b"\x00\x02\xa0\x62\x14"
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=13,
            start_element=1,
            count=1,
            inline_data=b"\x00\x00\xa0\x62\x00",
            mask=b"\x00\x00\xff\xff\x00",  # only the app-number octets matter
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    await runner.run()  # must not raise: manufacturer and version are masked out


async def test_compare_prop_takes_the_image_only_where_a_parameter_covers_it() -> None:
    from xknxeditor.download.errors import CompareMismatch
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    def run(covered: bytes | None) -> LoadProcedureRunner:
        # The hardware type: a parameter in the last octet selects the variant.
        image = DownloadImage(
            segments=(),
            properties=(
                PropertyValue(
                    object_index=0,
                    property_id=78,
                    occurrence=0,
                    data=b"\x00\x00\x00\x00\x00\x63",
                    covered=covered,
                ),
            ),
        )
        application = _application(
            LdCtrlCompareProp(
                obj_idx=0,
                prop_id=78,
                start_element=1,
                count=1,
                inline_data=b"\x00\x01\x00\x00\x00\x54",
            )
        )
        return LoadProcedureRunner(application, image, DeviceProgrammer(device))

    device = FakeDevice()
    device.properties[(0, 78)] = b"\x00\x01\x00\x00\x00\x63"
    # The parameter covers the last octet: it is checked, the others are the inline data.
    await run(b"\x00\x00\x00\x00\x00\xff").run()
    # Covering none of the octets, the inline data is checked as it is.
    with pytest.raises(CompareMismatch):
        await run(bytes(6)).run()
    # Without a mask the image is the property's data.
    device.properties[(0, 78)] = b"\x00\x00\x00\x00\x00\x63"
    await run(None).run()
    device.properties[(0, 78)] = b"\x00\x01\x00\x00\x00\x63"
    with pytest.raises(CompareMismatch):
        await run(None).run()


async def test_compare_prop_with_short_inline_data_compares_the_image() -> None:
    from xknxeditor.download.errors import CompareMismatch
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    def run(covered: bytes) -> LoadProcedureRunner:
        # A Gira 2029: six 6-octet elements of the hardware type with 7 octets of inline
        # data; the image holds one element.
        image = DownloadImage(
            segments=(),
            properties=(
                PropertyValue(
                    object_index=0,
                    property_id=78,
                    occurrence=0,
                    data=b"\x00\x00\x00\x20\x00\x03",
                    element_size=6,
                    covered=covered,
                ),
            ),
        )
        application = _application(
            LdCtrlCompareProp(
                obj_idx=0,
                prop_id=78,
                start_element=1,
                count=6,
                inline_data=b"\x00\x00\x00\x00\x20\x00\x03",
            )
        )
        return LoadProcedureRunner(application, image, DeviceProgrammer(device))

    device = FakeDevice()
    device.properties[(0, 78)] = b"\x00\x00\x00\x20\x00\x03"
    await run(b"\xff" * 6).run()
    reads = [p for p in device.sent if isinstance(p, PropertyValueRead)]
    assert [(p.start_index, p.count) for p in reads] == [(1, 1)]
    # Only the covered bits count.
    device.properties[(0, 78)] = b"\x11\x00\x00\x20\x00\x03"
    await run(b"\x00" + b"\xff" * 5).run()
    with pytest.raises(CompareMismatch):
        await run(b"\xff" * 6).run()
    # Nothing covered: nothing to compare.
    device.sent.clear()
    await run(bytes(6)).run()
    assert not [p for p in device.sent if isinstance(p, PropertyValueRead)]


async def test_compare_prop_mask_still_detects_marked_mismatch() -> None:
    from xknxeditor.download.errors import VerificationError
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    device = FakeDevice()
    device.properties[(0, 13)] = b"\x00\x02\xa0\x63\x14"  # app number differs
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=13,
            start_element=1,
            count=1,
            inline_data=b"\x00\x00\xa0\x62\x00",
            mask=b"\x00\x00\xff\xff\x00",
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    with pytest.raises(VerificationError, match="compare failed"):
        await runner.run()


async def test_abs_segment_writes_image_data_for_its_range() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=b"\x01\x02\x03\x04"),),
        properties=(),
    )
    application = _application(
        LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=0x4000,
            size=4,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, image)

    await runner.run()

    # segment allocated (LSM loading) and its image data written to memory
    assert device.load_states[1] == LoadState.LOADING
    assert bytes(device.memory[0x4000 + i] for i in range(4)) == b"\x01\x02\x03\x04"


async def test_abs_segment_without_image_only_allocates() -> None:
    application = _application(
        LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=0x9000,
            size=4,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert device.load_states[1] == LoadState.LOADING
    assert 0x9000 not in device.memory  # nothing written when image lacks the range


async def test_load_event_written_to_load_state_control() -> None:
    application = _application(LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0))
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    load_events = [
        p
        for p in device.sent
        if isinstance(p, PropertyValueWrite) and p.property_id == PID_LOAD_STATE_CONTROL
    ]
    assert load_events and load_events[0].data[0] == 0x01  # start loading


async def test_lsm_idx_addresses_object_directly() -> None:
    # For property based management LsmIdx is the interface object index.
    application = _application(LdCtrlLoad(lsm_idx=1, occurrence=0))
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert device.load_states[1] == LoadState.LOADING


async def test_connect_and_disconnect_are_noops() -> None:
    application = _application(LdCtrlConnect(), LdCtrlDisconnect())
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))

    await runner.run()

    assert device.sent == []


_ASSOCIATION_TABLE_TYPE = 2
_APPLICATION_TYPE = 3


def _scoped_application() -> Application:
    # group communication parts (address=1, association=2) and the application
    # part (3); automatic load controls follow their per-type rules.
    return _application(
        LdCtrlLoad(obj_type=1, occurrence=0),
        LdCtrlLoad(obj_type=_ASSOCIATION_TABLE_TYPE, occurrence=0),
        LdCtrlLoad(obj_type=_APPLICATION_TYPE, occurrence=0),
    )


def _scoped_device() -> FakeDevice:
    return FakeDevice(object_types={0: 0x0000, 1: 1, 2: 2, 3: 3})


async def test_auto_load_controls_in_parameter_scope() -> None:
    device = _scoped_device()
    runner = LoadProcedureRunner(
        _scoped_application(),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
        scope=DownloadScope.PARAMETERS,
    )
    await runner.run()
    assert set(device.load_states) == {3}


async def test_auto_load_controls_in_group_scope() -> None:
    device = _scoped_device()
    runner = LoadProcedureRunner(
        _scoped_application(),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
        scope=DownloadScope.GROUP_COMMUNICATION,
    )
    await runner.run()
    assert set(device.load_states) == {1, 2, 3}


class _GroupTableDevice(FakeDevice):
    allocated = True
    refuse_after_unload = False

    def _handle_property_write(self, payload: PropertyValueWrite) -> None:
        if payload.object_index == 3 and payload.property_id == PID_LOAD_STATE_CONTROL:
            if payload.data == unload():
                self.allocated = False
            elif (
                payload.data[0] == LoadEvent.ADDITIONAL
                and payload.data[1] == SegmentType.DATA_RELATIVE_ALLOCATION
                and (self.allocated or self.refuse_after_unload)
            ):
                self.load_states[3] = LoadState.ERROR
                return
        super()._handle_property_write(payload)

    def group_events(self) -> list[bytes]:
        return [
            p.data
            for p in self.sent
            if isinstance(p, PropertyValueWrite)
            and p.object_index == 3
            and p.property_id == PID_LOAD_STATE_CONTROL
        ]


def _group_runner(device: FakeDevice) -> LoadProcedureRunner:
    application, master = mask_fixture()
    scope = DownloadScope.GROUP_COMMUNICATION
    device.table_references = {1: 0x1000, 2: 0x2000, 3: 0x3000}
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(
            RelativeSegment(1, b"ADDR"),
            RelativeSegment(2, b"ASSOC!"),
            RelativeSegment(9, b"GROUPS!!"),
        ),
    )
    return LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        controls=resolve_download_controls(application, master, scope=scope),
        scope=scope,
        object_types=MAPPING,
    )


@pytest.mark.parametrize(
    "initial", [LoadState.LOADED, LoadState.LOADING, LoadState.ERROR]
)
async def test_group_download_recovers_after_refusal(
    initial: LoadState, caplog: pytest.LogCaptureFixture
) -> None:
    device = _GroupTableDevice(MAPPING, descriptor=0x07B0)
    device.load_states[3] = initial
    await _group_runner(device).run()

    allocation = data_relative_allocation(8)
    refused = [allocation] if initial != LoadState.ERROR else []
    assert device.group_events() == [
        start_loading(),
        *refused,
        unload(),
        start_loading(),
        allocation,
        load_complete(),
    ]
    assert all(device.load_states[i] == LoadState.LOADED for i in (1, 2, 3))
    step = (
        "relative allocation (size=8, mode=0, fill=0)" if refused else "start loading"
    )
    assert f"Object 3 entered ERROR during {step}" in caplog.text


async def test_group_download_does_not_retry_a_second_refusal() -> None:
    device = _GroupTableDevice(MAPPING, descriptor=0x07B0)
    device.refuse_after_unload = True
    with pytest.raises(LoadStateError, match="again after the unload"):
        await _group_runner(device).run()
    allocation = data_relative_allocation(8)
    assert device.group_events() == [
        start_loading(),
        allocation,
        unload(),
        start_loading(),
        allocation,
    ]
    assert device.load_states[3] == LoadState.ERROR


class _SegmentDevice(FakeDevice):
    """Object 3 refuses one load event once, and forgets its memory when it is unloaded."""

    def __init__(self, refused: bytes) -> None:
        super().__init__(object_types=dict(MAPPING), descriptor=0x07B0)
        self.refused: bytes | None = refused

    def _handle_property_write(self, payload: PropertyValueWrite) -> None:
        if payload.object_index == 3 and payload.property_id == PID_LOAD_STATE_CONTROL:
            if payload.data == self.refused:
                self.refused = None
                self.load_states[3] = LoadState.ERROR
                return
            if payload.data == unload():
                self.memory.clear()
        super()._handle_property_write(payload)

    def events(self, index: int) -> list[bytes]:
        return [
            p.data
            for p in self.sent
            if isinstance(p, PropertyValueWrite)
            and p.object_index == index
            and p.property_id == PID_LOAD_STATE_CONTROL
        ]


def _absolute(address: int, index: int = 3) -> LdCtrlAbsSegment:
    return LdCtrlAbsSegment(
        lsm_idx=index,
        seg_type=SegmentType.ABS_DATA,
        address=address,
        size=4,
        access=0,
        mem_type=0,
        seg_flags=0,
    )


def _allocation(address: int) -> bytes:
    return alloc_absolute_segment(SegmentType.ABS_DATA, address, 4)


def _memory(device: FakeDevice, address: int, size: int = 4) -> bytes:
    return bytes(device.memory.get(address + i, 0) for i in range(size))


async def test_the_recovery_repeats_the_earlier_segments_and_their_data() -> None:
    device = _SegmentDevice(_allocation(0x5000))
    image = DownloadImage(
        segments=(MemorySegment(0x4000, b"CODE"), MemorySegment(0x5000, b"DATA")),
        properties=(),
    )
    await LoadProcedureRunner(
        _application(
            LdCtrlLoad(lsm_idx=1),
            LdCtrlLoad(lsm_idx=3),
            # Of another object, and memory that object 3 did not allocate.
            _absolute(0x6000, index=1),
            LdCtrlWriteMem(address=0x100, size=1, verify=False, inline_data=b"\x01"),
            _absolute(0x4000),
            LdCtrlWriteMem(address=0x4000, size=4, verify=False),
            LdCtrlWriteMem(address=0x4001, size=1, verify=False, inline_data=b"X"),
            _absolute(0x5000),
            LdCtrlWriteMem(address=0x5000, size=4, verify=False),
            LdCtrlLoadCompleted(lsm_idx=3),
            LdCtrlLoadCompleted(lsm_idx=1),
        ),
        image,
        DeviceProgrammer(device),
    ).run()

    assert device.events(3) == [
        start_loading(),
        _allocation(0x4000),
        _allocation(0x5000),
        unload(),
        start_loading(),
        _allocation(0x4000),
        _allocation(0x5000),
        load_complete(),
    ]
    assert device.events(1) == [start_loading(), _allocation(0x6000), load_complete()]
    assert _memory(device, 0x4000) == b"CXDE"
    assert _memory(device, 0x5000) == b"DATA"
    assert [p.address for p in device.sent if isinstance(p, MemoryWrite)].count(
        0x100
    ) == 1


async def test_the_recovery_repeats_all_segments_before_the_task_segment() -> None:
    # As the masks MV-0020 and MV-0021: five segments and the task segment of one object.
    addresses = [0x4000 + 0x100 * i for i in range(5)]
    task = alloc_task_segment(0x4000, 1, bytes.fromhex("0072000101"))
    device = _SegmentDevice(task)
    await LoadProcedureRunner(
        _application(
            LdCtrlLoad(lsm_idx=3),
            *(_absolute(address) for address in addresses),
            LdCtrlTaskSegment(lsm_idx=3, address=0x4000),
            LdCtrlLoadCompleted(lsm_idx=3),
        ),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
    ).run()

    steps = [start_loading(), *(_allocation(address) for address in addresses), task]
    assert device.events(3) == [*steps, unload(), *steps, load_complete()]


async def test_the_recovery_repeats_nothing_from_before_the_last_load() -> None:
    device = _SegmentDevice(_allocation(0x5000))
    await LoadProcedureRunner(
        _application(
            LdCtrlLoad(lsm_idx=3),
            _absolute(0x4000),
            LdCtrlLoadCompleted(lsm_idx=3),
            LdCtrlLoad(lsm_idx=3),
            _absolute(0x5000),
            LdCtrlLoadCompleted(lsm_idx=3),
        ),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
    ).run()
    after = device.events(3)[device.events(3).index(unload()) :]
    assert after == [unload(), start_loading(), _allocation(0x5000), load_complete()]


async def test_the_recovery_leaves_out_a_write_the_device_may_refuse() -> None:
    def write(prop_id: int) -> LdCtrlWriteProp:
        return LdCtrlWriteProp(
            obj_idx=3,
            prop_id=prop_id,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\x01",
        )

    device = _SegmentDevice(_allocation(0x5000))
    runner = LoadProcedureRunner(
        _application(
            LdCtrlLoad(lsm_idx=3),
            # Before the first allocation: not lost.
            write(97),
            _absolute(0x4000),
            write(98),
            write(99),
            _absolute(0x5000),
            LdCtrlLoadCompleted(lsm_idx=3),
        ),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
    )
    execute = runner._execute  # pyright: ignore[reportPrivateUsage]
    written: list[int] = []

    async def run(control: object) -> None:
        if isinstance(control, LdCtrlWriteProp):
            written.append(control.prop_id)
            if control.prop_id == 99:
                raise PropertyAccessRejected("refused", error_code=1)
        await execute(control)

    runner._execute = run  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    runner._handle_control_error = lambda *_: True  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    await runner.run()
    assert written == [97, 98, 99, 98]
    assert device.load_states[3] == LoadState.LOADED


async def test_full_scope_runs_all_parts() -> None:
    device = _scoped_device()
    runner = LoadProcedureRunner(
        _scoped_application(),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
        scope=DownloadScope.FULL,
    )
    await runner.run()
    assert set(device.load_states) == {1, 2, 3}


class _FakeManager:
    """Connection manager handing out one fake device, counting open/close."""

    def __init__(self, device: FakeDevice) -> None:
        self.device = device
        self.opens = 0
        self.closes = 0

    async def open(self) -> FakeDevice:
        self.opens += 1
        return self.device

    async def close(self) -> None:
        self.closes += 1


def _managed_runner(
    *controls: object, **kwargs: object
) -> tuple[LoadProcedureRunner, _FakeManager]:
    device = FakeDevice(object_types={0: 0x0000, 1: _ADDRESS_TABLE_TYPE})
    manager = _FakeManager(device)
    runner = LoadProcedureRunner(
        _application(*controls),
        DownloadImage(segments=(), properties=()),
        connection_manager=manager,
        restart_cooldown=0,
        **kwargs,  # type: ignore[arg-type]
    )
    return runner, manager


async def test_connect_opens_and_disconnect_closes() -> None:
    runner, manager = _managed_runner(
        LdCtrlConnect(),
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlDisconnect(),
    )
    await runner.run()
    assert manager.opens == 1
    assert manager.closes == 1
    assert manager.device.load_states[1] == LoadState.LOADING


async def test_bus_control_auto_connects() -> None:
    runner, manager = _managed_runner(
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0)
    )
    await runner.run()
    assert manager.opens == 1  # opened automatically, no explicit Connect


async def test_restart_tears_down_and_next_control_reconnects() -> None:
    runner, manager = _managed_runner(
        LdCtrlConnect(),
        LdCtrlRestart(),
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
    )
    await runner.run()
    assert runner.restarted
    assert manager.device.restarted
    # opened for Connect, torn down by Restart, reopened for Load
    assert manager.opens == 2
    assert manager.closes >= 1


@pytest.mark.parametrize(
    "unanswered",
    [
        ManagementConnectionRefused,
        ManagementConnectionTimeout,
        # not sent, as the device restarts still from the control before
        ConnectionNotTaken,
        FrameNotSent,
    ],
)
async def test_master_reset_without_response_continues_after_the_restart(
    unanswered: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Some devices (Hager, mask 07B0, issue #130) restart on a Master Reset without answering
    # it: the connection drops or the response never comes. The device is taken as restarting,
    # the next control reconnects after the time a device may take without reporting one.
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("xknxeditor.download.procedure.asyncio.sleep", sleep)
    runner, manager = _managed_runner(
        LdCtrlConnect(),
        LdCtrlMasterReset(erase_code=5, channel_number=0),
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        LdCtrlDisconnect(),
    )
    manager.device.master_reset_unanswered = unanswered

    await runner.run()

    assert manager.device.master_reset == (5, 0)
    assert runner.restarted
    assert manager.opens == 2
    assert waits and waits[-1] == pytest.approx(
        UNCONFIRMED_MASTER_RESET_COOLDOWN, abs=0.5
    )
    assert manager.device.load_states[1] == LoadState.LOADING


async def test_a_confirmed_master_reset_waits_its_process_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("xknxeditor.download.procedure.asyncio.sleep", sleep)
    runner, manager = _managed_runner(
        LdCtrlConnect(),
        LdCtrlMasterReset(erase_code=5, channel_number=0),
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
    )
    manager.device.master_reset_process_time = 12

    await runner.run()

    assert manager.opens == 2
    assert waits and waits[-1] == pytest.approx(12, abs=0.5)


async def test_runner_requires_programmer_or_manager() -> None:
    with pytest.raises(DownloadError, match="programmer or a connection manager"):
        LoadProcedureRunner(_application(), DownloadImage(segments=(), properties=()))


async def test_expected_descriptor_mismatch_refuses_to_program() -> None:
    # Device reports mask 0x0705 (FakeDevice default); expecting System B 0x07B0.
    runner, manager = _managed_runner(
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        expected_descriptor=0x07B0,
    )
    with pytest.raises(DownloadError, match="device mask mismatch"):
        await runner.run()
    # It refused before driving the load state machine.
    assert manager.device.load_states == {}


async def test_expected_descriptor_match_proceeds() -> None:
    runner, manager = _managed_runner(
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        expected_descriptor=0x0705,
    )
    await runner.run()
    assert manager.device.load_states[1] == LoadState.LOADING


async def test_authorize_runs_when_levels_positive() -> None:
    runner, manager = _managed_runner(
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        authorize_levels=4,
    )
    await runner.run()
    # A device with access protection is authorized once on connect, with the
    # free access key.
    assert manager.device.authorize_keys == [0xFFFFFFFF]


@pytest.mark.parametrize(
    ("app_id", "mask", "swapped"),
    [
        ("M-0001_A-1234-10-ABCD", "MV-07B0", True),
        ("M-0001_A-1234-10-ABCD", "MV-0705", False),
        ("M-0002_A-1234-10-ABCD", "MV-07B0", False),
    ],
)
def test_the_devices_that_may_take_the_key_swapped(
    app_id: str, mask: str, swapped: bool
) -> None:
    from xknxeditor.download.procedure import swapped_access_key

    application = SimpleNamespace(
        id=app_id, program=SimpleNamespace(mask_version=mask), load_procedures=None
    )
    assert swapped_access_key(cast("Application", application)) is swapped


async def test_authorize_skipped_when_levels_zero() -> None:
    runner, manager = _managed_runner(
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        authorize_levels=0,
    )
    await runner.run()
    assert manager.device.authorize_keys == []


async def test_bcu1_skips_property_probes() -> None:
    runner, manager = _managed_runner(
        LdCtrlConnect(),
        LdCtrlWriteMem(address=0x10D, size=1, verify=True, inline_data=b"\x00"),
        max_apdu_length=239,
        negotiate_apdu=True,
        property_services=False,
    )
    # A BCU 1 mask: it offers no verify mode either.
    runner.application.program.mask_version = "MV-0012"
    manager.device.memory[0x10D] = 0x55

    await runner.run()

    assert not any(type(p).__name__ == "PropertyValueRead" for p in manager.device.sent)
    assert manager.device.memory[0x10D] == 0
    assert any(
        type(p).__name__ == "MemoryRead" and getattr(p, "address", None) == 0x10D
        for p in manager.device.sent
    )
    assert runner._programmer is not None
    assert runner._programmer.max_apdu_length == 15


async def test_negotiate_apdu_uses_device_maximum() -> None:
    runner, manager = _managed_runner(
        LdCtrlLoad(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        max_apdu_length=254,
        negotiate_apdu=True,
    )
    # Device Object PID_MAX_APDU_LENGTH (56) reports 40 octets.
    manager.device.properties[(0, 56)] = (40).to_bytes(2, "big")

    await runner.run()

    # The device's maximum APDU length was read (negotiated) before programming.
    assert any(
        type(p).__name__ == "PropertyValueRead"
        and getattr(p, "object_index", None) == 0
        and getattr(p, "property_id", None) == 56
        for p in manager.device.sent
    )
    assert runner._programmer is not None
    assert runner._programmer.max_apdu_length == 40
    assert runner._programmer.apdu_restricted_by is ApduRestriction.DEVICE


async def test_bcu1_apdu_is_restricted_by_the_device() -> None:
    runner, _ = _managed_runner(
        LdCtrlConnect(),
        max_apdu_length=239,
        negotiate_apdu=True,
        property_services=False,
    )
    await runner.run()
    assert runner._programmer is not None
    assert runner._programmer.apdu_restricted_by is ApduRestriction.DEVICE


async def test_property_element_longer_than_the_interface_frame_is_refused() -> None:
    """A 20-octet element (PDT_GENERIC_20, a Gira unit text) needs an APDU of 25 octets; behind
    an interface of standard frames nothing of it is sent, and the message names the limit."""
    write = LdCtrlWriteProp(
        obj_idx=0,
        prop_id=210,
        start_element=1,
        count=1,
        verify=True,
        inline_data=b"\xc2\xb0C".ljust(20, b"\x00"),
    )
    runner, manager = _managed_runner(
        LdCtrlConnect(), write, max_apdu_length=15, negotiate_apdu=True
    )
    manager.device.properties[(0, 56)] = (254).to_bytes(2, "big")
    manager.device.property_element_sizes[(0, 210)] = 20

    with pytest.raises(InsufficientApduLength) as raised:
        await runner.run()

    assert str(raised.value) == (
        "insufficient APDU length (restricted to 15 by capabilities of the bus interface, "
        "required: 25)"
    )
    assert not [p for p in manager.device.sent if isinstance(p, PropertyValueWrite)]


async def test_compare_prop_rejects_a_truncated_response() -> None:
    """A short reply must not shrink the compare onto a matching prefix.

    The compare is the gate that stops a download reaching the wrong device, so a device that
    answers one octet of a five octet application id has not passed it - it has failed to answer.
    """
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    device = FakeDevice()
    device.properties[(0, 13)] = b"\x00"  # truncated: 1 of 5 octets, and it matches
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=13,
            start_element=1,
            count=1,
            inline_data=b"\x00\x02\xa0\x62\x14",
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    with pytest.raises(UnexpectedAnswer, match="beyond the response"):
        await runner.run()


async def test_compare_prop_truncation_respects_the_mask() -> None:
    """Octets past the reply that the mask excludes are not data the compare was checking."""
    from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import (
        LdCtrlCompareProp,
    )

    device = FakeDevice()
    device.properties[(0, 13)] = b"\x00\x02\xa0\x62"  # 4 octets; the 5th is masked out
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=13,
            start_element=1,
            count=1,
            inline_data=b"\x00\x00\xa0\x62\x14",
            mask=b"\x00\x00\xff\xff\x00",  # version octet not checked
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    await runner.run()  # must not raise: nothing checkable lies beyond the reply


# Error the Zennio DIMinBOX ap1 procedure maps to success around an optional
# unload of interface object 5 (absent on a PeiType 0 variant): rejected write
# to a protected or non-existing resource.
_RESOURCE_WRITE_PROTECTED_ERROR = 3221498632


def _empty_image() -> DownloadImage:
    return DownloadImage(segments=(), properties=())


async def test_map_error_tolerates_unload_of_absent_object() -> None:
    # ap1 brackets the unload of object 5 with a MapError that maps the
    # absent-object error to success, then resets it. The unload must be
    # tolerated instead of aborting the download.
    application = _application(
        LdCtrlMapError(original_error=_RESOURCE_WRITE_PROTECTED_ERROR, mapped_error=0),
        LdCtrlUnload(lsm_idx=5, occurrence=0),
        LdCtrlMapError(
            original_error=_RESOURCE_WRITE_PROTECTED_ERROR,
            mapped_error=_RESOURCE_WRITE_PROTECTED_ERROR,
        ),
        LdCtrlUnload(lsm_idx=1, occurrence=0),
    )
    runner, device = _runner(application, _empty_image())
    device.absent_objects = {5}

    await runner.run()  # must not raise

    assert 5 not in device.load_states  # the rejected write did not take
    assert device.load_states[1] == LoadState.UNLOADED  # the present object unloaded


async def test_unload_of_absent_object_without_mapping_fails() -> None:
    # Without a MapError bracket, the same rejected unload is a real failure.
    application = _application(LdCtrlUnload(lsm_idx=5, occurrence=0))
    runner, device = _runner(application, _empty_image())
    device.absent_objects = {5}

    with pytest.raises(PropertyAccessRejected):
        await runner.run()


async def test_map_error_reset_rearms_the_failure() -> None:
    # A MapError that maps the error back to itself resets tolerance, so a later
    # unload of the absent object fails again.
    application = _application(
        LdCtrlMapError(original_error=_RESOURCE_WRITE_PROTECTED_ERROR, mapped_error=0),
        LdCtrlMapError(
            original_error=_RESOURCE_WRITE_PROTECTED_ERROR,
            mapped_error=_RESOURCE_WRITE_PROTECTED_ERROR,
        ),
        LdCtrlUnload(lsm_idx=5, occurrence=0),
    )
    runner, device = _runner(application, _empty_image())
    device.absent_objects = {5}

    with pytest.raises(PropertyAccessRejected):
        await runner.run()


async def test_map_error_does_not_hide_a_different_rejected_object() -> None:
    # The mapping tolerates the bracketed access only; a different object the
    # device also rejects after the reset still fails.
    application = _application(
        LdCtrlMapError(original_error=_RESOURCE_WRITE_PROTECTED_ERROR, mapped_error=0),
        LdCtrlUnload(lsm_idx=5, occurrence=0),
        LdCtrlMapError(
            original_error=_RESOURCE_WRITE_PROTECTED_ERROR,
            mapped_error=_RESOURCE_WRITE_PROTECTED_ERROR,
        ),
        LdCtrlUnload(lsm_idx=6, occurrence=0),
    )
    runner, device = _runner(application, _empty_image())
    device.absent_objects = {5, 6}

    with pytest.raises(PropertyAccessRejected):
        await runner.run()


async def test_map_error_for_a_different_error_does_not_tolerate() -> None:
    # A mapping armed for an unrelated error value must not swallow a rejection
    # that reports a different error, even while the arm window is open.
    application = _application(
        LdCtrlMapError(original_error=0xC0000001, mapped_error=0),
        LdCtrlUnload(lsm_idx=5, occurrence=0),
        LdCtrlMapError(original_error=0xC0000001, mapped_error=0xC0000001),
    )
    runner, device = _runner(application, _empty_image())
    device.absent_objects = {5}

    with pytest.raises(PropertyAccessRejected):
        await runner.run()


def _m112_application(*controls: object) -> Application:
    application = _application(*controls)
    application.program.mask_version = "MV-0701"
    return application


async def test_m112_unload_writes_memory_control() -> None:
    """MV-0701 drives LSM 1 through the 11-octet memory record at 0x0104."""
    application = _m112_application(LdCtrlUnload(lsm_idx=1, occurrence=0))
    runner, device = _runner(application, _empty_image())
    device.load_states[1] = LoadState.LOADED

    await runner.run()

    writes = [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    assert len(writes) == 1
    assert writes[0].data == bytes.fromhex("1400000000000000000000")
    assert device.load_states[1] == LoadState.UNLOADED
    assert not [
        payload
        for payload in device.sent
        if isinstance(payload, PropertyValueWrite)
        and payload.property_id == PID_LOAD_STATE_CONTROL
    ]
    assert any(
        isinstance(payload, MemoryRead) and payload.address == 0xB6EA
        for payload in device.sent
    )


async def test_m112_load_complete_uses_application_status() -> None:
    """LSM 3 status is the ApplicationLoadStatus byte at 0xB6EC."""
    application = _m112_application(
        LdCtrlLoad(lsm_idx=3),
        LdCtrlLoadCompleted(lsm_idx=3),
    )
    runner, device = _runner(application, _empty_image())

    await runner.run()

    records = [
        payload.data[0]
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    assert records == [0x31, 0x32]
    assert device.load_states[3] == LoadState.LOADED
    assert any(
        isinstance(payload, MemoryRead) and payload.address == 0xB6EC
        for payload in device.sent
    )


async def test_m112_pei_task_segment_skips_missing_status() -> None:
    """LSM 5 has no LoadStatus on MV-0701; ETS skips the PEI AllocAbsTask."""
    application = _m112_application(
        LdCtrlTaskSegment(lsm_idx=5, address=0x4400, occurrence=0)
    )
    runner, device = _runner(application, _empty_image())

    await runner.run()

    assert not [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    assert not [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryRead) and payload.address == 0xB6EE
    ]


def _unloads_of_the_mask(mask_version: str) -> Application:
    """An application of ``mask_version`` with the steps of that mask's Unload procedure."""
    application = _m112_application(
        *(LdCtrlUnload(lsm_idx=index) for index in (1, 2, 3, 4)),
        LdCtrlLoad(lsm_idx=5),
    )
    application.program.mask_version = mask_version
    return application


def _load_events(device: FakeDevice) -> list[tuple[int, bytes]]:
    return [
        (payload.object_index, bytes(payload.data[:1]))
        for payload in device.sent
        if isinstance(payload, PropertyValueWrite) and payload.property_id == 5
    ]


async def test_an_unload_takes_the_second_program_of_a_property_mapped_m112() -> None:
    """ETS unloads object 4 too, also when the product has no second program. Object 5 is the
    application's, not a load state machine."""
    runner, device = _runner(_unloads_of_the_mask("MV-0705"), _empty_image())
    device.load_states = dict.fromkeys((1, 2, 3, 4), LoadState.LOADED)

    await runner.run()

    assert _load_events(device) == [(index, b"\x04") for index in (1, 2, 3, 4)]
    assert set(device.load_states.values()) == {LoadState.UNLOADED}


async def test_an_unload_goes_on_without_an_object_for_the_second_program() -> None:
    runner, device = _runner(_unloads_of_the_mask("MV-0705"), _empty_image())
    device.absent_objects = {4}

    await runner.run()

    assert [device.load_states[index] for index in (1, 2, 3)] == [
        LoadState.UNLOADED
    ] * 3


async def test_the_products_own_error_handling_goes_first() -> None:
    application = _unloads_of_the_mask("MV-0705")
    unload = next(
        control
        for control in application.load_procedures.load_procedure[0].choice  # type: ignore[union-attr]
        if isinstance(control, LdCtrlUnload) and control.lsm_idx == 4
    )
    unload.on_error = [
        LdCtrlBaseOnError(cause=LdCtrlErrorCause.RESOURCE_NOT_FOUND, ignore=False)
    ]
    runner, device = _runner(application, _empty_image())
    device.absent_objects = {4}

    with pytest.raises(PropertyAccessRejected):
        await runner.run()


async def test_an_unload_the_application_refuses_still_fails() -> None:
    runner, device = _runner(_unloads_of_the_mask("MV-0705"), _empty_image())
    device.absent_objects = {3}

    with pytest.raises(PropertyAccessRejected):
        await runner.run()


async def test_m112_task_segment_keeps_manufacturer() -> None:
    """ETS writes the product manufacturer into BIM M112 AllocAbsTask records."""
    application = _m112_application(
        LdCtrlTaskSegment(lsm_idx=1, address=0x4000, occurrence=0)
    )
    runner, device = _runner(application, _empty_image())
    device.load_states[1] = LoadState.LOADING

    await runner.run()

    writes = [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    # M-0072, application 1, version 1. Not replaced with 0x0002.
    assert writes[0].data == bytes.fromhex("1302004000010072000101")


async def test_m112_task_segment_patches_manufacturer_when_requested() -> None:
    """LegacyPatchManufacturerIdInTaskSegment still forces manufacturer 0x0002."""
    application = _m112_application(
        LdCtrlTaskSegment(lsm_idx=1, address=0x4000, occurrence=0)
    )
    application.program.static = SimpleNamespace(  # type: ignore[attr-defined]
        options=SimpleNamespace(legacy_patch_manufacturer_id_in_task_segment=True)
    )
    runner, device = _runner(application, _empty_image())
    device.load_states[1] = LoadState.LOADING

    await runner.run()

    writes = [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    assert writes[0].data == bytes.fromhex("1302004000010002000101")


async def test_m112_code_only_segment_is_not_allocated() -> None:
    """A checksum-less code seed is not an AbsSegment allocation.

    The Merten 5701 segment at 0x5100 is 25856 bytes of application code and
    no parameter bytes. ETS never allocates it. The device does not ACK that
    11-octet record, so the full download stops there.
    """
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x5100,
                data=b"\x11" * 8,
                mask=b"\x00" * 8,
                initialized_mask=b"\xff" * 8,
            ),
        ),
        properties=(),
    )
    application = _m112_application(
        LdCtrlAbsSegment(
            lsm_idx=3,
            occurrence=0,
            seg_type=0,
            address=0x5100,
            size=8,
            access=0xF1,
            mem_type=3,
            seg_flags=0,
        )
    )
    runner, device = _runner(application, image)
    device.load_states[3] = LoadState.LOADING

    await runner.run()

    assert not [
        payload
        for payload in device.sent
        if isinstance(payload, (MemoryWrite, MemoryRead))
    ]


async def test_m112_load_status_octets_are_the_devices() -> None:
    """A code segment over the BIM M112 system octets (ABB MV-0701 applications from 0x4400
    to 0xD571): the device shows its load state at 0xB6EC whatever the segment holds, so the
    preview counts that octet as the device's own."""
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0xB6EB,
                data=b"\x00\x38\x00",
                mask=b"\x00\xff\x00",
            ),
        ),
        properties=(),
    )
    application = _m112_application(
        LdCtrlWriteMem(address=0xB6EB, size=3, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)
    device.memory.update({0xB6EB: 0x00, 0xB6EC: 0x01, 0xB6ED: 0x00})

    report = await runner.preflight()

    (segment,) = report.changed_segments
    assert segment.address + segment.changed_ranges[0].start == 0xB6EC
    assert 0xB6EC in report.device_written


async def test_m112_code_only_segment_is_not_previewed() -> None:
    """The preview leaves the segment as the download does: the device keeps its octets,
    so a preview right after a download finds nothing to change there (a Siemens
    5WG1 342-1AB01 segment at 0x5E5D, 20 octets of defaults, no checksum)."""
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x5E5D,
                data=b"\x02" * 4,
                mask=b"\x00" * 4,
                initialized_mask=b"\xff" * 4,
            ),
        ),
        properties=(),
    )
    application = _m112_application(
        LdCtrlAbsSegment(
            lsm_idx=3,
            occurrence=0,
            seg_type=0,
            address=0x5E5D,
            size=4,
            access=0xFF,
            mem_type=3,
            seg_flags=0,
        )
    )
    runner, device = _runner(application, image)
    device.load_states[3] = LoadState.LOADED

    report = await runner.preflight()

    assert not any(segment.changed for segment in report.segments)


async def test_m112_checksummed_code_seed_is_still_allocated() -> None:
    """Checksum bit 7 still allocates, so the seed is written into that range."""
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4400,
                data=b"\xaa\xbb",
                mask=b"\x00\x00",
                initialized_mask=b"\xff\xff",
            ),
        ),
        properties=(),
    )
    application = _m112_application(
        LdCtrlAbsSegment(
            lsm_idx=3,
            occurrence=0,
            seg_type=0,
            address=0x4400,
            size=2,
            access=0xF1,
            mem_type=3,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, image)
    device.load_states[3] = LoadState.LOADING

    await runner.run()

    writes = [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    assert writes and writes[0].data[0] == 0x33
    assert bytes(device.memory[0x4400 + i] for i in range(2)) == b"\xaa\xbb"


async def test_m112_abs_segment_sends_length() -> None:
    """ETS AbsSegment keeps the XML length, with a reserved octet after type."""
    application = _m112_application(
        LdCtrlAbsSegment(
            lsm_idx=1,
            occurrence=0,
            seg_type=0,
            address=0x4000,
            size=0x01FF,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, _empty_image())

    await runner.run()

    writes = [
        payload
        for payload in device.sent
        if isinstance(payload, MemoryWrite) and payload.address == 0x0104
    ]
    assert writes[0].data == bytes.fromhex("130000400001ffff038000")


def _abs_segment_image() -> DownloadImage:
    return DownloadImage(
        segments=(
            MemorySegment(
                address=0x4B20,
                data=b"\xaa\xbb\xcc\xdd",
                mask=b"\x00\x00\x00\x00",
                initialized_mask=b"\xff\xff\xff\xff",
            ),
        ),
        properties=(),
    )


# LSM 3 as the application program object, so a parameter download keeps its segment.
_APPLICATION_OBJECT = {0: 0, 3: 3}


def _abs_segment_control() -> LdCtrlAbsSegment:
    return LdCtrlAbsSegment(
        lsm_idx=3,
        occurrence=0,
        seg_type=0,
        address=0x4B20,
        size=4,
        access=0xFF,
        mem_type=3,
        seg_flags=0x80,
    )


async def test_a_parameters_download_writes_the_application_segment_of_a_memory_mapped_lsm() -> (
    None
):
    """A parameters download does not allocate the loaded application's segment again, on a
    memory-mapped LSM mask (BIM M112) either: it writes the parameter bytes and nothing of
    the code seed, and sends no load-control record."""
    application = _m112_application(_abs_segment_control())
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4B20,
                data=b"\xaa\xbb\xcc\xdd",
                mask=b"\x00\xff\x00\x00",
                initialized_mask=b"\xff\xff\xff\xff",
            ),
        ),
        properties=(),
    )
    device = _device()
    runner = LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        controls=[_abs_segment_control()],
        scope=DownloadScope.PARAMETERS,
        object_types=_APPLICATION_OBJECT,
    )

    await runner.run()

    assert device.memory == {0x4B21: 0xBB}


@pytest.mark.parametrize(
    ("scope", "written"),
    [
        (DownloadScope.FULL, {0x4B20: 0xAA, 0x4B21: 0xBB, 0x4B22: 0xCC, 0x4B23: 0xDD}),
        (
            DownloadScope.PARAMETERS,
            {0x4B20: 0xAA, 0x4B21: 0xBB, 0x4B22: 0xCC, 0x4B23: 0xDD},
        ),
        (DownloadScope.GROUP_COMMUNICATION, {}),
    ],
)
async def test_a_group_communication_download_leaves_a_parameter_segment_allocated_again(
    scope: DownloadScope, written: dict[int, int]
) -> None:
    """A product procedure that applies to partial downloads as well allocates the
    parameters' segment again in every one (M-0234 on MV-0705: LSM 0). On a memory-mapped
    mask the segment's code seed goes with the parameters: a download of the group
    communication alone writes neither, the device keeps its parameters."""
    control = _abs_segment_control()
    control.lsm_idx = 0
    application = _m112_application(control)
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4B20,
                data=b"\xaa\xbb\xcc\xdd",
                mask=b"\x00\xff\x00\x00",
                initialized_mask=b"\xff\xff\xff\xff",
            ),
        ),
        properties=(),
    )
    device = _device()
    runner = LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        controls=[control],
        scope=scope,
        object_types={0: 0},
    )

    await runner.run()

    assert {a: v for a, v in device.memory.items() if 0x4B20 <= a < 0x4B24} == written


@pytest.mark.parametrize(
    ("scope", "application_loaded", "count"),
    [
        (DownloadScope.FULL, False, 0xFE),
        (DownloadScope.FULL, True, 0x05),
        (DownloadScope.GROUP_COMMUNICATION, False, 0x05),
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, False, 0x05),
        (DownloadScope.PARAMETERS, False, None),
    ],
)
async def test_the_object_count_of_a_partial_download_is_the_number_of_objects(
    scope: DownloadScope, application_loaded: bool, count: int | None
) -> None:
    """A full download writes the product's count octet of the group object table; a
    download of the group communication without the code seed writes the number of
    objects in its place. A download of the parameters alone writes no octet of the
    table: the device keeps its count, its flags and its pointers."""
    application = _m112_application(_abs_segment_control())
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4B20,
                data=b"\xfe\x20\x20\xdd",
                mask=b"\xff\xff\xff\x00",
                initialized_mask=b"\xff\xff\xff\xff",
                partial_octets=((0, 0x05),),
                group_table=True,
            ),
        ),
        properties=(),
    )
    device = _device()
    runner = LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        controls=[_abs_segment_control()],
        scope=scope,
        object_types=_APPLICATION_OBJECT,
        application_loaded=application_loaded,
    )

    await runner.run()

    if count is None:
        assert not {0x4B20, 0x4B21, 0x4B22} & device.memory.keys()
    else:
        assert device.memory[0x4B20] == count
        assert (device.memory[0x4B21], device.memory[0x4B22]) == (0x20, 0x20)


@pytest.mark.parametrize("memory_mapped", [True, False])
@pytest.mark.parametrize(
    ("scope", "written"),
    [
        (DownloadScope.PARAMETERS, {0x4B23: 0x42}),
        (DownloadScope.GROUP_COMMUNICATION, {0x4B20: 0xCB, 0x4B21: 0x20, 0x4B22: 0x20}),
    ],
)
async def test_a_partial_download_writes_its_part_of_a_segment_shared_by_parameters_and_table(
    memory_mapped: bool, scope: DownloadScope, written: dict[int, int]
) -> None:
    """The group object table shares its code segment with the parameters: a download
    of the parameters alone writes the parameter octets of the segment and none of the
    table, also when its count differs from the product's; one of the group
    communication alone writes the table (the count as the number of objects) and no
    parameter."""
    control = _abs_segment_control()
    application = _m112_application(control) if memory_mapped else _application(control)
    image = DownloadImage(
        segments=(
            # The code segment: the parameter at 0x4B23.
            MemorySegment(
                address=0x4B20,
                data=b"\x00\x00\x00\x42",
                mask=b"\x00\x00\x00\xff",
            ),
            # The table over it: the count (product 0xCD, application 0xCB), flags.
            MemorySegment(
                address=0x4B20,
                data=b"\xcd\x20\x20\x00",
                mask=b"\xff\xff\xff\x00",
                partial_octets=((0, 0xCB),),
                group_table=True,
            ),
        ),
        properties=(),
    )
    device = _device()
    runner = LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        controls=[control],
        scope=scope,
        object_types=_APPLICATION_OBJECT,
    )

    await runner.run()

    assert device.memory == written


@pytest.mark.parametrize("memory_mapped", [True, False])
async def test_full_load_with_the_application_loaded_writes_no_code_seed(
    memory_mapped: bool,
) -> None:
    """A full procedure on a device that has the application loaded writes only
    what the tables and parameters set (the mask), not the segment's seed."""
    control = _abs_segment_control()
    application = _m112_application(control) if memory_mapped else _application(control)
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4B20,
                data=b"\xaa\xbb\xcc\xdd",
                mask=b"\x00\xff\x00\x00",
                initialized_mask=b"\xff\xff\xff\xff",
            ),
        ),
        properties=(),
    )
    device = _device()
    runner = LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        controls=[control],
        scope=DownloadScope.FULL,
        object_types=_APPLICATION_OBJECT,
        application_loaded=True,
    )

    await runner.run()

    written = {a: device.memory[a] for a in range(0x4B20, 0x4B24) if a in device.memory}
    assert written == {0x4B21: 0xBB}


async def test_abs_segment_keeps_the_parameter_mask_for_property_mapped_masks() -> None:
    """A property-mapped mask (System B, BCU2) does not reallocate a segment the way
    BIM M112 does; a parameter download writes only the parameter bytes, not the
    unchanged application code seed - otherwise a parameter download costs as much
    bus time as a full one on a large application (e.g. MV-0700's 28k code segment)."""
    application = _application(_abs_segment_control())
    device = _device()
    runner = LoadProcedureRunner(
        application,
        _abs_segment_image(),
        DeviceProgrammer(device),
        controls=[_abs_segment_control()],
        scope=DownloadScope.PARAMETERS,
        object_types=_APPLICATION_OBJECT,
    )

    await runner.run()

    assert all(0x4B20 + i not in device.memory for i in range(4))


_MCB = 27


def _mcb_write(**kwargs: object) -> LdCtrlWriteProp:
    return LdCtrlWriteProp(obj_idx=4, prop_id=_MCB, count=1, verify=False, **kwargs)  # type: ignore[arg-type]


def _mcb_writes(device: FakeDevice) -> list[str]:
    return [
        p.data.hex()
        for p in device.sent
        if isinstance(p, PropertyValueWrite) and p.property_id == _MCB
    ]


async def test_an_mcb_write_without_data_is_not_sent() -> None:
    # A Gira System B application writes the MCB with inline data after the allocation, and
    # once more without inline data after the segment, before any capture of the MCB.
    app = _application(
        LdCtrlConnect(),
        _mcb_write(inline_data=bytes.fromhex("0000070c003300000000")),
        _mcb_write(),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    device.property_element_sizes[4, _MCB] = 8
    await runner.run()
    assert _mcb_writes(device) == ["0000070c00330000"]
    assert device.properties[4, _MCB] == bytes.fromhex("0000070c00330000")


async def test_an_mcb_write_takes_the_capture_as_it_is() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_load_image_prop_t import (
        LdCtrlLoadImageProp,
    )

    app = _application(
        LdCtrlConnect(),
        LdCtrlLoadImageProp(obj_idx=4, prop_id=_MCB, count=1),
        _mcb_write(),
        LdCtrlDisconnect(),
    )
    runner, device = _runner(app, DownloadImage(segments=(), properties=()))
    device.property_element_sizes[4, _MCB] = 8
    device.properties[4, _MCB] = bytes.fromhex("0000070c0033abcd")
    await runner.run()
    # The CRC is written back as captured.
    assert _mcb_writes(device) == ["0000070c0033abcd"]


def _system_b_device() -> FakeDevice:
    """An MV-17B0 device: group object table object 3, application 4, PEI program 5."""
    device = FakeDevice(
        object_types={0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}, descriptor=0x17B0
    )
    for index in (3, 4, 5):
        device.load_states[index] = LoadState.LOADING
    return device


def _task_events(device: FakeDevice) -> dict[int, bytes]:
    return {
        payload.object_index: payload.data
        for payload in device.sent
        if isinstance(payload, PropertyValueWrite)
        and payload.property_id == PID_LOAD_STATE_CONTROL
        and payload.data[:2] == b"\x03\x02"
    }


def _pei(*controls: object) -> Application:
    pei = _application(*controls)
    pei.manufacturer_id = "M-0007"  # type: ignore[misc]
    pei.program.application_number = 0x6136  # type: ignore[misc]
    pei.program.application_version = 0x31  # type: ignore[misc]
    pei.program.pei_type = 2  # type: ignore[misc]
    return pei


async def test_converted_product_data_loads_the_pei_program_with_its_own_id() -> None:
    # Product data converted from older data loads the application on LSM 1 to 3 and the PEI
    # program on LSM 4: each task segment carries its own program's id and PEI type.
    controls = (
        LdCtrlTaskSegment(lsm_idx=4, address=0x1000),
        LdCtrlTaskSegment(lsm_idx=3, address=0x9000),
    )
    application = _application(*controls)
    application.program.mask_version = "MV-17B0"
    device = _system_b_device()
    runner = LoadProcedureRunner(
        application,
        _empty_image(),
        DeviceProgrammer(device),
        application2=_pei(),
    )

    await runner.run()

    events = _task_events(device)
    assert events[4] == bytes.fromhex("0302100002") + bytes.fromhex("0007613631")
    assert events[3] == bytes.fromhex("0302900001") + bytes.fromhex("0072000101")


async def test_the_pei_program_task_segment_of_its_own_object_takes_its_id() -> None:
    # With a task segment on the PEI program's object (5), the one on LSM 4 is the
    # application's.
    controls = (
        LdCtrlTaskSegment(lsm_idx=5, address=0x1000),
        LdCtrlTaskSegment(lsm_idx=4, address=0x9000),
    )
    application = _application(*controls)
    application.program.mask_version = "MV-17B0"
    device = _system_b_device()
    runner = LoadProcedureRunner(
        application,
        _empty_image(),
        DeviceProgrammer(device),
        application2=_pei(),
    )

    await runner.run()

    events = _task_events(device)
    assert events[5] == bytes.fromhex("0302100002") + bytes.fromhex("0007613631")
    assert events[4] == bytes.fromhex("0302900001") + bytes.fromhex("0072000101")
