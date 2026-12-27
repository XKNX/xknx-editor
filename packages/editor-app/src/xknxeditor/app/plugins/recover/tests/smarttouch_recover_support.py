from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.recover import smarttouch
from xknxeditor.app.plugins.recover.service import (
    RecoverEntry,
    RecoverService,
    _search_hooks,
)
from xknxeditor.app.programming import _image_for
from xknxeditor.recover import RecoveredDevice
from xknxeditor.recover import recover as recover_mod
from xknxeditor.recover.dossier import DeviceDossier
from xknxeditor.recover.read_config import RawGroupCommunication
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink


class FakeDevice:
    """A device that answers memory reads from its relative segments (object index -> base
    address and data) and keeps the reads it answered."""

    def __init__(self, segments: dict[int, tuple[int, bytes]]) -> None:
        self.segments = segments
        self.reads: list[tuple[int, int]] = []

    @classmethod
    def programmed(cls, device: Any) -> "FakeDevice":
        """A device holding the image the editor programs for ``device``."""
        image = _image_for(device)
        segments: dict[int, tuple[int, bytes]] = {}
        for n, segment in enumerate(device.app.program.static.code.relative_segment):
            data = next(
                b.memory.data
                for b in image.application_segments
                if b.object_index == segment.load_state_machine
                and b.memory.address == (segment.offset or 0)
            )
            segments[segment.load_state_machine] = ((n + 1) << 20, data)
        return cls(segments)

    def image(self) -> dict[int, bytes]:
        return {index: data for index, (_, data) in self.segments.items()}

    async def read_device_descriptor(self) -> int:
        return 0x07B0

    async def read_table_reference(self, object_index: int) -> int:
        return self.segments[object_index][0]

    async def read_memory(
        self, address: int, size: int, *, user: bool = False
    ) -> bytes:
        assert size > 0 and not user
        self.reads.append((address, size))
        for base, data in self.segments.values():
            if base <= address and address + size <= base + len(data):
                return data[address - base : address - base + size]
        raise AssertionError(f"Nothing at {address:#x}")


async def _read_back(
    monkeypatch: pytest.MonkeyPatch,
    fake: FakeDevice,
    application: Any,
    links: tuple[DecodedLink, ...] = (),
    group_objects: dict[int, DecodedGroupObject] | None = None,
) -> RecoveredDevice:
    """Read ``fake`` back as the recover plugin does, its tables giving ``links``."""

    async def dossier(_programmer: Any) -> DeviceDossier:
        return DeviceDossier()

    async def communication(*_args: Any, **_kwargs: Any) -> RawGroupCommunication:
        return RawGroupCommunication(
            None,
            sorted({link.group_address for link in links}),
            list(links),
            dict(group_objects or {}),
        )

    async def properties(*_args: Any, **_kwargs: Any) -> dict[Any, bytes]:
        return {}

    monkeypatch.setattr(recover_mod, "read_dossier", dossier)
    monkeypatch.setattr(recover_mod, "read_group_communication", communication)
    monkeypatch.setattr(recover_mod, "read_property_values", properties)
    return await recover_mod.recover_device(
        fake,  # type: ignore[arg-type]
        application,
        address="1.1.250",
        segment_read=smarttouch.segment_reader(application),
        **_search_hooks(application),
    )


def _add(
    proj: ProjectService, recovered: RecoveredDevice, application: Any, refs: Any
) -> int:
    entry = RecoverEntry(
        address=recovered.address,
        mask_version=0x07B0,
        application=application,
        product_ref_id=refs[0],
        hardware2program_ref_id=refs[1],
        recovered=recovered,
    )
    service = RecoverService(SimpleNamespace(project=proj))  # type: ignore[arg-type]
    assert service._add_recovered(entry), entry.error
    assert entry.device_id is not None
    return entry.device_id
