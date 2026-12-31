"""A download switches the communication of a group object without a link off. Read off the
device, that "off" is no choice of the user: the object communicates once it is linked."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._tested_device import (
    MASKS,
    application,
    object_ref,
)
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.programming import download_image
from xknxeditor.catalog.core.hardware import FactoryData
from xknxeditor.prod import Application
from xknxeditor.recover import RecoveredDevice, RecoveredParameters
from xknxeditor.recover.tables_decode import (
    DecodedGroupObject,
    DecodedLink,
    decode_com_object_table,
    decode_group_object_table_b,
)

_ADDRESS = "1.1.50"
_GROUP_ADDRESS = 0x0A03
_COMMUNICATION = 0x04
_READ = 0x08
# Where the application's group object table lies in memory, and a segment that is not it.
_TABLE_ADDRESS = 0x4200
_OTHER_ADDRESS = 0x4100
# The relative segments of a download: the group object table is the third.
_OBJECT_TABLE = 2
_LINKED, _UNLINKED, _THIRD = 1, 2, 3


def _factory_data(mask: str, *, holds_table: bool) -> FactoryData:
    """The factory image of a product, with the group object table or with other memory."""
    if mask == "MV-07B0":
        # Relative memory of the group object table object (3), or of another one.
        place = (12, 3 if holds_table else 4, 7, 0)
    else:
        place = (1, 0, 0, _TABLE_ADDRESS if holds_table else _OTHER_ADDRESS)
    raw = struct.pack("<Ii", 0x00010001, 1)
    raw += struct.pack("<IHHIIB", *place, 2, 1) + bytes(2)
    deflate = zlib.compressobj(wbits=-15)
    return FactoryData(deflate.compress(raw) + deflate.flush())


class _Setup:
    """A project with a device whose object 1 is linked, and what a download of it writes."""

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mask: str,
        factory: FactoryData | None = None,
        app: Application | None = None,
    ) -> None:
        self.mask = mask
        self.app = app or application(mask)
        self.catalog = CatalogService(tmp_path / "c.xknxcatalog")
        self.proj = ProjectService(self.catalog)
        self.proj.set_logger(Logger(LogService(), "project"))
        self.proj.new(tmp_path / "p.xknx")
        monkeypatch.setattr(self.catalog, "factory_image", lambda _program: factory)
        monkeypatch.setattr(self.proj, "_second_application_source", lambda _: None)
        monkeypatch.setattr(self.proj, "_resolve_app", lambda *_: self.app)
        monkeypatch.setattr(self.proj, "_application_source", lambda *_: None)
        node_id = self.proj.add_device("P-1", "HP-1", "Actuator", self.app)
        assert node_id is not None
        self.node_id = node_id
        self.link(node_id, _LINKED)

    def device(self, node_id: int) -> Device:
        device = self.proj.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def object(self, node_id: int, number: int) -> ComObject:
        found = self.device(node_id).find_com_object(object_ref(number))
        assert found is not None
        return found

    def link(self, node_id: int, number: int) -> None:
        ga = self.proj.create_group_address_value(_GROUP_ADDRESS + number)
        db_id = self.object(node_id, number).db_id
        assert ga is not None and db_id is not None
        self.proj.link_com_object_to_ga(db_id, ga, True)

    def table(self, node_id: int) -> bytes:
        """The group object table a download of the device writes."""
        device = self.device(node_id)
        image = download_image(device, self.proj.group_communication_for(device))
        if self.mask == "MV-07B0":
            return image.relative_segments[_OBJECT_TABLE].data
        return next(
            segment.data
            for segment in image.segments
            if segment.group_table and segment.address == _TABLE_ADDRESS
        )

    def flags_at(self, number: int) -> int:
        return 2 * number if self.mask == "MV-07B0" else 5 + 4 * number

    def flags(self, node_id: int, number: int) -> int:
        """The flag byte of an object in the table a download writes."""
        return self.table(node_id)[self.flags_at(number)]

    def recover(self, table: bytes, links: tuple[int, ...] = (_LINKED,)) -> int:
        """Add a device that holds ``table`` and a link of each object in ``links``."""
        objects: dict[int, DecodedGroupObject]
        if self.mask == "MV-07B0":
            objects = decode_group_object_table_b(table)
        else:
            objects = decode_com_object_table(table)
        entry = RecoverEntry(
            address=_ADDRESS,
            mask_version=int(self.mask[3:], 16),
            application=self.app,
            product_ref_id="P-1",
            hardware2program_ref_id="HP-1",
            recovered=RecoveredDevice(
                address=_ADDRESS,
                application_id=self.app.id,
                device_address=0x1132,
                group_addresses=[_GROUP_ADDRESS + number for number in links],
                links=[DecodedLink(_GROUP_ADDRESS + n, n, True) for n in links],
                group_objects=objects,
                parameters=RecoveredParameters(values={}, unknown=[]),
            ),
        )
        api = SimpleNamespace(project=self.proj, catalog=self.catalog)
        service = RecoverService(cast(Any, api))
        assert service._add_recovered(entry), entry.error  # pyright: ignore[reportPrivateUsage]
        assert entry.device_id is not None
        return entry.device_id


def _changed(table: bytes, offset: int, *, clear: int = 0, put: int = 0) -> bytes:
    changed = bytearray(table)
    changed[offset] = changed[offset] & ~clear | put
    return bytes(changed)


@pytest.mark.parametrize("mask", MASKS)
@pytest.mark.parametrize("elsewhere", [False, True])
def test_an_object_linked_after_recover_communicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mask: str, elsewhere: bool
) -> None:
    factory = _factory_data(mask, holds_table=False) if elsewhere else None
    setup = _Setup(tmp_path, monkeypatch, mask, factory)
    held = setup.table(setup.node_id)
    assert not held[setup.flags_at(_UNLINKED)] & _COMMUNICATION

    added = setup.recover(held)

    assert setup.object(added, _UNLINKED).flags.communication
    # As long as nothing is linked, the next download writes the table the device holds.
    assert setup.table(added) == held
    setup.link(added, _UNLINKED)
    assert setup.flags(added, _UNLINKED) & _COMMUNICATION
    setup.proj.close()


@pytest.mark.parametrize("mask", MASKS)
def test_a_linked_object_keeps_its_communication_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mask: str
) -> None:
    setup = _Setup(tmp_path, monkeypatch, mask)
    held = _changed(
        setup.table(setup.node_id), setup.flags_at(_LINKED), clear=_COMMUNICATION
    )
    added = setup.recover(held)
    assert not setup.object(added, _LINKED).flags.communication
    assert setup.table(added) == held
    setup.proj.close()


@pytest.mark.parametrize("mask", MASKS)
def test_with_the_table_in_the_factory_image_the_flag_is_the_objects_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mask: str
) -> None:
    setup = _Setup(tmp_path, monkeypatch, mask, _factory_data(mask, holds_table=True))
    built = setup.table(setup.node_id)
    # Such a download leaves the communication of an object without a link on.
    assert built[setup.flags_at(_UNLINKED)] & _COMMUNICATION
    held = _changed(built, setup.flags_at(_UNLINKED), clear=_COMMUNICATION)

    added = setup.recover(held)

    assert not setup.object(added, _UNLINKED).flags.communication
    assert setup.object(added, _THIRD).flags.communication
    assert setup.table(added) == held
    setup.proj.close()


@pytest.mark.parametrize("mask", MASKS)
def test_the_other_flags_and_the_priority_of_an_unlinked_object_are_taken_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mask: str
) -> None:
    setup = _Setup(tmp_path, monkeypatch, mask)
    # Read on, and the priority Alert (2) instead of Low (3).
    held = _changed(
        setup.table(setup.node_id), setup.flags_at(_UNLINKED), clear=0x03, put=_READ | 2
    )
    added = setup.recover(held)
    unlinked = setup.object(added, _UNLINKED)
    assert unlinked.flags.read and unlinked.priority == "Alert"
    assert unlinked.flags.communication
    assert setup.table(added) == held
    setup.proj.close()


@pytest.mark.parametrize("on_device", [False, True])
def test_a_product_without_the_flag_takes_what_the_device_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on_device: bool
) -> None:
    mask = "MV-07B0"
    text = (
        f'Number="{_UNLINKED}" FunctionText="Switch" ObjectSize="1 Bit" '
        'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag='
    )
    app = application(mask, {f'{text}"Enabled"': f'{text}"Disabled"'})
    setup = _Setup(tmp_path, monkeypatch, mask, app=app)
    assert not setup.object(setup.node_id, _UNLINKED).flags.communication
    held = _changed(
        setup.table(setup.node_id),
        setup.flags_at(_UNLINKED),
        put=_COMMUNICATION if on_device else 0,
    )
    added = setup.recover(held)
    assert setup.object(added, _UNLINKED).flags.communication is on_device
    setup.proj.close()
