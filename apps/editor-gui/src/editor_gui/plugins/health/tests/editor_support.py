"""An editor with a project, the Health panel and the MCP server on it, for the tests of what the
checks find."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.health import HealthPlugin
from editor_gui.plugins.health.ui import HealthPanel
from xknxeditor.app.csv_file import separator
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.health.messages import S as M
from xknxeditor.app.plugins.health.service import (
    CHECKS,
    Finding,
    HealthService,
)
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    segment_of,
    write_products,
)
from xknxeditor.app.plugins.project.tests.device_resolution_support import _fixture
from xknxeditor.proj.models import Device as DeviceRow
from xknxeditor.proj.models import DeviceAdditionalAddress

# pyright: reportPrivateUsage=false

_BUTTON_APP = "M-0008_A-7072-21-5CC3-O000A"

# The element a finding is about: (device, group address).
type Target = tuple[int | None, int | None]


class Editor:
    """A new project (line 1.1 on TP) with the products of the tests in its catalog, the Health
    panel and the MCP server on it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.ctx = _build_ctx(folder)
        self.project = self.ctx.api.project
        self.catalog = self.ctx.api.catalog
        products = folder / "couplers.knxprod"
        write_products(products)
        self.catalog.import_knxprod(products)
        self.catalog.import_knxprod(_fixture())
        self.project.new(folder / "p.xknx")
        self.plugin = HealthPlugin(self.ctx.api)
        # Where the rows of each text are.
        self.rows: dict[str, list[imgui.ImVec2]] = {}
        self.disabled: list[str] = []

    @property
    def health(self) -> HealthService:
        return self.plugin.service

    @property
    def panel(self) -> HealthPanel:
        return self.plugin._panel

    # --- the project ---

    def add(self, product: str, number: int, line: int = 1) -> int:
        return add(
            self.project, product, segment_of(self.project, 1, line), address=number
        )

    def device(self, node_id: int) -> Device:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def set_address(self, node_id: int, address: str) -> None:
        old = self.device(node_id).individual_address
        assert self.project.set_device_individual_address(node_id, old, address)

    def set_number(self, node_id: int, number: int) -> None:
        """The device number as another program may have written it: the editor refuses a
        duplicate or an invalid one."""
        self.project._svc.set_fields(
            cast(str, self.project._pid), [["device", node_id, {"address": number}]]
        )
        self.project._bump()

    def interface(self, number: int, *tunnels: int) -> int:
        """An IP interface with additional addresses of these device numbers."""
        node = self.add("ip interface", number)
        for index, tunnel in enumerate(tunnels, start=1):
            self.project.set_additional_address(node, index, f"1.1.{tunnel}")
        return node

    def set_tunnel(self, node_id: int, index: int, number: int) -> None:
        """The number of an additional address as another program may have written it."""
        session = self.project._svc._state(cast(str, self.project._pid)).session
        rows = (
            session.query(DeviceAdditionalAddress)
            .filter_by(device_id=node_id)
            .order_by(DeviceAdditionalAddress.id)
            .all()
        )
        rows[index - 1].address = number
        session.commit()
        self.project._bump(structural=False)

    def set_ip(self, node_id: int, **values: str | None) -> None:
        """IP settings as another program may have written them, None to leave one out."""
        session = self.project._svc._state(cast(str, self.project._pid)).session
        row = session.get(DeviceRow, node_id)
        assert row is not None
        config = {**(row.ip_config or {}), **values}
        row.ip_config = {k: v for k, v in config.items() if v is not None}
        session.commit()
        self.project._bump(structural=False)

    def fixed_ip(self, number: int, address: str) -> int:
        """An IP router with a fixed address nothing is wrong with."""
        node = self.add("ip router", number)
        assert (
            self.project.set_ip_settings(
                node, assign="Fixed", ip_address=address, subnet_mask="255.255.255.0"
            )
            is None
        )
        return node

    def group_address(self, address: str, dpt: str | None = "1.001") -> int:
        ga = self.project.create_group_address(address, f"Light {address}", dpt)
        assert ga is not None
        return ga

    def button(self) -> Device:
        product = next(
            p for p in self.catalog.get_products() if p.application_id == _BUTTON_APP
        )
        app = self.catalog.get_application(_BUTTON_APP)
        assert app is not None
        node = self.project.add_device(
            product.product_ref_id, product.hardware2program_ref_id, "Button", app
        )
        assert node is not None
        return self.device(node)

    def link(self, co: ComObject, ga: int) -> int:
        assert co.db_id is not None
        assert (
            self.project.link_com_object_to_ga(co.db_id, ga, is_sending=True)
            is not None
        )
        return next(
            a.id
            for a in self.project.get_assignments_for_ga(ga)
            if a.com_object_id == co.db_id
        )

    # --- the findings ---

    def found(self, check: str) -> list[Finding]:
        return [f for f in self.health.findings() if f.check == check]

    def targets(self, check: str) -> list[Target]:
        return [(f.device_node_id, f.ga_id) for f in self.found(check)]

    async def assert_same_everywhere(self) -> None:
        """MCP and both exports have what the window shows."""
        findings = self.health.findings()
        async with Client(build_server(self.ctx)) as client:
            listed = await _data(client, "project_health")
            exported = await _data(client, "project_health_export")
        assert listed["items"] == [
            {**asdict(f), "severity": f.severity.value} for f in findings
        ]
        assert listed["count"] == exported["count"] == len(findings)
        visible = self.panel.visible(findings)
        labels = self.health.export_labels(visible)
        # The file may have semicolons, the text of MCP has commas.
        assert exported["csv"] == labels.to_csv(visible, ",")
        assert self.health.export_csv(visible) == labels.to_csv(visible, separator())
        messages = [
            row[M.EXPORT_MESSAGE]
            for row in csv.DictReader(io.StringIO(exported["csv"]))
        ]
        assert messages == [f.message for f in findings]

    # --- the window ---

    def frame(self) -> None:
        self.rows.clear()
        self.disabled.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Health")
        self.panel.render()
        imgui.end()
        imgui.end_frame()

    def show_only(self, check: str) -> None:
        self.health.set_checks_hidden(set(CHECKS) - {check}, True)
        self.frame()

    def press(self, message: str, nth: int = 0) -> None:
        """Press the mouse on the row ``message``, the ``nth`` of those with this text."""
        at = self.rows[message][nth]
        imgui.get_io().add_mouse_pos_event(at.x + 6, at.y + 4)
        self.frame()
        imgui.get_io().add_mouse_button_event(0, True)
        self.frame()

    def release(self) -> None:
        imgui.get_io().add_mouse_button_event(0, False)
        self.frame()

    def led_to(self) -> Target:
        """The element the editor shows now, in a tab brought to the front."""
        project = self.project
        device, ga = project.selected_device, project.take_requested_group_address()
        assert project.take_focus_editor() == (device is not None)
        assert project.take_focus_group_addresses() == (ga is not None)
        project.selected_device = None
        return (device.node_id if device is not None else None, ga)


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Editor]:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    context = imgui.create_context()
    io_ = imgui.get_io()
    io_.set_ini_filename("")
    io_.display_size = imgui.ImVec2(1000, 800)
    io_.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = Editor(tmp_path)
    selectable, text_disabled = imgui.selectable, imgui.text_disabled

    def record_selectable(label: str, *args: Any) -> Any:
        result = selectable(label, *args)
        made.rows.setdefault(label.split("##")[0], []).append(imgui.get_item_rect_min())
        return result

    def record_disabled(text: str) -> None:
        text_disabled(text)
        made.disabled.append(text)

    monkeypatch.setattr(imgui, "selectable", record_selectable)
    monkeypatch.setattr(imgui, "text_disabled", record_disabled)
    yield made
    made.project.close()
    imgui.destroy_context(context)
