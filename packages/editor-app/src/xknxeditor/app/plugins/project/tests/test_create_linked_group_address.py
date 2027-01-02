"""Creating a group address and linking group objects to it in one go: who sends, and what each
of the actions does when that is refused."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.dpt import DPT_UNKNOWN, lookup_or_make_dpt
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.widgets.messages import S as WIDGET_S
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.proj.models import ComObjectLink


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _bulk(
    proj: ProjectService, tell: Callable[[str], object] = pytest.fail
) -> BulkEdits:
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    api = SimpleNamespace(project=proj, log=log, tell_refused=tell)
    return BulkEdits(cast(PluginAPI, api))


def _objects(proj: ProjectService) -> list[Any]:
    return [co for co in proj.devices[0].com_objects if co.db_id is not None]


def _links(proj: ProjectService, co: Any) -> dict[str, bool]:
    return {
        ga.name: link.is_sending
        for link in proj.get_links_for_com_object(co.db_id)
        if (ga := proj.get_group_address(link.group_address_id)) is not None
    }


def _core(proj: ProjectService) -> Any:
    return proj._svc  # pyright: ignore[reportPrivateUsage]


def _linked_before(proj: ProjectService, co: Any, *, sends: bool) -> None:
    """Link the object to "Old". Without ``sends`` as projects of an older version may have it:
    linked, but sending nowhere."""
    old = proj.create_group_address("5/0/1", "Old")
    assert old is not None and proj.link_com_object_to_ga(co.db_id, old) is not None
    if not sends:
        session = _core(proj)._state(proj.pid).session
        session.query(ComObjectLink).update({"is_sending": False})
        session.commit()
        proj._bump()  # pyright: ignore[reportPrivateUsage]
    assert _links(proj, co) == {"Old": sends}


@pytest.mark.parametrize("asked", [False, True])
@pytest.mark.parametrize("before", ["no link", "no sender"])
def test_the_first_link_sends_whether_asked_for_or_not(
    proj: ProjectService, before: str, asked: bool
) -> None:
    """So those who create a group address do not have to work it out."""
    co = _objects(proj)[0]
    if before == "no sender":
        _linked_before(proj, co, sends=False)
    new = proj.create_group_address("1/1/1", "New")
    assert new is not None
    assert proj.link_com_object_to_ga(co.db_id, new, is_sending=asked) is not None
    assert _links(proj, co)["New"] is True


@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("before", ["no link", "a sender", "no sender"])
@pytest.mark.parametrize("name", ["create", "pairs"])
def test_a_new_group_address_is_sent_on_only_without_another(
    proj: ProjectService, name: str, before: str, count: int
) -> None:
    """Made one after the other (one of them) and as one event (two)."""
    first, *others = _objects(proj)[: count + 1]
    if before != "no link":
        _linked_before(proj, first, sends=before == "a sender")
    if name == "create":
        made = _bulk(proj).auto_create_gas(
            proj.devices[0], [first, *others][:count], name_template="New {n}"
        )
        assert (made.linked, made.refused) == (count, [])
    else:
        specs = [(first, co, "", f"New {n}") for n, co in enumerate(others, 1)]
        assert _bulk(proj).mass_link_objects(specs) == (count, [])
    links = _links(proj, first)
    sends = before != "a sender"
    assert links.pop("New 1") is sends
    assert links.pop("New 2", False) is False
    assert links == ({} if before == "no link" else {"Old": not sends})


def test_the_second_object_of_a_pair_keeps_its_sender(proj: ProjectService) -> None:
    first, second = _objects(proj)[:2]
    specs = [(first, second, "", "New 1"), (first, second, "", "New 2")]
    assert _bulk(proj).mass_link_objects(specs) == (2, [])
    for co in (first, second):
        assert _links(proj, co) == {"New 1": True, "New 2": False}


def test_a_pair_takes_the_type_of_its_first_object(proj: ProjectService) -> None:
    first, second = _objects(proj)[:2]
    other = replace(first, dpt=lookup_or_make_dpt("14.019"))
    untyped = replace(first, dpt=DPT_UNKNOWN)
    specs = [
        (first, second, "", "One"),
        (other, second, "", "Two"),
        (untyped, second, "", "Three"),
    ]
    assert _bulk(proj).mass_link_objects(specs) == (3, [])
    assert {ga.name: ga.datapoint_type for ga in proj.group_addresses} == {
        "One": first.dpt.token,
        "Two": "DPST-14-19",
        # Linking gives it the type the project knows.
        "Three": first.dpt.token,
    }


def _programming(proj: ProjectService) -> list[str]:
    """The only device is being programmed; what the user is told."""
    told: list[str] = []
    proj.set_programming_guard(lambda _node: "busy", told.append)
    return told


def test_a_pair_on_a_device_being_programmed_is_left_out(proj: ProjectService) -> None:
    """In the window: the user is told why, and the result names the pair."""
    first, second = _objects(proj)[:2]
    told, history = _programming(proj), proj.history()
    refused: list[tuple[int, str]] = []
    result = _bulk(proj).mass_link_objects(
        [(first, second, "1/1/1", "Pair")], lambda *why: refused.append(why)
    )
    assert result == (0, ["Pair: link failed, rolled back"])
    assert refused == [(0, "link failed, rolled back")]
    assert told == ["busy"]
    assert (proj.group_addresses, proj.history()) == ([], history)


def test_a_pair_on_a_device_being_programmed_ends_the_call_over_mcp(
    proj: ProjectService,
) -> None:
    first, second = _objects(proj)[:2]
    told, history = _programming(proj), proj.history()
    token = raise_on_refusal.set(True)
    try:
        with pytest.raises(ValueError, match=r"^busy$"):
            _bulk(proj).mass_link_objects([(first, second, "1/1/1", "Pair")])
    finally:
        raise_on_refusal.reset(token)
    assert told == []
    assert (proj.group_addresses, proj.history()) == ([], history)


def test_an_object_on_a_device_being_programmed_is_named(proj: ProjectService) -> None:
    """In the window and over MCP alike: it is told with the others, not by itself."""
    co = _objects(proj)[0]
    told, history = _programming(proj), proj.history()
    made = _bulk(proj).auto_create_gas(proj.devices[0], [co])
    assert (made.linked, made.refused) == (0, [(co, "busy")])
    assert told == []
    assert (proj.group_addresses, proj.history()) == ([], history)
    assert raise_on_refusal.get() is False


def test_no_free_group_address_ends_the_pairs_but_not_the_objects(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _objects(proj)[:2]
    monkeypatch.setattr(
        _core(proj), "used_group_addresses", lambda *_: set(range(1, 0x10000))
    )
    made = _bulk(proj).auto_create_gas(proj.devices[0], [first])
    assert (made.linked, made.refused) == (0, [(first, S.GA_CREATE_NONE_FREE)])
    with pytest.raises(ValueError, match=r"^no free group address available$"):
        _bulk(proj).mass_link_objects([(first, second, "", "Pair")])
    assert proj.group_addresses == []


def test_only_the_names_of_a_template_are_cut(proj: ProjectService) -> None:
    """MCP refuses a longer name of a pair itself, and the field in the window takes none."""
    first, second = _objects(proj)[:2]
    told: list[str] = []
    bulk, long = _bulk(proj, told.append), "x" * (MAX_NAME + 1)
    assert bulk.auto_create_gas(proj.devices[0], [first], "1/1/1", long).linked == 1
    assert told == [WIDGET_S.TEXT_CUT.format(limit=MAX_NAME)]
    assert bulk.mass_link_objects([(first, second, "1/1/2", long)]) == (1, [])
    assert [len(ga.name) for ga in proj.group_addresses] == [MAX_NAME, MAX_NAME + 1]
