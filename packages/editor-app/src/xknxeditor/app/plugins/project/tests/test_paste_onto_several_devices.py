"""A configuration pasted onto several devices reads only these devices again, and leaves the
project as if every device had been read again."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

from .bulk_undo_support import _join_group, _secure_pair
from .sending_address_support import _addresses, _output
from .several_devices_support import (
    count_full_reads,
    devices_state,
    reopened_state,
)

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
    """Seven equal devices. The first one, the source, has another function, a flag that differs
    and links; the others are linked to another group address."""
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
    light = service.create_group_address("1/1/1", "Light")
    blind = service.create_group_address("1/1/2", "Blind")
    assert light is not None and blind is not None
    source, *others = _node_ids(service)
    for node in others:
        _link_all(service, node, blind)
    assert service.set_param_on_selected([source], _FUNCTION, "2") == 1
    _link_all(service, source, light)
    device = service.find_device_by_node_id(source)
    assert device is not None
    last = device.get_visible_com_objects()[-1]
    service.set_flag(device, last.id, "read", not last.flags.read)
    yield service
    service.close()


def _link_all(proj: ProjectService, node_id: int, ga: int) -> None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    for co in device.get_visible_com_objects():
        assert co.db_id is not None
        assert proj.link_com_object_to_ga(co.db_id, ga) is not None


def _node_ids(proj: ProjectService) -> list[int]:
    return sorted(d.node_id for d in proj.devices)


def _paste(proj: ProjectService, source: int, targets: list[int]) -> None:
    """As the editor and an MCP client do."""
    clip = proj.copy_device_config(source)
    assert clip is not None
    with proj.one_undo_step("Pasted", atomic=True, structural=False):
        for node in targets:
            assert proj.paste_device_config(node, clip)[0]


def _content(state: dict[int, Any], node: int) -> Any:
    """Parameters, flags and linked group addresses, without the ids of the device's own rows."""
    parameters, objects, visible, *_ = state[node]
    return (
        parameters,
        {
            ref: (flags, [(ga, sends) for _, ga, sends in links])
            for ref, (_, flags, _, _, links) in objects.items()
        },
        visible,
    )


@pytest.mark.parametrize("count", [1, 5])
def test_only_the_targets_are_read_again(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    before = {d.node_id: d for d in proj.devices}
    source, *others = _node_ids(proj)
    targets = others[:count]
    reads = count_full_reads(proj, monkeypatch)

    _paste(proj, source, targets)

    after = {d.node_id: d for d in proj.devices}
    assert reads == []
    assert [n for n in sorted(after) if after[n] is not before[n]] == targets


def test_the_devices_equal_those_of_the_project_opened_again(
    proj: ProjectService,
) -> None:
    source, *others = _node_ids(proj)
    before = devices_state(proj)

    # Takes a group object away, with its links.
    _paste(proj, source, others[:5])
    fewer = devices_state(proj)
    for node in others[:5]:
        assert len(fewer[node][1]) < len(before[node][1])
        assert _content(fewer, node) == _content(fewer, source)
    assert fewer[others[5]] == before[others[5]]
    assert reopened_state(proj) == fewer

    # Adds it again. Only a value that was set is copied, also one like the default.
    for value in ("2", "3"):
        assert proj.set_param_on_selected([others[5]], _FUNCTION, value) == 1
    _paste(proj, others[5], others[:5])
    more = devices_state(proj)
    for node in others[:5]:
        assert len(more[node][1]) == len(before[node][1])
        assert _content(more, node) == _content(more, others[5])
    assert reopened_state(proj) == more


def test_undo_and_redo_are_one_step(proj: ProjectService) -> None:
    source, *others = _node_ids(proj)
    before = devices_state(proj)
    steps = len(proj.history())
    _paste(proj, source, others[:5])
    after = devices_state(proj)
    assert len(proj.history()) == steps + 1
    for _ in range(2):
        assert proj.undo()
        assert devices_state(proj) == before
        assert proj.redo()
        assert devices_state(proj) == after
    assert proj.undo()
    assert reopened_state(proj) == before


@pytest.mark.parametrize("failing", ["set_parameters", "set_com_object_flags"])
def test_a_failure_on_the_third_device_changes_none(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    source, *others = _node_ids(proj)
    before = devices_state(proj)
    steps = len(proj.history())
    store = getattr(proj._svc, failing)
    calls = 0

    def broken(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("broken")
        return store(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(proj._svc, failing, broken)
        with pytest.raises(RuntimeError, match="broken"):
            _paste(proj, source, others[:5])

    assert calls == 3
    assert devices_state(proj) == before
    assert len(proj.history()) == steps
    assert reopened_state(proj) == before


def test_all_devices_are_read_when_one_cannot_be_built_alone(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _node_ids(proj)[1]
    reads = count_full_reads(proj, monkeypatch)
    proj._bump_device(target)
    assert len(proj.devices) == _DEVICES
    assert reads == []

    with monkeypatch.context() as patched:
        patched.setattr(proj, "_build_device", lambda _row: None)
        proj._bump_device(target)
    assert len(proj.devices) == _DEVICES
    assert reads == [1]

    # Out of date anyway: a later edit of one device does not hide that.
    proj._bump()
    proj._bump_device(target)
    assert len(proj.devices) == _DEVICES
    assert reads == [1, 1]


def test_a_paste_with_knx_secure_equals_the_project_opened_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, proj, _ = _project_with_device(tmp_path)
    source, first = _secure_pair(proj)
    second = proj.clone_device(first)[0]
    device = proj.find_device_by_node_id(second)
    assert device is not None
    proj.set_secure_commissioning(device, True)
    heard, sent, old = _addresses(proj, "Heard", "Sent", "Old")
    _join_group(proj, source, heard)
    assert proj.link_com_object_to_ga(_output(proj, source).db_id, sent) is not None
    for node in (first, second):
        assert proj.link_com_object_to_ga(_output(proj, node).db_id, old) is not None
    proj.set_group_address_security(sent, "On")
    before = devices_state(proj)
    assert all(state[4] != "None" and state[5] is not None for state in before.values())
    reads = count_full_reads(proj, monkeypatch)

    _paste(proj, source, [first, second])

    after = devices_state(proj)
    assert reads == []
    assert {ga.name for ga in proj.group_addresses if ga.data_secure} == {
        "Heard",
        "Sent",
    }
    for node in (first, second):
        assert _content(after, node) == _content(after, source)
        # The Tool Key stays, the keys and senders of the tables follow the links.
        assert after[node][4] == before[node][4]
        assert after[node][5] != before[node][5]
    assert reopened_state(proj, "test") == after
    assert proj.undo()
    assert devices_state(proj) == before
    proj.close()
