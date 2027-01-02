"""What is kept of a project is forgotten once when another one opens."""

from __future__ import annotations

from xknxeditor.app.project_session import SessionWatch


def test_a_switch_is_noticed_once() -> None:
    session = 1
    watch = SessionWatch(lambda: session)
    assert not watch.switched()
    session = 2
    assert watch.switched()
    assert not watch.switched()
    session = 1
    assert watch.switched()


def test_switches_since_the_last_call_count_as_one() -> None:
    session = 1
    watch = SessionWatch(lambda: session)
    session = 2
    session = 3
    assert watch.switched()
    assert not watch.switched()
