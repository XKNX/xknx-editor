"""A device that takes the place of one loaded with KNX Secure does not hold its keys: the next
download asks for its own device certificate. Tested with a real project."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.connection.service import (
    ConnectionService,
    DeviceCertificateRequired,
)
from xknxeditor.app.plugins.project.operations_service import (
    OperationsService,
    StartedDownload,
)
from xknxeditor.app.plugins.project.program_queue import DownloadTarget, QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.registry import ApplicationFacts
from xknxeditor.proj.core.fdsk import Fdsk

_OLD = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(16)))
_NEW = Fdsk(bytes.fromhex("00FA87654321"), bytes(range(16, 32)))


class _Bench:
    """A project with a device loaded securely, its certificate in the project."""

    def __init__(self, tmp_path: Path) -> None:
        _, self.project, _ = _project_with_device(tmp_path)
        self.project.set_project_password("test")
        self.project.add_device_certificate(_OLD.label)
        self.project.set_secure_commissioning(self.device, True)
        self.queued: list[QueueItem] = []
        operations: Any = OperationsService.__new__(OperationsService)
        operations._api = SimpleNamespace(project=self.project, log=Mock())
        operations.program_queue = SimpleNamespace(
            enqueue=self.queued.append, conflict=lambda item: None
        )
        self.operations: Any = operations
        connection: Any = ConnectionService.__new__(ConnectionService)
        connection.project_keys = self.project.device_keys
        connection.keyring = None
        self.connection: Any = connection
        self.downloaded(_OLD)

    @property
    def device(self) -> Any:
        (device,) = self.project.devices
        return device

    @property
    def loaded_key(self) -> bytes | None:
        keys = self.project.device_keys(self.device)
        return keys.loaded_tool_key if keys is not None else None

    def downloaded(self, device: Fdsk) -> None:
        """Record a complete secure download into the device with this serial number."""
        keys = self.project.device_keys(self.device)
        assert keys is not None
        self.operations._record_commissioning(
            SimpleNamespace(
                node_id=self.device.node_id,
                download_target=SimpleNamespace(matches=lambda _project: True),
            ),
            StartedDownload("full", tool_key=keys.tool_key),
            DownloadResult(
                serial_number=device.serial_number, secured=True, tool_key_loaded=True
            ),
        )

    def session_keys(self) -> tuple[bytes, ...]:
        """The keys the next download would open its session with, in order."""
        # What download_tool_key gives for a device whose application has Data Secure.
        keys = self.project.device_keys(self.device)
        assert keys is not None and keys.tool_key is not None
        security = self.connection._download_security(self.device, keys.tool_key)
        return security.keys

    def take_over(self) -> None:
        """Yes to the question about the device found in programming mode."""
        device = self.device
        item = QueueItem(
            node_id=device.node_id,
            address=device.individual_address or "",
            name=device.name,
            scope=DownloadScope.FULL,
            download_target=DownloadTarget.capture(self.project, device),
        )
        item.generation = self.project.download_generation
        self.operations._program_again_with(item, _NEW.serial_number)
        assert len(self.queued) == 1

    def type_in(self) -> None:
        self.project.set_device_commissioning(
            self.device.node_id, serial_number=serial_to_project(_NEW.serial_number)
        )


@pytest.fixture
def bench(tmp_path: Path) -> Iterator[_Bench]:
    result = _Bench(tmp_path)
    yield result
    result.project.close()


@pytest.mark.parametrize("replace", [_Bench.take_over, _Bench.type_in])
def test_the_new_device_needs_its_own_certificate(
    bench: _Bench, replace: Callable[[_Bench], None]
) -> None:
    old = bench.loaded_key
    assert old is not None and bench.session_keys()[0] == old

    replace(bench)

    assert bench.loaded_key is None
    with pytest.raises(DeviceCertificateRequired):
        bench.session_keys()
    bench.project.add_device_certificate(_NEW.label)
    assert bench.session_keys()[0] == _NEW.key
    # Downloaded, it holds the Tool Key itself.
    bench.downloaded(_NEW)
    assert bench.session_keys()[0] == bench.loaded_key is not None


def test_the_wrong_button_does_not_lose_the_key(bench: _Bench) -> None:
    old = bench.session_keys()
    bench.take_over()
    bench.project.set_device_commissioning(
        bench.device.node_id, serial_number=serial_to_project(_OLD.serial_number)
    )
    assert bench.session_keys() == old


def test_a_new_ip_secure_device_is_looked_for_in_programming_mode(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored serial number of a KNX IP Secure device loaded securely is taken for its own,
    without looking for a device in programming mode."""
    project: ProjectService = bench.project
    monkeypatch.setattr(
        project, "device_ip_domain_address", lambda _: (b"\xe0\x00\x17\x0c", False)
    )
    device = SimpleNamespace(
        node_id=bench.device.node_id,
        app=SimpleNamespace(facts=ApplicationFacts(1, 1, "MV-57B0", True)),
    )
    assert project.serial_number_known(device)  # pyright: ignore[reportArgumentType]
    bench.type_in()
    assert not project.serial_number_known(device)  # pyright: ignore[reportArgumentType]
