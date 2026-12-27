"""Create Group Addresses for several objects of which some cannot be linked: they get no group
address, the numbers go on without a gap, and the user is told which ones and why (#1213)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from xknxeditor.app.device import ComObject, com_object_display_name
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _device,
    _join_group,
    _secure_pair,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import _TableLimits
from xknxeditor.proj import GroupAddressInUseError

from .bulk_undo_support import _reserve
from .bulk_undo_support import proj as proj
from .duplicate_group_addresses_support import _objects, _telling
from .one_step_per_click_support import (
    _assert_undone_step_kept,
    _state,
    _with_undone_step,
)


def _create(
    plugin: ProjectPlugin,
    objects: list[ComObject],
    start: str = "",
    template: str = "Object {n}",
) -> str | None:
    """OK in the dialog of the Group Objects tab."""
    create = plugin._create_gas_or_tell  # pyright: ignore[reportPrivateUsage]
    return create(plugin._api.project.devices[0], objects, start, template)  # pyright: ignore[reportPrivateUsage]


def _need_security(proj: ProjectService, *objects: ComObject) -> None:
    """These objects require KNX Secure, and their device is commissioned in the clear."""
    ids = {co.db_id for co in objects}
    proj.com_object_requires_security = lambda db_id: db_id in ids  # type: ignore[method-assign]


def _addresses(proj: ProjectService) -> dict[str, str]:
    return {ga.address: ga.name for ga in proj.group_addresses}


def _linked(proj: ProjectService, co: ComObject) -> list[tuple[str, bool]]:
    assert co.db_id is not None
    return [
        (ga.address, link.is_sending)
        for link in proj.get_links_for_com_object(co.db_id)
        if (ga := proj.get_group_address(link.group_address_id)) is not None
    ]


def _message(linked: int, refused: list[ComObject], reason: str) -> str:
    done = [M.ML_LINK_GA_CO_DONE(linked).format(count=linked)] if linked else []
    count = len(refused)
    return "\n".join(
        [
            *done,
            S.GA_CREATE_NOT_LINKED(count).format(count=count),
            *(
                f"#{co.number} {com_object_display_name(co)}: {reason}"
                for co in refused
            ),
        ]
    )


@pytest.mark.parametrize("start", ["", "1/1/1"])
def test_objects_that_require_security_are_left_out(
    proj: ProjectService, start: str
) -> None:
    plugin, told = _telling(proj)
    a, b, c, d = _objects(proj)[:4]
    _need_security(proj, a, c)
    before, steps = _state(proj), len(proj.history())

    assert _create(plugin, [a, b, c, d], start) is None
    first, second = ("1/1/1", "1/1/2") if start else ("0/0/1", "0/0/2")
    assert _addresses(proj) == {first: "Object 1", second: "Object 2"}
    assert [_linked(proj, co) for co in (a, b, c, d)] == [
        [],
        [(first, True)],
        [],
        [(second, True)],
    ]
    assert told == [_message(2, [a, c], M.GA_SECURE_REQUIRED)]

    made = _state(proj)
    assert len(proj.history()) == steps + 1
    label = M.ML_LINK_GA_CO_DONE(2).format(count=2)
    assert proj.history()[0].display_text == label
    assert proj.undo()
    assert _state(proj)[:4] == before[:4]
    assert proj.redo()
    assert _state(proj) == made


def test_objects_without_room_in_the_security_table_are_left_out(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin, told = _telling(proj)
    _secure_pair(proj)
    device = _device(proj)
    ga_id = proj.create_group_address("5/0/1", "Takes one of two places")
    assert ga_id is not None
    _join_group(proj, device.node_id, ga_id)
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_group_key_table_entries", 2
    )
    objects = _objects(proj)[1:4]
    assert _create(plugin, objects, "1/1/1") is None
    assert [_linked(proj, co) for co in objects] == [
        [("1/1/1", True)],
        [],
        [],
    ]
    assert set(_addresses(proj)) == {"5/0/1", "1/1/1"}
    name = f"{device.individual_address} {device.display_name}"
    reason = M.GA_SECURE_TABLES_FULL.format(device=name)
    assert told == [_message(1, objects[1:], reason)]


def test_objects_after_the_last_group_address_are_left_out(
    proj: ProjectService,
) -> None:
    plugin, told = _telling(proj)
    objects = _objects(proj)[:4]
    assert _create(plugin, objects, "31/7/254") is None
    assert set(_addresses(proj)) == {"31/7/254", "31/7/255"}
    assert told == [_message(2, objects[2:], M.GA_CREATE_NONE_FREE)]


def test_objects_are_left_out_when_the_project_has_no_free_address(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin, told = _telling(proj)
    core: Any = proj._svc  # pyright: ignore[reportPrivateUsage]
    # All but these two are in use.
    in_use = set(range(1, 0x10000)) - {0x0901, 0x0A05}
    monkeypatch.setattr(core, "used_group_addresses", lambda *_: set(in_use))
    objects = _objects(proj)[:3]
    assert _create(plugin, objects) is None
    assert set(_addresses(proj)) == {"1/1/1", "1/2/5"}
    assert told == [_message(2, objects[2:], M.GA_CREATE_NONE_FREE)]


def test_a_refused_object_does_not_use_up_the_last_address(
    proj: ProjectService,
) -> None:
    plugin, told = _telling(proj)
    a, b, c = _objects(proj)[:3]
    _need_security(proj, b)
    assert _create(plugin, [a, b, c], "31/7/254") is None
    assert _linked(proj, c) == [("31/7/255", True)]
    assert told == [_message(2, [b], M.GA_SECURE_REQUIRED)]


def _all_need_security(proj: ProjectService) -> str:
    _need_security(proj, *_objects(proj))
    return M.GA_SECURE_REQUIRED


def _being_programmed(proj: ProjectService) -> str:
    """All objects are the device's, so a device being programmed refuses each of them."""
    _reserve(proj, _device(proj).node_id)
    return "busy"


@pytest.mark.parametrize("obstacle", [_all_need_security, _being_programmed])
def test_when_all_are_refused_nothing_changes(
    proj: ProjectService, obstacle: Callable[[ProjectService], str]
) -> None:
    plugin, told = _telling(proj)
    reason = obstacle(proj)
    _with_undone_step(proj)
    before = _state(proj)
    objects = _objects(proj)[:3]
    # The text keeps the dialog open; the user is told it once.
    text = _message(0, objects, reason)
    assert _create(plugin, objects, "1/1/1") == text
    assert told == [text]
    assert _state(proj) == before
    _assert_undone_step_kept(proj)


def test_a_long_list_is_shortened(proj: ProjectService) -> None:
    plugin, told = _telling(proj)
    linked, *others = _objects(proj)
    refused = (others * 7)[:7]
    _need_security(proj, *refused)
    assert _create(plugin, [linked, *refused]) is None
    text = _message(1, refused, M.GA_SECURE_REQUIRED).split("\n")
    more = M.PARAMETER_REMOVED_LINKS_MORE.format(count=2)
    assert told == ["\n".join([*text[:-2], more])]


def test_an_object_the_project_does_not_have_is_named(proj: ProjectService) -> None:
    """One the application shows but the project has no entry for."""
    plugin, told = _telling(proj)
    a, b = _objects(proj)[:2]
    a = replace(a, db_id=None)
    assert _create(plugin, [a, b]) is None
    assert _addresses(proj) == {"0/0/1": "Object 1"}
    assert told == [_message(1, [a], M.GA_CREATE_NOT_IN_PROJECT)]


def test_nothing_is_told_when_all_are_linked(proj: ProjectService) -> None:
    plugin, told = _telling(proj)
    assert _create(plugin, _objects(proj)[:3]) is None
    assert len(proj.group_addresses) == 3
    assert told == []


def test_an_address_in_use_still_refuses_all(proj: ProjectService) -> None:
    """Also after an object that was left out: the third gets the second address."""
    plugin, told = _telling(proj)
    a, b, c = _objects(proj)[:3]
    assert proj.create_group_address("1/1/2", "Light") is not None
    _need_security(proj, b)
    before = _state(proj)
    reason = _create(plugin, [a, b, c], "1/1/1")
    assert reason == M.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/2 Light")
    assert told == [reason]
    assert _state(proj) == before
    with pytest.raises(GroupAddressInUseError):
        plugin.auto_create_gas(_device(proj), [a, b, c], "1/1/1")
