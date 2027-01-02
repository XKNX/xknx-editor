"""The recover service's project assembly, against the real Gira application."""

from __future__ import annotations

import dataclasses
import struct
import threading
import zlib
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from xknx import XKNX
from xknx.exceptions import (
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.lost_connection import InterfaceConnectionLost
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import (
    RecoverEntry,
    RecoverService,
    Verification,
)
from xknxeditor.app.plugins.recover.tests.service_support import _FakeAPI, _FakeProject
from xknxeditor.app.programming import VERDICT_BENIGN, VERDICT_NOT_LOADED
from xknxeditor.download.errors import (
    CompareMismatch,
    DownloadError,
    LoadStateError,
    MemoryReadNotAnswered,
    SegmentNotAllocated,
    TooManyEntries,
    UnexpectedAnswer,
)
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.preflight import (
    ExceededCapacity,
    LoadablePart,
    PartLoadState,
    PreflightReport,
    SegmentDiff,
)
from xknxeditor.prod import load
from xknxeditor.proj.core.medium import MediumError
from xknxeditor.recover import (
    AppId,
    RecoveredDevice,
    RecoveredParameters,
    RecoveryEffort,
)
from xknxeditor.recover.recover import com_object_ref_by_number
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink

_FIXTURE = (
    Path(__file__).resolve().parents[8]
    / "packages"
    / "prod"
    / "tests"
    / "fixtures"
    / "gira_2gang_button_interface.knxprod"
)


@pytest.fixture(scope="module")
def application():  # type: ignore[no-untyped-def]
    if not _FIXTURE.exists():
        pytest.skip(f"fixture missing: {_FIXTURE}")
    return next(iter(load(str(_FIXTURE)).applications.values()))


def test_apply_to_project_writes_links_flags_and_params(application) -> None:  # type: ignore[no-untyped-def]
    number_to_ref = com_object_ref_by_number(application)
    number = next(iter(number_to_ref))
    ref_id = number_to_ref[number]

    recovered = RecoveredDevice(
        address="1.1.5",
        application_id=application.id,
        device_address=0x1105,
        group_addresses=[0x0B00],
        links=[
            DecodedLink(group_address=0x0B00, group_object_number=number, sending=True)
        ],
        group_objects={
            number: DecodedGroupObject(
                number=number,
                priority="Low",
                communication=True,
                read=False,
                write=True,
                transmit=True,
                update=False,
                read_on_init=False,
                size_code=0,
                object_size="1 Bit",
            )
        },
        parameters=RecoveredParameters(values={ref_id: "1"}, unknown=[]),
    )

    project = _FakeProject(refs=list(number_to_ref.values()))
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    service.entries = [
        RecoverEntry(
            address="1.1.5",
            mask_version=0x07B0,
            application=application,
            product_ref_id="P-1",
            hardware2program_ref_id="HP-1",
            product_name="AKH-0400.03",
            recovered=recovered,
        )
    ]

    added = service.apply_to_project()

    assert added == 1
    # The values were read from the device: calculations give them back.
    assert project.recalculated == (7, [ref_id], True)
    # Device placed on the segment for its address, with the device octet set.
    assert project.segments_for == ["1.1.5"]
    # The segment is chosen for the media of the device's hardware.
    assert project.programs_for == ["HP-1"]
    assert project.addresses == [(1, 5)]
    # The bus has no clear name, so the device is named after the matched product.
    assert project.names == ["AKH-0400.03"]
    # ...and its individual address is recorded as the description.
    assert project.descriptions == [(7, "1.1.5")]
    # Recovered parameters are passed as overrides at creation.
    assert (ref_id, "1") in project.params
    assert project.gas == [0x0B00]  # created once
    assert len(project.links) == 1
    assert project.links[0][2] is True  # sending
    # Only the flags the group object does not have already are set.
    assert sorted(project.flags) == [
        (ref_id, "transmit", True),
        (ref_id, "write", True),
    ]
    # The device with its flags and links is one undo step.
    assert project.undo_steps == [3]


def _named(application: Any, held: str, product_text: Any) -> list[str]:
    """The name a device gets that holds ``held``, its product's text from ``product_text``."""
    from xknxeditor.download.ip_config import friendly_name
    from xknxeditor.recover import DeviceDossier
    from xknxeditor.recover.dossier import friendly_name_text

    recovered = RecoveredDevice(
        address="1.1.5",
        application_id=application.id,
        device_address=0x1105,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values={}, unknown=[]),
        dossier=DeviceDossier(friendly_name=friendly_name_text(friendly_name(held))),
    )
    project = _FakeProject(refs=[])
    api = _FakeAPI(project)
    api.catalog = SimpleNamespace(product_text=product_text)  # type: ignore[attr-defined]
    service = RecoverService(api)  # type: ignore[arg-type]
    service.entries = [
        RecoverEntry(
            address="1.1.5",
            mask_version=0x07B0,
            application=application,
            product_ref_id="P-1",
            hardware2program_ref_id="HP-1",
            product_name="AKH-0400.03",
            recovered=recovered,
        )
    ]
    assert service.apply_to_project() == 1
    return project.names


@pytest.mark.parametrize(
    ("held", "name"),
    [
        ("Router Keller", "Router Keller"),
        ("IP Router Küche", "IP Router Küche"),
        # A device nobody named holds its product's text, cut to 30 octets.
        ("IP Router „Küche“ und Wohnbereich", "AKH-0400.03"),
        # An earlier download wrote all of it in ASCII.
        ("IP Router Kuche und Wohnbereic", "AKH-0400.03"),
        ("AKH-0400.03", "AKH-0400.03"),
    ],
)
def test_an_ip_device_is_named_as_it_holds(  # type: ignore[no-untyped-def]
    application, held: str, name: str
) -> None:
    def product_text(_program: str, _product: str) -> str:
        return "IP Router „Küche“ und Wohnbereich"

    assert _named(application, held, product_text) == [name]


def test_a_damaged_product_file_leaves_out_its_text(  # type: ignore[no-untyped-def]
    application,
) -> None:
    from xknxeditor.prod.errors import ArchiveError

    def product_text(_program: str, _product: str) -> str:
        raise ArchiveError("File not found")

    assert _named(application, "Router Keller", product_text) == ["Router Keller"]


async def test_only_ip_hardware_is_read_for_its_name(  # type: ignore[no-untyped-def]
    application, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.recover import service as service_module
    from xknxeditor.app.plugins.recover.matching import CatalogCandidate

    asked: list[object] = []

    async def recover_device_at(
        _xknx: object, _address: str, _application: object, **kwargs: object
    ) -> RecoveredDevice:
        asked.append(kwargs["ip_device"])
        recovered = _rf_entry(application).recovered
        assert recovered is not None
        return recovered

    monkeypatch.setattr(service_module, "recover_device_at", recover_device_at)
    monkeypatch.setattr(service_module, "_SETTLE_SECONDS", 0)
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection = SimpleNamespace(
        master=None, xknx=XKNX(), interface_max_apdu_length=None
    )
    api.catalog = SimpleNamespace(  # type: ignore[attr-defined]
        get_application=lambda _id: application,
        hardware_is_ip_enabled=lambda program: program == "HP-IP",
        factory_image=lambda _program: None,
    )
    service = RecoverService(api)  # type: ignore[arg-type]
    entries = [RecoverEntry(address="1.1.3", mask_version=0x57B0) for _ in range(2)]
    for entry, program in zip(entries, ("HP-IP", "HP-TP"), strict=True):
        service._use_candidate(
            entry,
            CatalogCandidate(
                product_ref_id="P-1",
                hardware2program_ref_id=program,
                application_id=application.id,
                product_name="IP Router",
                mask_version="MV-57B0",
                application_version=None,
                mediums=(),
                match_reason="exact",
            ),
        )

    await service._recover(entries)

    assert asked == [True, False]


def test_apply_keeps_read_on_init_a_table_does_not_hold() -> None:
    project = _FakeProject(refs=["O-1_R"])
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    group_object = DecodedGroupObject(
        number=1,
        priority="Low",
        communication=True,
        read=False,
        write=True,
        transmit=True,
        update=True,
        read_on_init=None,  # a memory-mapped record
        size_code=0,
        object_size="1 Bit",
    )
    recovered = RecoveredDevice(
        address="1.1.28",
        application_id="A-1",
        device_address=0x111C,
        group_addresses=[],
        links=[],
        group_objects={1: group_object},
        parameters=RecoveredParameters(values={}, unknown=[]),
    )

    service._apply_flags(project.devices[0], recovered, {1: "O-1_R"})  # pyright: ignore[reportPrivateUsage]

    assert ("O-1_R", "update", True) in project.flags
    assert all(flag != "read_on_init" for _, flag, _ in project.flags)


def test_apply_skips_device_already_in_project(application) -> None:  # type: ignore[no-untyped-def]
    recovered = RecoveredDevice(
        address="1.1.5",
        application_id=application.id,
        device_address=0x1105,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values={}, unknown=[]),
    )
    project = _FakeProject(refs=[])
    project.pretend_exists = True  # a device already sits at 1.1.5
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    entry = RecoverEntry(
        address="1.1.5",
        mask_version=0x0705,
        application=application,
        product_ref_id="P-1",
        recovered=recovered,
    )
    service.entries = [entry]

    added = service.apply_to_project()

    assert added == 0  # skipped, not crashed
    assert project.addresses == []  # add_device never called
    assert entry.applied is True  # not retried each frame


def _rf_entry(application: Any) -> RecoverEntry:
    recovered = RecoveredDevice(
        address="1.1.3",
        application_id=application.id,
        device_address=0x1103,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values={}, unknown=[]),
    )
    return RecoverEntry(
        address="1.1.3",
        mask_version=0x27B0,
        application=application,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-rf",
        product_name="JU 1 S RF",
        recovered=recovered,
    )


def test_a_failed_add_is_shown_and_can_be_retried(application) -> None:  # type: ignore[no-untyped-def]
    project = _FakeProject(refs=[])
    project.add_error = MediumError("device_line_medium", device="JU 1 S RF")
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    entry = _rf_entry(application)
    service.entries = [entry]

    assert service.apply_to_open_project() == 0

    # The reason is kept and shown with the device, and the window says it failed.
    assert entry.error == "Device 'JU 1 S RF' is incompatible with line's medium type."
    assert entry.state == S.STATE_ERROR
    assert entry.error in service.entry_detail(entry)
    assert service.apply_error == S.APPLY_FAILED(1) % {"count": 1}
    assert entry.applied is False

    # Once the project accepts it, the next add tries it again.
    project.add_error = None
    assert service.apply_to_open_project() == 1
    assert entry.applied is True
    assert entry.error is None
    assert service.apply_error == ""


def test_devices_read_are_not_added_to_the_open_project_at_first(
    application,  # type: ignore[no-untyped-def]
) -> None:
    # A scan meant to only read leaves the open project alone until the user ticks the box.
    project = _FakeProject(refs=[])
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    assert service.auto_apply is False
    entry = _rf_entry(application)
    service.entries = [entry]
    service.poll()
    assert project.add_calls == 0
    assert entry.applied is not True


def test_a_scan_that_loses_the_connection_says_so() -> None:
    connection = ConnectionService()
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection = connection  # type: ignore[assignment]
    service = RecoverService(api)  # type: ignore[arg-type]
    assert connection.begin_operation("recover", "1.1.0")
    error = ManagementConnectionError("Error while sending Telegram")
    error.__cause__ = InterfaceConnectionLost("KNX/IP interface not connected")
    service._pending = Future()
    service._pending.set_exception(error)
    service.phase = "scanning"
    service.poll()
    assert service.error == PROJECT_S.CONNECTION_LOST
    (ended,) = connection.take_ended_operations()
    assert (ended.outcome, ended.message) == ("failed", PROJECT_S.CONNECTION_LOST)


_DETAIL = "technical detail"


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (ManagementConnectionTimeout(_DETAIL), PROJECT_S.DEVICE_NOT_RESPONDING),
        (ManagementConnectionRefused(_DETAIL), PROJECT_S.CONNECTION_ENDED),
        (MemoryReadNotAnswered(_DETAIL), PROJECT_S.MEMORY_NOT_ANSWERED),
        (UnexpectedAnswer(_DETAIL), PROJECT_S.UNEXPECTED_ANSWER),
        # Their texts tell what to do after a download.
        (LoadStateError(_DETAIL), _DETAIL),
        (SegmentNotAllocated(_DETAIL), _DETAIL),
        (CompareMismatch(_DETAIL), _DETAIL),
        (TooManyEntries(_DETAIL), _DETAIL),
        # One without a text of its own.
        (DownloadError(_DETAIL), _DETAIL),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else "",
)
async def test_a_device_that_cannot_be_read_or_verified_says_why(
    application,  # type: ignore[no-untyped-def]
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    text: str,
) -> None:
    from xknxeditor.app.plugins.recover import service as service_module

    async def fail(*_args: Any, **_kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(service_module, "recover_device_at", fail)
    monkeypatch.setattr(service_module, "verify_recovered", fail)
    monkeypatch.setattr(service_module, "_SETTLE_SECONDS", 0)
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection = SimpleNamespace(
        master=None,
        xknx=SimpleNamespace(current_address=IndividualAddress("1.1.250")),
        interface_max_apdu_length=None,
    )
    api.catalog = SimpleNamespace(  # type: ignore[attr-defined]
        factory_image=lambda _ref: None, hardware_is_ip_enabled=lambda _ref: False
    )
    service = RecoverService(api)  # type: ignore[arg-type]
    logs = LogService()
    service.set_logger(Logger(logs, "recover"))
    unread, read = _rf_entry(application), _rf_entry(application)
    unread.recovered = None
    await service._recover([unread])
    await service._verify([read])
    assert (unread.error, read.verify_error) == (text, text)
    # The technical text is in the log.
    assert [r.payload["error"] for r in logs.get_records()] == [_DETAIL, _DETAIL]


def test_a_failed_scan_says_why_and_logs_the_details() -> None:
    connection = ConnectionService()
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection = connection  # type: ignore[assignment]
    service = RecoverService(api)  # type: ignore[arg-type]
    logs = LogService()
    service.set_logger(Logger(logs, "recover"))
    assert connection.begin_operation("recover", "1.1.0")
    service._pending = Future()
    service._pending.set_exception(ManagementConnectionTimeout(_DETAIL))
    service.phase = "scanning"
    service.poll()
    assert service.error == PROJECT_S.DEVICE_NOT_RESPONDING
    (ended,) = connection.take_ended_operations()
    assert ended.message == PROJECT_S.DEVICE_NOT_RESPONDING
    (record,) = logs.get_records()
    assert record.payload["error"] == _DETAIL


def test_auto_apply_tries_a_device_once(application) -> None:  # type: ignore[no-untyped-def]
    project = _FakeProject(refs=[])
    project.add_error = RuntimeError("refused")
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    service.auto_apply = True
    entry = _rf_entry(application)
    service.entries = [entry]

    # Live auto-apply runs every frame: a device it could not add is not tried again ...
    service.poll()
    service.poll()
    assert project.add_calls == 1
    assert entry.error == "refused"
    # ... but an explicit add is.
    project.add_error = None
    assert service.apply_to_project() == 1
    assert project.add_calls == 2


def test_a_new_project_tries_failed_devices_again(
    application,
    tmp_path: Path,  # type: ignore[no-untyped-def]
) -> None:
    project = _FakeProject(refs=[])
    project.add_error = RuntimeError("refused")
    created: list[Path] = []
    project.new = created.append  # type: ignore[attr-defined]
    project.is_open_at = lambda _path: False  # type: ignore[attr-defined]
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    entry = _rf_entry(application)
    service.entries = [entry]
    service.apply_to_project()
    assert entry.error == "refused"

    project.add_error = None
    target = tmp_path / "recovered.xknx"
    assert service.create_project_and_apply(target) == 1
    assert created == [target]
    assert entry.applied is True and entry.error is None
    assert service.apply_error == ""


def test_a_failed_add_takes_back_what_it_changed(application) -> None:  # type: ignore[no-untyped-def]
    project = _FakeProject(refs=[])
    project.history = ["earlier edit"]
    project.add_error = MediumError("device_line_medium", device="JU 1 S RF")
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    service.entries = [_rf_entry(application)]

    assert service.apply_to_open_project() == 0

    # The line it made or changed for the device is undone; earlier edits stay.
    assert project.undone == ["line of 1.1.3"]
    assert project.history == ["earlier edit"]


def test_an_added_device_keeps_its_line(application) -> None:  # type: ignore[no-untyped-def]
    project = _FakeProject(refs=[])
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    service.entries = [_rf_entry(application)]

    assert service.apply_to_open_project() == 1
    assert project.undone == []
    assert project.history == ["line of 1.1.3"]


def test_a_failed_device_found_in_the_project_is_no_failure(application) -> None:  # type: ignore[no-untyped-def]
    project = _FakeProject(refs=[])
    project.add_error = RuntimeError("refused")
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    entry = _rf_entry(application)
    service.entries = [entry]
    service.apply_to_open_project()
    assert entry.error == "refused"

    # Then added another way (e.g. by hand): the next add finds it and counts no failure.
    project.pretend_exists = True
    service.apply_to_open_project()
    assert entry.error is None
    assert entry.applied is True
    assert entry.state == S.STATE_EXISTS
    assert service.apply_error == ""


def _incomplete_entry(application: Any) -> RecoverEntry:
    entry = _rf_entry(application)
    assert entry.recovered is not None
    entry.recovered = dataclasses.replace(
        entry.recovered,
        parameters=RecoveredParameters(
            values={}, unknown=[], differing_bytes=3, differing_objects=1, limited=True
        ),
    )
    entry.state = S.STATE_INCOMPLETE
    return entry


def test_an_incomplete_device_says_how_far_it_is_off(application) -> None:  # type: ignore[no-untyped-def]
    detail = RecoverService.entry_detail(_incomplete_entry(application))
    differs = ", ".join([S.BYTES(3) % {"count": 3}, S.GROUP_OBJECTS(1) % {"count": 1}])
    assert S.DETAIL_INCOMPLETE % {"what": differs} in detail
    assert S.DETAIL_MORE_EFFORT in detail
    # Only their number is known here.
    assert S.PLACES_UNKNOWN(3) % {"count": 3} in detail
    complete = RecoverService.entry_detail(_rf_entry(application))
    assert S.DETAIL_MORE_EFFORT not in complete


def test_a_device_not_read_yet_says_so(application) -> None:  # type: ignore[no-untyped-def]
    entry = _rf_entry(application)
    entry.recovered = None
    assert RecoverService.entry_detail(entry) == S.DETAIL_NOT_READ
    # One without a product cannot be read: nothing to say.
    entry.application = None
    assert RecoverService.entry_detail(entry) == ""


def test_what_was_read_is_summed_up(application) -> None:  # type: ignore[no-untyped-def]
    entry = _rf_entry(application)
    same = SegmentDiff(0x4400, b"\x01", b"\x01")
    entry.verification = Verification.of(PreflightReport((same,), ()))
    detail = RecoverService.entry_detail(entry)
    assert detail.startswith(
        ", ".join(
            [
                S.GROUP_ADDRESSES(0) % {"count": 0},
                S.LINKS(0) % {"count": 0},
                S.PARAMETERS(0) % {"count": 0},
            ]
        )
    )
    assert S.DETAIL_VERIFIED in detail
    other = SegmentDiff(0x4400, bytes(4), b"\x01" * 4, table_bytes=frozenset(range(4)))
    entry.verification = Verification.of(PreflightReport((other,), ()))
    assert S.DETAIL_VERIFY_DIFFERS(4) % {"count": 4} in RecoverService.entry_detail(
        entry
    )


def test_search_again_replaces_the_device_it_added(
    application: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _FakeProject(refs=[])
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    entry = _incomplete_entry(application)
    complete = _rf_entry(application)
    complete.address = "1.1.4"
    service.entries = [entry, complete]
    assert service.apply_to_open_project() == 2
    assert entry.device_id == 7
    assert service.can_search_again()
    project.pretend_exists = True

    searched: list[tuple[str, RecoveryEffort]] = []
    cancels: list[Any] = []
    masters: list[Any] = []

    def search(
        device: RecoveredDevice,
        _app: Any,
        effort: RecoveryEffort,
        _code_page: Any,
        cancel: Any = None,
        master: Any = None,
        editable_parameter_refs: Any = (),
        parameter_candidates: Any = (),
        known_values: Any = None,
        parameter_decoder: Any = None,
    ) -> RecoveredDevice:
        searched.append((device.address, effort))
        cancels.append(cancel)
        masters.append(master)
        return dataclasses.replace(
            device,
            parameters=RecoveredParameters(values={"R-1": "1"}, unknown=[]),
            effort=effort,
        )

    monkeypatch.setattr("xknxeditor.app.plugins.recover.service.search_again", search)
    service.effort = RecoveryEffort.MAXIMUM
    service.start_search_again()
    assert service.phase == "searching"
    pending = service._search
    assert pending is not None
    pending.result(timeout=60)
    service.poll()

    # Only the incomplete device is searched, with the effort chosen; the device it was added
    # as is replaced by the new result.
    assert searched == [("1.1.3", RecoveryEffort.MAXIMUM)]
    # With the master data the download resolves the load procedure with.
    assert masters == [service._api.connection.master]  # pyright: ignore[reportPrivateUsage]
    assert service.phase == "recovered"
    assert not service.busy
    assert entry.recovered is not None and entry.recovered.parameters.complete
    assert entry.state == S.STATE_RECOVERED
    assert project.removed == [7]
    assert project.add_calls == 3
    # The new one has the name and the place of the one before.
    assert project.names[-1] == "Its name"
    assert project.places == [project.device_place(7)]
    assert ("R-1", "1") in project.params
    assert not service.can_search_again()
    # Stop ends a running search: the search asks the service.
    assert cancels[0] is not None and not cancels[0]()
    service.stop()
    assert cancels[0]()


def test_parameters_without_a_value_are_told_apart(application) -> None:  # type: ignore[no-untyped-def]
    # Incomplete: the lossy one cannot be recovered, the other one is not found yet.
    entry = _rf_entry(application)
    assert entry.recovered is not None
    entry.recovered = dataclasses.replace(
        entry.recovered,
        parameters=RecoveredParameters(
            values={}, unknown=["P-1", "P-2"], lossy=["P-1"], differing_bytes=2
        ),
    )
    detail = RecoverService.entry_detail(entry)
    assert S.PARAMETERS_UNRECOVERABLE(1) % {"count": 1} in detail
    assert S.PARAMETERS_NOT_FOUND(1) % {"count": 1} in detail
    service = RecoverService(_FakeAPI(_FakeProject(refs=[])))  # type: ignore[arg-type]
    service.entries = [entry]
    totals = service.recovery_totals()
    assert (totals["unrecoverable"], totals["not_found"]) == (1, 1)
    summary = service.summary()
    assert summary.startswith(S.RECOVERED_DEVICES(1) % {"count": 1})
    assert S.PARAMETERS_NOT_FOUND(1) % {"count": 1} in summary
    # English uses the singular for one and the plural otherwise.
    assert S.LINKS(1) % {"count": 1} == "1 link"
    assert S.LINKS(2) % {"count": 2} == "2 links"


def test_the_actions_work_on_the_selected_devices(application) -> None:  # type: ignore[no-untyped-def]
    project = _FakeProject(refs=[])
    service = RecoverService(_FakeAPI(project))  # type: ignore[arg-type]
    chosen = _rf_entry(application)
    other = _rf_entry(application)
    other.address = "1.1.4"
    other.selected = False
    service.entries = [chosen, other]
    assert service.chosen() == [chosen]
    assert service.apply_to_open_project() == 1
    assert (chosen.applied, other.applied) == (True, False)
    assert '"1.1.4"' not in service.snapshot_text()


def test_a_snapshot_is_imported_as_read(application) -> None:  # type: ignore[no-untyped-def]

    from xknxeditor.catalog.core.products import ProductFacts
    from xknxeditor.recover import snapshots_json

    product = SimpleNamespace(
        hardware_name=None,
        manufacturer_name=None,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-1",
        name="JU 1 S RF",
        order_number="",
        application_id=application.id,
        application_version=application.program.application_version,
        has_catalog_item=True,
    )
    catalog = SimpleNamespace(
        io_lock=threading.RLock(),
        generation=0,
        find_products_for_application=lambda **_kwargs: [product],
        get_application=lambda _id: application,
        factory_image=lambda _id: None,
        product_name=lambda product: product.name or "",
        product_facts=lambda _id: ProductFacts(
            application.program.mask_version, False, None, None, ()
        ),
    )
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection.master = None
    api.catalog = catalog  # type: ignore[attr-defined]
    service = RecoverService(api)  # type: ignore[arg-type]
    device = _rf_entry(application).recovered
    assert device is not None
    device = dataclasses.replace(
        device,
        mask_version=int(application.program.mask_version.removeprefix("MV-"), 16),
    )
    imported = service.import_snapshot(snapshots_json([device]), "site.json")
    assert imported == 1
    (entry,) = service.entries
    assert entry.address == "1.1.3"
    assert entry.recovered is not None and entry.application is application
    assert entry.state == S.STATE_RECOVERED
    assert entry.recovered.com_object_refs is not None
    assert service.phase == "recovered"
    assert service.apply_status == S.SNAPSHOT_IMPORTED(1) % {
        "count": 1,
        "file": "site.json",
    }
    # Text that is no snapshot leaves the list as it is.
    assert service.import_snapshot("{}", "other.json") == 0
    assert service.entries == [entry]
    assert service.apply_error.startswith(S.SNAPSHOT_UNREADABLE.split("%")[0])


def _loaded_image() -> bytes:
    """A ``LoadedImage`` holding two octets of one property."""
    raw = struct.pack("<Ii", 0x00010001, 1)
    raw += struct.pack("<IHHIIB", 4, 1, 60, 0, 2, 1) + bytes([0x12, 0x34])
    deflate = zlib.compressobj(wbits=-15)
    return deflate.compress(raw) + deflate.flush()


async def test_a_device_is_read_with_its_products_factory_image(
    application, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    from xknxeditor.app.plugins.recover import service as service_module
    from xknxeditor.catalog.core.hardware import FactoryData

    passed: list[object] = []

    async def recover_device_at(
        _xknx: object, _address: str, _application: object, **kwargs: object
    ) -> RecoveredDevice:
        passed.append(kwargs["factory_image"])
        entry = _rf_entry(application)
        assert entry.recovered is not None
        return entry.recovered

    monkeypatch.setattr(service_module, "recover_device_at", recover_device_at)
    monkeypatch.setattr(service_module, "_SETTLE_SECONDS", 0)
    images = {"HP-rf": FactoryData(_loaded_image()), "HP-bad": FactoryData(b"none")}
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection = SimpleNamespace(
        master=None,
        xknx=SimpleNamespace(current_address=IndividualAddress("1.1.250")),
        interface_max_apdu_length=None,
    )
    api.catalog = SimpleNamespace(  # type: ignore[attr-defined]
        factory_image=images.get, hardware_is_ip_enabled=lambda _ref: False
    )
    service = RecoverService(api)  # type: ignore[arg-type]
    entries = [_rf_entry(application) for _ in range(3)]
    entries[0].app_id = AppId("M-0002", 0x6322, 0x10)
    entries[1].hardware2program_ref_id = "HP-none"
    # A factory image that cannot be read is left out, as one the product does not have.
    entries[2].hardware2program_ref_id = "HP-bad"
    await service._recover(entries)

    image, none, bad = passed
    assert image is not None
    assert image.segments[0].data == bytes([0x12, 0x34])  # type: ignore[attr-defined]
    assert none is None
    assert bad is None
    assert entries[0].recovered.observed_app_id == entries[0].app_id


def test_manual_apply_preserves_the_version_warning_in_the_project(application) -> None:
    from xknxeditor.app.plugins.recover.in_project import app_id_of

    entry = _rf_entry(application)
    layout = app_id_of(application.id)
    assert layout is not None
    entry.app_id = dataclasses.replace(
        layout, application_version=layout.application_version ^ 1
    )
    project = _FakeProject(refs=[])
    service = RecoverService(_FakeAPI(project))
    service.entries = [entry]
    service._auto_apply()
    assert project.add_calls == 0
    assert service.apply_to_project() == 1
    assert project.descriptions == [
        (7, f"{entry.address} | {service.version_warning(entry)}")
    ]


def test_verify_counts_bytes_as_the_download_preview_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The object count a full download keeps from the product data is managed by the
    # device; a flag byte of the group object table is configuration (issue #510).
    import asyncio

    from xknxeditor.app.plugins.recover import service as recover_service

    report = PreflightReport(
        segments=(
            SegmentDiff(0x4400, b"\x9e", b"\x95", corrected_bytes=frozenset({0})),
            SegmentDiff(0x4601, b"\x17", b"\xdf", table_bytes=frozenset({0})),
        ),
        properties=(),
    )

    async def verified(*_args: Any, **_kwargs: Any) -> PreflightReport:
        return report

    monkeypatch.setattr(recover_service, "verify_recovered", verified)
    monkeypatch.setattr(recover_service, "_SETTLE_SECONDS", 0)
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection.xknx = SimpleNamespace(current_address=IndividualAddress("1.1.250"))
    api.connection.interface_max_apdu_length = None
    service = RecoverService(api)  # type: ignore[arg-type]
    entry = _rf_entry(SimpleNamespace(id="M-00FA_A-0001-01-0000"))
    asyncio.run(service._verify([entry]))  # pyright: ignore[reportPrivateUsage]
    assert entry.verification is not None
    classes = entry.verification.classes
    assert (classes.config_bytes, classes.default_bytes, classes.runtime_bytes) == (
        1,
        0,
        1,
    )
    report = PreflightReport(segments=report.segments[:1], properties=())
    asyncio.run(service._verify([entry]))  # pyright: ignore[reportPrivateUsage]
    assert entry.verification.result == VERDICT_BENIGN
    assert S.DETAIL_VERIFIED_BENIGN in RecoverService.entry_detail(entry)
    # The same bytes, but the device does not run them.
    state = PartLoadState(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED)
    report = PreflightReport(report.segments, (), load_states=(state,))
    asyncio.run(service._verify([entry]))  # pyright: ignore[reportPrivateUsage]
    assert entry.verification.result == VERDICT_NOT_LOADED
    assert S.DETAIL_VERIFIED not in RecoverService.entry_detail(entry)
    assert S.DETAIL_VERIFY_NOT_LOADED in RecoverService.entry_detail(entry)
    # A device without room for the configuration is not verified.
    exceeded = (ExceededCapacity(1, 53, planned=3, capacity=2),)
    report = PreflightReport(report.segments, (), exceeded_capacities=exceeded)
    asyncio.run(service._verify([entry]))  # pyright: ignore[reportPrivateUsage]
    detail = RecoverService.entry_detail(entry)
    assert S.DETAIL_VERIFIED not in detail
    assert S.DETAIL_VERIFY_FAILED % {"error": "the device holds at most 2"} in detail
