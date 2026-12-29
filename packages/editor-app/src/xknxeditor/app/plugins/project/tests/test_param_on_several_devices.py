"""A parameter set on several devices in one step reads only these devices again, and leaves the
project as if every device had been read again."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_PRODUCT = (
    Path(__file__).resolve().parents[8]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_APP_ID = "M-0008_A-7072-21-5CC3-O000A"
# The function of the first button: "2" takes a group object away, "3" is the default.
_FUNCTION = f"{_APP_ID}_MD-1_M-100_MI-1_UP-3_R-6"
_DEVICES = 7


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    """Seven equal devices, the first two objects of each linked and one flag of each changed."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_PRODUCT)
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    for n in range(_DEVICES):
        service.add_device(
            product.product_ref_id,
            product.hardware2program_ref_id,
            f"Buttons {n}",
            app,
        )
    ga = service.create_group_address("1/1/1", "Light")
    assert ga is not None
    for device in service.devices:
        for co in device.com_objects[:2]:
            assert co.db_id is not None
            assert service.link_com_object_to_ga(co.db_id, ga) is not None
        last = device.com_objects[-1]
        service.set_flag(device, last.id, "read", not last.flags.read)
    yield service
    service.close()


def _node_ids(proj: ProjectService) -> list[int]:
    return sorted(d.node_id for d in proj.devices)


def _state(proj: ProjectService) -> dict[int, Any]:
    """What the devices in memory hold: parameters, group objects, flags and links."""
    state: dict[int, Any] = {}
    for d in proj.devices:
        assert d.dynamic_ui is not None
        shown = d.dynamic_ui.active_parameter_ref_ids()
        state[d.node_id] = (
            {ref: d.get_param_value(ref) for ref in shown},
            {
                co.id: (
                    co.db_id,
                    repr(co.flags),
                    [
                        (link.id, link.is_sending)
                        for link in proj.get_links_for_com_object(co.db_id)
                    ],
                )
                for co in d.com_objects
                if co.db_id is not None
            },
            {co.id for co in d.get_visible_com_objects()},
        )
    return state


def _reopened(proj: ProjectService) -> dict[int, Any]:
    path = proj.path
    assert path is not None
    proj.close()
    proj.open(path)
    return _state(proj)


def _count_full_reads(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> list[int]:
    """Gets an entry each time all devices are read with their contents."""
    reads: list[int] = []
    read = proj._svc.devices

    def counted(project_id: str, *, with_contents: bool = False) -> Any:
        if with_contents:
            reads.append(1)
        return read(project_id, with_contents=with_contents)

    monkeypatch.setattr(proj._svc, "devices", counted)
    return reads


@pytest.mark.parametrize("count", [2, 5])
def test_only_the_changed_devices_are_read_again(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    before = {d.node_id: d for d in proj.devices}
    changed = _node_ids(proj)[:count]
    reads = _count_full_reads(proj, monkeypatch)

    assert proj.set_param_on_selected(changed, _FUNCTION, "2") == count

    after = {d.node_id: d for d in proj.devices}
    assert reads == []
    assert [n for n in after if after[n] is not before[n]] == changed
    assert {n: d.get_param_value(_FUNCTION) for n, d in after.items()} == {
        n: "2" if n in changed else before[n].get_param_value(_FUNCTION) for n in after
    }


def test_all_devices_of_a_program_are_changed_without_reading_all_again(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = proj.devices[0]
    reads = _count_full_reads(proj, monkeypatch)
    assert proj.set_param_on_matching(device, _FUNCTION, "2") == _DEVICES
    assert {d.get_param_value(_FUNCTION) for d in proj.devices} == {"2"}
    assert reads == []


def test_the_devices_equal_those_of_the_project_opened_again(
    proj: ProjectService,
) -> None:
    changed = _node_ids(proj)[1:6]
    before = _state(proj)

    # Takes a group object away, with its links.
    assert proj.set_param_on_selected(changed, _FUNCTION, "2") == 5
    fewer = _state(proj)
    assert all(len(fewer[n][1]) < len(before[n][1]) for n in changed)
    assert _reopened(proj) == fewer

    # Adds it again.
    assert proj.set_param_on_selected(changed, _FUNCTION, "3") == 5
    more = _state(proj)
    assert all(len(more[n][1]) == len(before[n][1]) for n in changed)
    assert _reopened(proj) == more


def test_undo_and_redo_are_one_step(proj: ProjectService) -> None:
    before = _state(proj)
    steps = len(proj.history())
    assert proj.set_param_on_selected(_node_ids(proj)[:5], _FUNCTION, "2") == 5
    after = _state(proj)
    assert len(proj.history()) == steps + 1
    for _ in range(2):
        assert proj.undo()
        assert _state(proj) == before
        assert proj.redo()
        assert _state(proj) == after
    assert proj.undo()
    assert _reopened(proj) == before


def test_a_failure_on_the_third_device_changes_none(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _state(proj)
    steps = len(proj.history())
    store = proj._svc.set_parameters
    calls = 0

    def failing(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("broken")
        return store(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(proj._svc, "set_parameters", failing)
        with pytest.raises(RuntimeError, match="broken"):
            proj.set_param_on_selected(_node_ids(proj)[:5], _FUNCTION, "2")

    assert calls == 3
    assert _state(proj) == before
    assert len(proj.history()) == steps
    assert _reopened(proj) == before
