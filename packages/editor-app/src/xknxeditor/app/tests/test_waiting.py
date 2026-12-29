"""The helper with which the tests wait for the background."""

import pytest

from xknxeditor.app.tests import waiting
from xknxeditor.app.tests.waiting import until, wait_until


def test_it_goes_on_once_the_thing_has_happened() -> None:
    steps: list[int] = []
    wait_until(lambda: len(steps) == 3, step=lambda: steps.append(1), pause=0)
    assert len(steps) == 3


async def test_a_limit_reached_says_what_was_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(waiting, "PATIENCE", 0.0)
    lamps: list[int] = []
    with pytest.raises(AssertionError, match=r"still waiting for: the scan$"):
        wait_until(lambda: False, "the scan")
    with pytest.raises(AssertionError, match=r"still waiting for: .*len\(lamps\) == 2"):
        wait_until(lambda: len(lamps) == 2)
    with pytest.raises(AssertionError, match=r"still waiting for: the scan$"):
        await until(lambda: False, "the scan")
    with pytest.raises(AssertionError, match=r"still waiting for: .*len\(lamps\) == 3"):
        await until(lambda: len(lamps) == 3)
