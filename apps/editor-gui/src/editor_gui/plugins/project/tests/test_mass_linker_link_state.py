"""Mass Linker retains link state for the duration of a bulk action."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call

from editor_gui.plugins.project.plugin import ProjectPlugin

# Exercise the Mass Linker action without setting up the panel or a project database.
# pyright: reportPrivateUsage=false


def test_bulk_link_reads_each_objects_links_once_and_tracks_successes() -> None:
    existing = SimpleNamespace(group_address_id=10, is_sending=False)
    sender = SimpleNamespace(group_address_id=20, is_sending=True)
    read = Mock(side_effect=[[existing], [sender], [existing]])
    # An initial rejection may be retried. The first successful link becomes the sender.
    link = Mock(side_effect=[None, 1, 2, 3])
    project = SimpleNamespace(
        one_undo_step=lambda _label, **_kwargs: nullcontext(),
        noticing_unsecured=nullcontext,
        asking_security_once=nullcontext,
        as_one_event=lambda _edits: None,  # one after the other
        get_links_for_com_object=read,
        link_com_object_to_ga=link,
    )
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(project=project, log=Mock())  # type: ignore[assignment]
    first = SimpleNamespace(db_id=1, name="First")
    second = SimpleNamespace(db_id=2, name="Second")
    count, errors = plugin.mass_link_group_addresses(
        [
            (first, 10),
            (first, 11),
            (second, 21),
            (first, 11),
            (first, 11),
            (first, 12),
        ]
    )
    assert count == 3
    assert errors == [
        "First: already linked",
        "First: link failed",
        "First: already linked",
    ]
    assert read.call_args_list == [call(1), call(2)]
    assert link.call_args_list == [
        call(1, 11, is_sending=True, on_refused=ANY),
        call(2, 21, is_sending=False, on_refused=ANY),
        call(1, 11, is_sending=True, on_refused=ANY),
        call(1, 12, is_sending=False, on_refused=ANY),
    ]
    assert plugin.mass_link_group_addresses([(first, 10)]) == (
        0,
        ["First: already linked"],
    )
    assert read.call_args_list == [call(1), call(2), call(1)]
