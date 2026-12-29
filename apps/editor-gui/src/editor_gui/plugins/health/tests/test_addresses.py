"""Duplicate and invalid addresses, and links between a group object and a group address of
another size: found in the project, however they came into it."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from xknx.dpt.dpt import DPTBase
from xknx.dpt.payload import DPTBinary

from editor_gui.plugins.project.tests.application_change_support import _setup
from xknxeditor.app.device import UnloadedDevice
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import (
    CHECK_DUPLICATE_ADDRESS,
    CHECK_DUPLICATE_GROUP_ADDRESS,
    CHECK_INVALID_ADDRESS,
    CHECK_INVALID_GROUP_ADDRESS,
    CHECK_NO_ADDRESS,
    CHECK_SIZE_MISMATCH,
    Finding,
    HealthService,
    Severity,
)
from xknxeditor.app.plugins.health.tests.service_support import (
    _ComObject,
    _Device,
    _Ga,
    _link,
    _Project,
)
from xknxeditor.app.plugins.health.type_sizes import datapoint_type_size
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_FIXTURES = Path(__file__).parents[7] / "packages/proj/tests/fixtures"


def _found(project: Any, check: str) -> list[Finding]:
    findings = HealthService(cast(Any, project)).findings()
    return [f for f in findings if f.check == check]


def test_every_device_of_a_duplicate_address_is_reported() -> None:
    project = _Project(
        devices=[
            _Device(1, "Actuator", [], "1.1.1"),
            _Device(2, "Button", [], "1.1.2"),
            _Device(3, "Copy", [], "1.1.1"),
        ],
        # Its application is missing, its address counts all the same.
        unloaded_devices=[_Device(4, "Missing product", [], "1.1.2")],
    )
    found = _found(project, CHECK_DUPLICATE_ADDRESS)
    assert [(f.device_node_id, f.severity) for f in found] == [
        (1, Severity.ERROR),
        (2, Severity.ERROR),
        (3, Severity.ERROR),
        (4, Severity.ERROR),
    ]
    assert found[0].message == S.HEALTH_DUPLICATE_ADDRESS.format(
        address="1.1.1", devices="Actuator, Copy"
    )
    # The device the finding leads to comes first.
    assert found[2].message == S.HEALTH_DUPLICATE_ADDRESS.format(
        address="1.1.1", devices="Copy, Actuator"
    )


def test_of_many_devices_at_one_address_only_the_first_are_named() -> None:
    project = _Project(devices=[_Device(n, f"D{n}", [], "1.1.1") for n in range(1, 10)])
    found = _found(project, CHECK_DUPLICATE_ADDRESS)
    assert len(found) == 9
    assert found[8].message == S.HEALTH_DUPLICATE_ADDRESS.format(
        address="1.1.1", devices="D9, D1, D2, D3, D4, …"
    )


def test_an_additional_address_is_named_as_one() -> None:
    project = _Project(
        devices=[
            _Device(1, "Button", [], "1.1.5"),
            _Device(2, "Interface", [], "1.1.10"),
        ],
        unloaded_devices=[_Device(3, "Router", [], "1.1.0")],
        additional={2: {1: "1.1.200", 2: "1.1.5"}, 3: {4: "1.1.5"}},
    )
    found = _found(project, CHECK_DUPLICATE_ADDRESS)
    assert [(f.device_node_id, f.message) for f in found] == [
        (
            node,
            f"Duplicate individual address 1.1.5: {devices}",
        )
        for node, devices in (
            (
                1,
                "Button, Interface (additional address 2), Router (additional address 4)",
            ),
            (
                2,
                "Interface (additional address 2), Button, Router (additional address 4)",
            ),
            (
                3,
                "Router (additional address 4), Button, Interface (additional address 2)",
            ),
        )
    ]


def test_a_device_that_uses_an_address_twice_has_one_finding() -> None:
    project = _Project(
        devices=[_Device(1, "Interface", [], "1.1.10")],
        additional={1: {1: "1.1.10", 2: "1.1.201", 3: "1.1.201"}},
    )
    found = _found(project, CHECK_DUPLICATE_ADDRESS)
    assert [f.message for f in found] == [
        "Duplicate individual address 1.1.10: Interface, Interface (additional address 1)",
        "Duplicate individual address 1.1.201: Interface (additional address 2), "
        "Interface (additional address 3)",
    ]


def test_an_additional_address_counts_for_a_device_without_one_of_its_own() -> None:
    project = _Project(
        devices=[_Device(1, "Interface", []), _Device(2, "Button", [], "1.1.5")],
        additional={1: {1: "1.1.5"}},
    )
    found = _found(project, CHECK_DUPLICATE_ADDRESS)
    assert [f.device_node_id for f in found] == [1, 2]


def test_a_product_without_an_application_program_needs_no_address() -> None:
    power_supply = _Device(1, "Power supply", [], has_application=False)
    project = _Project(devices=[power_supply, _Device(2, "Button", [])])
    found = _found(project, CHECK_NO_ADDRESS)
    assert [f.device_node_id for f in found] == [2]


def test_a_device_whose_product_data_is_missing_needs_an_address_too() -> None:
    missing = UnloadedDevice(4, "Missing product", "", "", None)
    project = _Project(unloaded_devices=[missing])
    (found,) = _found(project, CHECK_NO_ADDRESS)
    assert found.device_node_id == 4


def test_devices_without_an_address_are_no_duplicates() -> None:
    project = _Project(devices=[_Device(1, "A", []), _Device(2, "B", [])])
    assert _found(project, CHECK_DUPLICATE_ADDRESS) == []
    assert _found(project, CHECK_INVALID_ADDRESS) == []


def test_an_invalid_individual_address_is_an_error() -> None:
    project = _Project(
        devices=[
            _Device(1, "Too far", [], "1.1.300"),
            _Device(2, "Below", [], "1.1.-5"),
            _Device(3, "Last", [], "15.15.255"),
            _Device(4, "Coupler", [], "1.1.0"),
        ],
        unloaded_devices=[_Device(5, "Area", [], "16.1.1")],
    )
    found = _found(project, CHECK_INVALID_ADDRESS)
    assert [f.device_node_id for f in found] == [1, 2, 5]
    assert {f.severity for f in found} == {Severity.ERROR}
    assert found[0].message == S.HEALTH_INVALID_ADDRESS.format(
        address="1.1.300", device="Too far"
    )


def test_every_group_address_of_a_duplicate_is_reported() -> None:
    project = _Project(
        group_addresses=[
            _Ga(1, "1/1/1", "Light"),
            _Ga(2, "1/1/2", "Blind"),
            _Ga(3, "1/1/1", "Light again"),
        ]
    )
    found = _found(project, CHECK_DUPLICATE_GROUP_ADDRESS)
    assert [(f.ga_id, f.severity) for f in found] == [
        (1, Severity.ERROR),
        (3, Severity.ERROR),
    ]
    assert found[1].message == S.HEALTH_DUPLICATE_GROUP_ADDRESS.format(
        address="1/1/1", name="Light again"
    )


def test_an_invalid_group_address_is_an_error() -> None:
    project = _Project(
        group_addresses=[
            _Ga(1, "0/0/0", "Reserved", raw=0),
            _Ga(2, "0/0/1", "First"),
            _Ga(3, "31/7/255", "Last"),
            _Ga(4, "32/0/1", "Beyond", raw=65537),
            _Ga(5, "-1/0/1", "Below", raw=-2047),
        ]
    )
    found = _found(project, CHECK_INVALID_GROUP_ADDRESS)
    assert [f.ga_id for f in found] == [5, 1, 4]
    assert {f.severity for f in found} == {Severity.ERROR}
    assert found[2].message == S.HEALTH_INVALID_GROUP_ADDRESS.format(
        address="32/0/1", name="Beyond"
    )


def _linked(object_size: str, datapoint_type: str | None) -> _Project:
    co = _ComObject(10, number=3, name="Dimming", object_size=object_size)
    return _Project(
        devices=[_Device(1, "Dimmer", [co], "1.1.5")],
        group_addresses=[_Ga(7, "1/1/1", "Light", datapoint_type)],
        links=[_link(10, 7, sending=True, transmit=True)],
    )


def test_a_group_object_of_another_size_is_an_error() -> None:
    (found,) = _found(_linked("4 Bit", "DPST-1-1"), CHECK_SIZE_MISMATCH)
    assert found.severity is Severity.ERROR
    # Health jumps to the device, its context menu also to the group address.
    assert (found.device_node_id, found.ga_id) == (1, 7)
    assert found.message == S.HEALTH_SIZE_MISMATCH.format(
        device="1.1.5  Dimmer",
        object="3 Dimming",
        size="4 Bit",
        address="1/1/1",
        name="Light",
        type="1.001",
        type_size="1 Bit",
    )


@pytest.mark.parametrize(
    ("object_size", "datapoint_type"),
    [
        ("1 Bit", "DPT-3"),  # a type without a subtype
        ("1 Bit", "DPST-3-7"),
        ("1 Byte", "DPST-9-1"),
        ("1 Bit", "5.001"),
        ("2 Bytes", "DPST-14-19"),
        ("1 Byte", "DPT-1"),
    ],
)
def test_sizes_that_do_not_fit(object_size: str, datapoint_type: str) -> None:
    assert len(_found(_linked(object_size, datapoint_type), CHECK_SIZE_MISMATCH)) == 1


@pytest.mark.parametrize(
    ("object_size", "datapoint_type"),
    [
        ("1 Bit", "DPST-1-1"),
        ("1 Bit", "DPST-1-11"),  # another subtype
        ("1 Byte", "DPST-5-1"),
        ("1 Byte", "DPST-20-102"),  # another main type of the same size
        ("4 Bit", "DPT-3"),
        ("4 Bit", None),  # reported as having no datapoint type
        ("4 Bit", ""),
        ("4 Bit", "DPT-9999"),  # a type of unknown size
        ("4 Bit", "garbage"),
        ("LegacyVarData", "DPST-1-1"),
        ("", "DPST-1-1"),
    ],
)
def test_sizes_that_fit_or_are_unknown(
    object_size: str, datapoint_type: str | None
) -> None:
    assert _found(_linked(object_size, datapoint_type), CHECK_SIZE_MISMATCH) == []


def test_the_size_of_a_hidden_group_object_does_not_matter() -> None:
    project = _linked("4 Bit", "DPST-1-1")
    project.devices[0].inactive.add(10)
    assert _found(project, CHECK_SIZE_MISMATCH) == []


def test_the_device_overview_shows_the_size_but_not_the_group_addresses() -> None:
    project = _linked("4 Bit", "DPST-1-1")
    project.group_addresses.append(_Ga(8, "1/1/1", "Light again"))
    checks = {f.check for f in HealthService(cast(Any, project)).device_findings()}
    assert CHECK_SIZE_MISMATCH in checks
    assert CHECK_DUPLICATE_GROUP_ADDRESS not in checks
    assert len(_found(project, CHECK_DUPLICATE_GROUP_ADDRESS)) == 2


def test_the_sizes_are_those_xknx_encodes() -> None:
    def types(base: type[Any]) -> list[type[Any]]:
        return [t for sub in base.__subclasses__() for t in (sub, *types(sub))]

    checked: set[int] = set()
    for transcoder in types(DPTBase):
        main = getattr(transcoder, "dpt_main_number", None)
        length = getattr(transcoder, "payload_length", None)
        if main is None or length is None:
            continue
        if transcoder.payload_type is DPTBinary:
            size = f"{length} Bit"
        else:
            size = f"{length} Byte{'s' if length > 1 else ''}"
        assert datapoint_type_size(main) == size, transcoder
        checked.add(main)
    assert {1, 2, 3, 5, 9, 14, 16, 20} <= checked


def _service(tmp_path: Path) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "test.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    return project


_NEW_CHECKS = (
    CHECK_DUPLICATE_ADDRESS,
    CHECK_INVALID_ADDRESS,
    CHECK_DUPLICATE_GROUP_ADDRESS,
    CHECK_INVALID_GROUP_ADDRESS,
    CHECK_SIZE_MISMATCH,
)


def test_the_test_project_has_no_such_finding(tmp_path: Path) -> None:
    project = _service(tmp_path)
    project.import_knxproj(
        _FIXTURES / "xknx_test_project_no_password.knxproj", tmp_path / "i.xknx"
    )
    try:
        assert project.devices and project.group_addresses and project.device_links()
        findings = HealthService(project).findings()
        assert [f for f in findings if f.check in _NEW_CHECKS] == []
    finally:
        project.close()


def test_a_project_with_such_addresses_opens_and_names_them(tmp_path: Path) -> None:
    """As earlier versions of the editor could write them: into the project itself."""
    _catalog, project, _db = _setup(tmp_path)
    (device,) = project.devices
    core, pid = project._svc, cast(str, project._pid)  # pyright: ignore[reportPrivateUsage]
    core.set_individual_address(pid, device.node_id, "1.1.5")
    raw = [65537, -2047, 0, 2305, 2305]
    ga_ids = [core.create_group_address(pid, 0, value, "x") for value in range(1, 6)]
    core.set_fields(
        pid,
        [
            ["device", device.node_id, {"address": 300}],
            *(
                ["group_address", ga_id, {"address": value}]
                for ga_id, value in zip(ga_ids, raw, strict=True)
            ),
        ],
    )
    project.close()

    reopened = _service(tmp_path)
    reopened.open(tmp_path / "p.xknx")
    try:
        assert sorted(ga.raw for ga in reopened.group_addresses) == sorted(raw)
        assert [
            d.individual_address
            for d in (*reopened.devices, *reopened.unloaded_devices)
        ] == ["1.1.300"]
        assert [f.device_node_id for f in _found(reopened, CHECK_INVALID_ADDRESS)] == [
            device.node_id
        ]
        invalid = _found(reopened, CHECK_INVALID_GROUP_ADDRESS)
        assert {f.ga_id for f in invalid} == set(ga_ids[:3])
        duplicate = _found(reopened, CHECK_DUPLICATE_GROUP_ADDRESS)
        assert {f.ga_id for f in duplicate} == set(ga_ids[3:])
    finally:
        reopened.close()
