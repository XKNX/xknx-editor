"""The device's download is the application's own: the editor's image of a device the app
configured holds the clusters, the raw data and the capabilities where the app put them."""

import asyncio
import base64
from functools import cache
from types import SimpleNamespace
from typing import cast

from packages.download.tests.conftest import FakeDevice
from packages.vendor.tests.griesser_jax_support import (
    DCA_DEVICE,
    application,
    device_values,
    product_member,
)
from xknxeditor.download.image import DownloadImage, GroupCommunication, build_image
from xknxeditor.download.merge import resolve_download_controls
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.project_data import SeedDevice
from xknxeditor.prod.master import parse_master_xml
from xknxeditor.vendor.griesser.jax import named_values, sector_layout

# Object indices of the device: the application's interface object (50010) and the one
# telling the firmware's formats (50013).
MAPPING = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4, 6: 50010, 7: 50013}
CAPABILITIES = bytes.fromhex("aca0483780809000800c000a")


@cache
def _image() -> DownloadImage:
    seed = SimpleNamespace(
        parameters=[
            SimpleNamespace(ref_id=k, value=v)
            for k, v in device_values(DCA_DEVICE).items()
        ],
        module_instances=[],
        com_objects=[],
    )
    return build_image(
        application(),
        device=cast("SeedDevice", seed),
        group_communication=GroupCommunication(device_address=0x1101, links=()),
    )


def image() -> DownloadImage:
    application()
    device_values(DCA_DEVICE)
    return _image()


def _fake(mapping: dict[int, int]) -> FakeDevice:
    fake = FakeDevice(mapping, 0x07B0)
    fake.properties[0, 78] = bytes.fromhex("00EE00017009")
    fake.property_element_sizes[0, 78] = 6
    fake.properties[7, 67] = b"\x06"
    fake.property_element_sizes[7, 67] = 1
    fake.properties[0, 12] = b"\x00\xee"
    fake.property_element_sizes[0, 12] = 2
    fake.table_references = {i: 0x10000 * i for i in range(1, 6)}
    return fake


def _run(fake: FakeDevice, mapping: dict[int, int]) -> None:
    app = application()
    built = image()
    master = parse_master_xml(product_member("knx_master.xml"))
    controls = resolve_download_controls(
        app, master.raw, parameter_values=dict(built.procedure_parameters)
    )
    runner = LoadProcedureRunner(
        app, built, DeviceProgrammer(fake), controls=controls, object_types=mapping
    )
    asyncio.run(runner.run())


def test_the_image_holds_the_sectors_and_the_raw_data():
    app = application()
    values = named_values(app, device_values(DCA_DEVICE))
    layout = sector_layout(app)
    (segment,) = image().application_segments
    memory = segment.memory.data
    assert segment.object_index == 4
    assert len(memory) == layout.code_segment_size == 6148
    assert memory[0] == 1
    for i in range(layout.sector_count):
        word = memory[4 + 4 * i : 8 + 4 * i]
        assert int.from_bytes(word, "little") == int(values.get(f"Sector{i}", "0")), i
    raw = base64.b64decode(values["RawDataSectors"])
    offset = layout.raw_data_offset
    # The raw parameter's length comes first.
    assert memory[offset : offset + 4] == len(raw).to_bytes(4, "little")
    assert memory[offset + 4 : offset + 4 + len(raw)] == raw
    (capabilities,) = (
        p for p in image().properties if (p.object_type, p.property_id) == (50010, 71)
    )
    assert capabilities.data.startswith(CAPABILITIES)
    assert not capabilities.data[len(CAPABILITIES) :].strip(b"\0")


def test_the_load_procedure_writes_the_capabilities_and_the_segment():
    fake = _fake(MAPPING)
    _run(fake, MAPPING)
    assert fake.properties[6, 71].startswith(CAPABILITIES)
    base = fake.table_references[4]
    (segment,) = image().application_segments
    memory = segment.memory.data
    assert bytes(fake.memory.get(base + i, 0) for i in range(len(memory))) == memory


def test_a_device_without_the_format_object_is_programmed_all_the_same():
    mapping = {k: v for k, v in MAPPING.items() if v != 50013}
    fake = _fake(mapping)
    _run(fake, mapping)
    assert fake.properties[6, 71].startswith(CAPABILITIES)
