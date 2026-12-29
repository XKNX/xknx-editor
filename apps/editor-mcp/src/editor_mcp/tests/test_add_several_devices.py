"""Several devices added with one call and named with a running number."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from editor_mcp.tests.structure_support import _error, _needs_fixture
from xknxeditor.app.plugins.project.service import ProjectService

# pyright: reportPrivateUsage=false

pytestmark = _needs_fixture


class _Site(NamedTuple):
    client: Client[Any]
    project: ProjectService
    product: str

    async def batch(self, atomic: bool = True, **params: Any) -> dict[str, Any]:
        params = {"product_ref_id": self.product, **params}
        return await _data(
            self.client,
            "project_batch",
            operations=[{"op": "add_device", "params": params}],
            atomic=atomic,
        )

    def names(self) -> list[str]:
        devices = sorted(self.project.devices, key=lambda device: device.node_id)
        return [device.name for device in devices]


@asynccontextmanager
async def _site(tmp_path: Path) -> AsyncIterator[_Site]:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = (await _data(client, "catalog_list_products"))["items"]
        yield _Site(client, project, products[0]["product_ref_id"])


def _full_after(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, room: int
) -> None:
    """Only the first ``room`` addresses of a line are free."""
    free = project._svc.next_free_individual_address_for_segment

    def next_free(*args: Any, **kwargs: Any) -> int:
        number = free(*args, **kwargs)
        if number > room:
            raise ValueError("no free individual address on this line")
        return number

    monkeypatch.setattr(
        project._svc, "next_free_individual_address_for_segment", next_free
    )


async def test_the_tool_adds_and_names_them_in_one_step(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        steps = len(site.project.history())
        added = await _data(
            site.client,
            "project_add_device",
            product_ref_id=site.product,
            name="Lamp 08",
            count=3,
        )
        assert [item["name"] for item in added["items"]] == [
            "Lamp 08",
            "Lamp 09",
            "Lamp 10",
        ]
        assert [item["node_id"] for item in added["items"]] == added["node_ids"]
        assert added["count"] == 3
        assert site.names() == ["Lamp 08", "Lamp 09", "Lamp 10"]
        assert len(site.project.history()) == steps + 1
        await _data(site.client, "project_undo")
        assert site.names() == []


async def test_the_batch_adds_and_names_them(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        steps = len(site.project.history())
        (result,) = (await site.batch(name="Push Button", count=2))["results"]
        assert result["status"] == "ok"
        nodes = result["result"]["node_ids"]
        assert result["result"]["node_id"] == nodes[0] and len(nodes) == 2
        assert site.names() == ["Push Button 1", "Push Button 2"]
        assert len(site.project.history()) == steps + 1


async def test_one_device_gets_the_name_as_it_is(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        (result,) = (await site.batch(name="Lamp 08", count=1))["results"]
        assert "node_ids" not in result["result"]
        added = await _data(
            site.client, "project_add_device", product_ref_id=site.product, name="Hall"
        )
        assert added["name"] == "Hall" and "node_ids" not in added
        assert site.names() == ["Lamp 08", "Hall"]


@pytest.mark.parametrize(
    ("params", "issue"),
    [
        ({"count": 0}, "count must be 1 to 100"),
        ({"count": 101}, "count must be 1 to 100"),
        ({"count": 2, "name": "x" * 254}, "too long with its number"),
    ],
)
async def test_what_no_project_can_get_is_refused(
    tmp_path: Path, params: dict[str, Any], issue: str
) -> None:
    async with _site(tmp_path) as site:
        await _error(
            site.client,
            "project_add_device",
            issue,
            product_ref_id=site.product,
            **params,
        )
        (result,) = (await site.batch(**params))["results"]
        assert issue in result["error"]
        assert site.names() == []


@pytest.mark.parametrize("count", ["2", None, True, 1.5])
async def test_the_batch_takes_a_whole_number_only(
    tmp_path: Path, count: object
) -> None:
    async with _site(tmp_path) as site:
        (result,) = (await site.batch(count=count))["results"]
        assert result["error"] == "count must be a whole number"


async def test_all_are_added_or_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _site(tmp_path) as site:
        _full_after(site.project, monkeypatch, 2)
        steps = len(site.project.history())
        issue = "only 2 of 3 devices can be added: the line has no free"
        await _error(
            site.client,
            "project_add_device",
            issue,
            product_ref_id=site.product,
            count=3,
        )
        # Also when the batch keeps what other operations did.
        (result,) = (await site.batch(atomic=False, count=3))["results"]
        assert issue in result["error"]
        assert (site.names(), len(site.project.history())) == ([], steps)
