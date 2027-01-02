"""The next free number of a middle group, which the form for a new group address proposes."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _create(proj: ProjectService, group: str, numbers: range) -> None:
    for number in numbers:
        assert proj.create_group_address(f"{group}/{number}") is not None


def test_the_lowest_free_number_is_given(proj: ProjectService) -> None:
    assert proj.next_free_in_middle_group(1, 1) == 0
    _create(proj, "1/1", range(3))
    _create(proj, "1/1", range(4, 5))
    assert proj.next_free_in_middle_group(1, 1) == 3
    assert proj.next_free_in_middle_group(1, 2) == 0


@pytest.mark.parametrize("group", ["1/1", "31/7"])
def test_a_full_group_has_none(proj: ProjectService, group: str) -> None:
    main, middle = map(int, group.split("/"))
    _create(proj, group, range(255))
    assert proj.next_free_in_middle_group(main, middle) == 255
    _create(proj, group, range(255, 256))
    assert proj.next_free_in_middle_group(main, middle) is None


def test_the_reserved_address_is_never_given(proj: ProjectService) -> None:
    assert proj.next_free_in_middle_group(0, 0) == 1
    _create(proj, "0/0", range(1, 256))
    assert proj.next_free_in_middle_group(0, 0) is None


def test_none_without_a_project_and_during_an_import(proj: ProjectService) -> None:
    proj._io_lock.acquire()
    try:
        # The lock lets its own thread in again, so ask from another one.
        with ThreadPoolExecutor(1) as other:
            assert other.submit(proj.next_free_in_middle_group, 1, 1).result() is None
    finally:
        proj._io_lock.release()
    proj.close()
    assert proj.next_free_in_middle_group(1, 1) is None
