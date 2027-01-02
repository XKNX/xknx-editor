"""Recording a successful download in the project."""

from __future__ import annotations

import re
import sqlite3
import zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call

import pytest

from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import downloads
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import MasterResetRefused
from xknxeditor.download.master_reset import MasterResetResult
from xknxeditor.proj.core.fdsk import Fdsk


def _record(scope: str, serial: bytes | None = None) -> MagicMock:
    service = MagicMock()
    ProjectService.record_download(service, 7, scope, serial)
    return service.set_device_commissioning


def test_full_download_marks_everything_loaded() -> None:
    call = _record("full", b"\x00\xfa\x01\x02\x03\x04")
    ((args, kwargs),) = call.call_args_list
    assert args == (7,)
    assert kwargs["serial_number"] == "APoBAgME"
    assert kwargs["last_download"]
    assert all(
        kwargs[flag]
        for flag in (
            "individual_address_loaded",
            "application_program_loaded",
            "communication_part_loaded",
            "medium_config_loaded",
            "parameters_loaded",
        )
    )


def test_partial_scopes_set_only_their_part() -> None:
    ((_, kwargs),) = _record("par").call_args_list
    assert kwargs == {
        "serial_number": None,
        "last_download": kwargs["last_download"],
        "mac_address": None,
        "parameters_loaded": True,
        # A download leaves the device's "Last Modified" as it was.
        "download": True,
        # The address it is found at comes later (see record_found_ip).
        "ip_address": None,
        # Only an unload clears what the device no longer holds.
        "clear_load_data": False,
        "clear_network": False,
        "binary_updates": {},
        "filter_table_digest": None,
    }
    ((_, kwargs),) = _record("ia").call_args_list
    assert kwargs["individual_address_loaded"] is True


def _tool_key(service: ProjectService, device: Any) -> bytes:
    keys = service.device_keys(device)
    assert keys is not None and keys.tool_key is not None
    return keys.tool_key


def test_unload_clears_the_download_time() -> None:
    ((_, kwargs),) = _record("unload").call_args_list
    assert kwargs["last_download"] is None
    assert kwargs["application_program_loaded"] is False
    # The application only: the device keeps its address.
    assert "individual_address_loaded" not in kwargs
    ((_, kwargs),) = _record("unload_all").call_args_list
    assert kwargs["last_download"] is None
    assert kwargs["individual_address_loaded"] is False
    assert kwargs["medium_config_loaded"] is False


def test_a_factory_reset_by_an_unload_gives_the_device_its_fdsk_back() -> None:

    service = MagicMock()
    device = object()
    ProjectService.record_secure_download(
        service,
        device,
        DownloadResult(factory_reset=True),
        None,
    )
    service.record_factory_reset.assert_called_once_with(device)


def test_a_device_switched_to_plain_holds_no_tool_key_any_more(tmp_path: Path) -> None:
    """Else every later download would reach it with that key and switch it to plain again."""
    _, project, _ = _project_with_device(tmp_path)
    fdsk = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(16)))
    project.set_project_password("test")
    project.add_device_certificate(fdsk.label)
    (device,) = project.devices
    project.set_device_commissioning(
        device.node_id, serial_number=serial_to_project(fdsk.serial_number)
    )
    project.set_secure_commissioning(device, True)
    tool_key = _tool_key(project, device)
    project.record_secure_download(
        device, DownloadResult(tool_key_loaded=True, secured=True), tool_key
    )
    project.set_secure_commissioning(device, False)

    # Without the certificate the device keeps the key, and the project knows it.
    kept = DownloadResult(secured=True, answered_key=tool_key)
    project.record_secure_download(device, kept, None)
    keys = project.device_keys(device)
    assert keys is not None and keys.held == (tool_key,)

    restored = DownloadResult(
        secured=True, answered_key=fdsk.key, factory_key_restored=True
    )
    project.record_secure_download(device, restored, None)
    keys = project.device_keys(device)
    assert keys is not None and (keys.held, keys.fdsk) == ((), fdsk.key)
    project.close()


def test_unknown_scope_records_nothing() -> None:
    _record("eval").assert_not_called()


def test_an_unload_clears_what_the_device_no_longer_holds() -> None:
    ((_, kwargs),) = _record("unload", b"\x00\xfa\x01\x02\x03\x04").call_args_list
    assert (kwargs["clear_load_data"], kwargs["clear_network"]) == (True, False)
    # Nothing read during an unload is recorded.
    assert kwargs["serial_number"] is None
    ((_, kwargs),) = _record("unload_all").call_args_list
    assert (kwargs["clear_load_data"], kwargs["clear_network"]) == (True, True)


def test_a_partial_download_with_the_ip_settings_marks_them_loaded() -> None:
    service = MagicMock()
    ProjectService.record_download(service, 7, "grp", None, medium_config=True)
    ((_, kwargs),) = service.set_device_commissioning.call_args_list
    assert kwargs["communication_part_loaded"] is True
    assert kwargs["medium_config_loaded"] is True
    assert "parameters_loaded" not in kwargs


def _parts(**loaded: bool):
    from types import SimpleNamespace

    from xknxeditor.download.scope import DownloadScope

    flags = {
        "individual_address_loaded": True,
        "application_program_loaded": True,
        "parameters_loaded": True,
        "communication_part_loaded": True,
        "medium_config_loaded": True,
        **loaded,
    }
    service = MagicMock()
    service.get_device_info.return_value = SimpleNamespace(**flags)
    return ProjectService.download_parts(service, 7, DownloadScope.PARTIAL)


def test_a_partial_download_loads_what_the_device_needs() -> None:
    from xknxeditor.download.scope import DownloadScope, PartialDownload

    # The 1.0.47 case: group addresses linked after the last download.
    assert _parts(communication_part_loaded=False) == PartialDownload(
        DownloadScope.GROUP_COMMUNICATION
    )
    assert _parts(parameters_loaded=False, medium_config_loaded=False) == (
        PartialDownload(DownloadScope.PARAMETERS, medium_config=True)
    )
    assert _parts(individual_address_loaded=False).scope is DownloadScope.FULL


@pytest.mark.parametrize(("yes", "no"), [("1", "0"), ("true", "false")])
@pytest.mark.parametrize("addressed", [True, False])
def test_an_imported_device_needs_only_its_group_communication(
    tmp_path: Path, yes: str, no: str, addressed: bool
) -> None:
    """ETS 4 writes what is loaded as "1" and "0", later versions as "true" and "false"."""
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.download.scope import DownloadScope, PartialDownload

    loaded = (
        f'IndividualAddressLoaded="{yes}" ApplicationProgramLoaded="{yes}" '
        f'CommunicationPartLoaded="{no}" MediumConfigLoaded="{yes}" '
        f'ParametersLoaded="{yes}"'
    )
    source = tmp_path / "ets.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(source, "w") as changed,
    ):
        for name in original.namelist():
            data = original.read(name)
            if name.endswith("/0.xml"):
                data, count = re.subn(
                    rb'(<DeviceInstance [^>]*?)Address="1"',
                    rb"\1" + (b'Address="1" ' if addressed else b"") + loaded.encode(),
                    data,
                )
                assert count == 1
            changed.writestr(name, data)
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.import_knxproj(source, tmp_path / "p.xknx")
    try:
        (device,) = service.devices
        assert service.download_parts(
            device.node_id, DownloadScope.PARTIAL
        ) == PartialDownload(DownloadScope.GROUP_COMMUNICATION)
        assert service.pending_downloads() == {device.node_id: ("group_communication",)}
    finally:
        service.close()


def test_other_scopes_are_loaded_as_they_are() -> None:
    from xknxeditor.download.scope import DownloadScope, PartialDownload

    service = MagicMock()
    parts = ProjectService.download_parts(service, 7, DownloadScope.PARAMETERS)
    assert parts == PartialDownload(DownloadScope.PARAMETERS)
    service.get_device_info.assert_not_called()


def test_a_device_not_in_the_project_gets_a_full_download() -> None:
    from xknxeditor.download.scope import DownloadScope

    service = MagicMock()
    service.get_device_info.return_value = None
    parts = ProjectService.download_parts(service, 7, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.FULL


def test_the_ip_settings_go_with_a_full_download_or_when_changed() -> None:
    from xknxeditor.download.scope import DownloadScope, PartialDownload

    service = MagicMock()
    service.ip_download_config.return_value = "settings"
    device = object()
    for parts, settings in (
        (PartialDownload(DownloadScope.FULL), "settings"),
        (PartialDownload(DownloadScope.APPLICATION), "settings"),
        (PartialDownload(DownloadScope.PARAMETERS), None),
        (PartialDownload(DownloadScope.GROUP_COMMUNICATION, True), "settings"),
    ):
        assert ProjectService.download_ip_config(service, device, parts) == settings


def test_the_ip_secure_settings_go_with_the_ip_settings() -> None:
    """A partial download writes them after a change; what it did not write is not recorded."""
    from xknxeditor.download.scope import DownloadScope, PartialDownload

    service = MagicMock()
    service.ip_secure_config.return_value = "secrets"
    device, keyring = object(), object()
    for parts, settings in (
        (PartialDownload(DownloadScope.FULL), "secrets"),
        (PartialDownload(DownloadScope.APPLICATION), "secrets"),
        (PartialDownload(DownloadScope.PARAMETERS), None),
        (PartialDownload(DownloadScope.PARAMETERS, True), "secrets"),
        (PartialDownload(DownloadScope.UNLOAD), None),
    ):
        assert (
            ProjectService.download_ip_secure(service, device, parts, keyring)
            == settings
        )
    service.ip_secure_config.assert_called_with(device, keyring)


# -- with a real project ------------------------------------------------------------------------

_SERIAL = b"\x00\xfa\x01\x02\x03\x04"
_OTHER = b"\x00\xfa\x01\x02\x03\x05"


@pytest.fixture
def loaded(tmp_path: Path) -> Iterator[tuple[ProjectService, Any]]:
    """A project with a device that was downloaded completely."""
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,
    )

    _, service, _ = _project_with_device(tmp_path)
    device = service.devices[0]
    service.record_download(device.node_id, "full", _SERIAL)
    assert service.pending_downloads() == {}
    yield service, device
    service.close()


_NOT_THE_ADDRESS = (
    "application_program",
    "parameters",
    "group_communication",
    "medium_config",
)


@pytest.mark.parametrize("scope", ["ia", "ia_overwrite"])
def test_the_address_in_another_device_leaves_the_rest_to_load(
    loaded: tuple[ProjectService, Any], scope: str
) -> None:
    service, device = loaded
    node = device.node_id
    # The same device, and one whose serial number cannot be read.
    for serial in (_SERIAL, None):
        service.record_download(node, scope, serial)
        assert service.pending_downloads() == {}
    service.record_download(node, scope, _OTHER)
    assert set(service.pending_downloads()[node]) == set(_NOT_THE_ADDRESS)
    assert service.undo()
    assert set(service.pending_downloads()[node]) == set(_NOT_THE_ADDRESS)
    service.record_download(node, "full")
    assert service.pending_downloads() == {}


def test_the_first_serial_number_read_changes_nothing_loaded(
    loaded: tuple[ProjectService, Any],
) -> None:
    service, device = loaded
    service.set_device_commissioning(device.node_id, serial_number="")
    service.record_download(device.node_id, "ia", _OTHER)
    assert service.pending_downloads() == {}


def test_a_serial_number_taken_over_is_that_of_another_device(
    loaded: tuple[ProjectService, Any],
) -> None:
    """The secured device in programming mode replaces the project's: recorded before the second
    attempt, which then finds the serial number it expects."""
    from types import SimpleNamespace

    from xknxeditor.app.plugins.project.operations_service import OperationsService

    service, device = loaded
    node = device.node_id
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(project=service)
    # Also while the download of the device holds it.
    service.set_programming_guard(lambda _: "busy")
    plugin.set_serial_number(device, _OTHER, taken_over=True)
    service.set_programming_guard(lambda _: None)
    everything = {"individual_address", *_NOT_THE_ADDRESS}
    assert set(service.pending_downloads()[node]) == everything
    assert service.undo()
    assert set(service.pending_downloads()[node]) == everything
    service.record_download(node, "ia", _OTHER)
    assert set(service.pending_downloads()[node]) == set(_NOT_THE_ADDRESS)


@pytest.mark.parametrize("confirmed", [True, False])
@pytest.mark.parametrize(
    ("code", "lost"),
    [
        (1, set()),
        (2, {"individual_address", *_NOT_THE_ADDRESS}),
        (3, {"individual_address"}),
        (4, {"application_program", "parameters", "group_communication"}),
        (5, {"parameters"}),
        (6, {"group_communication"}),
        (7, set(_NOT_THE_ADDRESS)),
    ],
)
def test_a_master_reset_takes_its_part_of_the_device(
    loaded: tuple[ProjectService, Any], code: int, lost: set[str], confirmed: bool
) -> None:
    service, device = loaded
    service.set_project_password("test")
    service.set_secure_commissioning(device, True)
    service.set_tool_key_loaded(device, _tool_key(service, device))
    service.record_download(device.node_id, "full", _SERIAL)
    before = service.cursor
    # The reset runs in the queue, which holds the device.
    service.set_programming_guard(lambda _: "busy")
    service.record_master_reset(device, code, confirmed=confirmed)
    service.set_programming_guard(lambda _: None)

    def pending() -> set[str]:
        return set(service.pending_downloads().get(device.node_id, ()))

    assert pending() == lost
    keys = service.device_keys(device)
    # Only the factory reset with the address gives the device its FDSK back. Without a
    # confirmation it may hold its Tool Key still, which the project could not get back.
    assert keys is not None
    assert (keys.loaded_tool_key is None) == (code == 2 and confirmed)
    if lost:
        assert service.undo()
        assert service.cursor == before
        assert pending() == lost


class _Reset:
    """A factory reset that keeps the address, running in the queue of a real project; the
    connection is a stand-in."""

    def __init__(self, project: ProjectService, device: Any) -> None:
        from xknxeditor.app.plugins.base import PluginAPI
        from xknxeditor.app.plugins.project.operations_service import OperationsService

        connection = MagicMock(busy=None, xknx=object())
        connection.busy_for_queue.return_value = False
        connection.take_refusal.return_value = None
        connection.take_ended_operations.return_value = []
        connection.connection_label.return_value = "USB"
        self.answer: Future[Any] = Future()
        connection.master_reset_device.return_value = self.answer
        self.project = project
        self.node_id: int = device.node_id
        self.log = MagicMock()
        self.operations = OperationsService(
            PluginAPI(1, project, MagicMock(), connection, self.log)
        )
        item = self.operations.enqueue_action(self.node_id, "reset", erase_code=7)
        assert item is not None and item.future is self.answer, item

    def end(self, *, confirmed: bool) -> None:
        self.answer.set_result(MasterResetResult(confirmed=confirmed))
        self.operations.tick()

    def pending(self) -> set[str]:
        return set(self.project.pending_downloads().get(self.node_id, ()))


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_master_reset_is_recorded_after_save_as(
    loaded: tuple[ProjectService, Any], tmp_path: Path, confirmed: bool
) -> None:
    service, device = loaded
    reset = _Reset(service, device)
    service.save_as(tmp_path / "copy.xknx")
    # How it ends is not known yet, and goes on into the new file.
    assert reset.pending() == set()
    reset.end(confirmed=confirmed)
    assert reset.pending() == set(_NOT_THE_ADDRESS)


def test_closing_the_project_during_a_master_reset_records_it_as_not_confirmed(
    loaded: tuple[ProjectService, Any],
) -> None:
    service, device = loaded
    path = service.path
    assert path is not None
    reset = _Reset(service, device)
    service.close()
    service.open(path)
    assert reset.pending() == set(_NOT_THE_ADDRESS)
    # The project opened again may have been changed meanwhile: what comes later is not its own.
    service.record_download(reset.node_id, "full", _SERIAL)
    reset.end(confirmed=True)
    assert reset.pending() == set()


def test_a_master_reset_is_not_recorded_in_another_project_that_closes(
    loaded: tuple[ProjectService, Any], tmp_path: Path
) -> None:
    service, device = loaded
    path = service.path
    assert path is not None
    reset = _Reset(service, device)
    service.close()
    service.open(path)
    service.record_download(reset.node_id, "full", _SERIAL)
    # The reset still runs while this project closes too.
    service.close()
    service.open(path)
    assert reset.pending() == set()


def test_closing_the_project_right_after_a_refused_master_reset_records_nothing(
    loaded: tuple[ProjectService, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project closes before the UI thread has taken the result."""
    service, device = loaded
    path = service.path
    assert path is not None
    reset = _Reset(service, device)
    monkeypatch.setattr(reset.operations.program_queue, "_submit", lambda _: None)
    reset.answer.set_exception(MasterResetRefused(7, 0, 2))
    service.close()
    service.open(path)
    assert reset.pending() == set()


def test_closing_the_project_right_after_a_master_reset_records_how_it_ended(
    loaded: tuple[ProjectService, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, device = loaded
    path = service.path
    assert path is not None
    reset = _Reset(service, device)
    monkeypatch.setattr(reset.operations, "_when_project_free", lambda _: None)
    monkeypatch.setattr(reset.operations.program_queue, "_submit", lambda _: None)
    record = MagicMock(wraps=service.record_master_reset)
    monkeypatch.setattr(service, "record_master_reset", record)
    reset.answer.set_result(MasterResetResult(confirmed=True))
    service.close()
    assert [call.kwargs for call in record.call_args_list] == [{"confirmed": True}]
    service.open(path)
    assert reset.pending() == set(_NOT_THE_ADDRESS)


def test_the_project_closes_when_a_master_reset_cannot_be_recorded(
    loaded: tuple[ProjectService, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, device = loaded
    reset = _Reset(service, device)
    monkeypatch.setattr(
        service, "record_master_reset", MagicMock(side_effect=OSError("disk full"))
    )
    service.close()
    assert not service.is_open
    warning = reset.log.warning.call_args
    assert warning.args == ("master reset not recorded",)
    assert warning.kwargs["error"] == "disk full"


@pytest.mark.parametrize("confirmed", [True, False])
def test_an_unload_by_a_factory_reset_keeps_the_keys_until_it_is_confirmed(
    loaded: tuple[ProjectService, Any], confirmed: bool
) -> None:
    from types import SimpleNamespace

    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.download.download import DownloadResult
    from xknxeditor.proj.core.fdsk import Fdsk

    service, device = loaded
    node = device.node_id
    certificate = Fdsk(_SERIAL, bytes(range(16)))
    service.set_project_password("test")
    service.add_device_certificate(certificate.label)
    service.set_secure_commissioning(device, True)
    service.set_tool_key_loaded(device, _tool_key(service, device))
    service.record_download(node, "full", _SERIAL)
    before = service.device_keys(device)
    assert before is not None and before.loaded_tool_key and before.fdsk

    operations: Any = OperationsService.__new__(OperationsService)
    operations._api = SimpleNamespace(project=service)
    operations._record_commissioning(
        node,
        "unload_all",
        DownloadResult(
            secured=True, factory_reset=confirmed, reset_unconfirmed=not confirmed
        ),
        target=SimpleNamespace(matches=lambda project: True),
    )

    # Either way everything has to be loaded again.
    assert set(service.pending_downloads()[node]) == {
        "individual_address",
        *_NOT_THE_ADDRESS,
    }
    keys = service.device_keys(device)
    assert keys is not None
    if confirmed:
        assert keys.loaded_tool_key is None
    else:
        # The device is reached with its Tool Key, or with the FDSK of its certificate, which
        # the project finds by the serial number.
        assert keys == before


def test_a_changed_ip_secure_password_has_to_be_loaded(
    loaded: tuple[ProjectService, Any],
) -> None:
    service, device = loaded
    node = device.node_id
    service.set_project_password("test")
    changes: tuple[dict[str, Any], ...] = (
        {"authentication_code": "code-1"},
        {"commissioning_password": "password-1"},
        {"interface_password": ("BI-1", "tunnel-1")},
        {"secure_tunnelling": False},
    )
    for change in changes:
        steps = len(service.history())
        service.set_ip_secure_settings(device, **change)
        assert service.pending_downloads() == {node: ("medium_config",)}
        assert len(service.history()) == steps
        service.record_download(node, "par", medium_config=True)
        # The same again changes nothing.
        service.set_ip_secure_settings(device, **change)
        assert service.pending_downloads() == {}


def test_a_device_that_is_not_loaded_gets_the_application_with_the_next_partial_download(
    loaded: tuple[ProjectService, Any],
) -> None:
    from xknxeditor.download.scope import DownloadScope

    service, device = loaded
    node = device.node_id
    service.record_download(node, "full", _SERIAL)
    # Recorded while the queue still holds the device.
    service.set_programming_guard(lambda _: "busy")
    service.record_application_not_loaded(node)
    service.set_programming_guard(lambda _: None)

    lost = {"application_program", "group_communication"}
    assert set(service.pending_downloads()[node]) == lost
    parts = service.download_parts(node, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.APPLICATION
    info = service.get_device_info(node)
    assert info is not None and info.individual_address_loaded
    # The device told it, so undo leaves it.
    assert service.undo()
    assert set(service.pending_downloads()[node]) == lost
    service.record_download(node, "ap1")
    assert service.pending_downloads() == {}


@pytest.mark.parametrize(
    ("scope", "medium", "lost"),
    [
        ("full", False, set(_NOT_THE_ADDRESS)),
        ("ap1", False, set(_NOT_THE_ADDRESS)),
        ("par", False, {"application_program", "parameters"}),
        ("grp", True, {"application_program", "group_communication", "medium_config"}),
        ("ia", False, set()),
        ("unload", False, set(_NOT_THE_ADDRESS) - {"medium_config"}),
        ("unload_all", False, set(_NOT_THE_ADDRESS)),
    ],
)
def test_an_interrupted_download_leaves_its_parts_not_loaded(
    loaded: tuple[ProjectService, Any], scope: str, medium: bool, lost: set[str]
) -> None:
    from xknxeditor.download.scope import DownloadScope

    service, device = loaded
    node = device.node_id
    service.record_download(node, "full", _SERIAL)
    assert service.pending_downloads() == {}
    # Recorded while the queue still holds the device.
    service.set_programming_guard(lambda _: "busy")
    service.record_interrupted_download(node, scope, medium_config=medium)
    service.set_programming_guard(lambda _: None)

    def pending() -> set[str]:
        return set(service.pending_downloads().get(node, ()))

    assert pending() == lost
    # The device did not confirm another address, and it is still the same device.
    info = service.get_device_info(node)
    assert info is not None and info.individual_address_loaded
    assert info.serial_number == serial_to_project(_SERIAL)
    if lost:
        # The device does not run the application any more: the next partial download loads all
        # of it. It happened on the bus, so undo leaves it.
        parts = service.download_parts(node, DownloadScope.PARTIAL)
        assert parts.scope is DownloadScope.APPLICATION
        assert service.undo()
        assert pending() == lost
    service.record_download(node, "ap1")
    assert pending() == set()


@pytest.fixture
def after_a_crash(
    loaded: tuple[ProjectService, Any], tmp_path: Path
) -> Iterator[Callable[..., ProjectService]]:
    """Opens the project file as an editor finds it when the one before ended without closing."""
    opened: list[ProjectService] = []

    def reopen(password: str | None = None) -> ProjectService:
        path = loaded[0].path
        assert path is not None
        left = tmp_path / f"left{len(opened)}.xknx"
        with (
            closing(sqlite3.connect(path)) as source,
            closing(sqlite3.connect(left)) as copy,
        ):
            source.backup(copy)
        catalog = loaded[0]._catalog  # pyright: ignore[reportPrivateUsage]
        service = ProjectService(catalog)
        service.set_logger(Logger(LogService(), "project"))
        opened.append(service)
        service.open(left, password)
        return service

    yield reopen
    for service in opened:
        service.close()


@pytest.mark.parametrize(
    ("scope", "medium", "lost"),
    [
        ("full", False, set(_NOT_THE_ADDRESS)),
        ("par", False, {"application_program", "parameters"}),
        ("grp", True, {"application_program", "group_communication", "medium_config"}),
        ("ia", False, set[str]()),
        ("unload", False, set(_NOT_THE_ADDRESS) - {"medium_config"}),
    ],
)
def test_a_download_the_editor_did_not_survive_leaves_its_parts_not_loaded(
    loaded: tuple[ProjectService, Any],
    after_a_crash: Callable[..., ProjectService],
    scope: str,
    medium: bool,
    lost: set[str],
) -> None:
    service, device = loaded
    node = device.node_id
    service.note_running_download(node, scope, medium_config=medium)
    # Nothing is lost as long as the editor runs it.
    assert service.pending_downloads() == {}
    later = after_a_crash()
    assert set(later.pending_downloads().get(node, ())) == lost
    # Loaded again, it stays loaded.
    later.record_download(node, "full", _SERIAL)
    path = later.path
    assert path is not None
    later.close()
    later.open(path)
    assert later.pending_downloads() == {}


def test_a_download_that_ended_leaves_nothing_behind(
    loaded: tuple[ProjectService, Any], after_a_crash: Callable[..., ProjectService]
) -> None:
    service, device = loaded
    # Also when none was noted.
    service.drop_running_download(device.node_id)
    service.note_running_download(device.node_id, "full")
    service.drop_running_download(device.node_id)
    assert after_a_crash().pending_downloads() == {}


def test_the_download_of_another_running_editor_is_not_cut_off(
    loaded: tuple[ProjectService, Any],
    after_a_crash: Callable[..., ProjectService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, device = loaded
    service.note_running_download(device.node_id, "full")
    monkeypatch.setattr(downloads, "with_project", lambda *_: ["the other editor"])
    second = after_a_crash()
    assert second.pending_downloads() == {}
    # That one has ended too, without recording it.
    monkeypatch.undo()
    path = second.path
    assert path is not None
    second.close()
    second.open(path)
    assert device.node_id in second.pending_downloads()


def test_a_secure_download_the_editor_did_not_survive_keeps_its_tool_key(
    loaded: tuple[ProjectService, Any], after_a_crash: Callable[..., ProjectService]
) -> None:
    """Whether the device took it is open, so the project must not lose it."""
    service, device = loaded
    service.set_project_password("test")
    service.set_secure_commissioning(device, True)
    key = _tool_key(service, device)
    service.note_running_download(device.node_id, "full")
    later = after_a_crash("test")
    (after,) = later.devices
    later.set_secure_commissioning(after, False)
    keys = later.device_keys(after)
    assert keys is not None and keys.loaded_tool_key == key


def test_a_download_runs_although_it_cannot_be_noted(
    loaded: tuple[ProjectService, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, device = loaded
    core = service._svc  # pyright: ignore[reportPrivateUsage]
    refuse = MagicMock(side_effect=OSError("disk full"))
    for name in ("note_running_download", "drop_running_download", "running_downloads"):
        monkeypatch.setattr(core, name, refuse)
    service.note_running_download(device.node_id, "full")
    service.drop_running_download(device.node_id)
    path = service.path
    assert path is not None
    service.open(path)
    assert refuse.call_count == 3
    assert [d.node_id for d in service.devices] == [device.node_id]


@pytest.mark.parametrize(
    ("loaded_key", "sent", "kept"),
    [(True, True, True), (False, True, True), (False, False, False)],
)
def test_a_tool_key_written_before_the_interruption_is_kept(
    loaded: tuple[ProjectService, Any], loaded_key: bool, sent: bool, kept: bool
) -> None:
    service, device = loaded
    service.set_project_password("test")
    service.set_secure_commissioning(device, True)
    keys = service.device_keys(device)
    assert keys is not None and keys.loaded_tool_key is None
    service.record_interrupted_download(
        device.node_id,
        "full",
        tool_key=keys.tool_key,
        tool_key_loaded=loaded_key,
        tool_key_sent=sent,
    )
    # Even without secure commissioning the project still reaches the device with its key.
    service.set_secure_commissioning(device, False)
    after = service.device_keys(device)
    assert (after and after.loaded_tool_key) == (keys.tool_key if kept else None)
    assert service.download_disables_security(device) is kept


@pytest.mark.parametrize("confirmed", [True, False])
def test_an_unconfirmed_tool_key_does_not_replace_the_one_the_device_held(
    loaded: tuple[ProjectService, Any], confirmed: bool
) -> None:
    service, device = loaded
    service.set_project_password("test")
    service.set_secure_commissioning(device, True)
    service.set_tool_key_loaded(device, _tool_key(service, device))
    first = service.device_keys(device)
    service.set_secure_commissioning(device, False)
    service.set_secure_commissioning(device, True)
    second = service.device_keys(device)
    assert first is not None and second is not None
    assert second.tool_key != second.loaded_tool_key == first.tool_key
    service.record_interrupted_download(
        device.node_id,
        "full",
        tool_key=second.tool_key,
        tool_key_loaded=confirmed,
        tool_key_sent=True,
    )
    after = service.device_keys(device)
    assert after is not None and after.tool_key == second.tool_key
    held = second.tool_key if confirmed else first.tool_key
    assert after.loaded_tool_key == held


def _serial_number(service: ProjectService, node: int) -> str:
    info = service.get_device_info(node)
    assert info is not None
    return info.serial_number or ""


def test_the_serial_number_of_the_device_at_the_address_completes_the_project(
    loaded: tuple[ProjectService, Any],
) -> None:
    service, device = loaded
    node = device.node_id
    service.set_device_commissioning(node, serial_number="")
    assert _serial_number(service, node) == ""
    # One that cannot tell the device apart is not recorded.
    shared = DownloadResult(answering_serial_number=bytes(6))
    service.record_download(node, "full", result=shared)
    assert _serial_number(service, node) == ""
    found = DownloadResult(answering_serial_number=_SERIAL)
    service.record_download(node, "full", result=found)
    assert _serial_number(service, node) == serial_to_project(_SERIAL)
    # Another one does not replace it: that may be the wrong device.
    other = DownloadResult(answering_serial_number=_OTHER)
    service.record_download(node, "full", result=other)
    assert _serial_number(service, node) == serial_to_project(_SERIAL)


def test_the_serial_number_of_another_device_of_the_project_is_not_recorded(
    loaded: tuple[ProjectService, Any],
) -> None:
    service, device = loaded
    service.record_download(device.node_id, "full", _SERIAL)
    info = service.get_device_info(device.node_id)
    assert info is not None
    second = service.add_device(
        info.product_ref_id, info.hardware2program_ref_id, "Second", device.app
    )
    assert second is not None
    assert _serial_number(service, second) == ""
    # The first device answered at the second one's address.
    result = DownloadResult(answering_serial_number=_SERIAL)
    service.record_download(second, "full", result=result)
    assert _serial_number(service, second) == ""


def test_the_tool_key_of_a_replacement_stays_with_its_serial_number(
    loaded: tuple[ProjectService, Any],
) -> None:
    """The loaded keys go with the serial number a download records (see ``loaded_keys``), so the
    key it wrote is noted after that number."""
    from types import SimpleNamespace

    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.download.download import DownloadResult

    service, device = loaded
    service.set_project_password("test")
    service.set_secure_commissioning(device, True)
    service.record_download(device.node_id, "full", _SERIAL)
    keys = service.device_keys(device)
    assert keys is not None and keys.loaded_tool_key is None
    operations: Any = OperationsService.__new__(OperationsService)
    operations._api = SimpleNamespace(project=service)
    operations._find_ip_after_download = lambda _node_id: None
    operations._record_commissioning(
        device.node_id,
        "full",
        DownloadResult(
            serial_number=b"\x00\xfa\x09\x09\x09\x09",
            tool_key_loaded=True,
            secured=True,
        ),
        target=SimpleNamespace(matches=lambda project: True),
        tool_key=keys.tool_key,
    )
    after = service.device_keys(device)
    assert after is not None and after.loaded_tool_key == keys.tool_key is not None


@pytest.mark.parametrize(
    ("end", "state", "pending"),
    [
        ("failed", "failed", True),
        ("canceled", "canceled", True),
        ("failed before the cancel", "failed", True),
        ("canceled before writing", "canceled", False),
        ("finished", "finished", False),
    ],
)
def test_a_download_that_did_not_end_well_never_shows_as_loaded(
    loaded: tuple[ProjectService, Any], end: str, state: str, pending: bool
) -> None:
    """Through the queue, with a device loaded before: it stays so only if nothing was written."""
    from concurrent.futures import Future
    from unittest.mock import Mock

    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.download.errors import PartialDownloadError
    from xknxeditor.download.scope import DownloadScope

    service, device = loaded
    service.set_device_individual_address(
        device.node_id, device.individual_address or "", "1.1.7"
    )
    service.record_download(device.node_id, "full", _SERIAL)
    assert service.pending_downloads() == {}
    connection = Mock(keyring=None)
    connection.busy_for_queue.return_value = False
    connection.take_refusal.return_value = None
    connection.connection_label.return_value = "USB"
    connection.identifying.stop_all.return_value = []
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    operations = OperationsService(PluginAPI(1, service, Mock(), connection, Mock()))
    submitted: list[Any] = []
    operations.program_queue._submit = submitted.append  # pyright: ignore[reportPrivateUsage]
    item = operations.enqueue_program(device.node_id, DownloadScope.FULL, origin="MCP")
    assert item is not None and item.future is future
    if end.startswith("canceled"):
        operations.cancel(item)
    if end == "canceled before writing":
        future.cancel()
    elif end == "finished":
        future.set_result(DownloadResult(serial_number=_SERIAL))
    else:
        future.set_exception(PartialDownloadError("failed after writing"))
    if end == "failed before the cancel":
        operations.cancel(item)
    submitted.pop()()
    assert item.state.value == state
    assert bool(service.pending_downloads()) is pending
    info = service.get_device_info(device.node_id)
    assert info is not None and info.application_program_loaded is not pending


@pytest.mark.parametrize(
    ("scope", "told"),
    [
        ("full", [call.downloaded(7)]),
        ("ap1", [call.downloaded(7)]),
        ("par", [call.downloaded(7)]),
        ("par,grp", [call.downloaded(7)]),
        # The gateway does not have the types of the project then.
        ("unload", [call.tables_written(7)]),
        ("unload_all", [call.tables_written(7)]),
        ("grp", []),
    ],
)
def test_a_download_of_the_parameters_writes_the_tables_of_a_dali_gateway(
    scope: str, told: list[Any]
) -> None:
    service = MagicMock()
    ProjectService.record_download(service, 7, scope)
    assert service.dali_lamps.method_calls == told
    service.reset_mock()
    # One that broke off may have written them, so the lamps' types are not known to be there.
    ProjectService.record_interrupted_download(service, 7, scope)
    assert service.dali_lamps.method_calls == ([call.tables_written(7)] if told else [])
