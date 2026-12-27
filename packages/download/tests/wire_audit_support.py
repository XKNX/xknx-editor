from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from xknx.telegram.apci import PropertyValueRead, PropertyValueWrite
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download.crc import segment_crc
from xknxeditor.download.image import DownloadImage, RelativeSegment, build_image
from xknxeditor.download.load_state import LoadState
from xknxeditor.namespaces.intermediate.application_program_static_t_code_relative_segment import (
    ApplicationProgramStaticCodeRelativeSegment,
)
from xknxeditor.namespaces.intermediate.hawk_configuration_data_t import (
    HawkConfigurationData,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_base_t import LdCtrlBase
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.master_data_t import MasterData as RawMasterData
from xknxeditor.prod import Application, load
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

from .conftest import FakeDevice
from .group_communication_support import MAPPING
from .image_support import _FIXTURE

WIRE = json.loads((Path(__file__).parent / "fixtures/wire_capture.json").read_text())
WIRE_WRITES = json.loads(
    (Path(__file__).parent / "fixtures/wire_capture_writes.json").read_text()
)


def seeded_application(
    *segments: tuple[int, int, bytes],
) -> tuple[Application, DynamicUI]:
    original = next(iter(load(_FIXTURE).applications.values()))
    program = original.program
    assert program.static.code is not None
    declarations = [
        ApplicationProgramStaticCodeRelativeSegment(
            id=f"segment-{n}",
            size=len(data),
            data=data,
            load_state_machine=index,
            offset=offset,
        )
        for n, (index, offset, data) in enumerate(segments)
    ]
    program.static.code.absolute_segment = []
    program.static.code.relative_segment = declarations
    program.application_number = 0x200
    program.application_version = 0x10
    if program.static.options is not None:
        program.static.options.prefer_partial_download_if_application_loaded = False
    app = cast(
        Application,
        SimpleNamespace(
            program=program, manufacturer_id="M-00FA", load_procedures=None
        ),
    )
    ui = cast(
        DynamicUI,
        SimpleNamespace(
            segment_base_addrs=lambda: {s.id: s.offset for s in declarations},
            encode_to_memory_masked=lambda: {
                s.id: (s.data, b"\x00" * s.size) for s in declarations
            },
            encode_to_typed_properties_masked=lambda: {},
            module_load_controls=lambda: {},
        ),
    )
    return app, ui


class CaptureDevice(FakeDevice):
    """Serialize every request and model the captured System B memory lifecycle."""

    def __init__(self) -> None:
        super().__init__(MAPPING, 0x07B0)
        self.table_references = {int(i): row["base"] for i, row in WIRE.items()}
        self.allocations: dict[int, int] = {}
        self.load_states = {i: LoadState.LOADED for i in range(1, 5)}
        self.load_states[5] = LoadState.UNLOADED
        for i, row in WIRE.items():
            self.memory.update(
                {row["base"] + n: b for n, b in enumerate(bytes.fromhex(row["data"]))}
            )
            self.properties[int(i), 27] = bytes.fromhex(row["mcb"])
        self.properties[4, 13] = bytes.fromhex("00fa020010")
        self.compare_checkpoints: list[dict[int, LoadState]] = []

    async def send_data(self, payload, wait_for_ack=True):
        payload.to_knx()
        assert payload.calculated_length() <= 15
        await super().send_data(payload, wait_for_ack)

    async def request(self, payload, expected):
        payload.to_knx()
        assert payload.calculated_length() <= 15
        if (
            isinstance(payload, PropertyValueRead)
            and self.load_states[4] == 2
            and (payload.object_index, payload.property_id) == (4, 27)
        ):
            self.compare_checkpoints.append(dict(self.load_states))
        return await super().request(payload, expected)

    def _handle_property_write(self, payload: PropertyValueWrite) -> None:
        super()._handle_property_write(payload)
        index, data = payload.object_index, payload.data
        if payload.property_id != 5:
            return
        if data[:2] == b"\x03\x0b":
            size = int.from_bytes(data[2:6], "big")
            self.allocations[index] = size
            if data[6] & 1:
                self.memory.update(
                    {self.table_references[index] + n: data[7] for n in range(size)}
                )
        elif data[0] == 2:
            size = self.allocations[index]
            actual = bytes(
                self.memory[self.table_references[index] + n] for n in range(size)
            )
            access = 0x32 if index == 4 else 0x33
            self.properties[index, 27] = (
                size.to_bytes(4, "big")
                + bytes([0, access])
                + segment_crc(actual).to_bytes(2, "big")
            )


def capture_application(
    *merge2_controls: LdCtrlBase,
) -> tuple[Application, DownloadImage]:
    """Build the captured application and splice optional early property gates."""
    data = bytes.fromhex(WIRE["4"]["data"])
    app, ui = seeded_application((4, 0, data))
    app.load_procedure_style = LoadProcedureStyle.MERGED_PROCEDURE  # type: ignore[misc]
    app.program.id = "M-00FA_A-1000-10-0001"
    # The captured download used A_Memory_Write: the device's application declares no
    # extended memory services (the fixture's Gira application does).
    assert app.program.static.options is not None
    app.program.static.options.supports_extended_memory_services = False
    app.program.is_secure_enabled = False
    app.load_procedures = XmlParser().from_path(  # type: ignore[misc]
        Path(__file__).parent / "fixtures/systemb_fragments.xml", LoadProcedures
    )
    app.load_procedures.load_procedure[0].choice.extend(merge2_controls)
    built = build_image(app, ui=ui)
    image = DownloadImage(
        built.segments,
        built.properties,
        tuple(
            RelativeSegment(MAPPING[i], bytes.fromhex(WIRE[str(i)]["data"]))
            for i in (1, 2, 3)
        ),
        object_segments=built.object_segments,
        application_segments=built.application_segments,
    )
    return app, image


def capture_master() -> RawMasterData:
    configuration = XmlParser().from_path(
        Path(__file__).parent / "fixtures/systemb_procedures.xml",
        HawkConfigurationData,
    )
    return cast(
        RawMasterData,
        SimpleNamespace(
            mask_versions=SimpleNamespace(
                mask_version=[
                    SimpleNamespace(
                        id="MV-07B0", hawk_configuration_data=[configuration]
                    )
                ]
            )
        ),
    )
