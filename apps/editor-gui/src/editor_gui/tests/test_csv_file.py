"""The three CSV lists for a spreadsheet, each written by its window in a German and an English
region: the labels, Health and the filter table."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import file_dialogs
from editor_gui.plugins.health.ui import HealthPanel
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.filter_table import FilterTableDialog
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets.dpt_value import dpt_label
from xknxeditor.app import csv_file, regional
from xknxeditor.app.csv_file import csv_text, safe_cell
from xknxeditor.app.plugins.health.service import ExportLabels, Finding, Severity
from xknxeditor.app.plugins.project.service import CouplerFilterTable, FilterTableEntry

BOM = b"\xef\xbb\xbf"

# A name of the project and the cell it becomes.
_NAMES = {
    "Küche, Süd; Ölofen ß": "Küche, Süd; Ölofen ß",
    'The "big" light': 'The "big" light',
    "First line\nsecond\r\nthird": "First line\nsecond\r\nthird",
    "-K1": "'-K1",
    "+K1": "'+K1",
    "=1+1": "'=1+1",
    "@SUM(A1)": "'@SUM(A1)",
    "-5": "-5",
    "21,5": "21,5",
}

Export = Callable[[list[str], Path], list[list[str]]]


@pytest.fixture(params=["de", "en"])
def region(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    """The region of the user, by the language of the window: as in the browser UI."""
    monkeypatch.setattr(regional, "_system_has_locale", lambda: False)
    before = get_locale()
    set_locale(request.param)
    yield request.param
    set_locale(before)


def _closed(path: Path) -> Any:
    """A save dialog the user has closed with ``path``."""
    return SimpleNamespace(ready=lambda *_: True, result=lambda: str(path))


def _labels(names: list[str], path: Path) -> list[list[str]]:
    infos = {
        i: SimpleNamespace(
            description=name,
            order_number="",
            manufacturer_name="",
            product_name="",
            hardware_name="",
            serial_number="",
        )
        for i, name in enumerate(names)
    }
    panel: Any = SimpleNamespace(
        _label_fields={"ia", "name", "description"},
        _label_mode=0,
        _get_device_info=infos.get,
        _status="",
        _files=file_dialogs.Asked(),
    )
    panel._write_label_table = lambda path, table: ToolsPanel._write_label_table(
        panel, path, table
    )
    panel._label_record = lambda device: ToolsPanel._label_record(panel, device)
    devices: list[Any] = [
        SimpleNamespace(node_id=i, individual_address=f"1.1.{i}", name=name, app=None)
        for i, name in enumerate(names)
    ]
    ToolsPanel._start_label_export(panel, devices)
    panel._files.poll()
    assert str(path) in panel._status
    fields = S.TOOLS_LABEL_FIELDS
    return [
        [fields["ia"], fields["name"], fields["description"]],
        *([f"1.1.{i}", _NAMES[n], _NAMES[n]] for i, n in enumerate(names)),
    ]


def _health(names: list[str], path: Path) -> list[list[str]]:
    findings = [Finding(Severity.INFO, "catalog", name, check="c") for name in names]
    labels = ExportLabels(
        ("Kind", "Check", "Category", "Message", "Device", "Address"),
        {"c": "Größe"},
        {Severity.INFO: "Hint"},
        {},
        {},
    )
    panel: Any = SimpleNamespace(
        _service=SimpleNamespace(export_csv=labels.to_csv),
        status_error=None,
        _files=file_dialogs.Asked(),
    )
    panel._write_export = lambda *args: HealthPanel._write_export(panel, *args)
    HealthPanel.export(panel, findings)
    panel._files.poll()
    assert not panel.status_error
    return [
        list(labels.header),
        *(["Hint", "Größe", "catalog", _NAMES[n], "", ""] for n in names),
    ]


def _filter_table(names: list[str], path: Path) -> list[list[str]]:
    dialog = FilterTableDialog(lambda _node: None)
    dialog._table = CouplerFilterTable(
        "1.1.0",
        "Coupler",
        [
            FilterTableEntry(0x0800 + i, f"1/0/{i}", name, "DPST-1-1")
            for i, name in enumerate(names)
        ],
    )
    dialog._write(str(path))
    assert not dialog._error
    return [
        [S.GA_WRITE_ADDRESS, S.FILTER_TABLE_NAME, S.GA_WRITE_DPT],
        *([f"1/0/{i}", _NAMES[n], dpt_label("DPST-1-1")] for i, n in enumerate(names)),
    ]


@pytest.mark.parametrize("export", [_labels, _health, _filter_table])
def test_a_spreadsheet_of_the_region_reads_the_file(
    export: Export, region: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "list.csv"
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_a, **_k: _closed(path))
    expected = export(list(_NAMES), path)
    data = path.read_bytes()
    assert data.startswith(BOM) and data.count(BOM) == 1
    text = data.decode("utf-8-sig")
    # A line break in a name stays as it is; each row ends as the format says.
    assert text.endswith("\r\n") and "\r\r" not in text
    delimiter = {"de": ";", "en": ","}[region]
    assert list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)) == (
        expected
    )


def test_a_file_name_of_the_filter_table_without_an_extension_gets_one(
    tmp_path: Path,
) -> None:
    _filter_table(["-5"], tmp_path / "table")
    assert [p.name for p in tmp_path.iterdir()] == ["table.csv"]


@pytest.mark.parametrize("decimal", [".", "'", ""])
def test_only_a_decimal_comma_needs_the_semicolon(
    decimal: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    formats = regional.RegionalFormat(decimal=decimal)
    monkeypatch.setattr(csv_file, "regional_format", lambda: formats)
    assert csv_text(["a", "b"], []) == "a,b\r\n"


def test_a_given_delimiter_wins_over_the_region(region: str) -> None:
    assert csv_text(["a", "b"], [["1", "x;y"]], ",") == "a,b\r\n1,x;y\r\n"


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r", "\n"])
def test_what_could_run_as_a_formula_gets_an_apostrophe(prefix: str) -> None:
    assert safe_cell(f"{prefix}x") == f"'{prefix}x"
    # In the header too.
    assert next(
        csv.reader(io.StringIO(csv_text([f"{prefix}x"], [], ","), newline=""))
    ) == [f"'{prefix}x"]


@pytest.mark.parametrize("text", ["-5", "+5", "-5.5", "-5,5", "5", "0", "-0"])
def test_a_number_stays_a_number(text: str) -> None:
    assert safe_cell(text) == text


@pytest.mark.parametrize(
    "text", ["-5+1", "-", "--5", "-5-6", "-5\n", "-1E5", "-.", "-1.2.3", "-²", "-5 "]
)
def test_what_only_begins_like_a_number_is_no_number(text: str) -> None:
    assert safe_cell(text) == f"'{text}"


@pytest.mark.parametrize("text", ["", "Kitchen Light", "1/2/3", "1.1.5", "K-1"])
def test_ordinary_text_stays(text: str) -> None:
    assert safe_cell(text) == text
