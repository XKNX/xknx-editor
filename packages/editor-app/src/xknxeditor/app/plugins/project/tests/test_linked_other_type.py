"""Linking a group object to a group address of another data point type tells which ones are meant, in
one message per action, and leaves the entry in the log."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.device import ComObject, device_label
from xknxeditor.app.dpt_formats import TypeNames
from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins.com_objects import LINKED_OTHER_TYPE
from xknxeditor.proj import GroupAddressSecurityError


class _Site:
    def __init__(self, folder: Path) -> None:
        _, self.project, _ = _project_with_device(folder)
        self.log = LogService()
        self.project.set_logger(Logger(self.log, "project"))

    @property
    def objects(self) -> list[ComObject]:
        """The group objects of the type 1.001."""
        return [
            co
            for co in self.project.devices[0].com_objects
            if co.db_id is not None and co.dpt.code == "1.001"
        ]

    def address(self, address: str, name: str, dpt: str | None) -> int:
        ga = self.project.create_group_address(address, name)
        assert ga is not None
        if dpt is not None:
            self.project.set_group_address_dpt(ga, dpt)
        return ga

    def addresses(self, count: int, dpt: str = "1.008") -> list[int]:
        return [self.address(f"1/1/{n}", f"No {n}", dpt) for n in range(1, count + 1)]

    def link(self, ga: int, *, at: int = 0) -> int | None:
        return self.project.link_com_object_to_ga(_id(self.objects[at]), ga)

    def link_all(self, pairs: list[tuple[ComObject, int]]) -> None:
        quiet = SimpleNamespace(info=lambda *_a, **_k: None)
        api = SimpleNamespace(project=self.project, log=quiet, tell_refused=pytest.fail)
        edits = BulkEdits(cast(PluginAPI, api))
        assert edits.mass_link_group_addresses(pairs) == (len(pairs), [])

    def told(self) -> list[str]:
        taken = self.project.take_notices()
        assert {level for level, _ in taken} <= {"warning"}
        return [text for _, text in taken]

    def logged(self) -> int:
        return sum(r.event == LINKED_OTHER_TYPE for r in self.log.get_records())


def _id(co: ComObject) -> int:
    assert co.db_id is not None
    return co.db_id


@pytest.fixture
def site(tmp_path: Path) -> Iterator[_Site]:
    site = _Site(tmp_path)
    yield site
    site.project.close()


@pytest.fixture
def german() -> Iterator[None]:
    before = get_locale()
    set_locale("de")
    yield
    set_locale(before)


def test_the_message_names_what_was_linked(site: _Site) -> None:
    ga = site.address("1/1/1", "Blind", "1.008")
    assert site.link(ga) is not None
    co = site.objects[0]
    assert site.told() == [
        f"{device_label(site.project.devices[0])}: group object {co.number} {co.name} has the "
        "data type 1.001 Switch, group address 1/1/1 Blind keeps 1.008 Up Down"
    ]
    assert site.project.group_address_dpt(ga) == "DPST-1-8"
    # Told once, and the entry stays in the log.
    assert (site.told(), site.logged()) == ([], 1)


@pytest.mark.usefixtures("german")
def test_the_message_is_in_the_language_of_the_user_interface(site: _Site) -> None:
    names = TypeNames({}, {"DPST-1-1": "Schalten", "DPST-1-8": "Auf/Ab"})
    site.project.type_names = lambda: names
    site.link(site.address("1/1/1", "Rollladen", "1.008"))
    (text,) = site.told()
    assert "hat den Datentyp 1.001 Schalten" in text
    assert text.endswith("die Gruppenadresse 1/1/1 Rollladen behält 1.008 Auf/Ab")


@pytest.mark.parametrize(
    ("dpt", "shown"),
    [
        ("1.002", "1.002 "),  # a subtype of the same size
        ("9.001", "9.001 "),
        ("DPT-1", "1.xxx "),
        ("1.001", None),  # the same type
        (None, None),  # none: the address takes that of the object
    ],
)
def test_the_cases_that_are_told(
    site: _Site, dpt: str | None, shown: str | None
) -> None:
    assert site.link(site.address("1/1/1", "One", dpt)) is not None
    told = site.told()
    assert (len(told), site.logged()) == ((0, 0) if shown is None else (1, 1))
    assert all(f"1/1/1 One keeps {shown}" in text for text in told)


def test_another_address_to_send_on_is_told_too(site: _Site) -> None:
    same, other = (
        site.address("1/1/1", "A", None),
        site.address("1/1/2", "B", "1.008"),
    )
    site.link(same)
    site.link(other)
    site.told()
    assert site.project.set_com_object_sending(_id(site.objects[0]), other)
    (text,) = site.told()
    assert "1/1/2 B" in text
    assert site.project.set_com_object_sending(_id(site.objects[0]), same)
    assert site.told() == []


@pytest.mark.parametrize("count", [2, 5, 7])
def test_several_links_of_one_action_are_one_message(site: _Site, count: int) -> None:
    co = site.objects[0]
    # Not made in the order of the addresses.
    site.link_all([(co, ga) for ga in reversed(site.addresses(count))])
    (text,) = site.told()
    lines = text.splitlines()
    named = min(count, 5)
    assert [f"1/1/{n} No {n} " in line for n, line in enumerate(lines[:named], 1)] == [
        True
    ] * named
    more = [S.PARAMETER_REMOVED_LINKS_MORE.format(count=count - 5)]
    assert lines[named:] == (more if count > 5 else [])
    assert site.logged() == count


def test_nothing_is_told_before_the_action_ends(site: _Site) -> None:
    """The window goes on drawing while an action runs on another thread."""
    first, second = site.addresses(2)
    linked, drawn = threading.Event(), threading.Event()

    def work() -> None:
        with site.project.one_undo_step():
            site.link(first)
            linked.set()
            drawn.wait(20)
            site.link(second)

    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert linked.wait(20)
        assert site.told() == []
    finally:
        drawn.set()
        worker.join()
    (text,) = site.told()
    assert len(text.splitlines()) == 2


def test_an_attempt_that_is_not_made_says_nothing(site: _Site) -> None:
    (ga,) = site.addresses(1)

    class Stopped(Exception):
        pass

    def fails() -> None:
        assert site.link(ga) is not None
        raise ValueError

    assert site.project.as_one_event(fails) is None
    assert (site.told(), site.logged()) == ([], 0)
    with pytest.raises(Stopped), site.project.one_undo_step(atomic=True):
        site.link(ga)
        raise Stopped
    assert site.told() == []


def test_a_sender_that_is_taken_back_is_not_told(site: _Site) -> None:
    same, other = (
        site.address("1/1/1", "A", None),
        site.address("1/1/2", "B", "1.008"),
    )
    site.link(same)
    site.link(other)
    site.told()
    site.project.set_com_object_sending(_id(site.objects[0]), other)
    assert site.project.undo()
    assert site.told() == []


def test_a_link_refused_by_knx_secure_says_nothing(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    (ga,) = site.addresses(1)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise GroupAddressSecurityError("refused")

    monkeypatch.setattr(
        site.project._svc,  # pyright: ignore[reportPrivateUsage]
        "link_com_object",
        refuse,
    )
    assert site.link(ga) is None
    assert (site.told(), site.logged()) == ([], 0)


def test_the_message_of_a_closed_project_is_dropped(
    site: _Site, tmp_path: Path
) -> None:
    site.link(site.addresses(1)[0])
    site.project.close()
    site.project.new(tmp_path / "other.xknx")
    assert site.told() == []


def test_linking_again_changes_nothing_and_tells_nothing(site: _Site) -> None:
    ga, other = site.addresses(2)
    link = site.link(ga)
    site.link(other)
    site.told()
    steps, logged = len(site.project.history()), site.logged()
    assert link is not None and site.link(ga) == link
    assert (len(site.project.history()), site.logged()) == (steps, logged)
    assert site.told() == []
    co = _id(site.objects[0])
    # Asked to send on the one it only listens to, it does so with the link it has.
    again = site.project.link_com_object_to_ga(co, other, is_sending=True)
    links = site.project.get_links_for_com_object(co)
    assert [(x.id, x.group_address_id, x.is_sending) for x in links] == [
        (link, ga, False),
        (again, other, True),
    ]
