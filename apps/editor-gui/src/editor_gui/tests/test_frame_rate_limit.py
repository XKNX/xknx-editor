"""How many frames the window draws while the user works."""

from __future__ import annotations

import math

import pytest

from editor_gui.classic import frame_rate_limit

_TICK = 1000 / 64  # ms, the system timer of Windows


@pytest.fixture(params=[False, True], ids=["graphics", "software"])
def software(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    if request.param:
        monkeypatch.setenv("XKNX_SOFTWARE_GL", "1")
    else:
        monkeypatch.delenv("XKNX_SOFTWARE_GL", raising=False)
    return request.param


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_sixty_frames_or_half_of_it_with_software_graphics(
    software: bool, platform: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("sys.platform", platform)
    assert frame_rate_limit() == (30.0 if software else 60.0)


def test_on_windows_a_frame_ends_with_the_tick_before_the_usual_limit(
    software: bool, monkeypatch: pytest.MonkeyPatch
):
    """The sleep is rounded up to whole milliseconds and then to a tick of the system timer."""
    monkeypatch.setattr("sys.platform", "win32")
    ticks = math.ceil((1000 / frame_rate_limit() + 1) / _TICK)
    assert ticks == (2 if software else 1)
    # With the 60 or 30 fps of the other systems it would take one tick more.
    assert math.ceil(1000 / (30 if software else 60) / _TICK) == ticks + 1
