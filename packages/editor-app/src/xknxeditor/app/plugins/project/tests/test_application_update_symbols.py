"""The symbols of an MDT display in an application update: they stay when the new version stores
them in the same way, and are named in words when it does not or a replacement lacks them."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import pytest

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.mdt_service_support import (
    MadeUpCatalog,
    add_device,
)
from xknxeditor.app.plugins.project.tests.mdt_service_support import project as project
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.vendor.mdt import encode_symbol

BUTTON = "M-0083_A-0098-11-0000"  # 36 slots, two libraries
BUTTON_NEW = "M-0083_A-0098-12-0000"
CENTRAL = "M-0083_A-0054-14-0000"  # 20 slots, one library
CENTRAL_NEW = "M-0083_A-0054-15-0000"
UNKNOWN = "M-0083_A-0001-02-0000"  # no display
SYMBOLS = {BUTTON: "M0083-A0041", CENTRAL: "M0083-A00D1"}
FOREIGN = "M0008-A0001"

Stored = dict[tuple[str, str], tuple[bytes, str]]


def _update_to(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, old: str, new: str
) -> None:
    """Make ``new`` the version that replaces ``old``."""
    # Only to have the application; the device goes again.
    project.remove_device(add_device(project, new, address=200))
    assert not project.devices
    assert isinstance(project._catalog, MadeUpCatalog)
    assert new in project._catalog.made_up
    program = ProgramSummary(
        id=f"HP-{new}",
        hardware_id="H-1",
        application_id=new,
        application_name="MDT",
        application_number=1,
        application_version=2,
        registration_status="Registered",
    )
    monkeypatch.setattr(
        project,
        "local_update_target",
        lambda d: program if d.app is not None and d.app.id == old else None,
    )


def _stored(project: ProjectService, node: int) -> Stored:
    row = project._device_row(node)
    assert row is not None
    return {
        (r.app_id, r.suffix): (bytes(r.data), r.metadata_xml) for r in row.addin_data
    }


def _drawn(project: ProjectService, app: str, address: int = 5) -> int:
    """A device with a symbol of its own, an entry the editor does not know and, as imported,
    further attributes; the push button also with the newer library."""
    node = add_device(project, app, address=address)
    project.set_mdt_symbol(node, 7, (bytes(64 * address) + b"\xff" * 4096)[:4096].hex())
    if app == BUTTON:
        project.set_mdt_symbol_library(node, True)
    assert project._pid is not None
    project._svc.set_device_addin_data(
        project._pid,
        node,
        SYMBOLS[app],
        {"Other": b"\x00\xff"},
        metadata={"Other": '<AddinData Own="1" />'},
    )
    project._bump(structural=False)
    return node


def _app_id(project: ProjectService, node: int) -> str:
    device = project.find_device_by_node_id(node)
    assert device is not None and device.app is not None
    return device.app.id


def _update(project: ProjectService, node: int) -> tuple[str, ...]:
    """What the update names as lost of the tools' data; it is one step, undone and redone."""
    before, steps = _stored(project, node), len(project.history())
    old = _app_id(project, node)
    device = project.find_device_by_node_id(node)
    assert device is not None
    result = project.update_application(device)
    assert result is not None
    after, new = _stored(project, node), _app_id(project, node)
    assert new != old
    assert len(project.history()) == steps + 1
    assert project.undo()
    assert (_app_id(project, node), _stored(project, node)) == (old, before)
    assert project.redo()
    assert (_app_id(project, node), _stored(project, node)) == (new, after)
    return result.lost.plugin_data


@pytest.mark.parametrize(("old", "new"), [(BUTTON, BUTTON_NEW), (CENTRAL, CENTRAL_NEW)])
def test_symbols_the_new_version_can_use_stay(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, old: str, new: str
) -> None:
    _update_to(project, monkeypatch, old, new)
    node = _drawn(project, old)
    before, shown = _stored(project, node), project.mdt_symbols(node)
    assert before[SYMBOLS[old], "Other"] == (b"\x00\xff", '<AddinData Own="1" />')

    assert _update(project, node) == ()

    assert _stored(project, node) == before
    assert project.mdt_symbols(node) == shown
    assert shown["new_library"] is (old == BUTTON)
    assert [symbol["slot"] for symbol in shown["symbols"]] == [7]
    # They are what a later "Program Symbols" sends, and can be edited as before.
    payload = project.mdt_symbol_payload(node)
    assert payload == {7: encode_symbol(bytes(320) + b"\xff" * 3776)}
    project.set_mdt_symbol(node, 7, None)
    assert project.mdt_symbols(node)["symbols"] == []
    assert project.undo()
    assert _stored(project, node) == before


@pytest.mark.parametrize(
    ("old", "new"),
    [(CENTRAL, BUTTON_NEW), (BUTTON, CENTRAL_NEW), (BUTTON, UNKNOWN)],
    ids=["more slots", "fewer slots", "no display"],
)
def test_symbols_of_another_kind_are_named_as_lost(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, old: str, new: str
) -> None:
    _update_to(project, monkeypatch, old, new)
    node = _drawn(project, old)
    assert _update(project, node) == (S.MDT_SAVED_SYMBOLS,)
    assert _stored(project, node) == {}


def test_the_data_of_another_tool_does_not_stay_with_the_symbols(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _update_to(project, monkeypatch, BUTTON, BUTTON_NEW)
    node = _drawn(project, BUTTON)
    symbols = _stored(project, node)
    assert project._pid is not None
    # Also the symbols of the other kind of display, which this device cannot show.
    for app in (FOREIGN, SYMBOLS[CENTRAL]):
        project._svc.set_device_addin_data(
            project._pid, node, app, {"Symbol_7_data": b"1"}
        )
    project._bump(structural=False)
    assert set(_update(project, node)) == {FOREIGN, S.MDT_SAVED_SYMBOLS}
    assert _stored(project, node) == symbols


def test_several_devices_keep_their_symbols_in_one_step(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _update_to(project, monkeypatch, BUTTON, BUTTON_NEW)
    nodes = [_drawn(project, BUTTON, address) for address in (5, 6, 7)]
    before = [_stored(project, node) for node in nodes]
    assert before[0] != before[1] != before[2]
    steps = len(project.history())

    made = project.update_applications(nodes)

    assert [d.result and d.result.lost.plugin_data for d in made.devices] == [()] * 3
    assert len(project.history()) == steps + 1
    for app, move in ((BUTTON_NEW, None), (BUTTON, "undo"), (BUTTON_NEW, "redo")):
        if move is not None:
            assert getattr(project, move)()
        assert [_app_id(project, node) for node in nodes] == [app] * 3
        assert [_stored(project, node) for node in nodes] == before


def test_a_replacement_names_the_symbols(project: ProjectService) -> None:
    place = project.device_place(_drawn(project, BUTTON))
    assert place is not None and place.lost == (S.MDT_SAVED_SYMBOLS,)
    plain = project.device_place(add_device(project, BUTTON, address=6))
    assert plain is not None and plain.lost == ()
