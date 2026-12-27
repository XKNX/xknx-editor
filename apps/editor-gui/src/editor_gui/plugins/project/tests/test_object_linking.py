"""Pair rollback and batch undo through the Mass Linker on a real project."""

import pytest

from xknxeditor.app.device import ComObject
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService

from .bulk_undo_support import _hold_io_lock, _plugin
from .bulk_undo_support import proj as proj


def _pair(proj: ProjectService) -> tuple[ComObject, ComObject]:
    source, target, *_ = (
        co for co in proj.devices[0].get_visible_com_objects() if co.db_id is not None
    )
    return source, target


@pytest.mark.parametrize("failure", ["source", "target", "exception"])
def test_failed_pair_restores_history_links_and_group_ranges(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    source, target = _pair(proj)
    assert source.db_id is not None and target.db_id is not None
    assert proj.create_group_address("1/1/1", "Redo me") is not None
    assert proj.undo()
    cursor = proj.cursor
    groups = proj.get_group_range_tree()
    calls: list[int] = []
    real_link = proj.link_com_object_to_ga

    def link(
        co_id: int, ga_id: int, *, is_sending: bool = False, **_kwargs: object
    ) -> int | None:
        calls.append(co_id)
        if failure == "source":
            return None
        if co_id == target.db_id:
            if failure == "exception":
                raise RuntimeError("link error")
            return None
        return real_link(co_id, ga_id, is_sending=is_sending)

    monkeypatch.setattr(proj, "link_com_object_to_ga", link)
    plugin = _plugin(proj)
    pairs = [(source, target, "2/2/1", "Failed pair")]
    if failure == "exception":
        with pytest.raises(RuntimeError, match="link error"):
            plugin.mass_link_objects(pairs)
    else:
        assert plugin.mass_link_objects(pairs) == (
            0,
            ["Failed pair: link failed, rolled back"],
        )

    assert calls == (
        [source.db_id] if failure == "source" else [source.db_id, target.db_id]
    )
    assert proj.cursor == cursor
    assert proj.group_addresses == []
    assert proj.get_group_range_tree() == groups
    assert proj.get_links_for_com_object(source.db_id) == []
    assert proj.get_links_for_com_object(target.db_id) == []
    assert proj.redo()
    assert [ga.name for ga in proj.group_addresses] == ["Redo me"]


def test_successful_pairs_share_one_undo_and_keep_the_existing_sender(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(proj)
    assert source.db_id is not None and target.db_id is not None
    sender = proj.create_group_address("1/1/1", "Existing sender")
    assert sender is not None
    assert proj.link_com_object_to_ga(source.db_id, sender, is_sending=True) is not None
    # The project treats an object's first assignment as its sender by default.
    assert proj.link_com_object_to_ga(target.db_id, sender, is_sending=True) is not None
    real_link = proj.link_com_object_to_ga
    target_calls = 0

    def link(
        co_id: int, ga_id: int, *, is_sending: bool = False, **_kwargs: object
    ) -> int | None:
        nonlocal target_calls
        if co_id == target.db_id:
            target_calls += 1
            if target_calls == 2:
                return None
        return real_link(co_id, ga_id, is_sending=is_sending)

    monkeypatch.setattr(proj, "link_com_object_to_ga", link)
    result = _plugin(proj).mass_link_objects(
        [
            (source, target, "2/1/1", "First"),
            (source, target, "3/1/1", "Rejected"),
            (source, target, "3/1/1", "Second"),
        ]
    )
    assert result == (2, ["Rejected: link failed, rolled back"])

    def check_linked() -> None:
        new_addresses = {ga.id: ga for ga in proj.group_addresses if ga.id != sender}
        assert {ga.name for ga in new_addresses.values()} == {"First", "Second"}
        assert all(
            ga.datapoint_type == source.dpt.token for ga in new_addresses.values()
        )
        source_links = proj.get_links_for_com_object(source.db_id)
        assert {ln.group_address_id for ln in source_links} == {sender, *new_addresses}
        assert [ln.group_address_id for ln in source_links if ln.is_sending] == [sender]
        target_links = proj.get_links_for_com_object(target.db_id)
        assert {ln.group_address_id for ln in target_links} == {sender, *new_addresses}
        assert [ln.group_address_id for ln in target_links if ln.is_sending] == [sender]

    check_linked()
    assert proj.undo()
    assert [ga.id for ga in proj.group_addresses] == [sender]
    assert [
        ln.group_address_id for ln in proj.get_links_for_com_object(source.db_id)
    ] == [sender]
    assert [
        ln.group_address_id for ln in proj.get_links_for_com_object(target.db_id)
    ] == [sender]
    assert proj.redo()
    check_linked()


def test_rejected_pair_leaves_no_address_while_importing(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(proj)
    assert proj.create_group_address("1/1/1", "Keep") is not None
    history = proj.history()
    monkeypatch.setattr(proj, "link_com_object_to_ga", lambda *args, **kwargs: None)

    with _hold_io_lock(proj):
        result = _plugin(proj).mass_link_objects([(source, target, "2/2/1", "Pair")])

    assert result == (0, ["Pair: link failed, rolled back"])
    assert [ga.address for ga in proj.group_addresses] == ["1/1/1"]
    assert proj.history() == history
    assert not proj.redo()


def test_invalid_address_skips_only_its_pair(proj: ProjectService) -> None:
    source, target = _pair(proj)
    result = _plugin(proj).mass_link_objects(
        [
            (source, target, "1/1/1", "First"),
            (source, target, "invalid", "Rejected"),
            (source, target, "1/1/2", "Last"),
        ]
    )
    assert result == (2, [f"Rejected: {S.GA_RENUMBER_FAILED}"])
    assert {ga.name for ga in proj.group_addresses} == {"First", "Last"}
    assert proj.undo()
    assert not proj.group_addresses
