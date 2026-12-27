"""Compare Devices over real devices: the window shows every difference in their header, parameters
and group objects with their flags and group addresses, "Copy" copies the rows shown and only them,
and the MCP tool gives the same rows."""

from __future__ import annotations

import contextlib
import sqlite3
import sys
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import device_compare
from editor_gui.plugins.project.ui.device_compare import DeviceComparePanel
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.parameter_search import value_display
from xknxeditor.app.plugins.project.device_diff import (
    DeviceDiffResult,
    DiffRow,
    walk_parameters,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import application as residency

_NAME = "7072-21-5CC3"
# Another version of the same application, in a program and hardware of its own.
_NEWER = "7072-22-5CC3"
_HARDWARE = "H-8.20.2F.2F.205192.2000-0-O000A"
_NEWER_HARDWARE = "H-8.20.2F.2F.205192.2000-1-O000A"


@pytest.fixture(autouse=True)
def _room_for_every_application(monkeypatch: pytest.MonkeyPatch) -> None:
    """The applications earlier tests left in memory push none of a test's own out: the window
    would load it again in the background first."""
    monkeypatch.setattr(residency, "_budget", [sys.maxsize])


def _newer_product(path: Path) -> Path:
    """The product with its application as the next version (22h instead of 21h)."""
    with zipfile.ZipFile(_FIXTURE) as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            for old, new in (
                (_NAME, _NEWER),
                (_HARDWARE, _NEWER_HARDWARE),
                ('ApplicationVersion="33"', 'ApplicationVersion="34"'),
            ):
                data = data.replace(old.encode(), new.encode())
            target.writestr(name.replace(_NAME, _NEWER), data)
    return path


@dataclass
class _Bench:
    """Two devices of one product, and the panel of the editor comparing them."""

    ctx: McpContext
    a: int
    b: int
    panel: DeviceComparePanel

    @property
    def proj(self) -> ProjectService:
        return self.ctx.api.project

    def device(self, node: int) -> Any:
        device = self.proj.find_device_by_node_id(node)
        assert device is not None
        return device

    def objects(self, node: int) -> list[Any]:
        return [
            co
            for co in self.device(node).get_visible_com_objects()
            if co.db_id is not None
        ]

    def show(self, a: int, b: int) -> DeviceDiffResult:
        """What the window compares once both are chosen."""
        panel = self.panel
        panel._a_id, panel._b_id = a, b  # pyright: ignore[reportPrivateUsage]
        for _ in range(2):
            imgui.new_frame()
            imgui.begin("Compare")
            panel.render()
            imgui.end()
            imgui.end_frame()
        result = panel._result  # pyright: ignore[reportPrivateUsage]
        assert result is not None
        return result

    def differences(self) -> DeviceDiffResult:
        """The rows that differ."""
        result = self.show(self.a, self.b)
        return DeviceDiffResult(
            *([r for r in rows if r.kind != "same"] for rows in result.sections)
        )


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Bench]:
    ctx = _build_ctx(tmp_path)
    catalog, project = ctx.api.catalog, ctx.api.project
    catalog.import_knxprod(_FIXTURE)
    (product,) = catalog.get_products()
    project.new(tmp_path / "p.xknx")
    first = project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Button",
        catalog.get_application(product.application_id),
    )
    assert first is not None
    (second,) = project.clone_device(first)
    plugin = _build_project_plugin(ctx.api)
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Bench(ctx, first, second, plugin._compare_panel)  # pyright: ignore[reportPrivateUsage]
    imgui.destroy_context(context)
    project.close()


def _pair(row: DiffRow) -> tuple[str, str, str]:
    return row.kind, row.a, row.b


def test_a_copy_differs_only_in_its_name_and_address(bench: _Bench) -> None:
    found = bench.differences()
    assert [r.key for r in found.header if r.key != "Name"] == ["Address"]
    assert found.parameters == found.com_objects == []


def test_a_changed_parameter_shows_both_values(bench: _Bench) -> None:
    device = bench.device(bench.b)
    parameter, _path = next(
        (p, path)
        for p, path in walk_parameters(device.get_ui(), [])
        if p.value in ("0", "1")
    )
    old = parameter.value
    new = "1" if old == "0" else "0"
    bench.proj.set_param(device, parameter.ref_id, new)
    changed = [r for r in bench.differences().parameters if r.kind == "changed"]
    # Shown as on the parameter page, and as stored.
    assert (
        "changed",
        value_display(parameter, old),
        value_display(parameter, new),
    ) in [_pair(r) for r in changed]
    assert (old, new) in [r.stored for r in changed]
    assert any(r.label.endswith(parameter.label) for r in changed)


@pytest.mark.parametrize(
    "flag",
    ["communication", "read", "write", "transmit", "update", "read_on_init"],
)
def test_every_flag_is_compared(bench: _Bench, flag: str) -> None:
    co = bench.objects(bench.b)[0]
    now = getattr(co.flags, flag)
    bench.proj.set_flag(bench.device(bench.b), co.id, flag, not now)
    (row,) = bench.differences().com_objects
    assert row.kind == "changed" and row.key == f"{co.number:05d}"


def _link(bench: _Bench, node: int, *links: tuple[int, bool]) -> None:
    co = bench.objects(node)[0]
    for ga, sending in links:
        assert bench.proj.link_com_object_to_ga(co.db_id, ga, is_sending=sending)


def _addresses(bench: _Bench) -> tuple[int, int]:
    one = bench.proj.create_group_address("1/1/2", "One")
    two = bench.proj.create_group_address("1/1/10", "Two")
    assert one is not None and two is not None
    return one, two


def test_the_group_addresses_are_compared(bench: _Bench) -> None:
    one, two = _addresses(bench)
    _link(bench, bench.a, (one, True), (two, False))
    _link(bench, bench.b, (one, True))
    (row,) = bench.differences().com_objects
    assert row.kind == "changed"
    assert row.a.endswith("-> 1/1/2 (T) 1/1/10") and row.b.endswith("-> 1/1/2 (T)")


def test_the_one_it_sends_on_is_a_difference(bench: _Bench) -> None:
    one, two = _addresses(bench)
    _link(bench, bench.a, (one, True), (two, False))
    _link(bench, bench.b, (two, True), (one, False))
    (row,) = bench.differences().com_objects
    assert row.a.endswith("-> 1/1/2 (T) 1/1/10")
    assert row.b.endswith("-> 1/1/10 (T) 1/1/2")


def test_the_order_of_the_others_is_no_difference(bench: _Bench) -> None:
    one, two = _addresses(bench)
    sending = bench.proj.create_group_address("2/1/1", "Sending")
    assert sending is not None
    _link(bench, bench.a, (sending, True), (one, False), (two, False))
    _link(bench, bench.b, (sending, True), (two, False), (one, False))
    assert bench.differences().com_objects == []


def test_priority_and_datapoint_type_are_compared(bench: _Bench) -> None:
    first, second, *_ = bench.objects(bench.b)
    bench.proj.set_com_object_priority(bench.device(bench.b), first.id, "Alert")
    bench.proj.set_com_object_datapoint_type(
        bench.device(bench.b), second.id, "DPST-1-2"
    )
    assert [r.kind for r in bench.differences().com_objects] == ["changed"] * 2


def test_another_version_of_the_application_lines_up(
    bench: _Bench, tmp_path: Path
) -> None:
    catalog, proj = bench.ctx.api.catalog, bench.proj
    catalog.import_knxprod(_newer_product(tmp_path / "newer.knxprod"))
    product = next(p for p in catalog.get_products() if _NEWER in p.application_id)
    newer = proj.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Newer",
        catalog.get_application(product.application_id),
    )
    assert newer is not None
    result = bench.show(bench.a, newer)
    (application,) = (r for r in result.header if r.key == "Application")
    assert application.kind == "changed"
    assert application.a.endswith(" (2.1)") and application.b.endswith(" (2.2)")
    assert result.parameters and result.com_objects
    assert {r.kind for r in (*result.parameters, *result.com_objects)} == {"same"}


def test_a_product_without_an_application_has_nothing_of_the_other(
    bench: _Bench, tmp_path: Path
) -> None:
    """As a power supply: compared with it, everything is only on the other device."""
    proj = bench.proj
    info = proj.get_device_info(bench.a)
    assert info is not None
    program = info.hardware2program_ref_id
    with (
        contextlib.closing(sqlite3.connect(tmp_path / "catalog.xknxcatalog")) as db,
        db,
    ):
        db.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " SELECT ?, hardware_id, NULL, knxprod_path, 'Registered'"
            " FROM hardware_programs WHERE id = ?",
            (f"{program}-supply", program),
        )
    bench.ctx.api.catalog.refresh()
    supply = proj.add_device("", f"{program}-supply", "Supply", None)
    assert supply is not None
    result = bench.show(bench.a, supply)
    rows = (*result.parameters, *result.com_objects)
    assert rows and {r.kind for r in rows} == {"removed"}
    result = bench.show(supply, bench.a)
    rows = (*result.parameters, *result.com_objects)
    assert rows and {r.kind for r in rows} == {"added"}


def _copied(bench: _Bench, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """What a click on "Copy" gives, as cells."""
    copied: list[str] = []
    with monkeypatch.context() as patch:
        patch.setattr(device_compare, "icon_button", lambda *_a, **_k: True)
        patch.setattr(imgui, "set_clipboard_text", copied.append)
        bench.show(bench.a, bench.b)
    return [line.split("\t") for line in copied[-1].split("\n")]


def test_only_the_rows_shown_are_copied(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = bench.proj
    # A text with a tab and a line break stays in its cell.
    proj.set_device_name(bench.b, bench.device(bench.b).name, "Up\tper\nfloor")
    co = bench.objects(bench.b)[0]
    proj.set_flag(bench.device(bench.b), co.id, "read_on_init", True)
    head, *lines = _copied(bench, monkeypatch)
    assert head == ["Field", "1.1.1  Button", "1.1.2  Up per floor"]
    assert [line[0] for line in lines if len(line) == 3][:2] == [
        "Individual Address",
        "Name",
    ]
    rows = [line for line in lines if len(line) == 3]
    assert len(rows) == 3  # name, address and the object
    bench.panel._only_diff = False  # pyright: ignore[reportPrivateUsage]
    every = [line for line in _copied(bench, monkeypatch) if len(line) == 3]
    result = bench.show(bench.a, bench.b)
    assert len(every) == 1 + sum(map(len, result.sections))


async def test_the_mcp_tool_gives_the_rows_of_the_window(bench: _Bench) -> None:
    one, two = _addresses(bench)
    _link(bench, bench.a, (one, True), (two, False))
    _link(bench, bench.b, (two, True))
    co = bench.objects(bench.b)[1]
    bench.proj.set_flag(bench.device(bench.b), co.id, "read_on_init", True)
    result = bench.show(bench.a, bench.b)
    async with Client(build_server(bench.ctx)) as client:
        for only in (True, False):
            told = await _data(
                client,
                "project_compare_devices",
                node_id_a=bench.a,
                node_id_b=bench.b,
                only_differences=only,
            )
            assert told["difference_count"] == result.difference_count
            for name, rows in zip(
                ("header", "parameters", "com_objects"), result.sections, strict=True
            ):
                assert [
                    (
                        r["label"],
                        r["kind"],
                        r.get("a_text", r["a"]),
                        r.get("b_text", r["b"]),
                    )
                    for r in told[name]
                ] == [
                    (r.label, *_pair(r)) for r in rows if not only or r.kind != "same"
                ]
    links = next(r for r in told["com_objects"] if r["a_links"])
    assert links["a_links"] == [
        {"address": "1/1/2", "sending": True},
        {"address": "1/1/10", "sending": False},
    ]
    assert links["b_links"] == [{"address": "1/1/10", "sending": True}]
