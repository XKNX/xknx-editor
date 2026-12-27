"""What Settings > General > Memory Use keeps in memory to switch between devices quickly."""

from __future__ import annotations

import pytest

from xknxeditor.app import memory_use as module
from xknxeditor.app.memory_use import (
    MemoryUse,
    applications_now,
    memory_use,
    normalized,
)

_MB = 1_000_000


def test_low_and_high_do_not_depend_on_the_free_memory() -> None:
    assert memory_use("low", 64_000 * _MB) == MemoryUse(256 * _MB, 1)
    assert memory_use("high", 100 * _MB) == MemoryUse(16_000 * _MB, 10)


@pytest.mark.parametrize(
    ("free_mb", "applications_mb", "devices"),
    [
        # A Raspberry Pi with a little free: the floor, one device.
        (600, 256, 1),
        # A quarter of what is free.
        (1_600, 400, 1),
        (4_000, 1_000, 3),
        (10_000, 2_500, 6),
        # A large computer: the ceiling.
        (64_000, 4_000, 6),
    ],
)
def test_automatic_follows_the_free_memory(
    free_mb: int, applications_mb: int, devices: int
) -> None:
    use = memory_use("automatic", free_mb * _MB)
    assert use == MemoryUse(applications_mb * _MB, devices)


def test_automatic_without_knowing_the_free_memory_keeps_a_moderate_amount() -> None:
    assert memory_use("automatic", None) == MemoryUse(1_000 * _MB, 3)


@pytest.mark.parametrize(
    ("free_mb", "most_mb", "now_mb"),
    [
        # Nothing taken yet: what a start with this much free memory gives.
        (8_000, 0, 2_000),
        # Other programs took the memory: no more than the most so far and a little.
        (200, 1_000, 1_050),
        (0, 1_000, 1_000),
        # Never less than the floor.
        (100, 50, 256),
        # The free memory cannot be read: the budget of the start stays.
        (None, 0, 4_000),
    ],
)
def test_automatic_grows_by_a_share_of_what_is_free_now(
    monkeypatch: pytest.MonkeyPatch, free_mb: int | None, most_mb: int, now_mb: int
) -> None:
    free = None if free_mb is None else free_mb * _MB
    monkeypatch.setattr(module, "available_memory", lambda: free)
    assert applications_now(most_mb * _MB) == now_mb * _MB


@pytest.mark.parametrize("value", [None, "", "huge", 3])
def test_an_unknown_setting_is_the_automatic_one(value: object) -> None:
    assert normalized(value) == "automatic"
    assert normalized("low") == "low"
