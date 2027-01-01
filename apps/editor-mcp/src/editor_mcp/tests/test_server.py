"""End-to-end tests for the embedded MCP server against the live GUI services (headless).

FastMCP's in-memory client drives the editor runtime. Tools run inline through a synchronous
``run_on_ui``. Bus tests use stubs and need no gateway.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import call, patch

import pytest
from fastmcp import Client
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import (
    DeviceDescriptorRead,
    GroupValueRead,
    GroupValueResponse,
    GroupValueWrite,
)

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import (
    _FIXTURE,
    T,
    _build,
    _build_ctx,
    _data,
    _hold_project_lock,
    _ids,
    _schemas,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.monitor.address_filter import (
    AddressFilter,
    AddressFilters,
    AddressKind,
)
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.tests.doc_links_support import (
    character_ranges,
    one_long_character,
    pdf_with_character_map,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_extension import (
    ApplicationProgramStaticExtension,
)


def test_connection_uses_the_mcp_keyring(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    key = bytes(range(16))
    with patch.object(ctx.keyring, "backbone_key", return_value=key):
        assert ctx.api.connection.secure_backbone() == (key, 2000)


async def test_server_without_imgui(tmp_path: Path) -> None:
    """A fresh interpreter must register the same tools and serve reads and edits without ImGui."""
    code = (
        "import asyncio, sys\n"
        "sys.modules['imgui_bundle'] = None\n"
        "from editor_mcp.tests.server_support import _headless_server\n"
        "asyncio.run(_headless_server())"
    )
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, check=True, timeout=120)
    headless = json.loads((tmp_path / "tools.json").read_text(encoding="utf-8"))
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        assert headless == await _schemas(client)


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_full_edit_flow(tmp_path: Path) -> None:
    from xknxeditor.app import __version__, build_info, feedback

    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        # New project.
        assert (await _data(client, "project_new", path=str(tmp_path / "p.xknx")))[
            "open"
        ] is True

        # Import a product into the catalog and find it (list tools return {items, count}).
        added = await _data(client, "catalog_import_product", path=str(_FIXTURE))
        assert added["added_refs"]
        products = await _data(client, "catalog_list_products")
        assert products["count"] >= 1
        product_ref = products["items"][0]["product_ref_id"]

        # Add the device (returns the created device), then list its com-objects.
        device = await _data(client, "project_add_device", product_ref_id=product_ref)
        node_id = device["node_id"]
        assert isinstance(node_id, int)
        # Device dicts carry the (editable) description, in both the list and the single view.
        listed = await _data(client, "project_list_devices")
        assert all("description" in d for d in listed["items"])
        assert "description" in (
            await _data(client, "project_get_device", node_id=node_id)
        )
        com_objects = (
            await _data(client, "project_list_com_objects", node_id=node_id)
        )["items"]
        assert com_objects
        linkable = next(co for co in com_objects if co["linkable"])
        ref_id, db_id = linkable["ref_id"], linkable["db_id"]

        # Parameters are introspectable (ref_id + allowed values), enabling project_set_parameter.
        params = await _data(client, "project_list_parameters", node_id=node_id)
        assert "count" in params and isinstance(params["items"], list)

        # The nested parameter tree exposes the same parameters under their group headings.
        tree = await _data(client, "project_parameter_tree", node_id=node_id)

        def _params_in(nodes: list[dict[str, Any]]) -> int:
            n = 0
            for nd in nodes:
                if nd.get("kind") == "parameter":
                    n += 1
                n += _params_in(nd.get("children", []))
            return n

        assert _params_in(tree["items"]) == params["count"]

        # Batch: create a GA and link the com-object atomically in one call.
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "create_group_address",
                    "params": {"address": "1/1/1", "name": "Test"},
                },
            ],
        )
        assert batch["applied"] is True and batch["ok"] == 1
        ga_id = batch["results"][0]["result"]["group_address_id"]

        link = await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=ref_id,
            group_address_id=ga_id,
        )
        assert isinstance(link["link_id"], int)
        assert link["com_object_db_id"] == db_id

        # The link shows up in the GA's assignments, resolved to its device.
        assignments = (
            await _data(client, "project_get_ga_assignments", group_address_id=ga_id)
        )["items"]
        assert any(a["com_object_db_id"] == db_id for a in assignments)
        assert any(a["node_id"] == node_id for a in assignments)

        # ...and the reverse lookup (com-object -> group addresses) finds the same GA.
        links = (
            await _data(
                client,
                "project_get_com_object_links",
                node_id=node_id,
                com_object_ref_id=ref_id,
            )
        )["items"]
        assert any(link_["group_address_id"] == ga_id for link_ in links)

        # Why the group address is in the clear: its device is commissioned in the clear.
        security = await _data(
            client, "project_get_group_address_security", group_address="1/1/1"
        )
        assert security["id"] == ga_id and security["address"] == "1/1/1"
        assert security["security"] == security["effective_security"] == "Auto"
        assert security["secured"] is False and security["state"] == "plain"
        [linked] = security["group_objects"]
        assert linked["com_object_db_id"] == db_id and linked["node_id"] == node_id
        assert linked["com_object_name"] and linked["device_secure"] is False
        assert {d["state"] for d in security["domains"]} <= {"plain"}
        assert security["bus_interfaces"] == []

        # Undo removes the link.
        assert (await _data(client, "project_undo"))["undone"] is True
        assignments = (
            await _data(client, "project_get_ga_assignments", group_address_id=ga_id)
        )["items"]
        assert not any(a["com_object_db_id"] == db_id for a in assignments)

        # status aggregates editor + project + capabilities.
        st = await _data(client, "status")
        assert st["project"]["open"] is True
        assert "FULL" in st["capabilities"]["download_scopes"]
        assert st["editor"] == {
            "version": __version__,
            "commit": build_info.commit(),
            "installation": feedback.installation(),
            "operating_system": feedback.operating_system(),
        }

        # The Feedback menu's links, for the user to open.
        links = await _data(client, "feedback_links")
        assert links["bug_report_url"] == feedback.bug_report_url()
        assert links["feature_request_url"] == feedback.feature_request_url()
        assert links["issues_url"] == feedback.ISSUES_URL
        assert links["version"] == __version__
        assert links["environment"] == feedback.environment()

        # Export to a .knxproj archive.
        dest = tmp_path / "out.knxproj"
        assert (await _data(client, "project_export_knxproj", dest=str(dest)))[
            "status"
        ] == "exported"
        assert dest.exists()


def _kinds(nodes: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for nd in nodes:
        out.add(nd.get("kind"))
        out |= _kinds(nd.get("children", []))
    return out


def _params_in(nodes: list[dict[str, Any]]) -> int:
    n = 0
    for nd in nodes:
        if nd.get("kind") == "parameter":
            n += 1
        n += _params_in(nd.get("children", []))
    return n


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_parameter_tree_outline_and_subtree(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        # Small device (well under the auto-outline threshold): the plain call returns the full tree.
        full = await _data(client, "project_parameter_tree", node_id=node_id)
        assert full["outline"] is False
        assert "parameter_count" not in full
        assert "parameter" in _kinds(full["items"])

        # outline=True: containers only, each with subtree counts, no parameter/com-object leaves.
        outline = await _data(
            client, "project_parameter_tree", node_id=node_id, outline=True
        )
        assert outline["outline"] is True
        assert _kinds(outline["items"]) <= {"tab", "block"}
        assert all(
            {"parameter_count", "com_object_count"} <= nd.keys()
            for nd in outline["items"]
        )

        # A container id from the outline scopes the read to just that subtree. Scoped reads need
        # tree_token from the same response — without it the server refuses rather than guessing.
        ids = _ids(outline["items"])
        assert ids, "outline should expose at least one container id"
        with pytest.raises(Exception, match="requires tree_token"):
            await _data(
                client,
                "project_parameter_tree",
                node_id=node_id,
                subtree_id=ids[0],
            )
        sub = await _data(
            client,
            "project_parameter_tree",
            node_id=node_id,
            subtree_id=ids[0],
            tree_token=outline["tree_token"],
        )
        assert 0 < _params_in(sub["items"]) <= _params_in(full["items"])

        # An unknown id is a clear error, not an empty result.
        with pytest.raises(Exception, match="no tab/block at id"):
            await _data(
                client,
                "project_parameter_tree",
                node_id=node_id,
                subtree_id="nope",
                tree_token=outline["tree_token"],
            )

        # list_parameters search filters by label and shown value.
        allp = await _data(client, "project_list_parameters", node_id=node_id)
        label = next((p["label"] for p in allp["items"] if p.get("label")), "")
        needle = label[: max(3, len(label) // 2)]
        filtered = await _data(
            client, "project_list_parameters", node_id=node_id, search=needle
        )
        assert 0 < filtered["count"] <= allp["count"]
        assert all(
            needle.casefold()
            in f"{p['label']}\n{p.get('value_label', p['value'])}".casefold()
            for p in filtered["items"]
        )


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_set_parameter_result_and_no_silent_retry(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        params = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        enums = [
            p
            for p in params
            if p.get("widget", {}).get("type") == "enum"
            and p.get("access") == "READ_WRITE"
        ]
        if not enums:
            pytest.skip("fixture has no enum parameter to exercise reject/accept")
        a = enums[0]

        # A successful set returns a verified read-back, not just the requested value.
        res = await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=a["ref_id"],
            value=a["value"],
        )
        assert res["ref_id"] == a["ref_id"]
        assert res["requested"] == a["value"]
        assert res["active"] is True
        assert res["value"] == a["value"]

        # A rejected set raises and must NOT take effect — not now, and not via a later retry.
        # (The exact message is type-dependent; assert only that it raises with some reason.)
        with pytest.raises(Exception, match=r".+"):
            await _data(
                client,
                "project_set_parameter",
                node_id=node_id,
                parameter_ref_id=a["ref_id"],
                value="____invalid_choice____",
            )
        after_reject = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=a["ref_id"],
        )
        assert after_reject["value"] == a["value"]

        # A later successful set of ANY parameter does not resurrect the rejected value.
        other = next((p for p in enums[1:]), a)
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=other["ref_id"],
            value=other["value"],
        )
        again = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=a["ref_id"],
        )
        assert again["value"] == a["value"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_find_potential_com_objects(tmp_path: Path) -> None:
    """find_potential_com_objects lists the application's declared objects (static catalogue) with
    the documented fields."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        res = await _data(client, "find_potential_com_objects", node_id=node_id)
        assert res["count"] >= 1
        for it in res["items"]:
            assert {
                "ref_id",
                "number",
                "name",
                "function_text",
                "dpt",
                "object_size",
            } <= it.keys()
            assert isinstance(it["dpt"], list)
            assert isinstance(it["number"], int)


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_resolve_parameter_by_label(tmp_path: Path) -> None:
    """project_resolve_parameter maps a human label to a ref_id, errors on an ambiguous or unknown
    label (never guesses), and resolves an enum value_label to its raw value."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        items = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        by_label: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            if it.get("label"):
                by_label.setdefault(it["label"], []).append(it)
        unique = next((v[0] for v in by_label.values() if len(v) == 1), None)
        assert unique is not None, (
            "fixture should have at least one uniquely-labelled parameter"
        )

        # A unique label resolves to exactly that parameter.
        res = await _data(
            client, "project_resolve_parameter", node_id=node_id, label=unique["label"]
        )
        assert res["ref_id"] == unique["ref_id"]

        # An unknown label is an error, not a guess.
        with pytest.raises(Exception, match="no active parameter labelled"):
            await _data(
                client,
                "project_resolve_parameter",
                node_id=node_id,
                label="___does_not_exist___",
            )

        # A label repeated across module instances is ambiguous without a scope.
        ambiguous = next((lbl for lbl, v in by_label.items() if len(v) > 1), None)
        if ambiguous is not None:
            with pytest.raises(Exception, match="ambiguous"):
                await _data(
                    client,
                    "project_resolve_parameter",
                    node_id=node_id,
                    label=ambiguous,
                )

        # value_label of an enum resolves to the raw value.
        enum_item = next(
            (
                it
                for it in items
                if it.get("widget", {}).get("type") == "enum"
                and it.get("value_label")
                and len(by_label[it["label"]]) == 1
            ),
            None,
        )
        if enum_item is not None:
            res2 = await _data(
                client,
                "project_resolve_parameter",
                node_id=node_id,
                label=enum_item["label"],
                value_label=enum_item["value_label"],
            )
            assert res2["resolved_value"] == enum_item["value"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_set_parameter_requires_editable_target(tmp_path: Path) -> None:
    """A write targets a VISIBLE and user-editable parameter (Access.READ_WRITE). An Access.READ
    parameter is read-only in the GUI; MCP must mirror that and reject the write at both entry
    points (standalone and batch). Codex-identified correctness gap: the old presence-only check
    accepted READ, and the batch path had no check at all."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        params = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        read_only = next((p for p in params if p.get("access") == "READ"), None)
        writable = next((p for p in params if p.get("access") == "READ_WRITE"), None)
        assert read_only and writable, (
            "fixture should expose both READ and READ_WRITE parameters"
        )

        # READ is rejected by the standalone setter with a clear message.
        with pytest.raises(Exception, match="not user-editable"):
            await _data(
                client,
                "project_set_parameter",
                node_id=node_id,
                parameter_ref_id=read_only["ref_id"],
                value=str(read_only.get("value") or "0"),
            )
        # The read-only value is unchanged.
        after = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=read_only["ref_id"],
        )
        assert after["value"] == read_only["value"]

        # The same ref via the batch path is also rejected now, with full rollback.
        bad = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_parameter",
                    "params": {
                        "node_id": node_id,
                        "parameter_ref_id": read_only["ref_id"],
                        "value": str(read_only.get("value") or "0"),
                    },
                }
            ],
        )
        assert bad["failed"] == 1
        assert "not user-editable" in bad["results"][0]["error"]

        # A READ_WRITE parameter still works (regression check).
        ok = await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=writable["ref_id"],
            value=str(writable["value"]),
        )
        assert ok["active"] is True

        # An unknown ref is rejected with the "not visible" message.
        with pytest.raises(Exception, match="not visible on device"):
            await _data(
                client,
                "project_set_parameter",
                node_id=node_id,
                parameter_ref_id="M-0008_A-7072-21-5CC3-O000A_P-99999_R-99999",
                value="0",
            )


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_tools_accept_device_address_and_group_address_strings(
    tmp_path: Path,
) -> None:
    """Device-scoped tools accept device_address (e.g. "1.1.1") instead of node_id, and
    project_link_com_object + the batch GA ops accept group_address (e.g. "0/0/1") instead of
    group_address_id. Saves two round-trips (list_devices + list_group_addresses) per call. Exactly
    one of each pair must be given; neither / both / unknown raises clearly."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]
        addr = (await _data(client, "project_get_device", node_id=node_id))[
            "individual_address"
        ]
        assert addr, "a fresh device should have a configured individual address"

        # 1) project_get_device, project_list_com_objects, project_list_parameters accept the str.
        by_addr = await _data(client, "project_get_device", device_address=addr)
        assert by_addr["node_id"] == node_id
        by_addr_cos = await _data(
            client, "project_list_com_objects", device_address=addr
        )
        by_id_cos = await _data(client, "project_list_com_objects", node_id=node_id)
        assert by_addr_cos["count"] == by_id_cos["count"]
        by_addr_params = await _data(
            client, "project_list_parameters", device_address=addr
        )
        assert by_addr_params["count"] > 0

        # 2) Neither / both forms raise.
        with pytest.raises(Exception, match="exactly one"):
            await _data(client, "project_get_device")
        with pytest.raises(Exception, match="exactly one"):
            await _data(
                client, "project_get_device", node_id=node_id, device_address=addr
            )
        with pytest.raises(Exception, match="no device with individual_address"):
            await _data(client, "project_get_device", device_address="99.99.99")

        # 3) project_link_com_object accepts BOTH device_address and group_address.
        co = next(co for co in by_id_cos["items"] if co["linkable"])
        ga_addr = "0/0/9"
        g_id = (await _data(client, "project_create_group_address", address=ga_addr))[
            "group_address_id"
        ]
        linked = await _data(
            client,
            "project_link_com_object",
            device_address=addr,
            com_object_ref_id=co["ref_id"],
            group_address=ga_addr,
            is_sending=True,
        )
        assert linked["already_linked"] is False
        assert linked["group_address_id"] == g_id
        # Idempotency via the string form.
        again = await _data(
            client,
            "project_link_com_object",
            device_address=addr,
            com_object_ref_id=co["ref_id"],
            group_address=ga_addr,
        )
        assert again["already_linked"] is True

        # 4) batch set_parameter + link_com_object accept the string forms too.
        enum_param = next(
            (
                p
                for p in by_addr_params["items"]
                if p.get("widget", {}).get("type") == "enum"
                and p.get("value") is not None
            ),
            None,
        )
        if enum_param is not None:
            res = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "set_parameter",
                        "params": {
                            "device_address": addr,
                            "parameter_ref_id": enum_param["ref_id"],
                            "value": enum_param["value"],
                        },
                    }
                ],
            )
            assert res["ok"] == 1 and res["results"][0]["result"]["node_id"] == node_id

        # 5) Unknown GA by string raises on link.
        with pytest.raises(Exception, match="no group address"):
            await _data(
                client,
                "project_link_com_object",
                node_id=node_id,
                com_object_ref_id=co["ref_id"],
                group_address="99/9/999",
            )


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_tree_token_detects_stale_scope(tmp_path: Path) -> None:
    """A scoped resolve/write refuses a tree_token that no longer matches the device structure, so
    a path that silently points to a different container after a structural change cannot retarget
    the write. Codex's finding: index paths are positional and survive a reshape with a different
    meaning; the token guards against that."""
    # A parameter whose value change reshapes the tree in Gira: toggling it activates/deactivates
    # 29 downstream params in the same module instance, re-indexing the siblings.
    parent = "M-0008_A-7072-21-5CC3-O000A_MD-1_M-200_MI-1_P-149_R-142"
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        outline = await _data(
            client, "project_parameter_tree", node_id=node_id, outline=True
        )
        token_a = outline["tree_token"]
        ids = _ids(outline["items"])
        assert ids
        sid = ids[-1]

        # Reshape the tree: changing the parent's value adds / removes active sub-parameters.
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=parent,
            value="3",
        )
        outline_b = await _data(
            client, "project_parameter_tree", node_id=node_id, outline=True
        )
        token_b = outline_b["tree_token"]
        assert token_a != token_b, "a reshape must change the tree_token"

        # The stale token on the SAME subtree_id is rejected by every scoped entry.
        with pytest.raises(Exception, match="stale tree_token"):
            await _data(
                client,
                "project_parameter_tree",
                node_id=node_id,
                subtree_id=sid,
                tree_token=token_a,
            )
        with pytest.raises(Exception, match="stale tree_token"):
            await _data(
                client,
                "project_resolve_parameter",
                node_id=node_id,
                label="whatever",
                subtree_id=sid,
                tree_token=token_a,
            )
        bad = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_parameter",
                    "params": {
                        "node_id": node_id,
                        "label": "whatever",
                        "subtree_id": sid,
                        "tree_token": token_a,
                        "value": "0",
                    },
                }
            ],
        )
        assert bad["failed"] == 1
        assert "stale tree_token" in bad["results"][0]["error"]

        # A scoped call WITHOUT a token is also refused — the server never falls back to a bare path.
        with pytest.raises(Exception, match="requires tree_token"):
            await _data(
                client,
                "project_resolve_parameter",
                node_id=node_id,
                label="whatever",
                subtree_id=sid,
            )


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_tree_token_survives_ordinary_edit(tmp_path: Path) -> None:
    """Ordinary (non-structural) value changes keep the mapping intact, so the tree_token stays
    valid — otherwise every edit would force a re-read."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        outline = await _data(
            client, "project_parameter_tree", node_id=node_id, outline=True
        )
        token = outline["tree_token"]
        # Pick a parameter whose set does NOT reshape the tree (its own ref_id stays active).
        params = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        stable = next(
            (
                p
                for p in params
                if p.get("widget", {}).get("type") == "number"
                and p.get("value") is not None
            ),
            params[0],
        )
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=stable["ref_id"],
            value=stable["value"],
        )
        again = await _data(
            client, "project_parameter_tree", node_id=node_id, outline=True
        )
        assert again["tree_token"] == token


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_tree_token_is_per_device(tmp_path: Path) -> None:
    """A tree_token from one device does not pass the check on another device, even for the same
    path, because the device node_id goes into the fingerprint."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        a = (await _data(client, "project_add_device", product_ref_id=product_ref))[
            "node_id"
        ]
        b = (await _data(client, "project_add_device", product_ref_id=product_ref))[
            "node_id"
        ]
        o_a = await _data(client, "project_parameter_tree", node_id=a, outline=True)
        with pytest.raises(Exception, match="stale tree_token"):
            await _data(
                client,
                "project_parameter_tree",
                node_id=b,
                subtree_id=_ids(o_a["items"])[0],
                tree_token=o_a["tree_token"],
            )


@pytest.mark.parametrize("existing_redo", [False, True])
async def test_failed_atomic_batch_restores_history(
    tmp_path: Path, existing_redo: bool
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "project_create_group_address", address="1/1/1")
        if existing_redo:
            await _data(client, "project_create_group_address", address="1/1/2")
            await _data(client, "project_create_group_address", address="1/1/3")
            assert (await _data(client, "project_undo"))["undone"]
            assert (await _data(client, "project_undo"))["undone"]
        history_before = await _data(client, "project_history")

        result = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "create_group_address", "params": {"address": address}}
                for address in ("1/2/1", "1/2/2", "invalid address", "1/2/3")
            ],
        )

        assert result["rolled_back"] and not result["applied"]
        assert [r["status"] for r in result["results"]] == [
            "ok",
            "ok",
            "error",
            "skipped",
        ]
        assert {ga.address for ga in project.group_addresses} == {"1/1/1"}
        assert await _data(client, "project_history") == history_before
        if existing_redo:
            assert (await _data(client, "project_redo"))["redone"]
            assert {ga.address for ga in project.group_addresses} == {"1/1/1", "1/1/2"}
            assert (await _data(client, "project_redo"))["redone"]
            assert {ga.address for ga in project.group_addresses} == {
                "1/1/1",
                "1/1/2",
                "1/1/3",
            }
        assert not (await _data(client, "project_redo"))["redone"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_failed_atomic_batch_restores_both_device_names(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        original_names: dict[int, str] = {}
        for name in ("Kitchen", "Hall"):
            device = await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name=name,
            )
            original_names[device["node_id"]] = name

        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "rename_device",
                    "params": {"node_id": node_id, "name": f"{name} new"},
                }
                for node_id, name in original_names.items()
            ]
            + [{"op": "rename_device"}],
        )

        assert result["rolled_back"] and result["ok"] == 2 and result["failed"] == 1
        devices = (await _data(client, "project_list_devices"))["items"]
        assert {
            device["node_id"]: device["name"] for device in devices
        } == original_names


async def test_atomic_batch_reports_a_failed_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    monkeypatch.setattr(project, "undo", lambda: False)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        with pytest.raises(Exception, match="Could not roll back project edits"):
            await _data(
                client,
                "project_batch",
                operations=[
                    {"op": "create_group_address", "params": {"address": "1/1/1"}},
                    {"op": "create_group_address", "params": {"address": "invalid"}},
                ],
            )


@pytest.mark.parametrize("atomic", [False, True])
async def test_applied_batch_keeps_separate_undo_steps(
    tmp_path: Path, atomic: bool
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        operations = [
            {"op": "create_group_address", "params": {"address": "1/1/1"}},
            {"op": "create_group_address", "params": {"address": "1/1/2"}},
        ]
        if not atomic:
            operations.insert(
                1, {"op": "create_group_address", "params": {"address": "invalid"}}
            )

        dry_run = await _data(
            client, "project_batch", operations=operations, atomic=atomic, dry_run=True
        )
        # The dry run reports the invalid address, as the apply does.
        assert dry_run["project_revision"] == project.project_revision
        assert dry_run["valid"] is atomic
        assert [r["valid"] for r in dry_run["results"]] == [
            op["params"]["address"] != "invalid" for op in operations
        ]
        assert not project.group_addresses

        result = await _data(
            client, "project_batch", operations=operations, atomic=atomic
        )
        assert result["applied"] and not result["rolled_back"]
        assert (
            result["project_revision"]
            == project.project_revision
            != dry_run["project_revision"]
        )
        assert result["ok"] == 2 and result["failed"] == (0 if atomic else 1)
        assert {ga.address for ga in project.group_addresses} == {"1/1/1", "1/1/2"}
        assert (await _data(client, "project_undo"))["undone"]
        assert {ga.address for ga in project.group_addresses} == {"1/1/1"}
        assert (await _data(client, "project_undo"))["undone"]
        assert not project.group_addresses


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_batch_activates_child_in_order(tmp_path: Path) -> None:
    """A batch whose earlier op activates a parameter a later op then sets: the batch applies ops
    sequentially, so the child is active in time and an ordered parent->child batch succeeds, while
    the reverse order fails and rolls back. Pins the dependency issue to edit ORDER (and the child's
    ref only materialising after the switch), not to missing deferred validation."""
    parent = "M-0008_A-7072-21-5CC3-O000A_MD-1_M-200_MI-1_P-135_R-136"
    child = "M-0008_A-7072-21-5CC3-O000A_MD-1_M-200_MI-1_UP-168_R-236"
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        def _set(ref: str, value: str) -> Any:
            return _data(
                client,
                "project_set_parameter",
                node_id=node_id,
                parameter_ref_id=ref,
                value=value,
            )

        # Learn a valid child value by briefly switching the parent on, then revert.
        await _set(parent, "1")
        cval = (
            await _data(
                client, "project_get_parameter", node_id=node_id, parameter_ref_id=child
            )
        )["value"]
        await _set(parent, "0")

        # With the parent off the child is inactive: a direct set is rejected (the single tool
        # reports it as an unknown parameter since it is absent from the UI).
        with pytest.raises(Exception, match=r"not visible on device|not active"):
            await _set(child, cval)

        def _batch(order: list[tuple[str, str]]) -> Any:
            return _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "set_parameter",
                        "params": {
                            "node_id": node_id,
                            "parameter_ref_id": ref,
                            "value": val,
                        },
                    }
                    for ref, val in order
                ],
            )

        # Ordered parent->child: the switch op activates the child before its op runs.
        ok = await _batch([(parent, "1"), (child, cval)])
        assert ok["ok"] == 2 and ok["failed"] == 0 and not ok["rolled_back"]

        # Reverse order child->parent: the child op runs while still inactive -> fail + rollback.
        await _set(parent, "0")
        bad = await _batch([(child, cval), (parent, "1")])
        assert bad["failed"] >= 1 and bad["rolled_back"] is True
        assert bad["results"][0]["status"] == "error"


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_batch_resolves_child_by_label_at_apply_time(tmp_path: Path) -> None:
    """A batch op addressed by label is resolved AT ITS TURN: an earlier op switches a parent on,
    then a later op names the child by its (now unique, active) label and resolves it — which a plain
    ref cannot express because the child's ref is not active up front. This closes the parent->child
    dependency the tester hit."""
    parent = "M-0008_A-7072-21-5CC3-O000A_MD-1_M-200_MI-1_P-135_R-136"
    child = "M-0008_A-7072-21-5CC3-O000A_MD-1_M-200_MI-1_UP-168_R-236"
    child_label = "At the beginning of the disabling function"
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        # Parent off: the child is inactive, so its label resolves to nothing.
        with pytest.raises(Exception, match="no active parameter labelled"):
            await _data(
                client, "project_resolve_parameter", node_id=node_id, label=child_label
            )

        # Batch: switch the parent on by ref, then set the child BY LABEL (resolved at its turn).
        res = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_parameter",
                    "params": {
                        "node_id": node_id,
                        "parameter_ref_id": parent,
                        "value": "1",
                    },
                },
                {
                    "op": "set_parameter",
                    "params": {
                        "node_id": node_id,
                        "label": child_label,
                        "value": "0",
                    },
                },
            ],
        )
        assert res["ok"] == 2 and res["failed"] == 0 and not res["rolled_back"]
        assert res["results"][1]["result"]["ref_id"] == child


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_link_feedback_dedup_dpt_and_sending(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]
        cos = (await _data(client, "project_list_com_objects", node_id=node_id))[
            "items"
        ]
        co = next(c for c in cos if c["linkable"])
        co_dpt = co.get("dpt")

        g1 = (await _data(client, "project_create_group_address"))["group_address_id"]

        # First link: created, not a duplicate.
        r1 = await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            group_address_id=g1,
            is_sending=True,
        )
        assert r1["already_linked"] is False

        # Re-linking the same pair is idempotent: same link, no duplicate row.
        r2 = await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            group_address_id=g1,
            is_sending=False,
        )
        assert r2["already_linked"] is True
        assert r2["link_id"] == r1["link_id"]
        assert r2["is_sending"] is True
        links = await _data(
            client,
            "project_get_com_object_links",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
        )
        assert links["count"] == 1

        # A second GA with a deliberately different DPT, linked sending: the result surfaces the
        # DPT mismatch, and the new link takes over sending from g1.
        g2 = (await _data(client, "project_create_group_address"))["group_address_id"]
        other_dpt = "5.001" if (co_dpt or "").startswith("1") else "1.001"
        await _data(
            client, "project_set_group_address_dpt", group_address_id=g2, dpt=other_dpt
        )
        r3 = await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            group_address_id=g2,
            is_sending=True,
        )
        assert r3["already_linked"] is False
        if co_dpt:
            assert r3["dpt_mismatch"]["group_address"] == other_dpt
        assert r3["replaced_sending_group_address_ids"] == [g1]
        assert {
            link.group_address_id
            for link in _project.get_links_for_com_object(co["db_id"])
            if link.is_sending
        } == {g2}


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_an_objects_first_link_sends_unless_told_otherwise(
    tmp_path: Path,
) -> None:
    """A linked group object always sends on exactly one of its group addresses: its first link
    sends, also with is_sending false; a later one sends only with is_sending true, in place of
    the current one. The batch op does the same."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product_ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]
        cos = (await _data(client, "project_list_com_objects", node_id=node_id))[
            "items"
        ]
        first, second = [c for c in cos if c["linkable"]][:2]
        gas = [
            (await _data(client, "project_create_group_address"))["group_address_id"]
            for _ in range(4)
        ]

        async def link(co: dict[str, Any], ga: int, **extra: Any) -> bool:
            result = await _data(
                client,
                "project_link_com_object",
                node_id=node_id,
                com_object_ref_id=co["ref_id"],
                group_address_id=ga,
                **extra,
            )
            return bool(result["is_sending"])

        assert await link(first, gas[0], is_sending=False) is True
        assert await link(first, gas[1]) is False
        assert await link(first, gas[2], is_sending=True) is True
        senders = [
            link.group_address_id
            for link in _project.get_links_for_com_object(first["db_id"])
            if link.is_sending
        ]
        assert senders == [gas[2]]
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "link_com_object",
                    "params": {
                        "node_id": node_id,
                        "com_object_ref_id": second["ref_id"],
                        "group_address_id": gas[3],
                        "is_sending": False,
                    },
                }
            ],
        )
        assert batch["results"][0]["result"]["is_sending"] is True


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_project_tools_require_open_project(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        status = await _data(client, "project_status")
        assert status["open"] is False
        with pytest.raises(Exception, match="no project is open"):
            await client.call_tool("project_add_device", {"product_ref_id": "x"})


async def test_an_untitled_project_is_told_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A client can tell that the user has not chosen a file yet; leaving the project asks nothing,
    so no call waits for an answer, and its file stays."""
    monkeypatch.setattr(
        "xknxeditor.app.plugins.project.service_mixins.project_file.config_dir",
        lambda: tmp_path / "data",
    )
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:

        async def untitled() -> set[bool]:
            return {
                (await _data(client, "status"))["project"]["untitled"],
                (await _data(client, "project_status"))["untitled"],
            }

        assert await untitled() == {False}  # none open
        path = project.new_untitled()
        assert await untitled() == {True}
        assert (await _data(client, "project_info"))["untitled"] is True
        await _data(
            client, "project_create_group_address", address="1/2/3", name="Kept"
        )

        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        assert await untitled() == {False}
        assert (await _data(client, "project_info"))["untitled"] is False
        await _data(client, "project_open", path=str(path))
        assert await untitled() == {True}
        assert [g.address for g in project.group_addresses] == ["1/2/3"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_delete_product(tmp_path: Path) -> None:
    """Deleting a product empties the catalog and leaves the device using it unloaded."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        await _data(client, "project_add_device", product_ref_id=ref)
        assert len(project.devices) == 1

        result = await _data(client, "catalog_delete_product", product_ref_id=ref)
        assert result["product_ref_id"] == ref
        assert result["affected_devices"] == 1
        assert len(result["removed_programs"]) == 1
        assert len(result["removed_files"]) == 1
        assert (await _data(client, "catalog_list_products"))["count"] == 0
        assert project.devices == []
        assert len(project.unloaded_devices) == 1

        with pytest.raises(Exception, match="not in the local catalog"):
            await client.call_tool("catalog_delete_product", {"product_ref_id": ref})


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_additional_address_tools(tmp_path: Path) -> None:
    """Additional individual addresses are assigned, set and read through the project tools."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        device = await _data(client, "project_add_device", product_ref_id=ref)
        node_id = device["node_id"]
        line = device["individual_address"].rsplit(".", 1)[0]
        info = await _data(client, "project_get_device", node_id=node_id)
        assert info["additional_addresses"] == []

        assigned = await _data(
            client, "project_assign_additional_addresses", node_id=node_id, count=2
        )
        assert [e["address"] for e in assigned["additional_addresses"]] == [
            f"{line}.255",
            f"{line}.254",
        ]
        changed = await _data(
            client,
            "project_set_additional_address",
            node_id=node_id,
            index=2,
            address=f"{line}.200",
            name="Tunnel 2",
        )
        assert changed["additional_addresses"][1] == {
            "index": 2,
            "address": f"{line}.200",
            "name": "Tunnel 2",
            "description": "",
        }
        cleared = await _data(
            client,
            "project_set_additional_address",
            node_id=node_id,
            index=1,
            address=None,
        )
        assert cleared["additional_addresses"][0]["address"] is None
        info = await _data(client, "project_get_device", node_id=node_id)
        assert [e["address"] for e in info["additional_addresses"]] == [
            None,
            f"{line}.200",
        ]
        with pytest.raises(Exception, match="already used in this line"):
            await client.call_tool(
                "project_set_additional_address",
                {
                    "node_id": node_id,
                    "index": 1,
                    "address": device["individual_address"],
                },
            )
        with pytest.raises(Exception, match="device number from 1 to 255"):
            await client.call_tool(
                "project_set_additional_address",
                {"node_id": node_id, "index": 1, "address": "0"},
            )
        with pytest.raises(Exception, match="not provide enough addresses"):
            await client.call_tool(
                "project_assign_additional_addresses",
                {"node_id": node_id, "count": 255},
            )
        # Undo of the clear brings the first address back.
        await _data(client, "project_undo")
        info = await _data(client, "project_get_device", node_id=node_id)
        assert info["additional_addresses"][0]["address"] == f"{line}.255"


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_import_knxprod_bytes(tmp_path: Path) -> None:
    """A .knxprod imports inline as base64 (remote client), then is readable via catalog tools."""
    import base64 as _b64

    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        payload = _b64.b64encode(_FIXTURE.read_bytes()).decode()
        added = await _data(
            client,
            "catalog_import_product_bytes",
            filename="dev.knxprod",
            data_base64=payload,
        )
        assert added["added_refs"]
        assert (await _data(client, "catalog_list_products"))["count"] >= 1

        # a non-ZIP payload is rejected before any import is attempted
        with pytest.raises(Exception, match=r"not a \.knxprod or \.vd1-\.vd5 archive"):
            await client.call_tool(
                "catalog_import_product_bytes",
                {
                    "filename": "x.knxprod",
                    "data_base64": _b64.b64encode(b"not a zip").decode(),
                },
            )


async def test_catalog_docs_builds_manufacturer_links(tmp_path: Path) -> None:
    """catalog_docs returns a site-scoped manufacturer search plus a web search (no network/project)."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        result = await _data(
            client,
            "catalog_docs",
            query="dimming curve",
            manufacturer="MDT technologies",
        )
        assert result["manufacturer"] == "MDT technologies"
        assert result["note"]  # guidance about large PDFs / preferring structured tools
        kinds = {r["kind"] for r in result["references"]}
        assert {"knx_database", "manufacturer_site", "web"} <= kinds
        knx = next(r for r in result["references"] if r["kind"] == "knx_database")
        assert "knx.org" in knx["url"]
        site = next(r for r in result["references"] if r["kind"] == "manufacturer_site")
        assert "mdt.de" in site["url"]


def test_manufacturer_domain_resolution() -> None:
    """Domain lookup is substring-based, so ordering and qualified keys matter (regression guard)."""
    from editor_mcp.tools.catalog import _domain_for

    # more specific key wins where one catalog name contains another
    assert _domain_for("ABB AG - BUSCH-JAEGER") == "busch-jaeger.de"
    assert _domain_for("ABB AG - STOTZ-KONTAKT") == "abb.com"
    # qualified keys do not leak into unrelated names
    assert _domain_for("Insta GmbH") == "insta.de"
    assert _domain_for("Instell") is None
    assert _domain_for("MDT technologies") == "mdt.de"
    assert _domain_for(None) is None
    assert _domain_for("Totally Unknown Maker") is None


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_catalog_docs_includes_resolved_document_url(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """With a product_ref_id, catalog_docs returns a best-effort resolved document_url AND the
    search references as a fallback (the resolver is mocked -- no network)."""
    import editor_mcp.tools.catalog as catalog_tools

    monkeypatch.setattr(
        catalog_tools,
        "_resolve_manual_url",
        lambda *a, **k: "https://www.mdt.de/download/MDT_THB.pdf",
    )
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        docs = await _data(
            client, "catalog_docs", query="channel A", product_ref_id=ref
        )
        assert docs["document_url"] == "https://www.mdt.de/download/MDT_THB.pdf"
        assert docs["references"]  # links are still returned as a fallback


def test_extra_doc_hosts_allowed() -> None:
    """Manufacturer alternate / distributor doc hosts are fetchable; unknown hosts are not."""
    import editor_mcp.tools.catalog as catalog_tools

    for url in (
        "https://www.basalte.world/x.pdf",
        "https://hager.ch/x.pdf",
        "https://partner.gira.com/x.pdf",  # subdomain of gira.com
        "https://partner.gira.de/data3/manual.pdf?download=1",
        "https://www.jung-group.com/manual.pdf",
        "https://sid.siemens.com/api/khub/documents/id/content",
        "https://search.abb.com/library/Download.aspx?DocumentID=manual",
        "https://library.e.abb.com/public/manual.pdf?signature=abc",
        "https://siblik.com/x.pdf",
        "https://www.futurasmus-knxgroup.es/x.pdf",
    ):
        assert catalog_tools._host_allowed(url), url
    assert not catalog_tools._host_allowed("https://evil.example.com/x.pdf")


@pytest.mark.parametrize("has_match", [True, False])
async def test_catalog_docs_checks_product_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_match: bool
) -> None:
    from xknxeditor.app import doc_links
    from xknxeditor.catalog.core.products import ProductSummary

    ctx = _build_ctx(tmp_path)
    ref = "M-0083_H-128-64_P-JAL.2D0810M.2E02"
    product = ProductSummary(
        product_ref_id=ref,
        hardware2program_ref_id="hardware",
        name="JAL-0810M.02 Shutter Actuator",
        order_number="JAL-0810M.02",
        application_id=None,
        manufacturer_id="M-0083",
        manufacturer_name="MDT technologies",
    )
    monkeypatch.setattr(ctx.api.catalog, "get_products", lambda: [product])
    knx = "https://www.knx.org"
    expected = f"{knx}/devices/131/M-0083_H-128-64/de-DE/download"
    search = """<div class="spotlight"><a href="/de/gerate/klic-mdi">KLIC-MDI</a></div>
      <div class="listings-view__listings-grid">
        <article class="node-device-card"><a class="node-device-card__wrapper"
          href="/de/gerate/wrong">Other device</a></article>"""
    if has_match:
        search += """<article class="node-device-card"><a class="node-device-card__wrapper"
          href="/de/gerate/jal">Shutter Actuator</a></article>"""
    search += "</div>"

    def detail(manufacturer_id: str, document: str) -> str:
        return f'''<div class="hero-header__content">
          <img src="/devices/{manufacturer_id}_H-x.jpg">
          <table class="project-details-table">
            <tr><td>Bestellnummer</td><td>JAL-0810M.02</td></tr>
          </table>
          <ul class="documentation-download-list">
            <li><a href="{document}">Manual.pdf</a></li>
          </ul></div>'''

    pages = {
        f"{knx}/de/gerate": search,
        f"{knx}/de/gerate/wrong": detail("M-0071", "https://www.zennio.com/wrong.pdf"),
        f"{knx}/de/gerate/jal": detail("M-0083", expected),
    }
    monkeypatch.setattr(doc_links, "_get_text", lambda url, params=None: pages.get(url))
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "catalog_docs", query="manual", product_ref_id=ref)
    assert result["order_number"] == "JAL-0810M.02"
    assert result["document_url"] == (expected if has_match else None)
    assert {r["kind"] for r in result["references"]} >= {
        "knx_database",
        "manufacturer_site",
    }


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_resolved_document_host_becomes_fetchable(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A host the resolver returned via catalog_docs becomes fetchable, without being hardcoded."""
    import editor_mcp.tools.catalog as catalog_tools

    catalog_tools._RESOLVED_DOC_HOSTS.discard("random-reseller.example")
    monkeypatch.setattr(
        catalog_tools,
        "_resolve_manual_url",
        lambda *a, **k: "https://random-reseller.example/manual.pdf",
    )
    assert not catalog_tools._host_allowed("https://random-reseller.example/manual.pdf")
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        ref = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        await _data(client, "catalog_docs", query="x", product_ref_id=ref)
    assert catalog_tools._host_allowed("https://random-reseller.example/manual.pdf")
    catalog_tools._RESOLVED_DOC_HOSTS.discard("random-reseller.example")


def _two_page_pdf() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


async def test_docs_fetch_reads_pages_without_dumping(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """catalog_docs_fetch returns page count + outline, a single page, and rejects bad input."""
    import editor_mcp.tools.catalog as catalog_tools

    monkeypatch.setattr(
        catalog_tools, "_download_doc", lambda url, refresh=False: _two_page_pdf()
    )
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        meta = await _data(client, "catalog_docs_fetch", url="https://knx.org/x.pdf")
        assert meta["total_pages"] == 2
        assert "outline" in meta

        one = await _data(
            client, "catalog_docs_fetch", url="https://knx.org/x.pdf", page=1
        )
        assert one["page"] == 1 and "text" in one

        with pytest.raises(Exception, match="out of range"):
            await client.call_tool(
                "catalog_docs_fetch", {"url": "https://knx.org/x.pdf", "page": 9}
            )


@pytest.mark.parametrize(
    "character_map,error",
    [(character_ranges, "/ToUnicode"), (one_long_character, None)],
)
async def test_docs_fetch_reads_a_page_with_a_large_character_map_in_little_memory(
    tmp_path: Path,
    monkeypatch: Any,
    caplog: pytest.LogCaptureFixture,
    character_map: Callable[[int], bytes],
    error: str | None,
) -> None:
    import editor_mcp.tools.catalog as catalog_tools

    unpacked = 5 * 1024 * 1024
    pdf = pdf_with_character_map(character_map(unpacked))
    monkeypatch.setattr(catalog_tools, "_download_doc", lambda url, refresh=False: pdf)
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        tracemalloc.start()
        try:
            result = await client.call_tool(
                "catalog_docs_fetch",
                {"url": "https://knx.org/x.pdf", "page": 1},
                raise_on_error=False,
            )
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    # The page was read: pypdf refused the map, or read the page without the skipped code.
    if error:
        assert result.is_error
        assert error in str(result.content[0])
    else:
        assert not result.is_error
        assert (result.data["page"], result.data["text"].strip()) == (1, "A")
    assert peak < 8 * unpacked
    assert [r for r in caplog.records if r.name.startswith("pypdf")] == []


async def test_docs_fetch_reads_a_pdf_up_to_a_limit_of_unpacked_data(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import editor_mcp.tools.catalog as catalog_tools
    from xknxeditor.app import doc_links

    monkeypatch.setattr(doc_links, "_MAX_UNPACKED", 100_000)
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        for size, refused in ((50_000, False), (150_000, True)):
            pdf = pdf_with_character_map(one_long_character(size))
            monkeypatch.setattr(
                catalog_tools, "_download_doc", lambda url, refresh=False, pdf=pdf: pdf
            )
            for how in ({"page": 1}, {"find": "a"}):
                result = await client.call_tool(
                    "catalog_docs_fetch",
                    {"url": "https://knx.org/x.pdf", **how},
                    raise_on_error=False,
                )
                assert result.is_error is refused, (size, how)
                if refused:
                    assert "Limit reached" in str(result.content[0])


def test_download_pdf_is_cached(tmp_path: Path, monkeypatch: Any) -> None:
    """A PDF URL is downloaded once, then served from the on-disk cache (and re-read offline)."""
    import editor_mcp.tools.catalog as catalog_tools

    monkeypatch.setattr(catalog_tools, "_docs_cache_dir", lambda: tmp_path)
    catalog_tools._MEM_CACHE.clear()
    calls = {"n": 0}

    def _fake_get(url: str) -> bytes:
        calls["n"] += 1
        return _two_page_pdf()

    monkeypatch.setattr(catalog_tools, "_http_get", _fake_get)
    first = catalog_tools._download_doc("https://knx.org/a.pdf")
    catalog_tools._MEM_CACHE.clear()  # force the on-disk path, not the process cache
    second = catalog_tools._download_doc("https://knx.org/a.pdf")
    assert first == second and calls["n"] == 1
    # it was persisted and indexed under a recognisable filename
    assert catalog_tools._read_index()
    catalog_tools._MEM_CACHE.clear()


def test_normalize_github_blob_url() -> None:
    """A github.com blob URL is rewritten to the raw file so the document (not HTML) is fetched."""
    from editor_mcp.tools.catalog import _normalize_doc_url

    assert (
        _normalize_doc_url(
            "https://github.com/OpenKNX/OFM-LedModule/blob/v1/doc/Applikationsbeschreibung-LedDimmer.md"
        )
        == "https://raw.githubusercontent.com/OpenKNX/OFM-LedModule/v1/doc/Applikationsbeschreibung-LedDimmer.md"
    )
    # non-blob / non-github URLs pass through unchanged
    assert _normalize_doc_url("https://www.mdt.de/x.pdf") == "https://www.mdt.de/x.pdf"


async def test_docs_fetch_reads_markdown(tmp_path: Path, monkeypatch: Any) -> None:
    """A markdown doc is read as text (heading outline + capped text), and find returns line hits."""
    import editor_mcp.tools.catalog as catalog_tools

    md = b"# Title\n\nintro line\n\n## Section A\n\nthe magic value is 42\n\n## Section B\n"
    monkeypatch.setattr(catalog_tools, "_download_doc", lambda url, refresh=False: md)
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        meta = await _data(
            client,
            "catalog_docs_fetch",
            url="https://raw.githubusercontent.com/OpenKNX/x/v1/doc/a.md",
        )
        assert meta["content_type"] == "text"
        titles = [h["title"] for h in meta["outline"]]
        assert titles == ["Title", "Section A", "Section B"]
        assert "magic value" in meta["text"]

        hit = await _data(
            client,
            "catalog_docs_fetch",
            url="https://raw.githubusercontent.com/OpenKNX/x/v1/doc/a.md",
            find="magic",
        )
        assert hit["match_count"] == 1
        assert hit["matches"][0]["line"] == 7


async def test_docs_fetch_rejects_disallowed_host(tmp_path: Path) -> None:
    """The fetch is restricted to documentation hosts (no open SSRF)."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="host not allowed"):
            await client.call_tool(
                "catalog_docs_fetch", {"url": "https://evil.example.com/x.pdf"}
            )


async def test_mutation_rejected_while_project_locked(tmp_path: Path) -> None:
    """A project mutation must reject with 'project busy' while a background worker holds io_lock."""
    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))

        with _hold_project_lock(ctx), pytest.raises(Exception, match="project busy"):
            await client.call_tool("project_create_group_address", {"address": "1/1/1"})


def _cemi(code: CEMIMessageCode, destination: Any, payload: Any, src: str) -> bytes:
    telegram = Telegram(destination_address=destination, payload=payload)
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress(src))
    return CEMIFrame(code=code, data=data).to_knx()


async def test_monitor_telegrams_limits_matching_frames(tmp_path: Path) -> None:
    from xknxeditor.app.plugins.monitor import records

    ctx = _build_ctx(tmp_path)
    log = ctx.monitor.channels[MonitorKind.GROUP].log
    async with Client(build_server(ctx)) as client:
        assert await _data(client, "monitor_telegrams") == {
            "items": [],
            "count": 0,
            "missing": {"count": 0, "complete_from": None},
        }
        code = CEMIMessageCode.L_DATA_IND
        dst = GroupAddress("1/2/3")
        write = _cemi(code, dst, GroupValueWrite(DPTBinary(1)), "1.1.1")
        read = _cemi(code, dst, GroupValueRead(), "1.1.2")
        response = _cemi(code, dst, GroupValueResponse(DPTBinary(0)), "1.1.3")
        log.replace(
            [
                MonitorRecord(RecordKind.TELEGRAM, 100, write),
                MonitorRecord(RecordKind.TELEGRAM, 101, read),
                MonitorRecord(RecordKind.COMMENT, 102, text="ignored"),
                MonitorRecord(RecordKind.TELEGRAM, 103, b"\x00"),
                MonitorRecord(RecordKind.TELEGRAM, 104, response),
            ]
        )

        with patch.object(records, "decode_cemi", wraps=records.decode_cemi) as decode:
            tail = await _data(client, "monitor_telegrams", limit=2)
            assert tail["count"] == 2
            assert [item["service"] for item in tail["items"]] == ["Read", "Response"]
            assert tail["items"][0]["payload"] is None
            assert call(write) not in decode.call_args_list
            decode.reset_mock()
            assert await _data(client, "monitor_telegrams", limit=2) == tail
            decode.assert_not_called()

        full = await _data(client, "monitor_telegrams", limit=0)
        assert full["count"] == 3
        assert full["items"][0]["service"] == "Write"
        assert full["items"][1:] == tail["items"]
        for limit in (-1, 10):
            assert await _data(client, "monitor_telegrams", limit=limit) == full


async def test_monitor_telegrams_of_certain_addresses(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    channel = ctx.monitor.channels[MonitorKind.GROUP]
    # 2/1/1 has the same 16 bits as the device 1.1.1.
    sent = [
        ("1.1.1", "1/1/1"),
        ("1.1.1", "1/1/10"),
        ("1.1.2", "1/1/1"),
        ("1.1.10", "2/1/1"),
        ("1.1.2", "1/1/10"),
    ]
    channel.log.replace(
        MonitorRecord(
            RecordKind.TELEGRAM,
            ticks,
            _cemi(
                CEMIMessageCode.L_DATA_IND,
                GroupAddress(destination),
                GroupValueWrite(DPTBinary(1)),
                source,
            ),
        )
        for ticks, (source, destination) in enumerate(sent)
    )
    # Those of the window do not count.
    channel.address_filters = AddressFilters(
        (AddressFilter(AddressKind.DEVICE, IndividualAddress("1.1.1").raw, hide=True),)
    )
    async with Client(build_server(ctx)) as client:

        async def read(**args: Any) -> list[tuple[str, str]]:
            data = await _data(client, "monitor_telegrams", **args)
            assert data["count"] == len(data["items"])
            return [(item["source"], item["destination"]) for item in data["items"]]

        assert await read() == sent
        assert await read(group_addresses=[], exclude_senders=[]) == sent
        assert await read(group_addresses=["1/1/1"]) == [sent[0], sent[2]]
        # In any spelling.
        assert await read(group_addresses=["1/257"]) == [sent[0], sent[2]]
        assert await read(group_addresses=["1/1/1", "2/1/1"]) == [*sent[:3:2], sent[3]]
        assert await read(senders=["1.1.1"]) == sent[:2]
        assert await read(senders=["1.1.1"], group_addresses=["1/1/10"]) == [sent[1]]
        assert await read(exclude_group_addresses=["1/1/1"]) == [sent[1], *sent[3:]]
        assert await read(exclude_senders=["1.1.2", "1.1.10"]) == sent[:2]
        assert await read(senders=["1.1.2"], exclude_senders=["1.1.2"]) == []
        # The newest of what is left.
        assert await read(group_addresses=["1/1/1"], limit=1) == [sent[2]]
        assert await read(exclude_senders=["1.1.2"], limit=2) == [sent[1], sent[3]]
        for wrong in (
            {"group_addresses": ["1.1.1"]},
            {"exclude_group_addresses": ["lamp"]},
            {"senders": ["1/1/1"]},
            {"exclude_senders": ["1.1"]},
        ):
            with pytest.raises(Exception, match=r"is not an? \w+ address"):
                await client.call_tool("monitor_telegrams", wrong)


async def test_network_tools_return_no_keys(tmp_path: Path) -> None:
    from xknx.telegram.apci import AuthorizeRequest, PropertyValueWrite

    ctx = _build_ctx(tmp_path)
    secret = bytes.fromhex("A1B2C3D4E5F60718293A4B5C6D7E8F90")
    write = PropertyValueWrite(
        object_index=5, property_id=56, count=1, start_index=1, data=secret
    )
    for payload in (
        AuthorizeRequest(key=0x1234ABCD),
        write,
        AuthorizeRequest(key=0xFFFFFFFF),
    ):
        ctx.monitor.on_sent_cemi(
            _cemi(
                CEMIMessageCode.L_DATA_REQ,
                IndividualAddress("1.1.5"),
                payload,
                "1.1.250",
            )
        )
    async with Client(build_server(ctx)) as client:
        telegrams = await _data(client, "network_telegrams")
        frames = await _data(client, "network_cemi_records")
    for result in (telegrams, frames):
        assert [i["key_removed"] for i in result["items"]] == [True, True, False]
        text = str(result).replace(" ", "").lower()
        for key in ("1234abcd", str(0x1234ABCD), secret.hex()):
            assert key not in text
    assert 'key="0"' in telegrams["items"][0]["telegram"]
    assert str(0xFFFFFFFF) in telegrams["items"][2]["telegram"]
    assert frames["items"][0]["raw"].endswith("d1 00 00 00 00 00")
    assert frames["items"][2]["raw"].endswith("d1 00 ff ff ff ff")


async def test_network_tools_read_the_monitor_logs(tmp_path: Path) -> None:
    """The network_* tools drive and read the Group Monitor and Bus Activity together."""
    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    monitor = ctx.monitor
    group = _cemi(
        CEMIMessageCode.L_DATA_IND,
        GroupAddress("1/2/3"),
        GroupValueWrite(DPTBinary(1)),
        "1.1.1",
    )
    request = _cemi(
        CEMIMessageCode.L_DATA_REQ,
        IndividualAddress("1.1.5"),
        DeviceDescriptorRead(),
        "1.1.250",
    )
    other = _cemi(
        CEMIMessageCode.L_DATA_IND,
        IndividualAddress("1.1.7"),
        DeviceDescriptorRead(),
        "1.1.5",
    )
    monitor.on_raw_cemi(group)
    monitor.on_sent_cemi(request)
    monitor.on_raw_cemi(other)
    async with Client(mcp) as client:
        state = await _data(client, "network_state")
        assert state["state"] == "capturing"
        assert state["recording"] == {"group_monitor": True, "bus_activity": True}
        assert state["telegrams"] == 3
        assert state["cemi_records"] == 3

        telegrams = await _data(client, "network_telegrams", limit=0)
        assert telegrams["count"] == 3
        items = telegrams["items"]
        assert [i["monitor"] for i in items] == [
            "group_monitor",
            "bus_activity",
            "bus_activity",
        ]
        assert all(i["source_type"] == "connection" for i in items)
        assert "GroupValueWrite" in items[0]["telegram"]
        assert 'direction="Outgoing"' in items[1]["telegram"]
        assert 'direction="Incoming"' in items[2]["telegram"]
        assert items[0]["timestamp"] <= items[2]["timestamp"]
        newest = await _data(client, "network_telegrams", limit=1)
        assert newest["count"] == 1
        assert "1.1.7" in newest["items"][0]["telegram"]

        cemi = await _data(client, "network_cemi_records")
        assert cemi["count"] == 3
        first = cemi["items"][0]
        assert first["msg_code"] == "L_DATA_IND"
        assert first["src_addr"] == "1.1.1"
        assert first["dst_addr"] == "1/2/3"
        assert isinstance(first["hops"], int)
        assert first["raw"] == group.hex(" ")
        assert [i["msg_code"] for i in cemi["items"]] == [
            "L_DATA_IND",
            "L_DATA_REQ",
            "L_DATA_IND",
        ]
        assert cemi["items"][2]["dst_addr"] == "1.1.7"

        assert (await _data(client, "status"))["capture"]["telegrams"] == 3

        assert (await _data(client, "network_stop"))["status"] == "stopped"
        state = await _data(client, "network_state")
        assert state["state"] == "stopped"
        monitor.on_raw_cemi(other)
        assert state["cemi_records"] == 3
        assert (await _data(client, "network_state"))["cemi_records"] == 3

        assert (await _data(client, "network_start"))["status"] == "capturing"
        assert (await _data(client, "network_state"))["recording"] == {
            "group_monitor": True,
            "bus_activity": True,
        }
        assert (await _data(client, "network_clear"))["status"] == "cleared"
        cleared = await _data(client, "network_state")
        assert cleared["cemi_records"] == 0
        assert cleared["state"] == "capturing"


async def test_network_statistics_detaches_before_decoding(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    log = ctx.monitor.channels[MonitorKind.GROUP].log
    raw = _cemi(
        CEMIMessageCode.L_DATA_IND,
        GroupAddress("1/2/3"),
        GroupValueWrite(DPTBinary(1)),
        "1.1.1",
    )
    cold = MonitorRecord(RecordKind.TELEGRAM, 100, raw)
    log.append(cold)
    log.append(MonitorRecord(RecordKind.TELEGRAM, 101, b"\x00"))

    def run_on_ui(fn: Callable[[], T], *, timeout: float = 30.0) -> T:
        result = fn()
        # A log replacement after the UI callback must not change this response.
        log.clear()
        cold.raw = b""
        return result

    ctx.run_on_ui = run_on_ui
    async with Client(build_server(ctx)) as client:
        stats = await _data(client, "network_statistics")
        assert stats["total"] == 1
        assert stats["sources"][0]["address"] == "1.1.1"
        assert cold.frame is None  # The worker left the live record's frame cache cold.
        assert (await _data(client, "network_statistics"))["total"] == 0


async def test_network_statistics_reuses_cold_samples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.monitor import records

    ctx = _build_ctx(tmp_path)
    log = ctx.monitor.channels[MonitorKind.GROUP].log
    raw = _cemi(
        CEMIMessageCode.L_DATA_IND,
        GroupAddress("1/2/3"),
        GroupValueWrite(DPTBinary(1)),
        "1.1.1",
    )
    log.replace(
        [
            MonitorRecord(RecordKind.TELEGRAM, 100, raw),
            MonitorRecord(RecordKind.TELEGRAM, 101, b"\x00"),
        ]
    )

    def unexpected_decode(raw: bytes) -> None:
        pytest.fail(f"decoded twice: {raw.hex()}")

    async with Client(build_server(ctx)) as client:
        assert (await _data(client, "network_statistics"))["total"] == 1
        with monkeypatch.context() as patch:
            patch.setattr(records, "decode_cemi", unexpected_decode)
            assert (await _data(client, "network_statistics"))["total"] == 1
        log.append(MonitorRecord(RecordKind.TELEGRAM, 102, raw))
        assert (await _data(client, "network_statistics"))["total"] == 2


async def test_network_statistics_aggregates(tmp_path: Path) -> None:
    """network_statistics ranks sources and destinations by telegram count and reports the rate."""
    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    monitor = ctx.monitor
    # Three telegrams from 1.1.1 (two to 1/2/3, one to 1/2/4) and one from 1.1.2 to 1/2/3.
    for src, dst in (("1.1.1", "1/2/3"), ("1.1.1", "1/2/3"), ("1.1.1", "1/2/4")):
        monitor.on_raw_cemi(
            _cemi(
                CEMIMessageCode.L_DATA_IND,
                GroupAddress(dst),
                GroupValueWrite(DPTBinary(1)),
                src,
            )
        )
    monitor.on_raw_cemi(
        _cemi(
            CEMIMessageCode.L_DATA_IND,
            GroupAddress("1/2/3"),
            GroupValueWrite(DPTBinary(0)),
            "1.1.2",
        )
    )
    async with Client(mcp) as client:
        stats = await _data(client, "network_statistics")
        assert stats["total"] == 4
        assert [(s["address"], s["count"]) for s in stats["sources"]] == [
            ("1.1.1", 3),
            ("1.1.2", 1),
        ]
        assert [(d["address"], d["count"]) for d in stats["destinations"]] == [
            ("1/2/3", 3),
            ("1/2/4", 1),
        ]
        # No project is open: names and descriptions come back empty, addresses resolved.
        assert all(s["name"] == "" and s["description"] == "" for s in stats["sources"])
        assert "bus_load" in stats and "per_minute" in stats
        # The busiest clock-minute is reported with its timestamp.
        assert stats["peak_per_minute"] == 4 and stats["peak_at"] is not None

        # limit caps each ranking to the top N.
        top1 = await _data(client, "network_statistics", limit=1)
        assert len(top1["sources"]) == 1 and top1["sources"][0]["address"] == "1.1.1"


_KNXPROJ = (
    Path(__file__).parents[5]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)


@pytest.mark.skipif(not _KNXPROJ.exists(), reason="knxproj fixture missing")
async def test_project_compact(tmp_path: Path) -> None:
    """project_compact reports unused product data on a dry run and removes it otherwise."""
    import sqlite3
    import zipfile

    from xknxeditor.proj import import_knxproj

    path = tmp_path / "p.xknx"
    import_knxproj(_KNXPROJ, path)
    with sqlite3.connect(path) as db:
        (blob,) = db.execute("SELECT imported_product_members FROM projects").fetchone()
        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(blob)) as src,
            zipfile.ZipFile(buffer, "w") as out,
        ):
            for name in src.namelist():
                out.writestr(name, src.read(name))
            out.writestr(
                "M-0003/Hardware.xml",
                '<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>'
                '<Manufacturer RefId="M-0003"><Hardware><Hardware Id="M-0003_H-1">'
                '<Products><Product Id="M-0003_H-1_P-1" /></Products>'
                "</Hardware></Hardware></Manufacturer></ManufacturerData></KNX>",
            )
            out.writestr("M-0003/M-0003_A-0001.xml", "<KNX />")
        db.execute(
            "UPDATE projects SET imported_product_members = ?", (buffer.getvalue(),)
        )
    db.close()

    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_open", path=str(path))
        dry = await _data(client, "project_compact")
        assert dry["status"] == "analysed"
        assert dry["removed"]["manufacturers"] == ["M-0003"]
        assert dry["removed"]["application_programs"] == ["M-0003_A-0001"]

        done = await _data(client, "project_compact", dry_run=False)
        assert done["status"] == "compacted"
        assert done["removed"]["manufacturers"] == ["M-0003"]
        assert done["file_size_after"] == path.stat().st_size

        again = await _data(client, "project_compact")
        assert again["nothing_unused"] is True


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_another_device_at_the_address_is_refused_without_the_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import Future

    from xknxeditor.download.errors import SerialNumberDiffers

    ctx = _build_ctx(tmp_path)
    found, stored = bytes.fromhex("00FA12345678"), bytes.fromhex("00FA0A0B0C0D")
    options: list[dict[str, Any]] = []

    def refuse(*_args: Any, **kwargs: Any) -> Future[Any]:
        options.append(kwargs)
        future: Future[Any] = Future()
        future.set_exception(
            SerialNumberDiffers("00FA12345678 instead of 00FA0A0B0C0D", found, stored)
        )
        return future

    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    for operation in ("program_device", "master_reset_device"):
        monkeypatch.setattr(ctx.api.connection, operation, refuse)
    recorded: list[object] = []
    for record in ("record_download", "record_master_reset"):
        monkeypatch.setattr(
            ctx.api.project, record, lambda *args, **_: recorded.append(args)
        )
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        added = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        node = {"node_id": added["node_id"]}
        await _data(client, "project_set_individual_address", **node, address="1.1.5")
        await _data(
            client, "project_set_serial_number", **node, serial_number=stored.hex()
        )
        calls = [
            ("connection_program_device", {"scope": "PARAMETERS"}),
            ("connection_program_device", {"scope": "UNLOAD"}),
            ("connection_master_reset_device", {"reset": "RESET_LINKS"}),
        ]
        for tool, arguments in calls:
            with pytest.raises(Exception, match="00FA12345678 instead"):
                await client.call_tool(tool, node | arguments)
    assert [o["project_serial_number"] for o in options] == [stored] * 3
    assert recorded == []


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_programming_tools_record_the_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import Future
    from types import SimpleNamespace

    from xknxeditor.download.download import DownloadResult
    from xknxeditor.download.errors import PartialDownloadError, RestartUnconfirmed
    from xknxeditor.download.load_state import LoadState
    from xknxeditor.download.master_reset import MasterResetResult
    from xknxeditor.download.partial import (
        DifferentProgramLoaded,
        GroupTablesNotLoaded,
        ProgramNotLoaded,
    )
    from xknxeditor.download.preflight import LoadablePart

    ctx = _build_ctx(tmp_path)
    connection = ctx.api.connection
    recorded: list[tuple[Any, ...]] = []
    tables: list[bytes | None] = []
    compared: list[bytes | None] = []

    def done(result: Any = None) -> Future[Any]:
        future: Future[Any] = Future()
        future.set_result(result)
        return future

    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    monkeypatch.setattr(
        connection,
        "assign_individual_address_for_device",
        lambda device, serial: (
            compared.append(serial),
            done(b"\x00\xfa\x01\x02\x03\x05"),
        )[1],
    )
    monkeypatch.setattr(
        connection,
        "master_reset_device",
        lambda device, code, **_: done(MasterResetResult(confirmed=False)),
    )
    monkeypatch.setattr(
        ctx.api.project,
        "record_download",
        lambda *args, filter_table=None, **_kwargs: (
            recorded.append(args),
            tables.append(filter_table),
        ),
    )
    monkeypatch.setattr(
        ctx.api.project,
        "record_master_reset",
        lambda device, code, *, confirmed: recorded.append(
            (device.node_id, "reset", code, confirmed)
        ),
    )
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.5"
        )
        # The bus write has already finished when I/O occupies the project.
        # Retry only the completion, never the download.
        attempts = 0
        busy = False

        def program(*args: Any, **kwargs: Any) -> Future[Any]:
            nonlocal attempts, busy
            attempts += 1
            busy = True
            return done(b"\x00\xfa\x01\x02\x03\x04")

        def run_on_ui(fn: Callable[[], T], *, timeout: float = 30.0) -> T:
            nonlocal busy
            if busy:
                busy = False
                with _hold_project_lock(ctx):
                    return fn()
            return fn()

        ctx.run_on_ui = run_on_ui
        monkeypatch.setattr(connection, "program_device", program)
        with monkeypatch.context() as patch:
            patch.setattr(
                ctx.api.project,
                "group_communication_for",
                lambda device: SimpleNamespace(filter_table=b"table"),
            )
            await _data(client, "connection_program_device", node_id=node_id)
        await _data(
            client,
            "project_set_serial_number",
            node_id=node_id,
            serial_number="00FA01020306",
        )
        await _data(client, "connection_assign_individual_address", node_id=node_id)
        # The device in programming mode is compared with the project's.
        assert compared == [bytes.fromhex("00FA01020306")]
        await _data(
            client,
            "connection_master_reset_device",
            node_id=node_id,
            reset="RESET_LINKS",
        )

        assert attempts == 1
        # The filter table of a coupler is recorded with its download, none with its address.
        assert tables == [b"table", None]

        # A timeout waiting for the project must not suggest repeating the bus write.
        with monkeypatch.context() as patch:
            patch.setattr("editor_mcp.tools.connection._RECORD_TIMEOUT", 0)
            with pytest.raises(
                Exception,
                match=r"device was programmed.*pending.*Do not retry.*bus again",
            ):
                await client.call_tool(
                    "connection_program_device", {"node_id": node_id}
                )
        assert attempts == 2

        # An unload by a reset the device did not confirm.
        monkeypatch.setattr(
            connection,
            "program_device",
            lambda *args, **kwargs: done(DownloadResult(reset_unconfirmed=True)),
        )
        unloaded = await _data(
            client, "connection_program_device", node_id=node_id, scope="UNLOAD_ALL"
        )
        assert unloaded["status"] == "not_confirmed"
        assert recorded.pop() == (node_id, "unload_all", None, None)

        # An address download whose restart is not known still tells the serial number.
        serial = bytes.fromhex("00FA12345678")
        doubt = RestartUnconfirmed(IndividualAddress("1.1.5"))
        monkeypatch.setattr(
            connection,
            "program_device",
            lambda *args, **kwargs: done(
                DownloadResult(serial_number=serial, restart_doubt=doubt)
            ),
        )
        assigned = await _data(
            client,
            "connection_program_device",
            node_id=node_id,
            scope="INDIVIDUAL_ADDRESS",
        )
        assert assigned["status"] == "restart_not_confirmed"
        assert recorded.pop() == (node_id, "ia", serial, None)

        # One that ends after it had begun to write leaves the device partially loaded.
        failed: Future[Any] = Future()
        failed.set_exception(
            PartialDownloadError("failed after ...", tool_key_loaded=True)
        )
        interrupted: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            ctx.api.project,
            "record_interrupted_download",
            lambda *args, **kwargs: interrupted.append((*args, kwargs)),
        )
        monkeypatch.setattr(connection, "program_device", lambda *a, **k: failed)
        with pytest.raises(Exception, match="failed after"):
            await client.call_tool("connection_program_device", {"node_id": node_id})
        assert interrupted == [
            (
                node_id,
                "full",
                {
                    "medium_config": False,
                    "tool_key": None,
                    "tool_key_loaded": True,
                    "tool_key_sent": True,
                },
            )
        ]

        # One refused because of an unloaded table wrote nothing.
        refused: Future[Any] = Future()
        refused.set_exception(
            GroupTablesNotLoaded([(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED)])
        )
        marked: list[int] = []
        monkeypatch.setattr(
            ctx.api.project, "record_application_not_loaded", marked.append
        )
        monkeypatch.setattr(connection, "program_device", lambda *a, **k: refused)
        with pytest.raises(Exception, match="address table"):
            await client.call_tool(
                "connection_program_device", {"node_id": node_id, "scope": "PARAMETERS"}
            )
        assert marked == [node_id]
        assert len(interrupted) == 1

        # Without a queue the client gets the text of the error itself. A program that is not
        # completely loaded is marked too, another one is not.
        for error, text, marks in (
            (
                ProgramNotLoaded("load status=2", LoadState.LOADING),
                r"application program.*\(load state: LOADING\).*whole application",
                [node_id],
            ),
            (
                ProgramNotLoaded("load status=3", LoadState.ERROR, pei_program=True),
                r"PEI program.*\(load state: ERROR\).*whole application",
                [node_id],
            ),
            (
                ProgramNotLoaded("load status=7", 7),
                r"load state: unknown, 7",
                [node_id],
            ),
            (DifferentProgramLoaded("other program"), "does not comply", []),
        ):
            not_loaded: Future[Any] = Future()
            not_loaded.set_exception(error)
            marked.clear()
            monkeypatch.setattr(
                connection, "program_device", lambda *a, _f=not_loaded, **k: _f
            )
            with pytest.raises(Exception, match=text):
                await client.call_tool(
                    "connection_program_device",
                    {"node_id": node_id, "scope": "PARAMETERS"},
                )
            assert marked == marks
            assert len(interrupted) == 1

        # The headless server has no queue. Never apply the first project's results
        # to a second project opened before the bus operation finishes.
        def refuse_in_another_project(*_args: Any, **_kwargs: Any) -> Future[Any]:
            ctx.api.project.new(tmp_path / "third.xknx")
            future: Future[Any] = Future()
            future.set_exception(ProgramNotLoaded("load status=0", LoadState.UNLOADED))
            return future

        marked.clear()
        monkeypatch.setattr(connection, "program_device", refuse_in_another_project)
        with pytest.raises(Exception, match="not completely loaded"):
            await client.call_tool(
                "connection_program_device", {"node_id": node_id, "scope": "PARAMETERS"}
            )
        assert marked == []
        await _data(client, "project_open", path=str(tmp_path / "p.xknx"))

        def switch_project(*_args: Any, **_kwargs: Any) -> Future[Any]:
            ctx.api.project.new(tmp_path / "other.xknx")
            return done()

        monkeypatch.setattr(connection, "program_device", switch_project)
        with pytest.raises(Exception, match="The download succeeded"):
            await client.call_tool("connection_program_device", {"node_id": node_id})
    assert recorded == [
        (node_id, "full", b"\x00\xfa\x01\x02\x03\x04", None),
        # Another device than the project's when the serial number is another one.
        (node_id, "ia", b"\x00\xfa\x01\x02\x03\x05"),
        (node_id, "reset", 6, False),
    ]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_programming_runs_in_the_operations_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import Future

    from xknxeditor.app.plugins.project.program_queue import (
        ORIGIN_MCP,
        OperationState,
        QueueItem,
    )
    from xknxeditor.download.download import DownloadResult
    from xknxeditor.download.errors import RestartNotTaken, RestartUnconfirmed
    from xknxeditor.download.load_state import LoadState
    from xknxeditor.download.preflight import (
        LoadablePart,
        PartLoadState,
        PreflightReport,
    )
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    connection = ctx.api.connection
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    direct: list[str] = []

    def program_device(*args: object, **kwargs: object) -> None:
        direct.append("program")

    def assign_individual_address(*args: object) -> None:
        direct.append("ia")

    def evaluate_device(*args: object) -> None:
        direct.append("test")

    monkeypatch.setattr(connection, "program_device", program_device)
    monkeypatch.setattr(
        connection, "assign_individual_address_for_device", assign_individual_address
    )
    monkeypatch.setattr(connection, "evaluate_device", evaluate_device)
    queued: list[QueueItem] = []
    outcome: dict[str, Any] = {"state": OperationState.FINISHED, "message": None}
    load_states = (
        PartLoadState(LoadablePart.APPLICATION_PROGRAM, LoadState.LOADING),
        PartLoadState(LoadablePart.ADDRESS_TABLE, LoadState.LOADED),
        PartLoadState(LoadablePart.ASSOCIATION_TABLE, None),
    )

    def queue_program(
        node_id: int, scope: Any, *, origin: str, **options: Any
    ) -> QueueItem:
        item = QueueItem(
            node_id=node_id,
            address="1.1.5",
            name="D",
            scope=scope,
            origin=origin,
            ended=Future(),
            **options,
        )
        queued.append(item)
        if outcome["state"] is not None:
            item.state = outcome["state"]
            item.message = outcome["message"]
            item.result = outcome.get("result")
            if item.test:
                item.result = PreflightReport(
                    segments=(), properties=(), load_states=load_states
                )
            assert item.ended is not None
            item.ended.set_result(item)
        return item

    canceled: list[QueueItem] = []
    ctx.api.queue_program = queue_program
    ctx.api.cancel_operation = canceled.append
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.5"
        )
        programmed = await _data(
            client, "connection_program_device", node_id=node_id, scope="PARAMETERS"
        )
        assert programmed == {
            "status": "programmed",
            "node_id": node_id,
            "scope": "PARAMETERS",
            "operation_id": queued[0].operation_id,
        }
        outcome.update(result=DownloadResult(reset_unconfirmed=True))
        unloaded = await _data(
            client, "connection_program_device", node_id=node_id, scope="UNLOAD_ALL"
        )
        assert unloaded == {
            "status": "not_confirmed",
            "node_id": node_id,
            "scope": "UNLOAD_ALL",
            "operation_id": queued[-1].operation_id,
        }
        assert queued.pop().scope is DownloadScope.UNLOAD_ALL
        address = IndividualAddress("1.1.5")
        for doubt, status in (
            (RestartUnconfirmed(address), "restart_not_confirmed"),
            (RestartNotTaken(address), "restart_not_taken"),
        ):
            outcome.update(result=DownloadResult(restart_doubt=doubt))
            for scope in ("PARAMETERS", "INDIVIDUAL_ADDRESS"):
                programmed = await _data(
                    client, "connection_program_device", node_id=node_id, scope=scope
                )
                assert programmed["status"] == status
                queued.pop()
            assigned = await _data(
                client, "connection_assign_individual_address", node_id=node_id
            )
            assert assigned["status"] == status
            queued.pop()
        outcome.update(result=None)
        assigned = await _data(
            client, "connection_assign_individual_address", node_id=node_id
        )
        assert assigned["status"] == "assigned"
        evaluated = await _data(
            client, "connection_evaluate_device", node_id=node_id, scope="PARAMETERS"
        )
        assert (evaluated["changed_bytes"], evaluated["config_bytes"]) == (0, 0)
        assert evaluated["locations"] == []
        assert evaluated["load_states"] == {
            "application_program": "loading",
            "address_table": "loaded",
            "association_table": "unknown",
        }
        assert evaluated["not_loaded"] == ["application_program"]
        tested = queued.pop()
        assert (tested.test, tested.scope, tested.origin) == (
            True,
            DownloadScope.PARAMETERS,
            ORIGIN_MCP,
        )
        # A partial download of a device never downloaded is a full one; the queue gets
        # the partial request and resolves it the same way.
        partial = await _data(
            client, "connection_program_device", node_id=node_id, scope="PARTIAL"
        )
        assert partial["scope"] == "FULL"
        assert queued.pop().scope is DownloadScope.PARTIAL
        # A different project can reuse both the node id and the individual address.
        with monkeypatch.context() as patch:

            def switch_project(_device: object) -> None:
                patch.setattr(
                    ctx.api.project,
                    "_download_generation",
                    ctx.api.project.download_generation + 1,
                )

            patch.setattr(ctx.api.project, "download_tool_key", switch_project)
            with pytest.raises(Exception, match="Device changed"):
                await client.call_tool(
                    "connection_program_device", {"node_id": node_id}
                )
        outcome.update(state=OperationState.CANCELED, message="Cancelled by user.")
        with pytest.raises(Exception, match="Cancelled by user"):
            await client.call_tool("connection_program_device", {"node_id": node_id})
        outcome.update(state=None)  # never ends: the tool gives up and cancels it
        with pytest.raises(Exception, match="did not finish"):
            await client.call_tool(
                "connection_program_device", {"node_id": node_id, "timeout": 0.2}
            )
    assert direct == []
    assert [(i.scope.name if i.scope else None, i.origin) for i in queued] == [
        ("PARAMETERS", ORIGIN_MCP),
        ("INDIVIDUAL_ADDRESS", ORIGIN_MCP),
        ("FULL", ORIGIN_MCP),
        ("FULL", ORIGIN_MCP),
    ]
    assert canceled == [queued[-1]]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_parameters_of_a_plugin_dialog_device_cannot_be_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device whose parameters the manufacturer's plugin dialog sets refuses parameter
    changes, alone and in a batch."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = await _data(client, "catalog_list_products")
        product_ref = products["items"][0]["product_ref_id"]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]
        params = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        assert params
        ref_id = params[0]["ref_id"]

        for module in ("project", "batch"):
            monkeypatch.setattr(
                f"editor_mcp.tools.{module}.parameters_in_plugin",
                lambda _device: True,
            )
        result = await client.call_tool(
            "project_set_parameter",
            {"node_id": node_id, "parameter_ref_id": ref_id, "value": "0"},
            raise_on_error=False,
        )
        assert result.is_error
        assert "plugin dialog" in str(result.content[0])
        plan = await client.call_tool(
            "project_plan_parameter",
            {"node_id": node_id, "parameter_ref_id": ref_id},
            raise_on_error=False,
        )
        assert plan.is_error
        assert "plugin dialog" in str(plan.content[0])
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_parameter",
                    "params": {
                        "node_id": node_id,
                        "parameter_ref_id": ref_id,
                        "value": "0",
                    },
                }
            ],
        )
        assert batch["applied"] is False
        assert "plugin dialog" in str(batch)


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_parameters_of_a_device_with_a_download_plugin_can_be_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manufacturer plugin that only programs the device leaves the parameters on the standard
    pages, so they can be set; one that also has a dialog keeps them to itself."""
    mcp, project = _build(tmp_path)
    # Programming is refused before anything is sent.
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = await _data(client, "catalog_list_products")
        product_ref = products["items"][0]["product_ref_id"]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]
        (device,) = project.devices
        assert device.app is not None
        static = device.app.program.static
        assert static is not None
        static.extension = ApplicationProgramStaticExtension(ets_download_plugin="{A}")

        params = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        listed = next(p for p in params if p["widget"]["type"] == "enum")
        param = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=listed["ref_id"],
        )
        value = next(
            str(c["value"])
            for c in param["widget"]["choices"]
            if str(c["value"]) != str(param["value"])
        )
        edit = {
            "node_id": node_id,
            "parameter_ref_id": param["ref_id"],
            "value": value,
        }
        await _data(client, "project_set_parameter", **edit)
        shown = await _data(client, "project_list_parameters", node_id=node_id)
        assert {p["ref_id"]: p["value"] for p in shown["items"]}[
            param["ref_id"]
        ] == value

        # Programming it without the plugin has to be confirmed, for the right reason.
        device.app.program.converted_from_pre_ets4_data = True
        result = await client.call_tool(
            "connection_program_device", {"node_id": node_id}, raise_on_error=False
        )
        assert result.is_error
        assert "may write more to the device" in str(result.content[0])

        static.extension.ets_ui_plugin = "{C}"
        result = await client.call_tool(
            "project_set_parameter", edit, raise_on_error=False
        )
        assert result.is_error
        assert "plugin dialog" in str(result.content[0])
        result = await client.call_tool(
            "connection_program_device", {"node_id": node_id}, raise_on_error=False
        )
        assert result.is_error
        assert "only in the manufacturer's plugin" in str(result.content[0])


async def test_rename_group_ranges_functions_and_device_descriptions(
    tmp_path: Path,
) -> None:
    """Group ranges, functions and device descriptions are editable over MCP (issue #132)."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))

        # Group ranges: listed with their ids, renamed directly and via project_batch.
        main = project.create_group_range(None, "Lihct")
        assert main is not None
        middle = project.create_group_range(main, "Dimmewert Status")
        assert middle is not None
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        by_id = {r["id"]: r for r in ranges}
        assert by_id[main]["depth"] == 0
        assert by_id[middle]["parent_id"] == main
        renamed = await _data(
            client, "project_rename_group_range", group_range_id=main, name="Licht"
        )
        assert renamed["name"] == "Licht"
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "rename_group_range",
                    "params": {"group_range_id": middle, "name": "Dimmwert Status"},
                }
            ],
        )
        assert batch["ok"] == 1
        dimm = (await _data(client, "project_list_group_ranges", name_contains="dimm"))[
            "items"
        ]
        assert [(r["id"], r["name"]) for r in dimm] == [(middle, "Dimmwert Status")]

        # An unnamed range keeps a fixed item shape; filtering and renaming to "" still work.
        unnamed = project.create_group_range(main, "")
        assert unnamed is not None
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        item = next(r for r in ranges if r["id"] == unnamed)
        assert (item["name"], item["description"]) == ("", "")
        assert (
            await _data(client, "project_list_group_ranges", name_contains="licht")
        )["count"] == 1
        cleared = await _data(
            client, "project_rename_group_range", group_range_id=middle, name=""
        )
        assert cleared["name"] == ""
        await _data(client, "project_undo")

        # Names are stripped like in the GUI.
        padded = await _data(
            client,
            "project_rename_group_range",
            group_range_id=main,
            name="  Licht EG ",
        )
        assert padded["name"] == "Licht EG"

        # Functions: the id comes from project_spaces.
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        room = (
            await _data(
                client,
                "project_create_space",
                space_type="Room",
                name="Wohnen",
                parent_id=building,
            )
        )["space_id"]
        function = project.create_function(room, "FT-1", "Wohenn Deckenlicht")
        assert function is not None
        result = await _data(
            client,
            "project_rename_function",
            function_id=function,
            name=" Wohnen Deckenlicht ",
        )
        assert result == {"function_id": function, "name": "Wohnen Deckenlicht"}

        def _functions(nodes: list[dict[str, Any]]) -> list[str]:
            out: list[str] = []
            for node in nodes:
                out += [f["name"] for f in node.get("functions", [])]
                out += _functions(node.get("children", []))
            return out

        spaces = (await _data(client, "project_spaces"))["items"]
        assert "Wohnen Deckenlicht" in _functions(spaces)
        with pytest.raises(Exception, match="no function"):
            await client.call_tool(
                "project_rename_function", {"function_id": 999999, "name": "x"}
            )
        await _data(client, "project_undo")
        spaces = (await _data(client, "project_spaces"))["items"]
        assert "Wohenn Deckenlicht" in _functions(spaces)


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_rename_device_sets_name_and_description(tmp_path: Path) -> None:
    """project_rename_device and the rename_device batch op also set the description."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]

        result = await _data(
            client,
            "project_rename_device",
            node_id=node_id,
            description="OGKind 1 (Terasse)",
        )
        assert result["description"] == "OGKind 1 (Terasse)"
        result = await _data(
            client,
            "project_rename_device",
            node_id=node_id,
            name="Taster",
            description="OG Kind 1 (Terrasse)",
        )
        assert (result["name"], result["description"]) == (
            "Taster",
            "OG Kind 1 (Terrasse)",
        )
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "rename_device",
                    "params": {"node_id": node_id, "description": "Flur"},
                }
            ],
        )
        assert batch["ok"] == 1
        device = await _data(client, "project_get_device", node_id=node_id)
        assert (device["name"], device["description"]) == ("Taster", "Flur")
        with pytest.raises(Exception, match="name, description or both"):
            await client.call_tool("project_rename_device", {"node_id": node_id})


async def test_catalog_docs_exposes_basalte_partner_portal(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        result = await _data(
            client, "catalog_docs", query="Sentido KNX", manufacturer="Basalte"
        )
        assert result["document_url"] is None
        portal = next(
            ref for ref in result["references"] if ref["kind"] == "manufacturer_portal"
        )
        assert portal["url"] == "https://www.basalte.world/"
        assert "partner login" in portal["hint"]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_set_parameter_in_all_channels_is_one_undo_step(tmp_path: Path) -> None:
    # As "Apply changes to all channels" in the parameter view (#469).
    program = "M-0008_A-7072-21-5CC3-O000A_MD-1"
    first = f"{program}_M-100_MI-1_P-135_R-136"  # "Use disabling function", channel 1
    second = f"{program}_M-200_MI-1_P-135_R-136"  # the same in channel 2
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = await _data(client, "catalog_list_products")
        product_ref = products["items"][0]["product_ref_id"]
        node_id = (
            await _data(client, "project_add_device", product_ref_id=product_ref)
        )["node_id"]

        async def value(ref_id: str) -> Any:
            return (
                await _data(
                    client,
                    "project_get_parameter",
                    node_id=node_id,
                    parameter_ref_id=ref_id,
                )
            )["value"]

        result = await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=first,
            value="1",
            all_channels=True,
        )
        assert result["channels"] == [second]
        assert result["skipped_channels"] == []
        assert "rejected_channels" not in result
        assert (await value(first), await value(second)) == ("1", "1")

        await _data(client, "project_undo")
        assert (await value(first), await value(second)) == ("0", "0")

        # With "Forced position", channel 2 has no "When pressed" of a switching channel, only
        # another parameter with this label.
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=f"{program}_M-200_MI-1_P-2_R-2",
            value="7",
        )
        result = await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=f"{program}_M-100_MI-1_UP-3_R-6",
            value="2",
            all_channels=True,
        )
        assert result["value"] == "2"
        assert result["channels"] == []
        assert result["skipped_channels"] == ["Channel 2 (...)"]
        assert await value(f"{program}_M-200_MI-1_UP-151_R-1002") == "1"


async def test_project_revision_tracks_gui_edits_and_undo(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        project.new(tmp_path / "first.xknx")
        before = (await _data(client, "project_status"))["project_revision"]
        assert isinstance(before, str)
        assert (await _data(client, "project_status"))["project_revision"] == before
        project.set_project_name("Renamed")
        edited = (await _data(client, "project_status"))["project_revision"]
        assert project.undo()
        undone = (await _data(client, "project_status"))["project_revision"]
        project.new(tmp_path / "second.xknx")
        switched = (await _data(client, "project_status"))["project_revision"]
        assert len({before, edited, undone, switched}) == 4


async def test_project_revision_guards_history_and_batch(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        project.new(tmp_path / "p.xknx")
        before = (await _data(client, "project_status"))["project_revision"]
        project.set_project_name("GUI edit")
        edited = project.project_revision
        history = await _data(client, "project_history")
        operations = [
            {"op": "create_group_address", "params": {"address": "1/1/1"}},
            {"op": "create_group_address", "params": {"address": "1/1/2"}},
        ]

        async def refused(tool: str, expected: str, **args: Any) -> None:
            result = await client.call_tool(
                tool,
                {"expected_project_revision": expected, **args},
                raise_on_error=False,
            )
            assert result.is_error
            assert "The project changed" in str(result.content[0])

        await refused("project_undo", before)
        await refused("project_jump_to", before, event_id=0)
        await refused("project_batch", before, operations=operations, atomic=False)
        assert not project.group_addresses
        assert project.project_revision == edited
        assert await _data(client, "project_history") == history

        undo = await _data(client, "project_undo", expected_project_revision=edited)
        assert undo["undone"] and undo["project_revision"] == project.project_revision
        assert undo["project_revision"] != edited
        await refused("project_redo", edited)
        redo = await _data(
            client, "project_redo", expected_project_revision=undo["project_revision"]
        )
        assert redo["redone"] and redo["project_revision"] == project.project_revision


async def test_project_revision_edit_schemas(tmp_path: Path) -> None:
    mcp = build_server(_build_ctx(tmp_path))
    async with Client(mcp) as client:
        schemas = await _schemas(client)
    key = "expected_project_revision"
    for name in (
        "project_set_name",
        "project_remove_device",
        "project_batch",
        "project_undo",
        "connection_set_project_connection",
        "connection_gira_dali_sync",
        "recover_import_snapshot",
        "recover_add_to_project",
        "backup_restore",
        "backup_restore_device",
    ):
        schema = schemas[name][0]
        assert "project_status" in schema["properties"][key]["description"]
        assert key not in schema.get("required", [])
    for name in (
        "project_status",
        "project_export_knxproj",
        "project_program_mdt_symbols",
        "connection_disconnect",
        "settings_set",
        "catalog_delete_product",
    ):
        assert key not in schemas[name][0]["properties"]


async def test_project_revision_guards_individual_edits(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        project.new(tmp_path / "p.xknx")
        before = (await _data(client, "project_status"))["project_revision"]
        await _data(
            client,
            "project_create_group_address",
            address="1/1/1",
            expected_project_revision=before,
        )
        edited = project.project_revision
        assert edited != before
        assert len(project.group_addresses) == 1
        result = await client.call_tool(
            "project_remove_group_address",
            {"group_address": "1/1/1", "expected_project_revision": before},
            raise_on_error=False,
        )
        assert result.is_error
        assert (
            "The project changed since you read it. Read it again, then retry."
            in str(result.content[0])
        )
        assert project.project_revision == edited
        assert len(project.group_addresses) == 1
        await _data(client, "project_remove_group_address", group_address="1/1/1")
        assert not project.group_addresses


async def test_project_revision_checked_when_ui_runs_edit(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    before = project.project_revision

    def run_on_ui(fn: Callable[[], T], *, timeout: float) -> T:
        project.set_project_name("GUI edit")
        return fn()

    ctx.run_on_ui = run_on_ui
    async with Client(build_server(ctx)) as client:
        result = await client.call_tool(
            "project_create_group_address",
            {"address": "1/1/1", "expected_project_revision": before},
            raise_on_error=False,
        )
        assert result.is_error
        assert "The project changed" in str(result.content[0])
        assert not project.group_addresses


def test_mcp_project_tools_load_no_widgets() -> None:
    from textwrap import dedent

    code = """
        import sys
        import editor_mcp.tools.project

        assert not [m for m in sys.modules if m.startswith("editor_gui.widgets")]
        assert "imgui_bundle" not in sys.modules
    """
    subprocess.run([sys.executable, "-c", dedent(code)], check=True)
