"""What the conversion of a product database left out is told part by part: programs, additional
files and the products that lack their program."""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import pytest

from xknxeditor.prod.loader import load
from xknxeditor.prod.openknx import knxprod_from_source
from xknxeditor.prod.vd import LeftOut, ProductWithoutProgram
from xknxeditor.prod.vd import baggage as vd_baggage
from xknxeditor.prod.vd.left_out import reason_text

from .coverage_baggage_support import _bag, _zip  # pyright: ignore[reportPrivateUsage]
from .coverage_helpers import MASTER, Tables, param, program, ptype
from .coverage_package_support import device_tables, ex_im
from .coverage_package_support import master as master
from .damaged_databases_support import _vd  # pyright: ignore[reportPrivateUsage]

_HARDWARE = "M-0083_H-D1-2"


def _convert(tables: Tables, master_xml: bytes) -> tuple[bytes, list[LeftOut]]:
    parts: list[LeftOut] = []
    data = knxprod_from_source(_vd(ex_im(tables)), master_xml, left_out=parts.append)
    return data, parts


def _with_second_product(**p2p: Any) -> Tables:
    """The good device, and another one (order number D-2) whose program 41 is converted too."""
    t = device_tables()
    t["application_program"].append(
        program(program_id=41, device_type=0x2001, program_name="Bad app")
    )
    for table, changes in (
        ("hw_product", {"PRODUCT_ID": 21, "PRODUCT_SERIAL_NUMBER": "D2"}),
        (
            "catalog_entry",
            {
                "CATALOG_ENTRY_ID": 31,
                "PRODUCT_ID": 21,
                "ORDER_NUMBER": "D-2",
                "ENTRY_NAME": "Second",
            },
        ),
        (
            "product_to_program",
            {"PROD2PROG_ID": 62, "PRODUCT_ID": 21, "PROGRAM_ID": 41, **p2p},
        ),
        (
            "virtual_device",
            {
                "VIRTUAL_DEVICE_ID": 71,
                "CATALOG_ENTRY_ID": 31,
                "PROGRAM_ID": p2p.get("PROGRAM_ID", 41),
                "PEI_PROGRAM_ID": p2p.get("PEI_PROGRAM_ID"),
                "VIRTUAL_DEVICE_NUMBER": 2,
            },
        ),
    ):
        t[table].append({**t[table][0], **changes})
    t["product_to_program_to_mt"].append(
        {"PROD2PROG2MT_ID": 63, "PROD2PROG_ID": 62, "MEDIUM_TYPE_NUMBER": 0}
    )
    return t


def _break_program(t: Tables, number: int = 41) -> None:
    """A parameter of program ``number`` that depends on itself."""
    t["parameter_type"].append({**ptype(150, 1, "t_bad", 8), "PROGRAM_ID": number})
    t["parameter"].append(
        {
            **param(250, 0, "Loop", 150, space=2, address=0x4400, bit=0, order=1),
            "PROGRAM_ID": number,
            "PAR_PARAMETER_ID": 250,
        }
    )


def _second(hardware_program: str | None) -> ProductWithoutProgram:
    hardware = "M-0083_H-D2-2"
    return ProductWithoutProgram(
        f"{hardware}_P-D.2D2", "Second", "D-2", "MDT technologies", hardware_program
    )


def _versions(data: bytes) -> set[tuple[str, str]]:
    """The product versions of the catalog in the package."""
    return {
        (item.product_ref_id, item.hardware2_program_ref_id)
        for item in load(data).catalog_items.values()
    }


def test_nothing_is_told_without_losses(master: bytes) -> None:
    data, parts = _convert(_with_second_product(), master)
    assert parts == []
    assert len(_versions(data)) == 2


def test_program_that_fails_with_the_product_that_needs_it(master: bytes) -> None:
    t = _with_second_product()
    _break_program(t)
    data, parts = _convert(t, master)
    [part] = parts
    assert (part.kind, part.name) == ("program", "Bad app v1.2")
    assert part.reason.startswith("A parameter depends on itself")
    # The package has no such version of the product.
    assert part.products == (_second(None),)
    [(product, _program)] = _versions(data)
    assert product == f"{_HARDWARE}_P-D.2D1"


def test_program_the_database_lacks(master: bytes) -> None:
    t = _with_second_product()
    t["application_program"].pop()
    data, parts = _convert(t, master)
    [part] = parts
    assert (part.kind, part.name) == ("program", "Id 41")
    assert part.reason == "The database does not have it"
    # Here the product is in the package, without a program.
    assert part.products == (_second("M-0083_H-D2-2_HP"),)
    assert ("M-0083_H-D2-2_P-D.2D2", "M-0083_H-D2-2_HP") in _versions(data)


def test_missing_program_beside_another_one_that_is_there(master: bytes) -> None:
    # The hardware program holds the signed id of the other one.
    t = _with_second_product(PROGRAM_ID=99, PEI_PROGRAM_ID=41)
    data, parts = _convert(t, master)
    [part] = parts
    assert part.name == "Id 99"
    [product] = part.products
    assert product.hardware2program_ref_id != "M-0083_H-D2-2_HP-2001-01-0000"
    assert (product.product_ref_id, product.hardware2program_ref_id) in _versions(data)


def test_every_product_of_a_program_is_told_once(master: bytes) -> None:
    t = _with_second_product()
    _break_program(t)
    # A second product of the same hardware, and the same program assigned twice.
    t["catalog_entry"].append(
        {**t["catalog_entry"][1], "CATALOG_ENTRY_ID": 32, "ORDER_NUMBER": "D-3"}
    )
    t["product_to_program"].append({**t["product_to_program"][1], "PROD2PROG_ID": 64})
    _data, [part] = _convert(t, master)
    assert [p.order_number for p in part.products] == ["D-2", "D-3"]


def test_products_that_are_not_registered_are_not_told(master: bytes) -> None:
    # They are never in the package, with or without their program.
    t = _with_second_product(PROD2PROG_STATUS_CODE=None)
    _break_program(t)
    _data, [part] = _convert(t, master)
    assert part.name == "Bad app v1.2"
    assert part.products == ()


def test_program_of_an_unknown_manufacturer(master: bytes) -> None:
    # (M-0041 is the one the master data lacks)
    t = _with_second_product()
    t["application_program"][1]["MANUFACTURER_ID"] = 0x41
    _data, [part] = _convert(t, master)
    assert (part.name, part.reason) == (
        "Bad app v1.2",
        "The manufacturer M-0041 is unknown",
    )
    assert [p.order_number for p in part.products] == ["D-2"]


def test_the_log_names_every_program_of_an_unknown_manufacturer(
    master: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    t = _with_second_product()
    t["application_program"] += [
        program(program_id=k, manufacturer_id=0x41, program_name=f"App {k}")
        for k in (42, 43)
    ]
    with caplog.at_level(logging.WARNING, "xknxeditor.prod.vd"):
        _convert(t, master)
    assert [m for m in caplog.messages if "App 42" in m]
    assert [m for m in caplog.messages if "App 43" in m]


def test_rows_with_damaged_program_numbers_do_not_end_the_import(
    master: bytes,
) -> None:
    # Such rows of a hardware the database lacks never mattered.
    t = _with_second_product()
    t["product_to_program"].append(
        {**t["product_to_program"][1], "PRODUCT_ID": 99, "PEI_PROGRAM_ID": "x"}
    )
    data, parts = _convert(t, master)
    assert parts == []
    assert len(_versions(data)) == 2


def test_program_without_a_name_and_number() -> None:
    t = _with_second_product()
    t["application_program"][1].update(PROGRAM_NAME=None, PROGRAM_VERSION=None)
    _break_program(t)
    _data, [part] = _convert(t, MASTER)
    assert part.name == "Id 41"


@pytest.mark.parametrize(
    ("row", "name", "reason"),
    [
        (_bag(1, "..", "a.txt"), "..\\a.txt", "The path leads out of the folder"),
        (_bag(1, "", "a?.txt"), "a?.txt", "Value does not match pattern (Name)"),
        (
            {
                **_bag(1, "docs", "two.txt", data=_zip(("a", b"1"), ("b", b"2"))),
                "COMPRESSION": "Z",
            },
            "docs\\two.txt",
            "The zipped archive in database contains more than one file!",
        ),
        (
            {**_bag(1, "docs", "a.txt"), "MANUFACTURERID": 0x41},
            "docs\\a.txt",
            "The manufacturer M-0041 is unknown",
        ),
    ],
)
def test_additional_file_with_its_reason(
    row: dict[str, Any],
    name: str,
    reason: str,
    master: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vd_baggage, "utc_offset", lambda _: dt.timedelta(0))
    t = device_tables()
    t["baggage"] = [row, _bag(2, "docs", "good.txt", data=b"good", time="2014-07-01")]
    _data, parts = _convert(t, master)
    assert parts == [LeftOut("file", name, reason)]


def test_reason_names_the_error_where_its_text_does_not() -> None:
    assert reason_text(ValueError("Not a number")) == "Not a number"
    assert reason_text(KeyError("MASK")) == "KeyError: 'MASK'"
    assert reason_text(ValueError()) == "ValueError: "
