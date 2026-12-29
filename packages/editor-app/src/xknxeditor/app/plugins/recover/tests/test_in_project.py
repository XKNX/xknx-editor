"""How the application a device reports compares with the one the project has for it."""

from __future__ import annotations

import pytest

from xknxeditor.app.plugins.recover.in_project import Comparison, app_id_of, compare
from xknxeditor.recover import AppId

_OURS = AppId("M-0008", 0x7072, 0x21)


@pytest.mark.parametrize(
    ("reported", "expected", "result"),
    [
        (_OURS, _OURS, Comparison.SAME),
        (AppId("M-0008", 0x7072, 0x22), _OURS, Comparison.OTHER_VERSION),
        (AppId("M-0008", 0x7072, 0x20), _OURS, Comparison.OTHER_VERSION),
        (AppId("M-0008", 0x7073, 0x21), _OURS, Comparison.OTHER_APPLICATION),
        # The same number of another manufacturer is another application.
        (AppId("M-0083", 0x7072, 0x21), _OURS, Comparison.OTHER_APPLICATION),
        (None, _OURS, Comparison.NOT_REPORTED),
        # A device without an application can answer empty or erased octets.
        (AppId("M-0000", 0, 0), _OURS, Comparison.NOT_REPORTED),
        (AppId("M-FFFF", 0xFFFF, 0xFF), _OURS, Comparison.NOT_REPORTED),
        (_OURS, None, Comparison.NOTHING_TO_COMPARE),
        (None, None, Comparison.NOTHING_TO_COMPARE),
    ],
)
def test_compare(
    reported: AppId | None, expected: AppId | None, result: Comparison
) -> None:
    assert compare(reported, expected) is result


@pytest.mark.parametrize(
    ("application_id", "app_id"),
    [
        ("M-0008_A-7072-21-9A5B", _OURS),
        ("m-0008_a-7072-21-9a5b-O0001", _OURS),
        ("M-00FA_A-A001-0A-0000", AppId("M-00FA", 0xA001, 0x0A)),
        ("", None),
        ("M-0008_H-1_HP-7072-21-9A5B", None),
    ],
)
def test_the_application_an_id_names(application_id: str, app_id: AppId | None) -> None:
    assert app_id_of(application_id) == app_id
