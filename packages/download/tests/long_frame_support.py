"""A System B application and a device for downloads in long frames."""

from __future__ import annotations

import functools
from pathlib import Path

from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    PropertyDescriptionResponse,
    PropertyValueRead,
)
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download.image import DownloadImage, RelativeSegment, build_image
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.prod import Application

from .conftest import FakeDevice
from .group_communication_support import MAPPING
from .wire_audit_support import WIRE, CaptureDevice, capture_master, seeded_application

SIZE = 600
DATA = bytes((7 * n + n // 256) % 256 for n in range(SIZE))
MCB_ENTRIES = 7
PID_MAX_APDU_LENGTH = 56
PID_MCB_TABLE = 27

long_frame_master = functools.cache(capture_master)


@functools.cache
def long_frame_application(
    extended: bool, capture: str = ""
) -> tuple[Application, DownloadImage]:
    """The captured System B application with a segment that takes several long frames, and a
    read of its seven memory control blocks in one control (an answer of 61 octets). ``capture``
    is a load control before it."""
    app, ui = seeded_application((4, 0, DATA))
    app.load_procedure_style = LoadProcedureStyle.MERGED_PROCEDURE  # type: ignore[misc]
    app.id = app.program.id = "M-00FA_A-1000-10-0001"  # type: ignore[misc]
    assert app.program.static.options is not None
    app.program.static.options.supports_extended_memory_services = extended
    app.program.is_secure_enabled = False
    fragments = (
        (Path(__file__).parent / "fixtures/systemb_fragments.xml")
        .read_text()
        .replace('Size="16"', f'Size="{SIZE}"')
        .replace(
            '<LdCtrlLoadImageProp ObjIdx="4" PropId="27"',
            f'{capture}<LdCtrlLoadImageProp ObjIdx="4" PropId="27" Count="{MCB_ENTRIES}"',
        )
        .replace("00000010003200000000", f"{SIZE:08X}003200000000")
    )
    app.load_procedures = XmlParser().from_string(fragments, LoadProcedures)  # type: ignore[misc]
    built = build_image(app, ui=ui)
    return app, DownloadImage(
        built.segments,
        built.properties,
        tuple(
            RelativeSegment(MAPPING[i], bytes.fromhex(WIRE[str(i)]["data"]))
            for i in (1, 2, 3)
        ),
        object_segments=built.object_segments,
        application_segments=built.application_segments,
    )


class LongFrameDevice(CaptureDevice):
    """A System B device that takes and gives frames of up to ``apdu`` octets."""

    def __init__(self, apdu: int) -> None:
        super().__init__()
        self.apdu = apdu
        # The property type it describes each property with, when given.
        self.described: int | None = None
        self.properties[0, PID_MAX_APDU_LENGTH] = apdu.to_bytes(2, "big")
        # Its segments lie apart, and hold other data than the download writes.
        self.table_references = {i: 0x1000 * i for i in range(1, 5)}
        self.memory = {0x1000 * i + n: 0xA5 for i in range(1, 5) for n in range(SIZE)}

    def state(self) -> tuple[object, ...]:
        properties = {k: v for k, v in self.properties.items() if k != (0, 14)}
        return dict(self.memory), properties, dict(self.load_states), self.restarted

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        await FakeDevice.send_data(self, payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        answer = await FakeDevice.request(self, payload, expected)
        if isinstance(answer.payload, PropertyDescriptionResponse) and self.described:
            answer.payload.type_ = self.described
        if (
            isinstance(payload, PropertyValueRead)
            and payload.property_id == PID_MCB_TABLE
            and payload.object_index == 4
        ):
            # It holds all seven entries, the ones after the first empty.
            entries = self.properties[4, PID_MCB_TABLE].ljust(MCB_ENTRIES * 8, b"\0")
            start = (payload.start_index - 1) * 8
            assert answer.payload is not None
            answer.payload.data = entries[start : start + payload.count * 8]  # type: ignore[attr-defined]
        return answer
