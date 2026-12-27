"""What a download learns about the frames that get through: for its path only, not from a single
lost exchange, and not for ever."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from xknxeditor.app import memory_cap_cache, settings
from xknxeditor.app.memory_cap_cache import learned_memory_cap, note_download

_APP = "M-0083_A-0012-34-ABCD"
_LINE_1 = "IpTunneling 192.0.2.1:3671 > 1.0 > 1.1.0 > 1.1"
_LINE_2 = "IpTunneling 192.0.2.1:3671 > 1.0 > 1.2.0 > 1.2"


@pytest.fixture(autouse=True)
def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)


def _download(limit: int | None, path: str = _LINE_1, negotiated: int = 239) -> int:
    """A download that starts as the editor starts it, over a path that passes a memory-service
    cap of ``limit`` octets (``None``: everything). Returns the cap it started with (0: none)."""
    started = learned_memory_cap(_APP, path)
    used = started
    if limit is not None and (used is None or used > limit):
        used = limit
    note_download(
        _APP,
        path,
        started=started,
        used=used,
        longest_frame=negotiated if used is None else used + 3,
    )
    return started or 0


def test_a_single_lost_exchange_leaves_no_limit() -> None:
    assert _download(15) == 0
    assert _download(None) == 0
    assert _download(15) == 0
    assert learned_memory_cap(_APP, _LINE_1) is None
    # Nothing is left behind either.
    assert _download(None) == 0
    assert settings.load_settings("memory_caps") == {}


def test_a_limit_two_downloads_in_a_row_found_is_used() -> None:
    assert [_download(15) for _ in range(4)] == [0, 0, 15, 15]


def test_a_limit_holds_for_its_path_only() -> None:
    for _ in range(2):
        _download(15)
    assert learned_memory_cap(_APP, _LINE_1) == 15
    assert learned_memory_cap(_APP, _LINE_2) is None
    assert learned_memory_cap("M-0083_A-0099-34-ABCD", _LINE_1) is None


def test_a_limit_is_tried_again_after_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in range(2):
        _download(15)
    now = time.time()
    monkeypatch.setattr(memory_cap_cache.time, "time", lambda: now + 31 * 24 * 3600)
    # Still there: one download is enough to know.
    assert [_download(15) for _ in range(2)] == [0, 15]
    monkeypatch.setattr(memory_cap_cache.time, "time", lambda: now + 62 * 24 * 3600)
    # The coupler was replaced.
    assert [_download(None) for _ in range(2)] == [0, 0]
    assert settings.load_settings("memory_caps") == {}


def test_a_shorter_limit_is_not_taken_from_a_single_lost_exchange_either() -> None:
    for _ in range(2):
        _download(52)
    assert _download(15) == 52
    assert learned_memory_cap(_APP, _LINE_1) == 52
    # The next download got through with it.
    assert _download(52) == 52
    assert _download(15) == 52
    assert _download(15) == 52
    assert learned_memory_cap(_APP, _LINE_1) == 15


def test_two_different_limits_agree_on_the_longer_one() -> None:
    _download(15)
    _download(52)
    assert learned_memory_cap(_APP, _LINE_1) == 52


def test_a_shorter_limit_that_was_disproved_is_not_suspected_any_more() -> None:
    # The path passes 52 octets, the first and the third download were disturbed as well.
    assert [_download(limit) for limit in (15, 52, 15)] == [0, 0, 52]
    assert learned_memory_cap(_APP, _LINE_1) == 52


def test_a_download_without_long_frames_tells_nothing() -> None:
    _download(15)
    # Only a few parameters: no frame was longer than the suspected limit.
    _download(None, negotiated=15)
    _download(15)
    assert learned_memory_cap(_APP, _LINE_1) == 15


def test_a_long_property_value_does_not_end_a_learned_limit() -> None:
    for _ in range(2):
        _download(12)
    note_download(_APP, _LINE_1, started=12, used=12, longest_frame=25)
    assert learned_memory_cap(_APP, _LINE_1) == 12


def test_the_limit_of_an_earlier_version_is_replaced() -> None:
    settings.save_settings("memory_caps", {_APP: 15})
    assert [_download(52) for _ in range(3)] == [0, 0, 52]


def test_without_an_application_or_a_path_nothing_is_learned() -> None:
    for app, path in ((None, _LINE_1), (_APP, None)):
        for _ in range(2):
            note_download(app, path, started=None, used=15, longest_frame=18)
        assert learned_memory_cap(app, path) is None
    assert settings.load_settings("memory_caps") == {}
