from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.device import ComObjectFlags
from xknxeditor.app.plugins.project.service_mixins.carry_over import DevicePlace


class _FakeComObject:
    def __init__(self, ref_id: str, db_id: int) -> None:
        self.id = ref_id
        self.db_id = db_id
        self.flags = ComObjectFlags()
        self.priority = "Low"


class _FakeDevice:
    def __init__(self, node_id: int, refs: list[str]) -> None:
        self.node_id = node_id
        self.individual_address = "1.1.3"
        self.display_name = ""
        self.app = None
        self._by_ref = {ref: _FakeComObject(ref, i + 1) for i, ref in enumerate(refs)}

    def find_com_object(self, ref_id: str) -> _FakeComObject | None:
        return self._by_ref.get(ref_id)


class _FakeProject:
    def __init__(self, refs: list[str]) -> None:
        self.is_open = True
        self.io_lock = threading.RLock()
        self._device = _FakeDevice(node_id=7, refs=refs)
        self._next_ga = 100
        self.links: list[tuple[int, int, bool]] = []
        self.flags: list[tuple[str, str, bool]] = []
        self.params: list[tuple[str, str]] = []
        self.gas: list[int] = []
        self.addresses: list[tuple[int | None, int | None]] = []
        self.names: list[str] = []
        self.descriptions: list[tuple[int, str]] = []
        self.segments_for: list[str] = []
        self.programs_for: list[str | None] = []
        self.path = Path("site.xknx")
        self.download_generation = 1
        self.revision = 0
        self.unloaded_devices: list[Any] = []
        # The error the next ``add_device`` calls raise (None: they add the device).
        self.add_error: Exception | None = None
        self.add_calls = 0
        self.pretend_exists = False
        self.recalculated: tuple[int, list[str], bool] | None = None
        # The edits of each undo step: the number of edits made before it ended.
        self.undo_steps: list[int] = []
        # The project's history (what the topology lookup changed), and what was undone.
        self.history: list[str] = []
        self.undone: list[str] = []
        self.removed: list[int] = []
        # What a device took over from the one it replaces.
        self.places: list[DevicePlace] = []
        # The product of the device added last.
        self.product: tuple[str, str | None] = ("", None)

    def reading(self) -> contextlib.AbstractContextManager[bool]:
        return contextlib.nullcontext(True)

    def device_settings(self, node_id: int) -> Any:
        """Nobody changes the device here."""
        return None

    def device_place(self, node_id: int) -> DevicePlace:
        return DevicePlace(
            space_id=None,
            segment_id=1,
            trades=(),
            texts={},
            attributes={},
            additional_addresses=(),
            ip_config={},
            secure=False,
            lost=(),
        )

    def take_over_place(self, node_id: int, place: DevicePlace) -> list[str]:
        self.places.append(place)
        return []

    def set_device_text(self, node_id: int, *, name: str) -> None:
        self.names.append(name)

    def loaded_key_ids(self) -> frozenset[int]:
        return frozenset()

    @property
    def cursor(self) -> int:
        return len(self.history)

    def undo(self) -> bool:
        if not self.history:
            return False
        self.undone.append(self.history.pop())
        return True

    @property
    def devices(self) -> list[_FakeDevice]:
        return [self._device]

    def find_device_by_address(self, address: str) -> _FakeDevice | None:
        return self._device if self.pretend_exists else None

    def recalculate_params(
        self, node_id: int, ref_ids: list[str], *, stored: bool = False
    ) -> dict[str, Any]:
        self.recalculated = (node_id, ref_ids, stored)
        return {}

    @contextlib.contextmanager
    def one_undo_step(self, label: str | None = None) -> Iterator[None]:
        yield
        self.undo_steps.append(len(self.links) + len(self.flags))

    @contextlib.contextmanager
    def noticing_unsecured(self) -> Iterator[None]:
        yield

    def find_or_create_segment_for_address(
        self, address: str, hardware2program_ref_id: str | None = None
    ) -> int:
        self.segments_for.append(address)
        self.programs_for.append(hardware2program_ref_id)
        # E.g. the line created, or its medium changed.
        self.history.append(f"line of {address}")
        return 1

    def add_device(
        self,
        product_ref_id: str,
        h2p: str | None,
        name: str,
        app: Any,
        *,
        segment_id: int | None = None,
        address: int | None = None,
        parameters: list[tuple[str, str]] | None = None,
        with_additional_addresses: bool = True,
        product: Any = None,
    ) -> int:
        assert not with_additional_addresses
        self.add_calls += 1
        if self.add_error is not None:
            raise self.add_error
        self.addresses.append((segment_id, address))
        self.names.append(name)
        self.product = (product_ref_id, h2p)
        self.params.extend(parameters or [])
        return 7

    def create_group_address_value(self, value: int, name: str = "") -> int:
        self._next_ga += 1
        self.gas.append(value)
        return self._next_ga

    def link_com_object_to_ga(
        self, com_object_id: int, ga_id: int, is_sending: bool = False
    ) -> int:
        self.links.append((com_object_id, ga_id, is_sending))
        return len(self.links)

    def set_flag(self, device: Any, ref_id: str, flag: str, value: bool) -> None:
        self.flags.append((ref_id, flag, value))

    def set_device_description(
        self, node_id: int, old_description: str, new_description: str
    ) -> None:
        self.descriptions.append((node_id, new_description))

    def set_param(self, device: Any, ref_id: str, value: str) -> None:
        self.params.append((ref_id, value))

    def find_device_by_node_id(self, node_id: int) -> _FakeDevice | None:
        return self._device if node_id == self._device.node_id else None

    def get_device_info(self, node_id: int) -> Any:
        return SimpleNamespace(
            name="Its name",
            serial_number="",
            product_ref_id=self.product[0],
            hardware2program_ref_id=self.product[1],
        )

    def remove_device(self, node_id: int) -> None:
        self.removed.append(node_id)

    def project_code_page(self) -> str | None:
        return None


class _FakeAPI:
    def __init__(self, project: _FakeProject) -> None:
        self.project = project
        self.connection = SimpleNamespace(master=object())
