"""Every finding names its check; the findings are grouped by it; a check can be hidden per
project; group addresses written from outside the project (seen in the Group Monitor or marked
so) have a value source; the findings export as CSV."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, cast

import pytest
from xknx.telegram import IndividualAddress

from xknxeditor.app.csv_file import separator
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import (
    CHECK_BUS_CURRENT,
    CHECK_COUPLER_WITHOUT_FILTER_TABLE,
    CHECK_DOWNLOAD_PENDING,
    CHECK_DUPLICATE_ADDRESS,
    CHECK_DUPLICATE_GROUP_ADDRESS,
    CHECK_DUPLICATE_IP_ADDRESS,
    CHECK_GATEWAY_OUTSIDE,
    CHECK_GROUP_TABLES_TOO_SMALL,
    CHECK_INCOMPLETE_IP_SETTINGS,
    CHECK_INVALID_ADDRESS,
    CHECK_INVALID_GROUP_ADDRESS,
    CHECK_INVALID_IP_ADDRESS,
    CHECK_INVALID_SUBNET_MASK,
    CHECK_MISSING_APPLICATION,
    CHECK_NO_ADDRESS,
    CHECK_NO_DATAPOINT_TYPE,
    CHECK_NO_VALUE_SOURCE,
    CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
    CHECK_SECURE_TABLES_TOO_SMALL,
    CHECK_SEVERAL_SENDERS,
    CHECK_SIZE_MISMATCH,
    CHECK_UNLINKED_OBJECTS,
    CHECKS,
    Finding,
    HealthService,
    Severity,
    check_name,
    group_findings,
)
from xknxeditor.app.plugins.health.tests.service_support import (
    _ComObject,
    _Device,
    _Ga,
    _link,
    _Project,
)
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    RouterWithoutSecuredRouting,
)
from xknxeditor.app.plugins.project.service_mixins.group_links import (
    CouplerWithoutFilterTable,
    OutgrownGroupTables,
)
from xknxeditor.app.plugins.project.service_mixins.security import OutgrownTables
from xknxeditor.app.plugins.project.service_mixins.topology import UnderpoweredSegment
from xknxeditor.proj.core.bus_load import BusCurrents


def _every_kind() -> _Project:
    """A project with a finding of every check."""
    return _Project(
        underpowered=[
            UnderpoweredSegment(2, 12, "1.1 Line", BusCurrents(700.0, 700.0, 640.0, 1))
        ],
        devices=[
            _Device(
                1,
                "Actuator",
                [_ComObject(10, object_size="4 Bit"), _ComObject(11)],
                "1.1.1",
            ),
            _Device(2, "Copy", [_ComObject(20), _ComObject(21)], "1.1.1"),
            _Device(3, "New", [], ""),
            _Device(4, "Far", [], "1.1.300"),
        ],
        group_addresses=[
            _Ga(1, "1/1/1", "No sender", "1.001", raw=0x0901),
            _Ga(2, "1/1/2", "Two senders", None, raw=0x0902),
            _Ga(3, "1/1/3", "Twice", "1.001"),
            _Ga(4, "1/1/3", "Twice again", "1.001"),
            _Ga(5, "32/0/1", "Beyond", "1.001", raw=65537),
        ],
        links=[
            _link(10, 1, sending=False),
            _link(20, 2, sending=True, transmit=True),
            _link(21, 2, sending=True, transmit=True),
        ],
        # Two devices of the missing product, and one whose product data is damaged.
        unloaded_devices=[
            _Device(5, "Missing", [], "1.1.5", program_ref="M-1_A-1"),
            _Device(6, "Missing too", [], "1.1.6", program_ref="M-1_A-1"),
            _Device(7, "Damaged", [], "1.1.7", program_ref="M-1_A-2"),
        ],
        pending={1: ("parameters",)},
        fixed_ips={
            1: {
                "IPAddress": "10.0.0.7",
                "SubnetMask": "255.0.0.0",
                "DefaultGateway": "11.0.0.1",
            },
            2: {"IPAddress": "10.0.0.7"},
            3: {"IPAddress": "224.0.23.12", "SubnetMask": "1.2.3.4"},
        },
        couplers=[CouplerWithoutFilterTable(1, "1.1.0", None, False)],
        routers=[RouterWithoutSecuredRouting(2, supports_it=True)],
        outgrown=[
            OutgrownTables(cast(Any, _Device(4, "Far", [], "1.1.300")), 1, 0, 2, 1)
        ],
        outgrown_groups=[
            OutgrownGroupTables(cast(Any, _Device(3, "Full", [], "1.1.3")), 5, 4, 9, 9)
        ],
    )


def test_every_check_has_its_findings_and_a_name() -> None:
    findings = HealthService(cast(Any, _every_kind())).findings()
    assert {f.check for f in findings} == set(CHECKS)
    by_check = {f.check: f for f in findings}
    assert by_check[CHECK_DUPLICATE_ADDRESS].severity is Severity.ERROR
    assert by_check[CHECK_NO_ADDRESS].device_node_id == 3
    assert by_check[CHECK_INVALID_ADDRESS].device_node_id == 4
    assert by_check[CHECK_COUPLER_WITHOUT_FILTER_TABLE].device_node_id == 1
    assert by_check[CHECK_DUPLICATE_GROUP_ADDRESS].ga_id == 4
    assert by_check[CHECK_INVALID_GROUP_ADDRESS].ga_id == 5
    assert by_check[CHECK_INCOMPLETE_IP_SETTINGS].device_node_id == 2
    assert by_check[CHECK_DUPLICATE_IP_ADDRESS].device_node_id == 2
    assert by_check[CHECK_INVALID_IP_ADDRESS].device_node_id == 3
    assert by_check[CHECK_INVALID_SUBNET_MASK].device_node_id == 3
    assert by_check[CHECK_GATEWAY_OUTSIDE].device_node_id == 1
    assert by_check[CHECK_ROUTER_WITHOUT_SECURED_ROUTING].device_node_id == 2
    assert by_check[CHECK_SECURE_TABLES_TOO_SMALL].device_node_id == 4
    # Only the table that is too small.
    full = [f for f in findings if f.check == CHECK_GROUP_TABLES_TOO_SMALL]
    assert [(f.device_node_id, f.message) for f in full] == [
        (3, "1.1.3  Full: places for group addresses: 4, needed: 5")
    ]
    assert by_check[CHECK_SIZE_MISMATCH].device_node_id == 1
    assert by_check[CHECK_BUS_CURRENT].segment_id == 12
    assert by_check[CHECK_DOWNLOAD_PENDING].category == "download-pending"
    # Each device, also several of one product, and one whose product data is damaged.
    missing = [f for f in findings if f.check == CHECK_MISSING_APPLICATION]
    assert [(f.device_node_id, f.message, f.category) for f in missing] == [
        (5, "1.1.5  Missing: product data missing", "catalog"),
        (6, "1.1.6  Missing too: product data missing", "catalog"),
        (7, "1.1.7  Damaged: product data missing", "catalog"),
    ]
    assert by_check[CHECK_UNLINKED_OBJECTS].device_node_id == 1
    assert by_check[CHECK_NO_DATAPOINT_TYPE].ga_id == 2
    assert by_check[CHECK_NO_VALUE_SOURCE].ga_id == 1
    assert by_check[CHECK_SEVERAL_SENDERS].ga_id == 2
    names = [check_name(check) for check in CHECKS]
    assert len(set(names)) == len(CHECKS)
    assert check_name(CHECK_DOWNLOAD_PENDING) == S.CHECK_DOWNLOAD_PENDING


def test_group_address_findings_follow_the_address_numbers() -> None:
    project = _Project(
        group_addresses=[
            _Ga(1, "1/2/1", "A"),
            _Ga(2, "1/1/10", "B"),
            _Ga(3, "1/1/9", "C"),
            _Ga(4, "1/1/2", "D"),
        ]
    )
    health = HealthService(cast(Any, project))
    findings = health.findings()
    (group,) = group_findings(findings)
    assert [f.message for f in group.findings] == [
        S.HEALTH_NO_DPT.format(address=address, name=name)
        for address, name in (
            ("1/1/2", "D"),
            ("1/1/9", "C"),
            ("1/1/10", "B"),
            ("1/2/1", "A"),
        )
    ]
    rows = list(
        csv.reader(io.StringIO(health.export_csv(findings)), delimiter=separator())
    )
    assert [row[5] for row in rows[1:]] == [
        "1/1/2 D",
        "1/1/9 C",
        "1/1/10 B",
        "1/2/1 A",
    ]


def test_group_addresses_of_the_same_number_stay_together_in_id_order() -> None:
    project = _Project(
        group_addresses=[
            _Ga(1, "1/1/1", "First"),
            _Ga(2, "1/1/2", "Between"),
            _Ga(3, "1/1/1", "Again"),
        ]
    )
    health = HealthService(cast(Any, project))
    findings = [f for f in health.findings() if f.check == CHECK_NO_DATAPOINT_TYPE]
    (group,) = group_findings(findings)
    assert [f.ga_id for f in group.findings] == [1, 3, 2]
    rows = list(
        csv.reader(io.StringIO(health.export_csv(findings)), delimiter=separator())
    )
    assert [row[5] for row in rows[1:]] == [
        "1/1/1 First",
        "1/1/1 Again",
        "1/1/2 Between",
    ]


def test_groups_count_their_findings_most_severe_first_then_by_name() -> None:
    findings = [
        Finding(Severity.INFO, "group-address", "c", check=CHECK_SEVERAL_SENDERS),
        Finding(Severity.WARNING, "address", "a", 1, check=CHECK_NO_ADDRESS),
        Finding(
            Severity.WARNING, "download-pending", "b", 2, check=CHECK_DOWNLOAD_PENDING
        ),
        Finding(Severity.WARNING, "address", "d", 3, check=CHECK_NO_ADDRESS),
        Finding(Severity.ERROR, "address", "e", 4, check=CHECK_DUPLICATE_ADDRESS),
    ]
    groups = group_findings(findings)
    assert [(g.check, g.severity, len(g.findings)) for g in groups] == [
        (CHECK_DUPLICATE_ADDRESS, Severity.ERROR, 1),
        # "No Individual Address" before "Programming Pending".
        (CHECK_NO_ADDRESS, Severity.WARNING, 2),
        (CHECK_DOWNLOAD_PENDING, Severity.WARNING, 1),
        (CHECK_SEVERAL_SENDERS, Severity.INFO, 1),
    ]
    assert [f.message for f in groups[1].findings] == ["a", "d"]
    assert groups[1].name == S.CHECK_NO_ADDRESS


def _no_source_project() -> _Project:
    return _Project(
        devices=[_Device(1, "Device", [_ComObject(12), _ComObject(13)], "1.1.1")],
        group_addresses=[
            _Ga(2, "1/1/2", "Visualisation", "1.001", raw=0x0902),
            _Ga(3, "1/1/3", "Nobody", "1.001", raw=0x0903),
        ],
        links=[_link(12, 2, sending=False), _link(13, 3, sending=False)],
    )


def _no_source(health: HealthService) -> list[int | None]:
    return [f.ga_id for f in health.findings() if f.check == CHECK_NO_VALUE_SOURCE]


def test_a_group_address_written_from_outside_the_project_has_a_source() -> None:
    health = HealthService(cast(Any, _no_source_project()))
    writers: dict[int, set[int]] = {}
    version = [0]
    health.bus_writers = lambda: (version[0], writers)
    assert _no_source(health) == [2, 3]
    # A device of the project writing it proves nothing: its links are known.
    writers[0x0902] = {IndividualAddress("1.1.1").raw}
    version[0] += 1
    assert _no_source(health) == [2, 3]
    # The visualisation's tunnel writes it: taken as soon as the writers change.
    writers[0x0902].add(IndividualAddress("1.1.250").raw)
    version[0] += 1
    assert _no_source(health) == [3]
    # Home Assistant's senders still count.
    health.external_senders = lambda: frozenset({0x0903})
    assert _no_source(health) == []


def test_a_group_address_marked_as_written_by_another_program_has_a_source() -> None:
    project = _no_source_project()
    project.group_addresses[1].has_another_program_sender = True
    project.revision += 1
    assert _no_source(HealthService(cast(Any, project))) == [2]


@pytest.fixture
def settings_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    return tmp_path


def test_hidden_checks_are_kept_per_project(settings_dir: Path) -> None:
    project = _every_kind()
    health = HealthService(cast(Any, project))
    assert health.hidden_checks() == frozenset()
    health.set_checks_hidden([CHECK_DOWNLOAD_PENDING, CHECK_NO_VALUE_SOURCE], True)
    assert health.hidden_checks() == {CHECK_DOWNLOAD_PENDING, CHECK_NO_VALUE_SOURCE}
    # Another service of the program (the MCP tools') sees them at once, and from the file.
    other = HealthService(cast(Any, project))
    assert other.hidden_checks() == health.hidden_checks()
    assert (settings_dir / "health.json").exists()
    other.set_checks_hidden([CHECK_NO_VALUE_SOURCE], False)
    assert health.hidden_checks() == {CHECK_DOWNLOAD_PENDING}
    # The findings stay: hiding is a matter of the list.
    assert any(f.check == CHECK_DOWNLOAD_PENDING for f in health.findings())
    # Another project has its own.
    second = _every_kind()
    second.guid = "guid-2"
    assert HealthService(cast(Any, second)).hidden_checks() == frozenset()
    health.show_all_checks()
    assert other.hidden_checks() == frozenset()
    with pytest.raises(ValueError, match="unknown checks"):
        health.set_checks_hidden(["nonsense"], True)


def test_without_a_project_nothing_is_hidden(settings_dir: Path) -> None:
    project = _every_kind()
    project.is_open = False
    health = HealthService(cast(Any, project))
    health.set_checks_hidden([CHECK_NO_ADDRESS], True)
    assert health.hidden_checks() == frozenset()
    assert not (settings_dir / "health.json").exists()


def test_the_export_has_a_row_per_finding_with_device_and_group_address() -> None:
    project = _every_kind()
    health = HealthService(cast(Any, project))
    findings = [
        f
        for f in health.findings()
        if f.check in (CHECK_DUPLICATE_ADDRESS, CHECK_NO_VALUE_SOURCE)
    ]
    findings.append(
        Finding(Severity.INFO, "catalog", "=1+2", check=CHECK_MISSING_APPLICATION)
    )
    rows = list(
        csv.reader(io.StringIO(health.export_csv(findings)), delimiter=separator())
    )
    assert rows == [
        [
            S.EXPORT_SEVERITY,
            S.EXPORT_CHECK,
            S.EXPORT_CATEGORY,
            S.EXPORT_MESSAGE,
            S.EXPORT_DEVICE,
            S.EXPORT_GROUP_ADDRESS,
        ],
        [
            S.HEALTH_SEVERITY_ERROR,
            S.CHECK_DUPLICATE_ADDRESS,
            "address",
            findings[0].message,
            "1.1.1 Actuator",
            "",
        ],
        [
            S.HEALTH_SEVERITY_ERROR,
            S.CHECK_DUPLICATE_ADDRESS,
            "address",
            findings[1].message,
            "1.1.1 Copy",
            "",
        ],
        [
            S.HEALTH_SEVERITY_WARNING,
            S.CHECK_NO_VALUE_SOURCE,
            "group-address",
            findings[2].message,
            "",
            "1/1/1 No sender",
        ],
        # A cell a spreadsheet would run as a formula is quoted.
        [
            S.HEALTH_SEVERITY_HINT,
            S.CHECK_MISSING_APPLICATION,
            "catalog",
            "'=1+2",
            "",
            "",
        ],
    ]


def test_only_a_check_whose_name_does_not_tell_it_all_has_a_tooltip() -> None:
    from xknxeditor.app.plugins.health.service import (
        check_description,
    )

    described = [c for c in CHECKS if check_description(c)]
    assert described == [
        CHECK_SECURE_TABLES_TOO_SMALL,
        CHECK_GROUP_TABLES_TOO_SMALL,
        CHECK_BUS_CURRENT,
        CHECK_UNLINKED_OBJECTS,
        CHECK_NO_VALUE_SOURCE,
    ]
    # Short lines: the tooltip wraps, and the text breaks where its thought does.
    for text in map(check_description, described):
        assert chr(10) in text and all(len(line) <= 120 for line in text.splitlines())
