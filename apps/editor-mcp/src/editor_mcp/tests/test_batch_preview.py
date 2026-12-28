"""The dry run of ``project_batch`` makes the operations on a copy of the project: it tells every
problem at once and what would change, and the open project stays as it is."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import gc
import tempfile
import time
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from editor_mcp.tools import batch
from xknxeditor.app import gira_gateway
from xknxeditor.app.plugins.backups import store
from xknxeditor.app.plugins.project.service import ProjectService

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_APP = "M-0008_A-7072-21-5CC3-O000A"
# "Debounce time" (a number) and "Function" of the first channel, and "Type of blind/shutter",
# which is only shown while the function is blind/shutter.
_DEBOUNCE = f"{_APP}_MD-1_M-100_MI-1_UP-35_R-137"
_FUNCTION = f"{_APP}_MD-1_M-100_MI-1_P-2_R-2"
_BLIND_TYPE = f"{_APP}_MD-1_M-100_MI-1_P-361_R-577"


@pytest.fixture(autouse=True)
def temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder of this test for temporary files, to see what is left behind."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@dataclass
class _Site:
    client: Client
    project: ProjectService
    path: Path
    node: int
    objects: list[str]

    async def preview(self, *operations: tuple[str, Any], **args: Any) -> Any:
        return await self.batch(*operations, dry_run=True, **args)

    async def batch(self, *operations: tuple[str, Any], **args: Any) -> Any:
        listed = [{"op": op, "params": params} for op, params in operations]
        return await _data(self.client, "project_batch", operations=listed, **args)

    def param(self, ref_id: str, value: str) -> tuple[str, dict[str, Any]]:
        params = {"node_id": self.node, "parameter_ref_id": ref_id, "value": value}
        return "set_parameter", params


@asynccontextmanager
async def _site(tmp_path: Path) -> AsyncGenerator[_Site]:
    """A device at 1.1.1 whose first objects are linked to 1/1/1 and 1/1/2."""
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        path = tmp_path / "p.xknx"
        await _data(client, "project_new", path=str(path))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name="Hall",
            )
        )["node_id"]
        listed = await _data(client, "project_list_com_objects", node_id=node)
        objects = [co["ref_id"] for co in listed["items"]]
        for number, ref_id in enumerate(objects[:2], start=1):
            address = f"1/1/{number}"
            await _data(
                client, "project_create_group_address", address=address, name="Light"
            )
            await _data(
                client,
                "project_link_com_object",
                node_id=node,
                com_object_ref_id=ref_id,
                group_address=address,
            )
        yield _Site(client, ctx.api.project, path, node, objects)


async def test_every_problem_is_told_at_once(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        link = {"com_object_ref_id": site.objects[0], "group_address": "9/0/1"}
        result = await site.preview(
            ("rename_device", {"device_address": "1.1.1", "name": "Kitchen"}),
            ("rename_device", {"device_address": "9.9.9", "name": "x"}),
            ("rename_group_address", {"group_address": "9/0/1", "name": "x"}),
            site.param(_DEBOUNCE, "99999"),
            site.param(_BLIND_TYPE, "1"),
            ("link_com_object", {"node_id": site.node, **link}),
            ("set_individual_address", {"node_id": site.node, "address": "99.1.1"}),
            ("create_group_address", {"address": "1/1/1"}),
            ("no_such_op", {}),
            ("rename_device", "Kitchen"),
        )
        assert result["valid"] is False
        issues = [row.get("issue", "") for row in result["results"]]
        assert [bool(issue) for issue in issues] == [False] + [True] * 9
        for issue, text in zip(
            issues[1:],
            (
                "9.9.9",
                "9/0/1",
                "outside 4..255",
                "to show it, set first",
                "9/0/1",
                "99.1.1",
                "already in use by 'Light'",
                "unknown op",
                "params must be an object",
            ),
            strict=True,
        ):
            assert text in issue
        # What the others would do is told all the same.
        ((device,),) = (result["changes"][key] for key in ("devices",))
        assert "Kitchen" in device["detail"]


async def test_the_open_project_stays_as_it_is(tmp_path: Path, temporary: Path) -> None:
    async with _site(tmp_path) as site:
        project = site.project
        await _data(site.client, "project_rename_device", node_id=site.node, name="X")
        await _data(site.client, "project_undo")
        project.set_multi_selection(site.node, [site.node])
        device = project.find_device_by_node_id(site.node)
        before = (project.project_revision, project.revision, project.state_key())
        history = await _data(site.client, "project_history")

        result = await site.preview(
            ("remove_device", {"node_id": site.node}),
            ("remove_group_address", {"group_address": "1/1/1"}),
        )
        assert result["valid"] is True
        assert result["project_revision"] == before[0]
        assert before == (
            project.project_revision,
            project.revision,
            project.state_key(),
        )
        assert await _data(site.client, "project_history") == history
        assert project.can_redo
        assert project.selected_node_ids == {site.node}
        assert project.find_device_by_node_id(site.node) is device
        # Neither of the two copies is left behind.
        gc.collect()
        assert list(temporary.glob("xknx_model_*")) == []


async def test_what_it_tells_is_what_applying_changes(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        operations = [
            ("rename_device", {"node_id": site.node, "name": "Kitchen"}),
            ("set_individual_address", {"node_id": site.node, "address": "1.1.7"}),
            site.param(_DEBOUNCE, "40"),
            # Hides an object with its link, and shows the parameter that is set next.
            site.param(_FUNCTION, "2"),
            site.param(_BLIND_TYPE, "1"),
            ("create_group_address", {"address": "1/1/3", "name": "New"}),
            ("rename_group_address", {"group_address": "1/1/3", "name": "Blind"}),
            (
                "link_com_object",
                {
                    "device_address": "1.1.7",
                    "com_object_ref_id": site.objects[2],
                    "group_address": "1/1/3",
                },
            ),
            ("set_group_address_dpt", {"group_address": "1/1/2", "dpt": "1.008"}),
            ("remove_group_address", {"group_address": "1/1/1"}),
            ("create_area", {"area_number": 5, "name": "Garden"}),
        ]
        earlier = tmp_path / "earlier.xknx"
        site.project.copy_to(earlier)
        preview = await site.preview(*operations)
        assert [row.get("issue") for row in preview["results"]] == [None] * 11

        applied = await site.batch(*operations)
        assert applied["applied"] is True
        compared = await _data(
            site.client, "project_compare_projects", path=str(earlier)
        )
        told = _reversed(preview["changes"])
        found = {
            section: [_plain(entry) for entry in entries]
            for section, entries in compared.items()
            if entries
        }
        # Each names the device by its address in the project that is open then.
        assert told["devices"][0].pop("key") == "1.1.1"
        assert found["devices"][0].pop("key") == "1.1.7"
        assert told == found


def _rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """In one order: each direction lists what only the other project has last."""
    return sorted(rows, key=lambda row: (row["label"], str(row)))


_KINDS = {"added": "removed", "removed": "added", "changed": "changed"}


def _reversed(changes: dict[str, Any]) -> dict[str, Any]:
    """``changes`` as the comparison of the later state with the earlier one tells them."""

    def row(item: dict[str, Any]) -> dict[str, Any]:
        names = {"before": "other", "after": "current"}
        names |= {f"{old}_text": f"{new}_text" for old, new in names.items()}
        out = {names.get(key, key): value for key, value in item.items()}
        return out | {"kind": _KINDS[item["kind"]]}

    def entry(item: dict[str, Any]) -> dict[str, Any]:
        out = {k: _rows(map(row, v)) for k, v in item.items() if isinstance(v, list)}
        return out | {"key": item["key"], "kind": _KINDS[item["kind"]]}

    return {
        section: [entry(e) for e in entries] for section, entries in changes.items()
    }


def _plain(entry: dict[str, Any]) -> dict[str, Any]:
    rows = {
        key: _rows({k: v for k, v in row.items() if k != "only_in"} for row in value)
        for key, value in entry.items()
        if isinstance(value, list)
    }
    return rows | {"key": entry["key"], "kind": entry["kind"]}


async def test_values_before_and_after(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        result = await site.preview(
            site.param(_DEBOUNCE, "40"), site.param(_FUNCTION, "2")
        )
        (device,) = result["changes"]["devices"]
        assert (device["key"], device["kind"]) == ("1.1.1", "changed")
        rows = {row["label"].strip(): row for row in device["parameters"]}
        debounce = next(row for label, row in rows.items() if "Debounce" in label)
        shown = await _data(
            site.client,
            "project_get_parameter",
            node_id=site.node,
            parameter_ref_id=_DEBOUNCE,
        )
        assert (debounce["before"], debounce["after"]) == (shown["value"], "40")
        function = next(
            row for label, row in rows.items() if label.endswith("Function")
        )
        assert (function["before"], function["after"]) != ("", "2")
        assert function["after"] == "2"
        # An enum's texts too, as the window shows them.
        assert function["after_text"] not in ("", "2")
        assert "only_in" not in device


async def test_lost_links_are_told_per_operation(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        first, second = (
            await site.preview(site.param(_DEBOUNCE, "40"), site.param(_FUNCTION, "2"))
        )["results"]
        assert first == {"index": 0, "op": "set_parameter", "valid": True}
        applied = await site.batch(site.param(_FUNCTION, "2"))
        lost = applied["results"][0]["result"]["lost_links"]
        assert lost and second["lost_links"] == lost


async def test_a_protected_project(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        site.project.set_project_password("secret")
        result = await site.preview(site.param(_DEBOUNCE, "40"))
        assert result["valid"] is True
        assert result["changes"]["devices"]


async def test_a_device_being_programmed(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        site.project.set_programming_guard(
            lambda node: "it is being programmed" if node in (None, site.node) else None
        )
        operation = site.param(_DEBOUNCE, "40")
        (row,) = (await site.preview(operation))["results"]
        applied = await site.batch(operation, atomic=False)
        assert (
            row["issue"] == applied["results"][0]["error"] == "it is being programmed"
        )


async def test_a_project_changed_meanwhile(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        stale = site.project.project_revision
        await _data(site.client, "project_rename_device", node_id=site.node, name="X")
        with pytest.raises(Exception, match="The project changed since"):
            await site.preview(
                site.param(_DEBOUNCE, "40"), expected_project_revision=stale
            )


async def test_a_preview_that_takes_too_long_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _site(tmp_path) as site:
        made: list[str] = []
        rename = ProjectService.set_device_text

        def slowly(self: ProjectService, node_id: int, **texts: Any) -> None:
            made.append(texts["name"])
            time.sleep(0.3)
            rename(self, node_id, **texts)

        operations = [
            ("rename_device", {"node_id": site.node, "name": str(n)}) for n in range(50)
        ]
        with monkeypatch.context() as patched:
            patched.setattr(ProjectService, "set_device_text", slowly)
            patched.setattr(batch, "_SLOW", 1.0)
            with pytest.raises(Exception, match="did not finish within 1 s"):
                await site.preview(*operations)
        # Not only told after all of them were made.
        assert len(made) < 10
        assert (await site.preview(*operations))["valid"] is True


async def test_an_address_another_operation_frees(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        elsewhere = await _data(
            site.client, "project_create_group_address", address="3/0/9"
        )
        ranges = (await _data(site.client, "project_list_group_ranges"))["items"]
        target = next(r["id"] for r in ranges if r["parent_id"] and "3/0" in str(r))
        assert elsewhere
        operations = [
            (
                "move_group_address",
                {"group_address": "1/1/2", "group_range_id": target},
            ),
            ("create_group_address", {"address": "1/1/2", "name": "New"}),
            # Refused for its datapoint type, so the address stays free.
            ("create_group_address", {"address": "4/0/1", "dpt": "garbage"}),
            ("create_group_address", {"address": "4/0/1"}),
            ("create_group_address", {"address": "4/0/1"}),
        ]
        preview = await site.preview(*operations)
        assert [r["valid"] for r in preview["results"]] == [
            True,
            True,
            False,
            True,
            False,
        ]
        assert preview["results"][4]["issue"] == (
            "group address 4/0/1 is already created by operation 3"
        )
        applied = await site.batch(*operations, atomic=False)
        assert [r["status"] == "ok" for r in applied["results"]] == [
            r["valid"] for r in preview["results"]
        ]


async def test_something_new_is_not_taken_for_what_was_removed(tmp_path: Path) -> None:
    """1/1/2 is the newest group address: SQLite would give its id to the next one."""
    async with _site(tmp_path) as site:
        result = await site.preview(
            ("remove_group_address", {"group_address": "1/1/2"}),
            ("create_group_address", {"address": "2/0/5", "name": "New"}),
            (
                "link_com_object",
                {
                    "node_id": site.node,
                    "com_object_ref_id": site.objects[1],
                    "group_address": "2/0/5",
                },
            ),
        )
        told = {(e["key"], e["kind"]) for e in result["changes"]["group_addresses"]}
        assert told == {("1/1/2", "removed"), ("2/0/5", "added")}
        (row,) = result["changes"]["devices"][0]["group_objects"]
        assert "1/1/2" in row["before"] and "2/0/5" in row["after"]


async def test_what_is_replaced_at_its_place(tmp_path: Path) -> None:
    """The new one is like the removed one in everything shown, and yet another one."""
    async with _site(tmp_path) as site:
        product = (await _data(site.client, "catalog_list_products"))["items"][0]
        operations = [
            ("remove_device", {"node_id": site.node}),
            (
                "add_device",
                {"product_ref_id": product["product_ref_id"], "name": "Hall"},
            ),
            ("create_group_address", {"address": "1/1/5", "name": "Spare"}),
            ("remove_group_address", {"group_address": "1/1/2"}),
            ("create_group_address", {"address": "1/1/2", "name": "Light"}),
        ]
        changes = (await site.preview(*operations))["changes"]
        assert sorted((e["key"], e["kind"]) for e in changes["devices"]) == [
            ("1.1.1", "added"),
            ("1.1.1", "removed"),
        ]
        assert sorted((e["key"], e["kind"]) for e in changes["group_addresses"]) == [
            ("1/1/2", "added"),
            ("1/1/2", "removed"),
            ("1/1/5", "added"),
        ]


async def test_the_comparison_is_stopped_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _site(tmp_path) as site:
        copied = await _data(
            site.client, "project_copy_device", node_id=site.node, count=2
        )
        compare = ProjectService._device_differences

        def slowly(self: ProjectService, *args: Any) -> Any:
            time.sleep(1.2)
            return compare(self, *args)

        monkeypatch.setattr(ProjectService, "_device_differences", slowly)
        monkeypatch.setattr(batch, "_SLOW", 1.0)
        with pytest.raises(Exception, match="did not finish within 1 s"):
            await site.preview(
                *(
                    (
                        "set_parameter",
                        {
                            "node_id": node,
                            "parameter_ref_id": _DEBOUNCE,
                            "value": "40",
                        },
                    )
                    for node in (site.node, *copied["node_ids"])
                )
            )


async def test_a_write_protected_project(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        operations = [site.param(_DEBOUNCE, "40"), ("no_such_op", {})]
        site.project.close()
        site.path.chmod(0o444)
        try:
            opened = await _data(site.client, "project_open", path=str(site.path))
            result = await site.preview(*operations)
        finally:
            site.path.chmod(0o644)
        assert opened["read_only"]
        first, second = result["results"]
        assert (first["valid"], first["issue"]) == (False, opened["read_only"])
        assert "unknown op" in second["issue"]
        assert (result["valid"], result["changes"]) == (False, {})


async def test_the_project_is_copied_beside_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A large one takes long to copy. An edit made meanwhile starts the preview over."""
    ctx_threads: list[bool] = []
    async with _site(tmp_path) as site:
        locked = site.project._io_lock
        copy_file = store.snapshot

        def copying(source: Path, dest: Path, progress: Any = None) -> None:
            # Another thread can take the lock: the window goes on.
            taken: list[bool] = []
            other = Thread(target=lambda: taken.append(_take(locked)))
            other.start()
            other.join()
            ctx_threads.extend(taken)
            copy_file(source, dest, progress)
            if len(ctx_threads) == 1:
                site.project.set_device_text(site.node, name="Edited meanwhile")

        monkeypatch.setattr(store, "snapshot", copying)
        result = await site.preview(
            ("rename_device", {"node_id": site.node, "name": "Kitchen"})
        )
        assert all(ctx_threads)
        assert result["project_revision"] == site.project.project_revision
        (device,) = result["changes"]["devices"]
        assert "'Edited meanwhile' -> 'Kitchen'" in device["detail"]


def _take(lock: Any) -> bool:
    if taken := lock.acquire(blocking=False):
        lock.release()
    return taken


async def test_what_was_copied_can_be_pasted_in_a_preview(tmp_path: Path) -> None:
    """The clipboard of the Gira gateways belongs to a session: the copy of the project gets it,
    and what is done there does not reach the open project's."""
    async with _site(tmp_path) as site:
        copied = gira_gateway.GiraGatewayClipboard(
            site.project.generation, "members", 1, 1, {1: "a"}, site.node, True
        )
        clipboards = gira_gateway._clipboards
        clipboards[site.project] = copied
        gira_gateway.set_name_decision(site.project, "all", True)
        copy = ProjectService(site.project.catalog)
        gira_gateway.capture_session(site.project)(copy)
        pasted = gira_gateway.clipboard(copy)
        assert pasted is not None and pasted.values == {1: "a"}
        assert gira_gateway.name_decisions(copy) == {"all": True}
        clipboards.pop(copy)
        assert gira_gateway.clipboard(site.project) is copied
