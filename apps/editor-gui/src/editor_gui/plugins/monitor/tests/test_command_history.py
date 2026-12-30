"""The list of what was sent from the command bar, without a window."""

from __future__ import annotations

from editor_gui.plugins.monitor.command_history import LIMIT, Command, CommandHistory


def _command(number: int) -> Command:
    return Command(f"1/1/{number}", number)


_TYPED = Command("1/2/", None)


def _step(history: CommandHistory, older: bool, entered: Command) -> Command:
    """The command bar after the key: what the step shows, else what it held."""
    command = history.step(older, entered)
    if command is None:
        return entered
    history.shown(command)
    return command


def test_up_and_down_go_through_the_list_and_back_to_what_was_typed() -> None:
    history = CommandHistory()
    for number in (1, 2, 3):
        history.sent(_command(number))
    bar = _TYPED
    seen: list[str] = []
    for older in (True, True, True, True, False, False, False, False):
        bar = _step(history, older, bar)
        seen.append(bar.text)
    assert seen == [
        *("1/1/3", "1/1/2", "1/1/1", "1/1/1"),
        *("1/1/2", "1/1/3", "1/2/", "1/2/"),
    ]


def test_an_empty_list_changes_nothing() -> None:
    history = CommandHistory()
    assert history.step(True, _TYPED) is None
    assert history.step(False, _TYPED) is None


def test_the_same_command_twice_in_a_row_counts_once() -> None:
    history = CommandHistory()
    for number in (1, 2, 2, 1):
        history.sent(_command(number))
    bar, seen = _TYPED, list[int | None]()
    for _ in range(4):
        bar = _step(history, True, bar)
        seen.append(bar.raw)
    assert seen == [1, 2, 1, 1]


def test_only_the_last_fifty_are_kept() -> None:
    history = CommandHistory()
    for number in range(1, 61):
        history.sent(_command(number))
    bar = _TYPED
    for _ in range(100):
        bar = _step(history, True, bar)
    assert LIMIT == 50 and bar.raw == 11


def test_up_right_after_sending_goes_to_the_one_before() -> None:
    history = CommandHistory()
    history.sent(_command(1))
    assert history.step(True, _command(1)) is None
    history.sent(_command(2))
    assert history.step(True, _command(2)) == _command(1)


def test_what_was_changed_on_the_way_comes_back_after_the_newest() -> None:
    history = CommandHistory()
    for number in (1, 2):
        history.sent(_command(number))
    _step(history, True, _TYPED)
    changed = Command("1/1/29", 29)
    assert _step(history, True, changed) == _command(1)
    assert _step(history, False, _command(1)) == _command(2)
    assert _step(history, False, _command(2)) == changed


def test_sending_starts_again_at_the_newest() -> None:
    history = CommandHistory()
    for number in (1, 2, 3):
        history.sent(_command(number))
    bar = _step(history, True, _step(history, True, _TYPED))
    history.sent(bar)
    assert history.step(False, bar) is None
    assert history.step(True, bar) == _command(3)


def test_clearing_forgets_all() -> None:
    history = CommandHistory()
    history.sent(_command(1))
    _step(history, True, _TYPED)
    history.clear()
    assert history.step(True, _TYPED) is None
    assert history.step(False, _TYPED) is None
