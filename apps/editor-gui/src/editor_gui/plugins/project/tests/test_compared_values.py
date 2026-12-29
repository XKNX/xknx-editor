"""Compare Devices and Project Diff show the values of parameters as the parameter page does and
tell by the stored ones whether they differ, decimal numbers as numbers; labels show the serial
number as the device panel does."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui import strings
from editor_gui.plugins.cockpit.service import CockpitService
from editor_gui.plugins.project.ui import device_compare, label_render
from editor_gui.plugins.project.ui.device_compare import DeviceComparePanel
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.widgets.parameter_widgets import (
    differing_param_refs,
    flatten_parameters,
)
from xknxeditor.app import parameter_search, regional
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.parameter_search import is_changed, value_display
from xknxeditor.app.plugins.project.device_diff import (
    DiffRow,
    diff_devices,
    snapshot_device,
)
from xknxeditor.app.plugins.project.project_diff import HIDDEN_SETTINGS
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests import (
    application_update_loads_support as products,
)
from xknxeditor.prod.parser_v2.ui import UiParameter
from xknxeditor.prod.parser_v2.ui.parameter import CheckBoxWidget, TextWidget

_APP = products._application_id(1, 1)  # pyright: ignore[reportPrivateUsage]
_NUMBER = 'Type="unsignedInt" minInclusive="0" maxInclusive="86400"'
# Name -> its type, default value and further attributes.
_PARAMETERS = {
    "Mode": (
        '<TypeRestriction Base="Value" SizeInBit="8">'
        '<Enumeration Text="Switching" Value="0" Id="{id}_EN-0" />'
        '<Enumeration Text="Blind" Value="2" Id="{id}_EN-2" />'
        '<Enumeration Text="Blind" Value="3" Id="{id}_EN-3" /></TypeRestriction>',
        "0",
        "",
    ),
    "Lock": (f'<TypeNumber SizeInBit="1" {_NUMBER} UIHint="CheckBox" />', "0", ""),
    "Follow-up": (
        '<TypeTime SizeInBit="24" Unit="Seconds" UIHint="Duration_hhmmss"'
        ' minInclusive="0" maxInclusive="86400" />',
        "300",
        "",
    ),
    "Setpoint": (
        '<TypeFloat Encoding="IEEE-754 Single" minInclusive="0" maxInclusive="50" />',
        "21.0",
        'SuffixText="°C"',
    ),
    "Text": ('<TypeText SizeInBit="80" />', "7", ""),
    # Shown only in the mode "Blind" (2).
    "Hidden": (
        '<TypeFloat Encoding="IEEE-754 Single" minInclusive="0" maxInclusive="50" />',
        "1.5",
        "",
    ),
    # A time without a display format.
    "Delay": (
        '<TypeTime SizeInBit="16" Unit="Minutes" minInclusive="0" maxInclusive="600" />',
        "5",
        "",
    ),
    # The page shows it as text, not in a field.
    "Runtime": (
        '<TypeTime SizeInBit="16" Unit="Minutes" minInclusive="0" maxInclusive="600" />',
        "7",
        'SuffixText="min" Access="Read"',
    ),
    # Never shown, set to 4 in the mode "Blind" (2).
    "Assigned": (f'<TypeNumber SizeInBit="8" {_NUMBER} />', "1", ""),
}
_REF = {
    name: f"{_APP}_P-{number}_R-{number}" for number, name in enumerate(_PARAMETERS, 1)
}


def _application_xml(number: int, version: int, _replaces: str) -> str:
    app = products._application_id(number, version)  # pyright: ignore[reportPrivateUsage]
    types = parameters = refs = ""
    for n, (name, (kind, value, more)) in enumerate(_PARAMETERS.items(), 1):
        type_id = f"{app}_PT-{n}"
        types += (
            f'<ParameterType Id="{type_id}" Name="T{n}">'
            f"{kind.replace('{id}', type_id)}</ParameterType>"
        )
        parameters += (
            f'<Parameter Id="{app}_P-{n}" Name="{name}" ParameterType="{type_id}"'
            f' Text="{name}" Value="{value}" {more} />'
        )
        refs += f'<ParameterRef Id="{app}_P-{n}_R-{n}" RefId="{app}_P-{n}" />'
    shown = "".join(
        f'<ParameterRefRef RefId="{app}_P-{n}_R-{n}" />' for n in (1, 2, 3, 4, 5, 7, 8)
    )
    return products._manufacturer(  # pyright: ignore[reportPrivateUsage]
        f"""<ApplicationPrograms><ApplicationProgram Id="{app}" ApplicationNumber="{number}"
    ApplicationVersion="{version}" ProgramType="ApplicationProgram"
    MaskVersion="MV-07B0" Name="Values" LoadProcedureStyle="MergedProcedure"
    PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
    MinEtsVersion="5.0">
<Static><Code /><ParameterTypes>{types}</ParameterTypes>
<Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs></Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General">{shown}
<choose ParamRefId="{app}_P-1_R-1"><when test="2">
<ParameterRefRef RefId="{app}_P-6_R-6" />
<Assign TargetParamRefRef="{app}_P-9_R-9" Value="4" /></when></choose>
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms>"""
    )


class _Bench:
    def __init__(self, tmp_path: Path) -> None:
        self.ctx = _build_ctx(tmp_path)
        catalog = self.ctx.api.catalog
        catalog.import_knxprod(
            products._write_product(tmp_path / "product.knxprod")  # pyright: ignore[reportPrivateUsage]
        )
        self.project: ProjectService = self.ctx.api.project
        self.project.new(tmp_path / "p.xknx")
        first = self.project.add_device(
            "M-00FA_H-1-1_P-1",
            products._program_id(1, 1, 1),  # pyright: ignore[reportPrivateUsage]
            "Device",
            catalog.get_application(_APP),
        )
        assert first is not None
        self.a = first
        (self.b,) = self.project.clone_device(first)

    def store(self, node: int, **values: str) -> None:
        """Store values as an import does, however their numbers are written."""
        project = self.project
        pid = project._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        for name, value in values.items():
            project._svc.set_parameter(  # pyright: ignore[reportPrivateUsage]
                pid, node, _REF[name.replace("_", "-")], value
            )
        # Built again from what is stored.
        path = project.working_path
        assert path is not None
        project.close()
        project.open(path)

    def device(self, node: int) -> Any:
        device = self.project.find_device_by_node_id(node)
        assert device is not None
        return device

    def rows(self) -> dict[str, DiffRow]:
        """The parameters of the comparison by their names."""
        a, b = (
            snapshot_device(self.device(node), lambda _co: (), lambda _ga: "")
            for node in (self.a, self.b)
        )
        rows = diff_devices(a, b).parameters
        return {r.label.rpartition(" > ")[2]: r for r in rows}


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Bench]:
    monkeypatch.setattr(products, "_application_xml", _application_xml)
    bench = _Bench(tmp_path)
    yield bench
    bench.project.close()


def test_values_are_shown_as_on_the_parameter_page(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Numbers have the regional decimal separator, here a point.
    monkeypatch.setattr(
        parameter_search,
        "regional_format",
        lambda: regional.RegionalFormat(decimal="."),
    )
    bench.store(
        bench.b,
        Mode="2",
        Lock="1",
        Follow_up="600",
        Setpoint="2.150000000000000E+001",
        Delay="10",
    )
    shown = {
        name: (row.a, row.b)
        for name, row in bench.rows().items()
        if row.kind == "changed"
    }
    assert shown == {
        "Mode": ("Switching", "Blind"),
        "Lock": ("Off", "On"),
        "Follow-up": ("00:05:00", "00:10:00"),
        "Setpoint": ("21 °C", "21.5 °C"),
        "Delay": ("5 Minutes", "10 Minutes"),
    }


def test_the_unit_of_a_time_is_in_the_language(
    bench: _Bench, request: pytest.FixtureRequest
) -> None:
    request.addfinalizer(lambda: strings.set_locale("en"))
    strings.set_locale("de")
    assert bench.rows()["Delay"].a == "5 Minuten"


def test_a_time_shown_as_text_has_only_its_own_suffix(bench: _Bench) -> None:
    assert bench.rows()["Runtime"].a == "7 min"


def test_options_with_the_same_text_are_told_apart(bench: _Bench) -> None:
    bench.store(bench.a, Mode="2")
    bench.store(bench.b, Mode="3")
    row = bench.rows()["Mode"]
    assert (row.kind, row.a, row.b) == ("changed", "Blind (2)", "Blind (3)")


def test_only_decimal_numbers_are_compared_as_numbers(bench: _Bench) -> None:
    bench.store(bench.a, Setpoint="2.150000000000000E+001", Text="007")
    bench.store(bench.b, Setpoint="21.5")
    rows = bench.rows()
    assert rows["Setpoint"].kind == "same"
    assert (rows["Text"].kind, rows["Text"].a, rows["Text"].b) == (
        "changed",
        "007",
        "7",
    )
    devices = [bench.device(bench.a), bench.device(bench.b)]
    assert differing_param_refs(devices) == {_REF["Text"]}


def test_a_number_written_otherwise_is_the_default(bench: _Bench) -> None:
    bench.store(bench.b, Setpoint="2.100000000000000E+001", Text="007")
    changed = [
        p.ref_id
        for p in flatten_parameters(bench.device(bench.b).get_ui())
        if is_changed(p)
    ]
    assert changed == [_REF["Text"]]


async def test_mcp_keeps_the_stored_values_beside_the_texts(bench: _Bench) -> None:
    bench.store(
        bench.b, Mode="2", Setpoint="2.100000000000000E+001", Hidden="1.500E+000"
    )
    async with Client(build_server(bench.ctx)) as client:
        told = await _data(
            client, "project_compare_devices", node_id_a=bench.a, node_id_b=bench.b
        )
        mode = next(r for r in told["parameters"] if r["label"].endswith("Mode"))
        assert (mode["a"], mode["b"]) == ("0", "2")
        assert (mode["a_text"], mode["b_text"]) == ("Switching", "Blind")
        assert not any(r["label"].endswith("Setpoint") for r in told["parameters"])
        modified = await _data(
            client, "project_list_parameters", node_id=bench.b, modified_only=True
        )
        assert [p["label"] for p in modified["items"]] == ["Mode"]
        bench.store(bench.b, Mode="0")
        hidden = await _data(
            client,
            "project_list_parameters",
            node_id=bench.b,
            modified_only=True,
            include_hidden=True,
        )
        assert hidden["items"] == []


async def _compared(bench: _Bench, tmp_path: Path, **values: str) -> list[Any]:
    """The devices of Project Diff after ``values`` were stored in the open project."""
    before = bench.project.working_path
    assert before is not None
    assert bench.project.save_as(tmp_path / "new.xknx") is not None
    bench.store(bench.b, **values)
    async with Client(build_server(bench.ctx)) as client:
        told = await _data(client, "project_compare_projects", path=str(before))
    return told["devices"]


async def test_project_diff_shows_the_texts_too(bench: _Bench, tmp_path: Path) -> None:
    bench.store(bench.b, Mode="0", Setpoint="21.0")
    (device,) = await _compared(
        bench, tmp_path, Mode="2", Setpoint="2.100000000000000E+001"
    )
    row = next(r for r in device["parameters"] if r["label"].endswith("Mode"))
    assert (row["current"], row["other"]) == ("2", "0")
    assert (row["current_text"], row["other_text"]) == ("Blind", "Switching")
    assert not any(r["label"].endswith("Setpoint") for r in device["parameters"])


async def test_a_number_written_otherwise_is_no_project_difference(
    bench: _Bench, tmp_path: Path
) -> None:
    """Neither a shown one nor one that no parameter page shows."""
    bench.store(bench.b, Setpoint="21.5", Hidden="2.5")
    assert (
        await _compared(
            bench,
            tmp_path,
            Setpoint="2.150000000000000E+001",
            Hidden="2.500000000000000E+000",
        )
        == []
    )


async def test_another_hidden_number_is_a_project_difference(
    bench: _Bench, tmp_path: Path
) -> None:
    bench.store(bench.b, Setpoint="21.5", Hidden="2.5")
    (device,) = await _compared(
        bench, tmp_path, Setpoint="2.150000000000000E+001", Hidden="3.5"
    )
    assert device["detail"] == HIDDEN_SETTINGS


async def test_a_parameter_set_back_to_its_default_is_no_project_difference(
    bench: _Bench, tmp_path: Path
) -> None:
    """The project stores the default then, its copy nothing."""
    before = bench.project.working_path
    assert before is not None
    assert bench.project.save_as(tmp_path / "new.xknx") is not None
    for value in ("1", "0"):
        bench.project.set_param(bench.device(bench.b), _REF["Lock"], value)
    async with Client(build_server(bench.ctx)) as client:
        told = await _data(client, "project_compare_projects", path=str(before))
    assert told["devices"] == []


@pytest.mark.parametrize(
    ("name", "value", "same"),
    [
        ("Text", "7", True),
        ("Setpoint", "2.100000000000000E+001", True),
        # No page shows it.
        ("Hidden", "1.5", True),
        ("Hidden", "1.500000000000000E+000", True),
        ("Hidden", "3.5", False),
    ],
)
async def test_a_value_only_one_project_stores(
    bench: _Bench, tmp_path: Path, name: str, value: str, same: bool
) -> None:
    devices = await _compared(bench, tmp_path, **{name: value})
    assert [d["detail"] for d in devices] == ([] if same else [HIDDEN_SETTINGS])


@pytest.mark.parametrize(("value", "same"), [("4", True), ("1", False)])
async def test_a_stored_value_is_compared_with_what_the_application_assigns(
    bench: _Bench, tmp_path: Path, value: str, same: bool
) -> None:
    """Without a stored value the parameter has the assigned one, not its default."""
    bench.store(bench.b, Mode="2")
    devices = await _compared(bench, tmp_path, Assigned=value)
    assert [d["detail"] for d in devices] == ([] if same else [HIDDEN_SETTINGS])


async def test_a_value_only_the_other_project_stores(
    bench: _Bench, tmp_path: Path
) -> None:
    without, stored = bench.project.working_path, tmp_path / "new.xknx"
    assert without is not None
    assert bench.project.save_as(stored) is not None
    bench.store(bench.a, Hidden="3.5")
    bench.store(bench.b, Lock="0")
    bench.project.close()
    bench.project.open(without)
    async with Client(build_server(bench.ctx)) as client:
        told = await _data(client, "project_compare_projects", path=str(stored))
    # Of the two devices only the one with another value.
    assert [d["detail"] for d in told["devices"]] == [HIDDEN_SETTINGS]


async def test_without_product_data_a_stored_default_is_still_told(
    bench: _Bench, tmp_path: Path
) -> None:
    """What a parameter has without a stored value is not known then."""
    before = bench.project.working_path
    assert before is not None
    assert bench.project.save_as(tmp_path / "new.xknx") is not None
    bench.store(bench.b, Text="7")
    async with Client(build_server(bench.ctx)) as client:
        await _data(client, "catalog_delete_product", product_ref_id="M-00FA_H-1-1_P-1")
        told = await _data(client, "project_compare_projects", path=str(before))
    assert [d["detail"] for d in told["devices"]] == [HIDDEN_SETTINGS]


def test_a_checkbox_reads_on_or_off() -> None:
    box = UiParameter(ref_id="P", label="Lock", value="1", widget=CheckBoxWidget())
    assert [value_display(box, value) for value in ("1", "0")] == ["On", "Off"]
    text = UiParameter(ref_id="P", label="Text", value="1", widget=TextWidget())
    assert value_display(text, "1") == "1"


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        (serial_to_project(bytes.fromhex("00837AA2039C")), "0083:7AA2039C"),
        ("", ""),
        ("not base64!", ""),
        ("AAEC", ""),
    ],
)
def test_labels_show_the_serial_number_of_the_device_panel(
    stored: str, shown: str
) -> None:
    panel = ToolsPanel.__new__(ToolsPanel)
    panel._label_fields = {"serial"}  # pyright: ignore[reportPrivateUsage]
    panel._get_device_info = lambda _node: SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        description="",
        order_number="",
        manufacturer_name="",
        product_name="",
        hardware_name="",
        serial_number=stored,
    )
    device: Any = SimpleNamespace(
        node_id=1, individual_address="1.1.1", name="Button", app=None
    )
    record = panel._label_record(device)  # pyright: ignore[reportPrivateUsage]
    # The table of the labels, the legend and the CSV file.
    _header, rows = label_render.build_table(
        [record], ["serial"], {"serial": "Serial Number"}
    )
    assert rows == [[shown]]


@pytest.mark.parametrize(
    ("stored", "line"),
    [
        (serial_to_project(bytes.fromhex("00837AA2039C")), "Serial: 0083:7AA2039C"),
        ("not base64!", None),
        ("", None),
    ],
)
def test_the_cockpit_shows_the_serial_number_of_the_device_panel(
    bench: _Bench, stored: str, line: str | None
) -> None:
    bench.project.set_device_commissioning(bench.a, serial_number=stored)
    rows = {row.node_id: row for row in CockpitService(bench.project).rows()}
    lines = rows[bench.a].commissioning_tooltip.split("\n")
    assert [text for text in lines if "Serial" in text] == ([line] if line else [])


def test_the_copied_table_has_the_texts(bench: _Bench) -> None:
    bench.store(bench.b, Mode="2")
    a, b = bench.device(bench.a), bench.device(bench.b)
    panel = DeviceComparePanel(
        lambda: [a, b], lambda _co: (), lambda _ga: "", lambda: 0
    )
    result = panel._diff(a, b)  # pyright: ignore[reportPrivateUsage]
    assert result is not None
    copied = panel._clipboard_text(result, a, b)  # pyright: ignore[reportPrivateUsage]
    assert "General > General > Mode\tSwitching\tBlind" in copied.split("\n")


def test_the_comparison_follows_the_language(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = bench.device(bench.a), bench.device(bench.b)
    panel = DeviceComparePanel(
        lambda: [a, b], lambda _co: (), lambda _ga: "", lambda: 0
    )
    shown = panel._diff(a, b)  # pyright: ignore[reportPrivateUsage]
    assert panel._diff(a, b) is shown  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(device_compare, "get_locale", lambda: "xx")
    assert panel._diff(a, b) is not shown  # pyright: ignore[reportPrivateUsage]
