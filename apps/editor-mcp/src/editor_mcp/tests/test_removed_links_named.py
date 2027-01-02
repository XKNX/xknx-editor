"""An edit that makes linked group objects disappear names the links that went with them:
``edit_smarttouch`` of ``project_batch`` as the single tools, ``project_set_plugin_parameter`` as
``project_set_parameter``."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build, _build_ctx, _data
from xknxeditor.app import plugin_params
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.smarttouch_window import (
    LIGHT,
    clock_ref,
    furnish,
    link_all,
    links,
    window_app,
)


@dataclass
class _Panel:
    server: FastMCP
    project: ProjectService
    node: int

    def edit(self, action: str, **params: Any) -> dict[str, Any]:
        return {
            "op": "edit_smarttouch",
            "params": {"node_id": self.node, "action": action, **params},
        }


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[_Panel]:
    """A SmartTouch whose three group objects are linked."""
    app = window_app()
    # On the class: a dry run works on a service of its own.
    monkeypatch.setattr(ProjectService, "_second_application_source", lambda *_: None)
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_: app)
    monkeypatch.setattr(ProjectService, "_application_source", lambda *_: None)
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    node = project.add_device("P-1", "HP-1", "SmartTouch", app)
    assert node is not None
    furnish(project, node)
    assert link_all(project, node) == 3
    yield _Panel(build_server(ctx), project, node)
    project.close()


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("delete", {"item_id": LIGHT}),
        ("set_parameter", {"ref_id": clock_ref(), "value": "0"}),
    ],
)
async def test_edit_smarttouch_names_the_links_the_single_tool_names(
    panel: _Panel, action: str, params: dict[str, Any]
) -> None:
    project, node = panel.project, panel.node
    before = links(project, node)
    async with Client(panel.server) as client:
        single = await _data(
            client, f"project_smarttouch_{action}", node_id=node, **params
        )
        gone = {address for _, address, _ in set(before) - set(links(project, node))}
        assert gone
        named = {link["group_address"].split()[0] for link in single["removed_links"]}
        assert named == gone
        assert project.undo() and links(project, node) == before

        operations = [panel.edit(action, **params)]
        dry = await _data(client, "project_batch", operations=operations, dry_run=True)
        assert dry["valid"], dry
        assert dry["results"][0]["removed_links"] == single["removed_links"]
        assert links(project, node) == before

        done = await _data(client, "project_batch", operations=operations)
        assert done["results"][0]["result"]["removed_links"] == single["removed_links"]


async def test_edit_smarttouch_names_only_the_links_of_its_own_operation(
    panel: _Panel,
) -> None:
    operations = [
        panel.edit("delete", item_id=LIGHT),
        panel.edit("rename", item_id=LIGHT + 1, name="Evening"),
    ]
    async with Client(panel.server) as client:
        dry = await _data(client, "project_batch", operations=operations, dry_run=True)
        done = await _data(client, "project_batch", operations=operations)
    deleted, renamed = dry["results"]
    assert deleted["removed_links"] and "removed_links" not in renamed
    deleted, renamed = (r["result"] for r in done["results"])
    assert deleted["removed_links"] and renamed["removed_links"] == []


# The Gira push-button's "combine K1/K2" selector, which takes group objects away, and another
# parameter of the device that takes none.
_APP = "M-0008_A-7072-21-5CC3-O000A"
_COMBINE = f"{_APP}_P-106_R-153"
_DELAY = "Delay after bus voltage return"


@dataclass
class _Plugin:
    client: Client
    project: ProjectService
    node: int

    async def rows(self) -> dict[str, dict[str, Any]]:
        read = await _data(self.client, "project_plugin_parameters", node_id=self.node)
        return {p["ref_id"]: p for s in read["sections"] for p in s["parameters"]}

    async def set(self, ref_id: str, value: str) -> dict[str, Any]:
        return await _data(
            self.client,
            "project_set_plugin_parameter",
            node_id=self.node,
            ref_id=ref_id,
            value=value,
        )


@asynccontextmanager
async def _plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[_Plugin]:
    """A device without a native configuration provider, each group object linked, whose
    parameters are shown as those of a plug-in."""
    mapping = plugin_params.mapping_for("M-0008_A-C030-21-AA50-O000A")
    monkeypatch.setattr(plugin_params, "mapping_for", lambda _app_id: mapping)
    server, project = _build(tmp_path)
    async with Client(server) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        added = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        link_all(project, added["node_id"])
        yield _Plugin(client, project, added["node_id"])


_needs_product = pytest.mark.skipif(
    not _FIXTURE.exists(), reason="knxprod fixture missing"
)


@_needs_product
async def test_a_plugin_parameter_names_the_links_as_a_parameter_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _plugin(tmp_path, monkeypatch) as site:
        before = links(site.project, site.node)
        expected = await _data(
            site.client,
            "project_set_parameter",
            node_id=site.node,
            parameter_ref_id=_COMBINE,
            value="1",
        )
        assert expected["lost_links"]
        assert site.project.undo() and links(site.project, site.node) == before

        result = await site.set(_COMBINE, "1")
        assert result["changed"]
        assert result["lost_links"] == expected["lost_links"]
        # A later change that takes no link does not name them again.
        delay = next(r for r, p in (await site.rows()).items() if _DELAY in p["label"])
        assert await site.set(delay, "5") == {
            "ref_id": delay,
            "value": "5",
            "changed": True,
        }


@_needs_product
async def test_a_row_of_the_manufacturers_data_names_no_links_of_an_earlier_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _plugin(tmp_path, monkeypatch) as site:
        # Its display settings are saved in data of the manufacturer, not as parameters.
        triton = plugin_params._load_mapping(
            str(plugin_params._MAPPINGS_DIR / "busch_jaeger_triton.json")
        )
        monkeypatch.setattr(plugin_params, "mapping_for", lambda _app_id: triton)
        await _data(
            site.client,
            "project_setup_triton_display",
            node_id=site.node,
            device_type="6136UP",
        )
        ref_id = next(r for r in await site.rows() if r.endswith(":line:1:data_type"))
        device = site.project.find_device_by_node_id(site.node)
        assert device is not None
        device.last_lost_links = [{"com_object_ref_id": "old"}]
        result = await site.set(ref_id, "eis1-switch")
        assert result["changed"] and "lost_links" not in result


@_needs_product
async def test_a_plugin_parameter_names_the_links_an_accepted_input_removes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A value still in a red field of the window is submitted again after every edit."""
    async with _plugin(tmp_path, monkeypatch) as site:
        before = {ref for ref, _, _ in links(site.project, site.node)}
        delay = next(r for r, p in (await site.rows()).items() if _DELAY in p["label"])
        device = site.project.find_device_by_node_id(site.node)
        assert device is not None
        device.param_inputs[_COMBINE] = "1"
        result = await site.set(delay, "5")
        gone = before - {ref for ref, _, _ in links(site.project, site.node)}
        assert gone
        assert {link["com_object_ref_id"] for link in result["lost_links"]} == gone
