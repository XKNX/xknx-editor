"""When a scan of a DALI gateway no longer tells what the gateway has."""

from __future__ import annotations

import pytest

from xknxeditor.app.dali_lamps import LampNumbers


async def test_written_tables_leave_the_numbers_of_the_lamps() -> None:
    lamps = LampNumbers()
    numbers = [lamps.version(1, line) for line in (0, 1)]
    tables = [lamps.tables_version(1, line) for line in (0, 1)]

    async def failing(_: object) -> None:
        assert lamps.tables_version(1, 0) != tables[0]
        raise OSError("no answer")

    op = lamps.writing_tables(1, 0, failing)
    assert lamps.tables_version(1, 0) == tables[0]
    with pytest.raises(OSError, match="no answer"):
        await op(None)
    # They may have been written in part. The other line and another gateway were not touched.
    assert lamps.tables_version(1, 0) != tables[0]
    assert lamps.tables_version(1, 1) == tables[1]
    assert lamps.tables_version(2, 0) == 0
    assert [lamps.version(1, line) for line in (0, 1)] == numbers


def test_a_download_writes_the_tables_of_every_line() -> None:
    lamps = LampNumbers()
    first = lamps.tables_written(1, 0)
    assert lamps.downloads(1) == 0
    lamps.downloaded(1)
    assert lamps.tables_version(1, 0) == lamps.tables_version(1, 1) != first
    assert lamps.downloads(1) != 0
    # Later groups on one line count there only.
    version = lamps.tables_version(1, 1)
    assert lamps.tables_written(1, 0) == lamps.tables_version(1, 0) != version
    assert lamps.tables_version(1, 1) == version
