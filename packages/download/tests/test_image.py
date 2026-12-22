"""Tests for download image assembly."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from xknxeditor.download.errors import ImageError
from xknxeditor.download.image import (
    DownloadImage,
    GroupCommunication,
    MemorySegment,
    build_image,
)
from xknxeditor.download.project_data import GroupObjectLink, SeedDevice
from xknxeditor.namespaces.intermediate import ComObjectInstanceRef, ComObjectPriority
from xknxeditor.prod import load
from xknxeditor.prod.application import parse_application_xml

from .test_parameters_download_tables import _APP, _TABLE, _XML

_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "prod"
    / "tests"
    / "fixtures"
    / "gira_2gang_button_interface.knxprod"
)


def test_read_within_segment() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x100, data=bytes(range(16))),),
        properties=(),
    )
    assert image.read(0x104, 4) == bytes([4, 5, 6, 7])


def test_read_outside_segment_raises() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x100, data=bytes(4)),),
        properties=(),
    )
    with pytest.raises(ImageError, match="no image data"):
        image.read(0x100, 8)


def test_memory_segment_end() -> None:
    assert MemorySegment(address=0x100, data=bytes(4)).end == 0x104


def test_masked_writes_within_segment() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x100, data=bytes(range(16))),),
        properties=(),
    )
    assert image.masked_writes(0x104, 4) == [(0x104, bytes([4, 5, 6, 7]))]


def test_masked_writes_missing_range_is_none() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x100, data=bytes(4)),),
        properties=(),
    )
    # No segment overlaps 0x900: the programming data is missing (distinct from an
    # empty list, which means covered-but-nothing-to-write). The write path turns
    # this into an ImageError.
    assert image.masked_writes(0x900, 4) is None


def test_masked_writes_allocation_larger_than_segment_clips() -> None:
    """An allocation larger than the image data that fills it writes only the data.

    Regression: a memory-mapped group-address / association table ``LdCtrlAbsSegment``
    declares the table's full capacity (here 513 octets) while the image segment holds
    only the few used entries. ``masked_writes`` must still return the (clipped) image
    run, not ``None`` - requiring full containment made it report the range as missing,
    so the write path (``_abs_segment``'s ``if runs``) and the preflight silently skipped
    the association table and the device kept its stale group-address links, so
    re-linked com-objects sent nothing on the bus.
    """
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=b"\x04\x11\x27\x11\x2a"),),
        properties=(),
    )
    runs = image.masked_writes(0x4000, 513)
    assert runs == [(0x4000, b"\x04\x11\x27\x11\x2a")]


def test_masked_writes_overlapping_segments_write_each_octet_once() -> None:
    """A group object table built on the code segment that also holds the parameters
    (BIM M112) covers the parameter segment: each octet is written once, not per segment."""
    parameters = MemorySegment(
        address=0x43FE,
        data=bytes([0, 0, 0xA1, 0xA2, 0, 0, 0xB1, 0]),
        mask=bytes([0, 0, 0xFF, 0xFF, 0, 0, 0xFF, 0]),
    )
    table = MemorySegment(
        address=0x43FE,
        data=bytes([0x08, 0x01, 0xA1, 0xA2, 0x30, 0x31, 0xB1, 0x32]),
        mask=bytes([0xFF, 0xFF, 0, 0, 0, 0, 0, 0]),
        initialized_mask=b"\xff" * 8,
    )
    image = DownloadImage(segments=(parameters, table), properties=())
    assert image.masked_writes(0x43FE, 8, include_initialized=True) == [
        (0x43FE, bytes([0x08, 0x01, 0xA1, 0xA2, 0x30, 0x31, 0xB1, 0x32]))
    ]
    # Without the seed only the masked octets of both are written, still once each.
    assert image.masked_writes(0x43FE, 8) == [
        (0x43FE, bytes([0x08, 0x01, 0xA1, 0xA2])),
        (0x4404, bytes([0xB1])),
    ]


def test_masked_writes_seed_never_writes_over_an_encoded_octet() -> None:
    """A segment holding the group tables whose seed covers a parameter segment inside it
    (ABB A01C: 0x4300 inside 0x4196): the parameters' values are written, not the seed, in
    a full download too, whichever range the procedure writes."""
    table = MemorySegment(
        address=0x4196,
        data=bytes([0x02, 0x11, 0x05, 0x00, 0x00, 0x0A]),
        mask=bytes([0xFF, 0xFF, 0, 0, 0, 0]),
        initialized_mask=b"\xff" * 6,
        group_table=True,
    )
    parameters = MemorySegment(
        address=0x4198,
        data=bytes([0x01, 0x94, 0x11]),
        mask=b"\xff" * 3,
        initialized_mask=b"\xff" * 3,
    )
    image = DownloadImage(segments=(table, parameters), properties=())
    full = [(0x4196, bytes([0x02, 0x11, 0x01, 0x94, 0x11, 0x0A]))]
    assert image.masked_writes(0x4196, 6, include_initialized=True) == full
    assert image.masked_writes(0x4198, 3, include_initialized=True) == [
        (0x4198, bytes([0x01, 0x94, 0x11]))
    ]
    # The seed still fills what nothing encodes.
    assert MemorySegment(
        address=0, data=b"\x01\x02", mask=b"\xff\x00", initialized_mask=b"\xff\xff"
    ).seed_runs() == [(1, b"\x02")]


def test_masked_writes_later_segment_wins_an_overlapping_octet() -> None:
    """Where overlapping segments disagree, the octet of the later one is written, as the
    device would hold it after both writes."""
    first = MemorySegment(address=0x100, data=b"\x01\x02\x03\x04")
    second = MemorySegment(address=0x102, data=b"\xaa\xbb\xcc")
    image = DownloadImage(segments=(first, second), properties=())
    assert image.masked_writes(0x100, 5) == [(0x100, b"\x01\x02\xaa\xbb\xcc")]
    assert image.masked_writes(0x101, 2) == [(0x101, b"\x02\xaa")]


def test_build_image_from_project_device() -> None:
    registry = load(_FIXTURE)
    applications = [
        app for app in registry.applications.values() if app.dynamic_ui() is not None
    ]
    assert applications
    application = applications[0]

    # A device with no configured parameters/modules must yield the same image
    # as the plain default build (seeding with empty project data is a no-op).
    device = cast(
        "SeedDevice",
        SimpleNamespace(parameters=[], module_instances=[], com_objects=[]),
    )
    seeded = build_image(application, device=device)
    default = build_image(application)

    assert isinstance(seeded, DownloadImage)
    assert {s.address for s in seeded.segments} == {s.address for s in default.segments}


def test_build_image_from_fixture() -> None:
    registry = load(_FIXTURE)
    applications = [
        app for app in registry.applications.values() if app.dynamic_ui() is not None
    ]
    assert applications, "fixture should contain at least one application"

    image = build_image(applications[0])

    assert isinstance(image, DownloadImage)
    # every assembled segment carries data at a concrete address
    for segment in image.segments:
        assert segment.data
        assert segment.address >= 0


def test_build_image_without_a_dynamic_section() -> None:
    # An application without parameters (e.g. an interface) has nothing to encode but still loads.
    from copy import deepcopy

    from xknxeditor.prod import Application

    original = next(iter(load(_FIXTURE).applications.values()))
    program = deepcopy(original.program)
    program.dynamic = None
    application = Application(program, original.version, original.manufacturer_id)
    assert application.dynamic_ui() is None
    image = build_image(application)
    assert isinstance(image, DownloadImage)


_OBJECT = f"{_APP}_O-1_R-1"
_LINKED = GroupCommunication(
    device_address=0x1101,
    links=(
        GroupObjectLink(com_object_ref_id=_OBJECT, group_address=0x0801, sending=True),
    ),
)


def _priority_image(
    mask: str = "MV-0020",
    *,
    product: str = "Low",
    device: str | None = None,
    seeded: bool = False,
) -> DownloadImage:
    """The image with the priority of object 1 from the product data and, with ``device``,
    changed in the project: in the evaluator, or ``seeded`` from a project device."""
    before, number, after = _XML.partition('Number="1"')
    after = after.replace('Priority="Low"', f'Priority="{product}"', 1)
    xml = (before + number + after).replace("MV-0020", mask)
    application = parse_application_xml(xml.encode(), "M-00FA")[0]
    if seeded:
        com_object = SimpleNamespace(
            ref_id=_OBJECT,
            channel_id=None,
            priority=device,
            read_flag=None,
            write_flag=None,
            communication_flag=None,
            transmit_flag=None,
            update_flag=None,
            read_on_init_flag=None,
        )
        seed = SimpleNamespace(
            parameters=[], module_instances=[], com_objects=[com_object]
        )
        return build_image(
            application,
            device=cast("SeedDevice", seed),
            group_communication=_LINKED,
        )
    ui = application.dynamic_ui()
    assert ui is not None
    # As the editor does: a reference for each group object the device has.
    for number in range(3):
        ui.set_com_obj_instance_ref(
            f"{_APP}_O-{number}_R-1",
            ComObjectInstanceRef(ref_id=f"{_APP}_O-{number}_R-1"),
        )
    if device is not None:
        ui.set_com_obj_instance_ref(
            _OBJECT,
            ComObjectInstanceRef(ref_id=_OBJECT, priority=ComObjectPriority(device)),
        )
    return build_image(application, ui=ui, group_communication=_LINKED)


@pytest.mark.parametrize("seeded", [False, True])
@pytest.mark.parametrize(
    ("product", "device", "bits"),
    [
        ("Low", None, 3),
        ("High", None, 1),
        ("Low", "High", 1),
        ("Low", "Alert", 2),
        ("High", "Low", 3),
    ],
)
def test_the_flag_byte_has_the_priority_of_the_device(
    product: str, device: str | None, bits: int, seeded: bool
) -> None:
    image = _priority_image(product=product, device=device, seeded=seeded)
    # The count, the RAM flags pointer, then 3 octets per object: the second is the flags.
    ((_, flags),) = image.masked_writes(_TABLE + 2 + 3 * 1 + 1, 1)
    assert flags[0] & 0x03 == bits


@pytest.mark.parametrize("mask", ["MV-0012", "MV-0020", "MV-0701", "MV-07B0"])
@pytest.mark.parametrize("priority", ["High", "Alert"])
def test_a_changed_priority_gives_the_image_of_a_product_with_it(
    mask: str, priority: str
) -> None:
    changed = _priority_image(mask, device=priority)
    assert changed == _priority_image(mask, product=priority)
    assert changed != _priority_image(mask)
