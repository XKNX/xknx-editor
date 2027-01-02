"""The Device Overview rows follow the project, also when it was busy while they were first asked for."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

from editor_gui.plugins.cockpit.service import CockpitRow, CockpitService
from xknxeditor.app.plugins.health.service import Severity


class _Project:
    """The parts of the project service the rows read; ``loading`` like a background task, which
    holds the lock."""

    is_open = True
    revision = 7

    def __init__(self) -> None:
        self.io_lock = threading.Lock()
        self._devices = [
            SimpleNamespace(
                node_id=1,
                individual_address="1.1.2",
                display_name="Switch Actuator",
                description="",
                has_application=True,
            )
        ]
        self._busy = False

    @property
    def loading(self) -> bool:
        return self._busy

    @loading.setter
    def loading(self, busy: bool) -> None:
        if busy:
            self.io_lock.acquire()
        else:
            self.io_lock.release()
        self._busy = busy

    @property
    def devices(self) -> list[Any]:
        # While a background task holds the project, its reads are empty placeholders.
        return [] if self.loading else self._devices

    @property
    def unloaded_devices(self) -> list[Any]:
        return []

    def parked_address(self, _node_id: int) -> str:
        return ""

    def get_device_infos(self) -> dict[int, Any]:
        return {}

    def get_space_tree(self) -> list[Any]:
        return []

    def pending_downloads(self) -> dict[int, tuple[str, ...]]:
        return {}


def _service(project: _Project) -> CockpitService:
    service = CockpitService(cast(Any, project))
    service._health = cast(Any, SimpleNamespace(device_findings=list))  # pyright: ignore[reportPrivateUsage]
    return service


def test_rows_asked_for_while_the_project_is_busy_appear_when_it_is_done() -> None:
    project = _Project()
    project.loading = True
    service = _service(project)
    assert service.rows() == []
    # Done, with the same revision: the rows are there without another edit.
    project.loading = False
    assert [r.individual_address for r in service.rows()] == ["1.1.2"]


def test_the_last_rows_stay_while_the_project_is_busy() -> None:
    project = _Project()
    service = _service(project)
    rows = service.rows()
    project.loading = True
    assert service.rows() is rows


def _finding_row(address: str, name: str, *messages: str) -> CockpitRow:
    return CockpitRow(
        node_id=1,
        individual_address=address,
        name=name,
        product_name="",
        order_number="",
        issues=[(Severity.INFO, m) for m in messages],
    )


def test_the_status_shows_the_finding_without_the_device() -> None:
    row = _finding_row(
        "1.1.2",
        "Switch Actuator",
        "1.1.2  Switch Actuator: 10 unlinked group object(s)",
    )
    assert row.issue_summary == "10 unlinked group object(s)"
    # A device without an address is named alone; a space before the colon (French).
    row = _finding_row("", "Sensor", "Sensor : pas d'adresse individuelle")
    assert row.issue_summary == "pas d'adresse individuelle"


def test_missing_product_data_is_named_before_a_more_severe_finding() -> None:
    row = _finding_row("1.1.2", "Actuator", "1.1.2  Actuator: product data missing")
    row.issues.append((Severity.ERROR, "Duplicate individual address 1.1.2"))
    assert row.issue_summary == "Duplicate individual address 1.1.2  (+1)"
    row.product_data_missing = True
    assert row.issue_summary == "product data missing  (+1)"
    # The color is still that of the most severe one, and the tooltip names all.
    assert row.top_severity is Severity.ERROR
    assert "Duplicate" in row.issue_tooltip


def test_a_finding_about_something_else_keeps_its_text() -> None:
    row = _finding_row(
        "1.1.2",
        "Switch Actuator",
        "Duplicate individual address 1.1.2 (1.1.2  Switch Actuator)",
        "1.1.2  Switch Actuator: 10 unlinked group object(s)",
    )
    assert row.issue_summary == (
        "Duplicate individual address 1.1.2 (1.1.2  Switch Actuator)  (+1)"
    )
    # The device's name followed by more of a name is not the device.
    row = _finding_row("", "Switch", "Switch Actuator: 3 unlinked group object(s)")
    assert row.issue_summary == "Switch Actuator: 3 unlinked group object(s)"


def test_a_full_width_colon_ends_the_device_too() -> None:
    row = _finding_row("1.1.2", "Aktor", "1.1.2  Aktor\uff1a10 个未链接的组对象")
    assert row.issue_summary == "10 个未链接的组对象"


def test_the_last_download_is_shown_in_local_time() -> None:
    from editor_gui.plugins.cockpit.service import (
        _commissioning,  # pyright: ignore[reportPrivateUsage]
    )
    from xknxeditor.app.local_time import stamp_text

    stored = "2026-01-24T11:38:26.8111136Z"
    info = SimpleNamespace(
        individual_address_loaded=True,
        application_program_loaded=True,
        communication_part_loaded=True,
        medium_config_loaded=True,
        parameters_loaded=True,
        serial_number="",
        last_download=stored,
    )
    _label, tooltip, done = _commissioning(cast(Any, info))
    assert done == 5
    assert tooltip.endswith(stamp_text(stored)) and stored not in tooltip


def test_another_project_never_shows_the_rows_of_the_one_before() -> None:
    """Also with the same revision, and a list of devices at the same place in memory."""
    project = cast(Any, _Project())
    project.generation = 1
    service = _service(project)
    assert [r.individual_address for r in service.rows()] == ["1.1.2"]
    project.generation = 2
    project.loading = True
    assert service.rows() == []
    project.loading = False
    project._devices[0].individual_address = "1.1.3"
    assert [r.individual_address for r in service.rows()] == ["1.1.3"]
