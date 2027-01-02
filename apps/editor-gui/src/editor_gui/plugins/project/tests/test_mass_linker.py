"""Tests for the Mass Linker: the plugin's link orchestration and the rows of the panel.

The orchestration methods live on ``ProjectPlugin`` but only touch ``self._api.project`` and
``self._api.log``; we build the plugin via ``__new__`` (skipping the heavy panel-wiring
``__init__``) and inject fakes, so the linking logic is exercised without a real project/DB.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests._mass_linker_rows import make_object
from editor_gui.plugins.project.ui.mass_linker import (
    MassLinkerPanel,
    _Row,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project import mass_linking
from xknxeditor.app.plugins.project.mass_linking import LinkAddress
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._undo import recording_plugin as _plugin
from xknxeditor.proj import GroupAddressInUseError
from xknxeditor.proj.core.addressing import GroupAddressStyle

# --- fakes ----------------------------------------------------------------


def _co(db_id, name="obj", major=1, minor=1):
    from xknxeditor.app.dpt import DPT

    return SimpleNamespace(
        db_id=db_id, name=name, dpt=DPT(major, minor, "", "", has_subtype=bool(minor))
    )


@dataclass
class FakeProject:
    # links hold objects with .com_object_id/.group_address_id/.is_sending, like the real service.
    links: list = field(default_factory=list)
    created: list[tuple[str | None, str]] = field(default_factory=list)
    dpts: list[tuple[int, str]] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    _next_ga: int = 100

    def rollback_on_error(self, *, group: bool):
        from contextlib import nullcontext

        assert group
        return nullcontext()

    def noticing_unsecured(self):
        from contextlib import nullcontext

        return nullcontext()

    asking_security_once = noticing_unsecured

    def as_one_event(self, _edits):
        return None  # one after the other

    @property
    def group_address_style(self) -> GroupAddressStyle:
        return GroupAddressStyle.THREE_LEVEL

    def get_links_for_com_object(self, co_db_id: int):
        return [ln for ln in self.links if ln.com_object_id == co_db_id]

    def link_com_object_to_ga(
        self, co_db_id, ga_id, is_sending=False, *, on_refused=None
    ):
        self.links.append(
            SimpleNamespace(
                com_object_id=co_db_id, group_address_id=ga_id, is_sending=is_sending
            )
        )
        return len(self.links)

    def create_group_address(self, address=None, name=""):
        for number, (used, used_by) in enumerate(self.created, 101):
            if address is not None and used == address:
                raise GroupAddressInUseError(address, number, used_by)
        self.created.append((address, name))
        self._next_ga += 1
        return self._next_ga

    def set_group_address_dpt(self, ga_id, dpt):
        self.dpts.append((ga_id, dpt))

    def remove_group_address(self, ga_id, address="", name=""):
        self.removed.append(ga_id)

    @property
    def link_tuples(self) -> list[tuple[int, int, bool]]:
        return [
            (ln.com_object_id, ln.group_address_id, ln.is_sending) for ln in self.links
        ]


# --- dpt token ------------------------------------------------------------


def test_dpt_token():
    assert ProjectPlugin._dpt_token(SimpleNamespace(major=1, minor=1)) == "DPST-1-1"
    assert ProjectPlugin._dpt_token(SimpleNamespace(major=5, minor=0)) == "DPT-5"
    assert ProjectPlugin._dpt_token(None) is None
    assert ProjectPlugin._dpt_token(SimpleNamespace(major=0, minor=0)) is None


# --- GA <> object ---------------------------------------------------------


def test_link_ga_co_pairs_and_first_is_sending():
    proj = FakeProject()
    plugin = _plugin(proj)
    count, errors = plugin.mass_link_group_addresses([(_co(1), 10), (_co(2), 11)])
    assert count == 2
    assert errors == []
    # Each com-object's first link is its sending address.
    assert proj.link_tuples == [(1, 10, True), (2, 11, True)]


def test_link_ga_co_skips_objects_without_db_id():
    proj = FakeProject()
    count, errors = _plugin(proj).mass_link_group_addresses(
        [(_co(None), 10), (_co(3), 11)]
    )
    assert count == 1
    assert len(errors) == 1
    assert proj.link_tuples == [(3, 11, True)]


# --- object <> object -----------------------------------------------------


def test_link_co_co_creates_ga_sets_dpt_links_both():
    proj = FakeProject()
    count, errors = _plugin(proj).mass_link_objects(
        [(_co(1, "src", 1, 1), _co(2, "tgt"), "", "src->tgt")]
    )
    assert count == 1
    assert errors == []
    assert proj.created == [(None, "src->tgt")]  # empty address -> auto, given name
    ga_id = proj.dpts[0][0]
    assert proj.dpts == [(ga_id, "DPST-1-1")]
    # source is sending, target receiving, both on the new GA.
    assert (1, ga_id, True) in proj.link_tuples
    assert (2, ga_id, False) in proj.link_tuples


def test_link_ga_co_skips_already_linked():
    proj = FakeProject()
    proj.link_com_object_to_ga(1, 10, is_sending=True)  # pre-existing link
    count, errors = _plugin(proj).mass_link_group_addresses([(_co(1), 10)])
    assert count == 0
    assert any("already linked" in e for e in errors)


def test_link_co_co_rejects_self_pair():
    proj = FakeProject()
    count, errors = _plugin(proj).mass_link_objects([(_co(1), _co(1), "", "x")])
    assert count == 0
    assert any("itself" in e for e in errors)
    assert proj.created == []


def test_link_co_co_uses_per_pair_address_and_name():
    proj = FakeProject()
    _plugin(proj).mass_link_objects(
        [(_co(1), _co(2), "1/1/1", "a"), (_co(3), _co(4), "1/1/2", "b")]
    )
    assert proj.created == [("1/1/1", "a"), ("1/1/2", "b")]


def test_link_co_co_empty_address_is_auto():
    proj = FakeProject()
    count, errors = _plugin(proj).mass_link_objects([(_co(1, "obj"), _co(2), "", "")])
    assert count == 1
    assert errors == []
    assert proj.created == [
        (None, "obj")
    ]  # empty address -> auto, empty name -> source name


def test_link_co_co_skips_duplicate_address_in_batch():
    proj = FakeProject()
    count, errors = _plugin(proj).mass_link_objects(
        [(_co(1), _co(2), "1/1/1", "a"), (_co(3), _co(4), "1/1/1", "b")]
    )
    assert count == 1  # only the first; the duplicate is skipped, not half-applied
    assert proj.created == [("1/1/1", "a")]
    assert errors == ["b: " + S.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/1 a")]


def _address(number: int, name: str, token: str) -> LinkAddress:
    return LinkAddress(
        number, 0x0800 + number, f"1/0/{number}", name, dpt_from_token(token)
    )


def _panel_with_target(ga_id: int) -> MassLinkerPanel:
    panel = MassLinkerPanel(
        get_devices=list,
        get_range_tree=list,
        is_open=lambda: True,
        on_link_ga_co=lambda pairs: (0, []),
        on_link_co_co=lambda pairs, on_refused: (0, []),
        get_selected_node_id=lambda: None,
        group_style=lambda: GroupAddressStyle.THREE_LEVEL,
    )
    co = make_object("Light", "DPST-1-1")
    row = _Row("1.1.1  Device", co)
    row.target_ga = ga_id
    panel._rows1.append(row)  # pyright: ignore[reportPrivateUsage]
    return panel


def test_targets_stay_while_the_group_addresses_cannot_be_read():
    # A busy project (e.g. rebuilding its devices after a language switch) returns no group
    # addresses for a while; that must not clear the rows' targets.
    panel = _panel_with_target(7)
    panel._refresh_statuses({})  # pyright: ignore[reportPrivateUsage]
    assert panel._rows1[0].target_ga == 7  # pyright: ignore[reportPrivateUsage]


def test_a_deleted_target_is_cleared():
    panel = _panel_with_target(7)
    other = _address(8, "Other", "DPT-1")
    panel._refresh_statuses({8: other})  # pyright: ignore[reportPrivateUsage]
    row = panel._rows1[0]  # pyright: ignore[reportPrivateUsage]
    assert (row.target_ga, row.status) == (None, "unmatched")


def _count_words(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """How often each text is split into words from now on."""
    split: Counter[str] = Counter()
    words = mass_linking._words  # pyright: ignore[reportPrivateUsage]

    def counted(text: str) -> str:
        split[text] += 1
        return words(text)

    monkeypatch.setattr(mass_linking, "_words", counted)
    return split


def test_match_by_name_splits_each_address_name_once(monkeypatch: pytest.MonkeyPatch):
    """Not once per row: a project has thousands of addresses, and this runs on the UI thread."""
    panel = _panel_with_target(9)  # "Light" 1.001, which gets another target
    rows = panel._rows1  # pyright: ignore[reportPrivateUsage]
    rows += [
        _Row("1.1.1  Device", make_object("kitchen blinds", "DPST-1-1")),
        _Row("1.1.1  Device", make_object("kitchen blinds", "DPST-1-11")),
        _Row("1.1.1  Device", make_object("Kitchen", "DPST-1-1")),
        _Row("1.1.1  Device", make_object("Garage", "DPST-1-1")),
    ]
    flat = [
        _address(7, "Hall-Light", "DPST-1-1"),
        _address(8, "Kitchen: Blinds", "DPST-1-1"),
        _address(9, "Kitchen!", "DPST-5-1"),
    ]
    split = _count_words(monkeypatch)
    panel._match_all(flat)  # pyright: ignore[reportPrivateUsage]
    assert {g.name: split[g.name] for g in flat} == {g.name: 1 for g in flat}
    assert [(r.target_ga, r.status) for r in rows] == [
        (7, "ready"),
        (8, "ready"),
        (8, "ambiguous"),  # another subtype
        (None, "incompatible"),
        (None, "unmatched"),
    ]


def test_only_rows_without_a_target_are_matched_when_objects_are_added(
    monkeypatch: pytest.MonkeyPatch,
):
    panel = _panel_with_target(7)  # "Light", linked to an address of another name
    rows = panel._rows1  # pyright: ignore[reportPrivateUsage]
    flat = [
        _address(7, "Hall", "DPST-1-1"),
        _address(8, "Light", "DPST-1-1"),
    ]
    split = _count_words(monkeypatch)
    # All objects linked already: nothing to match by name.
    panel._autopair_rows(flat, only_empty=True)  # pyright: ignore[reportPrivateUsage]
    assert not split
    assert [(r.target_ga, r.status) for r in rows] == [(7, "ready")]
    rows.append(_Row("1.1.1  Device", make_object("light", "DPST-1-1")))
    panel._autopair_rows(flat, only_empty=True)  # pyright: ignore[reportPrivateUsage]
    assert [(r.target_ga, r.status) for r in rows] == [(7, "ready"), (8, "ready")]


def test_an_edited_group_address_shows_as_a_target_at_once(tmp_path: Path) -> None:
    """The panel keeps its list while the project returns the same tree, so every edit, undo and
    another project must bring another one."""
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    panel = MassLinkerPanel(
        get_devices=list,
        get_range_tree=project.get_group_range_tree,
        is_open=lambda: True,
        on_link_ga_co=lambda pairs: (0, []),
        on_link_co_co=lambda pairs, on_refused: (0, []),
        get_selected_node_id=lambda: None,
        group_style=lambda: GroupAddressStyle.THREE_LEVEL,
    )

    def listed() -> list[tuple[str, str, int | None]]:
        flat, _by_id = panel._flat_gas()  # pyright: ignore[reportPrivateUsage]
        return [(ga.text, ga.name, ga.dpt.major) for ga in flat]

    project.new(tmp_path / "a.xknx")
    try:
        assert listed() == []
        ga_id = project.create_group_address("1/1/1", "Light", "1.001")
        assert ga_id is not None
        assert listed() == [("1/1/1", "Light", 1)]
        project.rename_group_address(ga_id, "Lamp")
        assert listed() == [("1/1/1", "Lamp", 1)]
        assert project.undo()
        assert listed() == [("1/1/1", "Light", 1)]
        project.new(tmp_path / "b.xknx")
        assert listed() == []
        assert project.create_group_address("2/2/2", "Blind", "1.008") is not None
        assert listed() == [("2/2/2", "Blind", 1)]
    finally:
        project.close()
