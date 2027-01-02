"""What the user is told after a ``.knxproj`` export: the facts about the file, and the notices for
every kind of result, in their order."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from xknxeditor.app import regional
from xknxeditor.app.export_outcome import ExportTarget
from xknxeditor.app.export_summary import (
    ExportSummary,
    Notice,
    summary_notices,
    summary_rows,
)
from xknxeditor.app.messages import S
from xknxeditor.app.regional import RegionalFormat
from xknxeditor.proj.core.control_characters import CleanedText
from xknxeditor.proj.core.knxproj_export import ExportResult
from xknxeditor.proj.core.missing_products import MissingProduct

_OPEN = 3


def _signer(_pid: str, _signature: bytes, _name: str) -> bytes | None:
    return None


def _summary(
    result: ExportResult,
    *,
    target: ExportTarget = ExportTarget.ETS6,
    session: int = _OPEN,
    signer: Callable[[str, bytes, str], bytes | None] | None = None,
    incompatible: tuple[str, ...] = (),
    left_out: tuple[str, ...] = (),
) -> ExportSummary:
    return ExportSummary(
        result=result,
        path="/files/Haus.knxproj",
        exported_at="01.01.2027 12:00",
        target=target,
        session=session,
        signer=signer,
        incompatible=incompatible,
        left_out=left_out,
        leave_out=(),
    )


_NO_KEY: dict[str, Any] = {"placeholder_key": True}
_FILES: dict[str, Any] = {
    "unverifiable_folders": ["P-1"],
    "unverifiable_files": ["план.pdf"],
}
_PRODUCT: dict[str, Any] = {
    "missing_products": [MissingProduct(7, "1.1.7 Button", "M-0001_H-1_P-1")]
}
_CLEANED: dict[str, Any] = {
    "cleaned_texts": [CleanedText("GroupAddress", "Name", "two\nlines")]
}
_NEWER: dict[str, Any] = {"schema_incompatible_products": ["M-0001"]}


def _no_key() -> Notice:
    return Notice("error", S.EXPORT_SUMMARY_NO_KEY.format(place=S.SIGNING_KEY_PLACE))


def _unsigned() -> Notice:
    return Notice("error", S.EXPORT_SUMMARY_UNSIGNED, ("план.pdf",))


def _not_certified() -> Notice:
    text = f"{S.EXPORT_SUMMARY_UNSIGNED} {S.EXPORT_SUMMARY_NOT_CERTIFIED}"
    return Notice("error", text, ("план.pdf",))


def _left_out() -> Notice:
    return Notice("warning", S.EXPORT_SUMMARY_LEFT_OUT(2), ("1.1.1", "1.1.2"))


def _no_product() -> Notice:
    device = "1.1.7 Button (M-0001_H-1_P-1)"
    return Notice("warning", S.EXPORT_SUMMARY_NO_PRODUCT(1), (device,))


def _cleaned() -> Notice:
    return Notice("note", S.EXPORT_CLEANED_TEXTS, ("two lines",))


def _newer(*devices: str) -> Notice:
    return Notice("error", S.EXPORT_SUMMARY_INCOMPAT, devices)


def _newer_to_leave_out() -> Notice:
    text = f"{S.EXPORT_SUMMARY_INCOMPAT} {S.EXPORT_SUMMARY_INCOMPAT_LEAVE_OUT(2)}"
    return Notice("error", text, ("1.1.3", "1.1.4"))


_TWO = ("1.1.3", "1.1.4")


@pytest.mark.parametrize(
    ("result", "options", "expected"),
    [
        pytest.param({}, {}, [], id="nothing"),
        pytest.param(_NO_KEY, {}, [_no_key], id="no key"),
        pytest.param(
            _NO_KEY, {"target": ExportTarget.ETS5}, [_no_key], id="no key for ETS 5"
        ),
        pytest.param(
            _NO_KEY, {"target": ExportTarget.EDITOR}, [], id="the editor needs no key"
        ),
        pytest.param(_FILES, {}, [_unsigned], id="file names"),
        pytest.param(
            _FILES,
            {"signer": _signer},
            [_not_certified],
            id="left without a certificate",
        ),
        pytest.param(
            {**_FILES, "certificate": True},
            {"signer": _signer},
            [_unsigned],
            id="file names with a certificate",
        ),
        pytest.param({}, {"left_out": ("1.1.1", "1.1.2")}, [_left_out], id="left out"),
        pytest.param(_PRODUCT, {}, [_no_product], id="no product"),
        pytest.param(_CLEANED, {}, [_cleaned], id="cleaned"),
        pytest.param(
            _NEWER, {"incompatible": _TWO}, [_newer_to_leave_out], id="newer data"
        ),
        pytest.param(
            _NEWER,
            {"incompatible": _TWO, "session": _OPEN - 1},
            [lambda: _newer(*_TWO)],
            id="newer data, another project is open",
        ),
        pytest.param(_NEWER, {}, [_newer], id="newer data no device uses"),
        pytest.param(
            {**_NO_KEY, **_FILES, **_PRODUCT, **_CLEANED, **_NEWER},
            {
                "signer": _signer,
                "left_out": ("1.1.1", "1.1.2"),
                "incompatible": _TWO,
            },
            [
                _no_key,
                _not_certified,
                _left_out,
                _no_product,
                _cleaned,
                _newer_to_leave_out,
            ],
            id="everything",
        ),
    ],
)
def test_the_notices_for_each_kind_of_result(
    result: dict[str, Any],
    options: dict[str, Any],
    expected: list[Callable[[], Notice]],
) -> None:
    summary = _summary(ExportResult(schema="23", **result), **options)
    assert summary_notices(summary, _OPEN) == [notice() for notice in expected]


@pytest.mark.parametrize("count", [200, 201])
def test_a_long_list_of_texts_is_cut(count: int) -> None:
    texts = [CleanedText("GroupAddress", "Name", "Licht")] * count
    (notice,) = summary_notices(
        _summary(ExportResult(schema="23", cleaned_texts=texts)), _OPEN
    )
    assert notice.items == ("Licht",) * 200 + ("…",) * (count > 200)


@pytest.mark.parametrize(
    ("incompatible", "session", "offered"),
    [
        (("1.1.3",), _OPEN, True),
        (("1.1.3",), _OPEN - 1, False),
        ((), _OPEN, False),
    ],
)
def test_the_devices_can_only_be_left_out_while_their_project_is_open(
    incompatible: tuple[str, ...], session: int, offered: bool
) -> None:
    result = ExportResult(schema="20", schema_incompatible_products=["M-0001"])
    summary = _summary(result, incompatible=incompatible, session=session)
    assert summary.can_leave_out(_OPEN) is offered


def test_the_facts_about_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        regional, "regional_format", lambda: RegionalFormat(decimal=",")
    )
    result = ExportResult(
        schema="23",
        project_name="Haus",
        file_size=2048,
        master_version=4,
        device_count=5,
        area_count=6,
        line_count=7,
        building_count=8,
        floor_count=9,
        room_count=10,
        group_address_count=11,
        com_object_link_count=12,
        function_count=13,
        manufacturer_count=14,
        signed=True,
    )
    assert summary_rows(_summary(result)) == [
        ("Project", "Haus"),
        ("File Size", "2,0 KB"),
        ("Format", "ETS6 (project/23)"),
        ("KNX Master Version", "4"),
        ("Exported at", "01.01.2027 12:00"),
        ("Devices", "5"),
        ("Areas/Lines", "6 / 7"),
        ("Buildings", "8"),
        ("Floors/Rooms", "9 / 10"),
        ("Group Addresses", "11"),
        ("Group Object Links", "12"),
        ("Functions", "13"),
        ("Manufacturer Data (M Folders)", "14"),
        ("Signed", "yes"),
        ("Certificate", "no"),
    ]


@pytest.mark.parametrize(
    ("schema", "name"),
    [
        ("14", "ETS4"),
        ("20", "ETS5/6 (project/20)"),
        ("22", "ETS6"),
        ("23", "ETS6 (project/23)"),
        ("21", "project/21"),
    ],
)
def test_the_format_is_the_one_that_was_written(schema: str, name: str) -> None:
    rows = dict(summary_rows(_summary(ExportResult(schema=schema))))
    assert rows[S.EXPORT_SUMMARY_FORMAT] == name


@pytest.mark.parametrize(
    ("result", "signed", "certificate"),
    [
        ({}, "no", "no"),
        ({"signed": True}, "yes", "no"),
        ({"signed": True, "placeholder_key": True}, "no", "no"),
        ({"signed": True, "certificate": True}, "yes", "yes"),
    ],
)
def test_a_file_signed_without_a_key_is_not_called_signed(
    result: dict[str, Any], signed: str, certificate: str
) -> None:
    rows = dict(summary_rows(_summary(ExportResult(schema="23", **result))))
    assert rows[S.EXPORT_SUMMARY_SIGNED] == signed
    assert rows[S.EXPORT_SUMMARY_CERTIFICATE] == certificate
