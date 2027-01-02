"""The Recover window over MCP: its state, a scan, the selection, adding the devices read back
to a project, and the snapshot (the bus itself replaced by a finished operation)."""

from __future__ import annotations

import dataclasses
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from xknx.telegram import IndividualAddress

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import (
    RecoverEntry,
    RecoverService,
    Verification,
)
from xknxeditor.catalog import DifferingProgram
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.preflight import (
    LoadablePart,
    PartLoadState,
    PreflightReport,
    SegmentDiff,
)
from xknxeditor.recover import (
    AppId,
    DeviceDossier,
    DifferingByte,
    RecoveredDevice,
    RecoveredParameters,
    RecoveryEffort,
)


def _server(tmp_path: Path) -> tuple[Any, RecoverService]:
    ctx = _build_ctx(tmp_path)
    assert ctx.recover is not None
    return build_server(ctx), ctx.recover


def _fake_bus(
    monkeypatch: pytest.MonkeyPatch, service: RecoverService, result: list[RecoverEntry]
) -> list[str]:
    """A connected bus whose operations end at once with ``result``; the operations begun."""
    begun: list[str] = []
    connection: Any = service._api.connection

    def begin(kind: str, what: str) -> bool:
        begun.append(what)
        return True

    def run_async(coroutine: Any) -> Future[Any]:
        coroutine.close()
        done: Future[Any] = Future()
        done.set_result(result)
        return done

    monkeypatch.setattr(service, "connected", lambda: True)
    # No download of missing products from the online catalog.
    monkeypatch.setattr(service, "_start_autofetch", lambda: None)
    monkeypatch.setattr(connection, "begin_operation", begin)
    monkeypatch.setattr(connection, "end_operation", lambda *_args: None)
    monkeypatch.setattr(connection, "run_async", run_async)
    return begun


def _see_the_catalog(service: RecoverService) -> None:
    """What the running editor does on every frame, here before a scan: the products imported so
    far are known then. Without it the next tool call matches the devices found with them in the
    background, which holds the project for a moment: it reads as empty meanwhile, and tools
    refuse with "project busy"."""
    assert not service.entries
    service.match_changed_catalog()


async def test_the_state_before_a_scan(tmp_path: Path) -> None:
    mcp, _service = _server(tmp_path)
    async with Client(mcp) as client:
        status = await _data(client, "recover_status")
    assert status["phase"] == "idle"
    assert status["connected"] is False
    assert status["busy"] is False
    assert status["entries"] == []
    assert status["auto_apply"] is False


async def test_a_scan_needs_a_connection_and_a_range(tmp_path: Path) -> None:
    mcp, _service = _server(tmp_path)
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="invalid range"):
            await client.call_tool("recover_scan", {"start": "1.1", "end": "x"})
        with pytest.raises(Exception, match="invalid range"):
            await client.call_tool("recover_scan", {"start": "1.1.9", "end": "1.1.1"})
        with pytest.raises(Exception, match="no KNX connection"):
            await client.call_tool("recover_scan", {"start": "1.1.1", "end": "1.1.9"})


async def test_a_scan_lists_the_devices_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service = _server(tmp_path)
    found = [
        RecoverEntry(address="1.1.3", mask_version=0x07B0),
        RecoverEntry(
            address="1.1.4",
            mask_version=0x07B0,
            app_id=AppId("M-0083", 0x1234, 0x10),
        ),
    ]
    begun = _fake_bus(monkeypatch, service, found)
    async with Client(mcp) as client:
        status = await _data(client, "recover_scan", start="1.1.1", end="1.1.9")
        assert begun == ["1.1.1..1.1.9"]
        assert status["phase"] == "scanned"
        assert [e["address"] for e in status["entries"]] == ["1.1.3", "1.1.4"]
        second = status["entries"][1]
        assert second["mask_version"] == "0x07b0"
        assert (second["manufacturer_id"], second["application_number"]) == (
            "M-0083",
            0x1234,
        )
        # Without a product in the catalog it cannot be selected.
        with pytest.raises(Exception, match="no product in the catalog"):
            await client.call_tool("recover_select", {"addresses": ["1.1.4"]})
        with pytest.raises(Exception, match="not found by the scan"):
            await client.call_tool("recover_select", {"addresses": ["1.1.7"]})
        deselected = await _data(
            client, "recover_select", addresses=["1.1.3"], selected=False
        )
        assert deselected["entries"][0]["selected"] is False
        with pytest.raises(Exception, match="no recoverable device selected"):
            await client.call_tool("recover_read_back", {})
        with pytest.raises(Exception, match="no selected device read back"):
            await client.call_tool("recover_verify", {})


async def test_settings_and_stop(tmp_path: Path) -> None:
    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        status = await _data(client, "recover_set_auto_apply", enabled=False)
        assert status["auto_apply"] is False and service.auto_apply is False
        await _data(client, "recover_stop")
    assert service._cancel is True


async def test_the_search_effort(tmp_path: Path) -> None:
    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        assert (await _data(client, "recover_status"))["search_effort"] == "medium"
        status = await _data(client, "recover_set_search_effort", effort="maximum")
        assert status["search_effort"] == "maximum"
        assert service.effort is RecoveryEffort.MAXIMUM
        with pytest.raises(Exception, match="unknown effort"):
            await client.call_tool("recover_set_search_effort", {"effort": "huge"})
        with pytest.raises(Exception, match="is incomplete"):
            await client.call_tool("recover_search_again", {})


async def test_not_available_without_the_window(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.recover = None
    mcp = build_server(ctx)
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="not available"):
            await client.call_tool("recover_status", {})


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_devices_read_back_are_added_to_the_project(tmp_path: Path) -> None:
    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        recovered = RecoveredDevice(
            address="1.1.3",
            application_id=application.id,
            device_address=0x1103,
            group_addresses=[0x0A03],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(values={}, unknown=[]),
            unread=("group object table",),
        )
        _see_the_catalog(service)
        service.entries = [
            RecoverEntry(
                address="1.1.3",
                mask_version=0x07B0,
                product_ref_id=product["product_ref_id"],
                hardware2program_ref_id=product["hardware2program_ref_id"],
                product_name=product["name"],
                application=application,
                recovered=recovered,
            )
        ]
        service.phase = "recovered"

        # Why the earlier result is still there after another read-back.
        entry = (await _data(client, "recover_status"))["entries"][0]
        assert entry["kept_reason"] is None
        service.entries[0].kept_reason = "kept: no answer"
        entry = (await _data(client, "recover_status"))["entries"][0]
        assert entry["kept_reason"] == "kept: no answer"
        assert "kept: no answer" in entry["details"]
        assert (entry["error"], entry["recovered"] is None) == (None, False)
        assert entry["recovered"]["not_read"] == ["group object table"]
        assert "flags of the group objects" in entry["details"]
        status = await _data(client, "recover_status")
        assert (status["apply_warning"], status["added_partly_read"]) == (None, [])

        with pytest.raises(Exception, match="no project is open"):
            await client.call_tool("recover_add_to_project", {})
        snapshot = await _data(client, "recover_snapshot")
        assert len(snapshot["devices"]) == 1

        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        result = await _data(client, "recover_add_to_project")
        assert (result["added"], result["failed"]) == (1, 0)
        assert result["added_partly_read"] == ["1.1.3"]
        assert "could not be read" in result["apply_warning"]
        entry = result["entries"][0]
        assert (entry["applied"], entry["status"]) == (True, "partly_read")
        assert entry["recovered"]["group_addresses"] == ["1/2/3"]
        assert entry["recovered"]["complete"] is True
        assert entry["recovered"]["not_read"] == ["group object table"]
        devices = (await _data(client, "project_list_devices"))["items"]
        assert [d["individual_address"] for d in devices] == ["1.1.3"]

        # Added once: a second add leaves the device that is already added alone.
        again = await _data(client, "recover_add_to_project")
        assert (again["added"], again["failed"]) == (0, 0)
        assert again["entries"][0]["applied"] is True
        devices = (await _data(client, "project_list_devices"))["items"]
        assert [d["individual_address"] for d in devices] == ["1.1.3"]

        # A new project gets it again. What the user is typing is stored in the open one before.
        stored: list[str] = []

        def after_open_edit(then: Callable[[], None]) -> None:
            stored.append(service._api.project.path.name)
            then()

        service._api.after_open_edit = after_open_edit
        fresh = await _data(
            client, "recover_add_to_new_project", path=str(tmp_path / "recovered")
        )
        assert fresh["added"] == 1
        assert fresh["path"].endswith("recovered.xknx")
        assert stored == ["p.xknx"]

        # An existing file is replaced only when asked for, the open project never.
        with pytest.raises(Exception, match="already exists"):
            await client.call_tool(
                "recover_add_to_new_project", {"path": str(tmp_path / "p")}
            )
        with pytest.raises(Exception, match="open project"):
            await client.call_tool(
                "recover_add_to_new_project",
                {"path": str(tmp_path / "recovered"), "overwrite": True},
            )
        status = await _data(client, "project_status")
        assert status["path"] == fresh["path"]
        devices = (await _data(client, "project_list_devices"))["items"]
        assert len(devices) == 1
        dotted = await _data(
            client, "recover_add_to_new_project", path=str(tmp_path / "p.new")
        )
        assert dotted["path"].endswith("p.new.xknx")
        assert (dotted["replaced_backups"], dotted["notices"]) == ([], [])
        replaced = await _data(
            client,
            "recover_add_to_new_project",
            path=str(tmp_path / "p.xknx"),
            overwrite=True,
        )
        assert replaced["added"] == 1 and replaced["path"].endswith("p.xknx")

        # The project that was in the file is a backup now.
        [backup] = replaced["replaced_backups"]
        assert any(backup in notice for notice in replaced["notices"])
        await _data(client, "project_undo")
        assert (await _data(client, "project_list_devices"))["items"] == []
        await _data(client, "backup_restore", path=backup)
        assert len((await _data(client, "project_list_devices"))["items"]) == 1


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_product_imported_after_a_scan_is_matched_in_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Meanwhile the state says busy, and the project is refused instead of read as empty."""
    mcp, service = _server(tmp_path)
    matching, go_on = threading.Event(), threading.Event()

    def match(entry: RecoverEntry) -> RecoverEntry:
        with service._api.catalog.io_lock:
            matching.set()
            assert go_on.wait(30)
        return entry

    monkeypatch.setattr(service, "_matched_again", match)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        _see_the_catalog(service)
        service.entries = [RecoverEntry(address="1.1.3", mask_version=0x07B0)]
        assert (await _data(client, "recover_status"))["busy"] is False
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        try:
            assert (await _data(client, "recover_status"))["busy"] is True
            assert matching.wait(30)
            with pytest.raises(Exception, match="project busy"):
                await client.call_tool("project_list_devices", {})
        finally:
            go_on.set()
        end = time.monotonic() + 30
        while (await _data(client, "recover_status"))["busy"]:
            assert time.monotonic() < end, "timed out"
            time.sleep(0.01)
        assert (await _data(client, "project_list_devices"))["items"] == []


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_the_name_an_ip_device_holds_names_it(tmp_path: Path) -> None:
    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        _see_the_catalog(service)
        service.entries = [
            RecoverEntry(
                address="1.1.3",
                mask_version=0x07B0,
                product_ref_id=product["product_ref_id"],
                hardware2program_ref_id=product["hardware2program_ref_id"],
                product_name=product["name"],
                application=application,
                recovered=RecoveredDevice(
                    address="1.1.3",
                    application_id=application.id,
                    device_address=0x1103,
                    group_addresses=[],
                    links=[],
                    group_objects={},
                    parameters=RecoveredParameters(values={}, unknown=[]),
                    dossier=DeviceDossier(friendly_name="Router Keller"),
                ),
            )
        ]
        service.phase = "recovered"

        entry = (await _data(client, "recover_status"))["entries"][0]
        assert entry["recovered"]["friendly_name"] == "Router Keller"
        assert "Router Keller" in entry["details"]

        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        result = await _data(client, "recover_add_to_project")
        assert (result["added"], result["failed"]) == (1, 0)
        devices = (await _data(client, "project_list_devices"))["items"]
        assert [d["name"] for d in devices] == ["Router Keller"]


_IN_MEMORY = DifferingByte(
    offset=96,
    device=0,
    planned=255,
    segment_id="M-00FA_A-1_AS-5000",
    address=0x5060,
    parameters=("ETS-Download",),
    setting=False,
)
_IN_PROPERTY = DifferingByte(
    offset=0,
    device=7,
    planned=7,
    object_type=50001,
    occurrence=1,
    property_id=51,
    parameters=("Level",),
    more_parameters=2,
    setting=True,
    implausible=True,
)


@pytest.mark.parametrize(
    ("loaded_key", "origin"), [(False, "mcp"), (False, "user"), (True, "mcp")]
)
@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_an_incomplete_device_is_searched_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loaded_key: bool, origin: str
) -> None:
    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        recovered = RecoveredDevice(
            address="1.1.3",
            application_id=application.id,
            device_address=0x1103,
            group_addresses=[],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(
                values={},
                unknown=[],
                differing_bytes=24,
                limited=True,
                differences=(_IN_MEMORY, _IN_PROPERTY, *(_IN_MEMORY,) * 20),
            ),
        )
        _see_the_catalog(service)
        service.entries = [
            RecoverEntry(
                address="1.1.3",
                mask_version=0x07B0,
                product_ref_id=product["product_ref_id"],
                hardware2program_ref_id=product["hardware2program_ref_id"],
                product_name=product["name"],
                application=application,
                recovered=recovered,
            )
        ]
        service.phase = "recovered"
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        added = await _data(client, "recover_add_to_project")
        entry = added["entries"][0]["recovered"]
        assert (entry["complete"], entry["differing_bytes"]) == (False, 24)
        assert len(entry["differences"]) == 20
        assert entry["differences"][:2] == [
            {
                "segment": "M-00FA_A-1_AS-5000",
                "address": "0x5060",
                "offset": 96,
                "device": "0x00",
                "planned": "0xff",
                "reason": "differs",
                "stored": "fixed",
                "parameters": ["ETS-Download"],
                "more_parameters": 0,
            },
            {
                "object_index": None,
                "object_type": 50001,
                "occurrence": 1,
                "property_id": 51,
                "offset": 0,
                "device": "0x07",
                "planned": "0x07",
                "reason": "no_settings_give_it",
                "stored": "setting",
                "parameters": ["Level"],
                "more_parameters": 2,
            },
        ]
        assert entry["more_differences"] == 2
        assert entry["differing_bytes_without_place"] == 2
        assert entry["more_effort_may_help"] is True
        project = service._api.project
        (device,) = project.devices
        if loaded_key:
            project.set_project_password("test")
            assert project.set_secure_commissioning(device, True)
            stored = project.device_keys(device)
            assert stored is not None and stored.tool_key is not None
            project.set_tool_key_loaded(device, stored.tool_key)
        cursor = project.cursor

        def search(
            device: RecoveredDevice,
            _app: object,
            effort: RecoveryEffort,
            _cp: object,
            cancel: object = None,
            master: object = None,
            editable_parameter_refs: object = (),
            parameter_candidates: object = (),
            known_values: object = None,
            parameter_decoder: object = None,
        ) -> RecoveredDevice:
            return dataclasses.replace(
                device,
                parameters=RecoveredParameters(values={}, unknown=[]),
                effort=effort,
            )

        monkeypatch.setattr(
            "xknxeditor.app.plugins.recover.service.search_again", search
        )
        await _data(client, "recover_set_search_effort", effort="medium")
        if origin == "mcp":
            # The editor can take the result on a frame outside the waiting tool call.
            from contextvars import Context

            poll = service.poll
            monkeypatch.setattr(service, "poll", lambda: Context().run(poll))
            result = await _data(client, "recover_search_again", timeout=60.0)
        else:
            service.start_search_again()
            assert service._search is not None
            service._search.result(timeout=60)
            service.poll()
            result = await _data(client, "recover_status")
        assert result["phase"] == "recovered"
        again = result["entries"][0]
        assert again["status"] == "recovered"
        assert again["recovered"]["complete"] is True
        assert again["recovered"]["search_effort"] == "medium"
        # The device added before is not added a second time.
        devices = (await _data(client, "project_list_devices"))["items"]
        assert [d["individual_address"] for d in devices] == ["1.1.3"]
        assert (project.cursor == cursor) is loaded_key
        assert again["applied"] is not loaded_key
        assert again["error"] == (S.NOT_REPLACED_LOADED_KEY if loaded_key else None)
        if not loaded_key:
            assert project.history()[0].origin == origin
            return
        # Its key would be deleted with it, so it stays; the client gets the reason, not the key.
        assert project.loaded_key_ids() == {device.node_id}
        added = await _data(client, "recover_add_to_project")
        assert (added["added"], added["failed"]) == (0, 1)
        assert added["entries"][0]["error"] == S.NOT_REPLACED_LOADED_KEY
        assert project.cursor == cursor
        keys = project.device_keys(project.devices[0])
        assert keys is not None and keys.loaded_tool_key is not None
        assert keys.loaded_tool_key.hex() not in json.dumps([result, added]).lower()


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_searching_again_takes_nothing_from_the_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    """As in the window: the texts stay, and a device whose settings were changed stays as it
    is until the client removes it."""
    mcp, service = _server(tmp_path)

    def search(
        device: RecoveredDevice, *_args: object, **_kwargs: object
    ) -> RecoveredDevice:
        return dataclasses.replace(
            device, parameters=RecoveredParameters(values={}, unknown=[])
        )

    monkeypatch.setattr("xknxeditor.app.plugins.recover.service.search_again", search)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        _see_the_catalog(service)
        service.entries = [
            RecoverEntry(
                address="1.1.3",
                mask_version=0x07B0,
                product_ref_id=product["product_ref_id"],
                hardware2program_ref_id=product["hardware2program_ref_id"],
                product_name=product["name"],
                application=application,
                recovered=RecoveredDevice(
                    address="1.1.3",
                    application_id=application.id,
                    device_address=0x1103,
                    group_addresses=[],
                    links=[],
                    group_objects={},
                    parameters=RecoveredParameters(
                        values={}, unknown=[], differing_bytes=4, limited=True
                    ),
                ),
            )
        ]
        service.phase = "recovered"
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "recover_add_to_project")
        project = service._api.project
        (device,) = project.devices
        project.set_device_text(device.node_id, name="Hall", description="Left")
        if changed:
            com_object = next(co for co in device.com_objects if co.db_id is not None)
            project.set_com_object_description(device, com_object.id, "Lamp")
        cursor = project.cursor
        again = (await _data(client, "recover_search_again", timeout=60.0))["entries"][
            0
        ]
        assert (project.cursor == cursor) is changed
        assert again["applied"] is not changed
        assert again["error"] == (S.NOT_REPLACED_CHANGED if changed else None)
        (device,) = project.devices
        assert (device.name, device.description) == ("Hall", "Left")
        if not changed:
            return
        added = await _data(client, "recover_add_to_project")
        assert (added["added"], added["failed"]) == (0, 1)
        assert added["entries"][0]["error"] == S.NOT_REPLACED_CHANGED
        assert project.cursor == cursor
        project.remove_device(device.node_id)
        assert (await _data(client, "recover_add_to_project"))["added"] == 1


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_snapshot_is_imported_without_the_bus(tmp_path: Path) -> None:
    from xknxeditor.recover import snapshots_json

    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        mask = int(str(application.program.mask_version).removeprefix("MV-"), 16)
        device = RecoveredDevice(
            address="1.1.3",
            application_id=application.id,
            device_address=0x1103,
            group_addresses=[0x0A03],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(values={}, unknown=[]),
            mask_version=mask,
        )
        path = tmp_path / "site.json"
        path.write_text(snapshots_json([device]), encoding="utf-8")
        result = await _data(client, "recover_import_snapshot", path=str(path))
        assert result["imported"] == 1
        entry = result["entries"][0]
        assert (entry["address"], entry["status"]) == ("1.1.3", "recovered")
        assert entry["recovered"]["group_addresses"] == ["1/2/3"]
        # Exported again, the same device comes back.
        snapshot = await _data(client, "recover_snapshot")
        assert [d["address"] for d in snapshot["devices"]] == ["1.1.3"]

        (tmp_path / "other.json").write_text("{}", encoding="utf-8")
        with pytest.raises(Exception, match="no recovery snapshot"):
            await client.call_tool(
                "recover_import_snapshot", {"path": str(tmp_path / "other.json")}
            )


async def test_catalog_candidates_are_visible_and_selectable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    from xknxeditor.app.plugins.recover.matching import CatalogCandidate

    mcp, service = _server(tmp_path)
    candidate = CatalogCandidate(
        "P-one",
        "HP-one",
        "APP-one",
        "First",
        "MV-0012",
        0x23,
        ("MT-0",),
        "compatible_mask",
    )
    entry = RecoverEntry(
        "1.1.5",
        0x0013,
        app_id=AppId("M-0002", 0x6322, 0x23),
        catalog_candidates=[
            candidate,
            dataclasses.replace(
                candidate, application_id="APP-two", hardware2program_ref_id="HP-two"
            ),
        ],
        candidates=2,
        compatibility_checked=True,
    )
    service.entries = [entry]
    monkeypatch.setattr(
        service._api.catalog,
        "get_application",
        lambda app_id: SimpleNamespace(id=app_id),
    )
    service.fetch_error = "alternative catalog: limit"
    service.kept_programs = [
        DifferingProgram("HP-one", kept=True),
        DifferingProgram("HP-two", kept=False),
    ]
    async with Client(mcp) as client:
        status = await _data(
            client,
            "recover_choose_candidate",
            device_address="1.1.5",
            candidate_index=1,
        )
        result = status["entries"][0]
        assert result["hardware2program_ref_id"] == "HP-two"
        assert result["product_mask_version"] == "MV-0012"
        assert result["mask_version"] == "0x0013"
        assert result["match_reason"] == "compatible_mask" and result["ambiguous"]
        assert not result["selected"] and result["compatibility_checked"]
        assert result["catalog_candidates"][1]["application_id"] == "APP-two"
        assert status["catalog_fetch_error"] == "alternative catalog: limit"
        assert status["differs_from_project"] == ["HP-one"]
        assert status["application_differs_from_project"] == ["HP-two"]
        selected = await _data(client, "recover_select", addresses=["1.1.5"])
        assert selected["entries"][0]["selected"]
        with pytest.raises(Exception, match="out of range"):
            await client.call_tool(
                "recover_choose_candidate",
                {"device_address": "1.1.5", "candidate_index": 3},
            )


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_missing_application_downloaded_and_imported_after_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import threading

    import httpx

    from xknxeditor.app.plugins.catalog.alternative import (
        AlternativeCatalogClient,
        AlternativeSettings,
    )
    from xknxeditor.prod import load

    data = _FIXTURE.read_bytes()
    app = next(iter(load(str(_FIXTURE)).applications.values()))
    parts = app.id.split("_")
    number, version = parts[1].split("-")[1:3]
    mask = app.program.mask_version
    assert mask
    index = {
        "schema": 1,
        "count": 1,
        "entries": [
            {
                "id": "product",
                "manufacturer": "Manufacturer",
                "manufacturerId": parts[0][2:],
                "name": "Product",
                "updated": "2026-11-14",
                "orderNumbers": [],
                "fileName": "product.knxprod",
                "fileType": "knxprod",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "download_url": "/api/download?path=product.knxprod",
                "programs": [
                    {
                        "key": app.id,
                        "displayKey": app.id,
                        "name": "Application",
                        "manufacturer": "Manufacturer",
                        "manufacturerId": parts[0][2:],
                        "applicationNumber": number,
                        "version": version,
                        "maskVersion": mask[3:],
                        "orderNumbers": [],
                        "productNames": [],
                    }
                ],
            }
        ],
    }
    requests: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/api/catalog/index.json":
            return httpx.Response(200, json=index)
        if request.url.path == "/api/auth/token":
            return httpx.Response(
                200,
                json={"token": "test-token", "expiresIn": 3600, "tokenType": "bearer"},
            )
        assert request.headers["authorization"] == "Bearer test-token"
        return httpx.Response(200, content=data)

    mcp, service = _server(tmp_path)
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings(
            "https://catalog.example", "test-user", "test-password"
        ),
        transport=httpx.MockTransport(serve),
    )
    monkeypatch.setattr(service._api.catalog, "alternative", client)
    monkeypatch.setattr(
        service._api.catalog,
        "online_catalog_items",
        lambda mid: pytest.fail("resolved product requested from official catalog"),
    )
    entry = RecoverEntry(
        "1.1.5",
        int(mask[3:], 16),
        app_id=AppId(parts[0], int(number, 16), int(version, 16)),
    )
    service.entries = [entry]
    service._identify_catalog(entry)
    assert not entry.recoverable
    worker = threading.Thread(target=service._autofetch)
    service._fetch_thread = worker
    worker.start()
    worker.join(60)
    try:
        assert not worker.is_alive()
        assert service.fetch_error == ""
        async with Client(mcp) as mcp_client:
            status = await _data(mcp_client, "recover_status")
        recovered_entry = status["entries"][0]
        assert recovered_entry["recoverable"]
        assert recovered_entry["catalog_candidates"][0]["application_id"] == app.id
        assert requests == [
            "/api/catalog/index.json",
            "/api/auth/token",
            "/api/download",
        ]
        assert not service._catalog_changed
    finally:
        client.close()


async def test_the_verify_result_by_kind_of_byte(tmp_path: Path) -> None:
    """Verify's bytes come apart as the download preview's: configured, default and
    runtime; only the configured ones make a device differ."""
    mcp, service = _server(tmp_path)
    report = PreflightReport(
        (
            SegmentDiff(0x10, b"\x00\x00", b"\x01\x01"),
            SegmentDiff(0x20, b"\x00", b"\x01", corrected_bytes=frozenset({0})),
        ),
        (),
        load_states=(PartLoadState(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED),),
    )
    service.entries = [
        RecoverEntry(
            address="1.1.3",
            mask_version=0x0705,
            verification=Verification.of(report),
        ),
        RecoverEntry(address="1.1.4", mask_version=0x0705),
    ]
    async with Client(mcp) as client:
        status = await _data(client, "recover_status")
    verified, unverified = status["entries"]
    assert (
        verified["verify_changed_bytes"],
        verified["verify_default_bytes"],
        verified["verify_runtime_bytes"],
    ) == (0, 2, 1)
    assert (
        unverified["verify_changed_bytes"],
        unverified["verify_default_bytes"],
        unverified["verify_runtime_bytes"],
    ) == (None, None, None)
    assert verified["verify_not_loaded"] == ["address_table"]
    assert unverified["verify_not_loaded"] == []
    assert unverified["verify_result"] is unverified["verify_error"] is None
    assert unverified["verify_not_compared"] == []


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_only_devices_tried_and_not_added_count_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None

        def entry(address: str) -> RecoverEntry:
            return RecoverEntry(
                address=address,
                mask_version=0x07B0,
                product_ref_id=product["product_ref_id"],
                hardware2program_ref_id=product["hardware2program_ref_id"],
                product_name=product["name"],
                application=application,
                recovered=RecoveredDevice(
                    address=address,
                    application_id=application.id,
                    device_address=None,
                    group_addresses=[],
                    links=[],
                    group_objects={},
                    parameters=RecoveredParameters(values={}, unknown=[]),
                ),
            )

        unread = entry("1.1.4")
        unread.recovered, unread.error = None, "no answer"
        # Failed in an earlier add, and left out of this one.
        left_out = entry("1.1.5")
        left_out.selected, left_out.error = False, "was refused"
        _see_the_catalog(service)
        service.entries = [entry("1.1.3"), unread, left_out, entry("1.1.6")]
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        real = service._api.project.add_device

        def add(*args: Any, **kwargs: Any) -> Any:
            if kwargs["address"] == 6:
                raise ValueError("refused")
            return real(*args, **kwargs)

        monkeypatch.setattr(service._api.project, "add_device", add)
        result = await _data(client, "recover_add_to_project")
        assert (result["added"], result["failed"]) == (1, 1)
        assert result["not_read"] == ["1.1.4"]
        result = await _data(
            client, "recover_add_to_new_project", path=str(tmp_path / "new.xknx")
        )
        assert (result["added"], result["failed"]) == (1, 1)
        assert result["not_read"] == ["1.1.4"]


async def test_the_product_of_a_device_read_can_be_chosen(
    tmp_path: Path,
) -> None:
    from xknxeditor.app.plugins.recover.tests.choose_product_support import (
        _image,
        _imported,
        _Products,
    )

    ctx = _build_ctx(tmp_path)
    ctx.recover, _entry = _imported(_Products(a=_image(9), b=_image(7)))
    async with Client(build_server(ctx)) as client:
        before = (await _data(client, "recover_status"))["entries"][0]
        assert (before["product_ref_id"], before["status"]) == ("P-a", "incomplete")
        result = await _data(
            client,
            "recover_choose_candidate",
            device_address="1.1.5",
            candidate_index=1,
        )
        # Waited for: worked out for this product.
        assert (result["busy"], result["phase"]) == (False, "recovered")
        after = result["entries"][0]
        assert (after["product_ref_id"], after["status"]) == ("P-b", "recovered")
        assert after["recovered"]["complete"] is True


@pytest.mark.parametrize("origin", ["mcp", "user"])
@pytest.mark.parametrize("read_back", [True, False], ids=["read_back", "snapshot"])
@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_auto_apply_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str, read_back: bool
) -> None:
    from unittest.mock import AsyncMock, Mock

    from xknxeditor.recover import snapshots_json

    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        device = RecoveredDevice(
            address="1.1.3",
            application_id=application.id,
            device_address=0x1103,
            group_addresses=[],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(values={}, unknown=[]),
            mask_version=int(
                str(application.program.mask_version).removeprefix("MV-"), 16
            ),
        )
        service.auto_apply = True
        if read_back:
            _see_the_catalog(service)
            service.entries = [
                RecoverEntry(
                    address=device.address,
                    mask_version=0x07B0,
                    application=application,
                    product_ref_id=product["product_ref_id"],
                    hardware2program_ref_id=product["hardware2program_ref_id"],
                )
            ]
            _fake_bus(monkeypatch, service, [])
            conn = service._api.connection
            connected = SimpleNamespace(current_address=IndividualAddress("1.1.250"))
            monkeypatch.setattr(type(conn), "xknx", property(lambda self: connected))
            pending: Future[Any] = Future()
            run = Mock(return_value=pending)
            monkeypatch.setattr(conn, "run_async", run)
            monkeypatch.setattr(
                "xknxeditor.app.plugins.recover.service.recover_device_at",
                AsyncMock(return_value=device),
            )
            if origin == "mcp":
                await _data(client, "recover_read_back", timeout=0)
            else:
                service.start_recover()
            pending.set_result(await run.call_args.args[0])
        else:
            path = tmp_path / "site.json"
            text = snapshots_json([device])
            if origin == "mcp":
                path.write_text(text, encoding="utf-8")
                await _data(client, "recover_import_snapshot", path=str(path))
            else:
                service.import_snapshot(text, path.name)
        # Auto-apply has to wait until a project is open.
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        service.poll()
        assert service.entries[0].applied
        assert service._api.project.history()[0].origin == origin


@pytest.mark.parametrize("product_first", [True, False])
async def test_a_product_of_a_project_recovers_a_device(
    tmp_path: Path, product_first: bool
) -> None:
    """A device of a snapshot whose product came with an ETS project, before or after it."""
    from xknxeditor.recover import snapshots_json

    app = "M-0002_A-A066-14-550B"
    mcp, service = _server(tmp_path)
    catalog, project = service._api.catalog, service._api.project
    source = knxproj_fixture()
    if product_first:
        catalog.import_project_products(source)
    device = RecoveredDevice(
        address="1.1.7",
        application_id=app,
        device_address=0x1107,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values={f"{app}_P-157_R-157": "1"}, unknown=[]),
        mask_version=0x0701,
    )
    path = tmp_path / "site.json"
    path.write_text(snapshots_json([device]), encoding="utf-8")
    try:
        async with Client(mcp) as client:
            result = await _data(client, "recover_import_snapshot", path=str(path))
            if not product_first:
                assert result["entries"][0]["status"] == "no_application"
                catalog.import_project_products(source)
                end = time.monotonic() + 60
                while (result := await _data(client, "recover_status"))["busy"]:
                    assert time.monotonic() < end, "the search did not end"
                    time.sleep(0.01)
            (entry,) = result["entries"]
            assert (entry["status"], entry["selected"]) == ("recovered", True)
            (listed,) = (await _data(client, "catalog_list_products"))["items"]
            (candidate,) = entry["catalog_candidates"]
            for key in ("product_ref_id", "hardware2program_ref_id", "application_id"):
                assert candidate[key] == listed[key]
            await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
            result = await _data(client, "recover_add_to_project")
            assert result["entries"][0]["applied"] is True
        added = project.find_device_by_address("1.1.7")
        assert added is not None and added.app is not None and added.app.id == app
        values = {ref.ref_id: ref.value for ref in added.parameter_instance_refs}
        assert values[f"{app}_P-157_R-157"] == "1"
    finally:
        project.close()


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_device_read_again_replaces_the_one_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also without auto_apply; and a device whose add was undone can be added again."""
    import asyncio
    from unittest.mock import AsyncMock

    mcp, service = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        application = service._api.catalog.get_application(product["application_id"])
        assert application is not None
        device = RecoveredDevice(
            address="1.1.3",
            application_id=application.id,
            device_address=0x1103,
            group_addresses=[],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(values={}, unknown=[]),
        )
        _see_the_catalog(service)
        service.entries = [
            RecoverEntry(
                address="1.1.3",
                mask_version=0x07B0,
                product_ref_id=product["product_ref_id"],
                hardware2program_ref_id=product["hardware2program_ref_id"],
                product_name=product["name"],
                application=application,
                recovered=device,
            )
        ]
        service.phase = "recovered"
        _fake_bus(monkeypatch, service, [])
        conn = service._api.connection
        connected = SimpleNamespace(current_address=IndividualAddress("1.1.250"))
        monkeypatch.setattr(type(conn), "xknx", property(lambda self: connected))

        def run_async(work: Any) -> Future[Any]:
            done: Future[Any] = Future()

            def run() -> None:
                try:
                    done.set_result(asyncio.run(work))
                except BaseException as exc:
                    done.set_exception(exc)

            threading.Thread(target=run).start()
            return done

        monkeypatch.setattr(conn, "run_async", run_async)
        monkeypatch.setattr(
            "xknxeditor.app.plugins.recover.service.recover_device_at",
            AsyncMock(return_value=dataclasses.replace(device, group_addresses=[1])),
        )
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        assert (await _data(client, "recover_add_to_project"))["added"] == 1
        project = service._api.project
        cursor = project.cursor
        result = await _data(client, "recover_read_back", timeout=60.0)
        (entry,) = result["entries"]
        assert (entry["applied"], entry["error"]) == (True, None)
        assert project.cursor > cursor
        assert project.history()[0].origin == "mcp"
        assert len(project.devices) == 1

        # Changed by hand: it stays, and the entry says why.
        (added,) = project.devices
        com_object = next(co for co in added.com_objects if co.db_id is not None)
        project.set_com_object_description(added, com_object.id, "Lamp")
        cursor = project.cursor
        result = await _data(client, "recover_read_back", timeout=60.0)
        (entry,) = result["entries"]
        assert (entry["applied"], entry["error"]) == (False, S.NOT_REPLACED_CHANGED)
        assert project.cursor == cursor

        while project.devices:
            await _data(client, "project_undo")
        (entry,) = (await _data(client, "recover_status"))["entries"]
        assert entry["applied"] is False
        again = await _data(client, "recover_add_to_project")
        assert (again["added"], again["failed"]) == (1, 0)
        assert again["entries"][0]["applied"] is True
        # Deleted instead of undone.
        (added,) = project.devices
        project.remove_device(added.node_id)
        assert (await _data(client, "recover_add_to_project"))["added"] == 1
