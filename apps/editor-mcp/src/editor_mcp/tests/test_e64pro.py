from dataclasses import replace
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.application import Application


@pytest.mark.parametrize("mdt", [True, False])
async def test_replacement_mcp_requires_revision_and_saves_readback(
    tmp_path, monkeypatch, mdt
):
    import asyncio
    from concurrent.futures import Future
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from xknxeditor.dali.model import DaliBusState, EcgState
    from xknxeditor.dali.profiles import PROFILES

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    data = (
        Path(__file__).parents[5]
        / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat"
    ).read_bytes()
    channel = 1 if mdt else 0
    profile = PROFILES[0 if mdt else 2]
    gateway = SimpleNamespace(
        node_id=7,
        individual_address="1.1.20",
        app=SimpleNamespace(id=profile.app_id_prefixes[0] + "21-1234"),
        dynamic_ui=None,
        binary_data=[]
        if mdt
        else [SimpleNamespace(name="Dalie64-Backup-Store", data=data)],
    )
    monkeypatch.setattr(project, "find_device_by_node_id", lambda _: gateway)
    monkeypatch.setattr(type(project), "devices", property(lambda _: [gateway]))
    monkeypatch.setattr(
        project,
        "get_device_info",
        lambda _: SimpleNamespace(order_number="SCN-DA642.04" if mdt else ""),
    )
    monkeypatch.setattr(ctx.api.connection, "_xknx", object())
    scan = DaliBusState(
        channel=channel,
        ecgs=[
            EcgState(
                slot=3,
                present=True,
                ecg_type=6,
                group_index=16,
                ets_ecg_index=9,
                long_address=0xABCDEF,
            )
        ],
    )
    commissioner = SimpleNamespace(
        connection=SimpleNamespace(
            profile=profile,
            channel=channel,
            read_table=AsyncMock(return_value=bytes(384)),
        ),
        replace_ecg=AsyncMock(return_value=scan),
        read_scenes=AsyncMock(return_value=[]),
        read_templates=AsyncMock(return_value=[]),
    )
    calls, saved = [], []

    def run_dali(device, op, *, channel=0, writes=True):
        op.validate_device(device)
        calls.append((channel, writes))
        future = Future()
        future.set_result(asyncio.run(op(commissioner)))
        return future

    monkeypatch.setattr(ctx.api.connection, "run_dali", run_dali)
    monkeypatch.setattr(
        project, "persist_dali_backup", lambda *args, **kwargs: saved.append(args)
    )
    async with Client(build_server(ctx)) as client:
        state = await _data(
            client,
            "project_dali_replacement_state",
            device_address="1.1.20",
            channel=channel,
        )
        assert state["has_backup"] is not mdt
        assert not calls
        with pytest.raises(Exception, match="revision changed"):
            await _data(
                client,
                "connection_dali_replace",
                node_id=7,
                channel=channel,
                revision="stale",
            )
        assert not calls
        result = await _data(
            client,
            "connection_dali_replace",
            node_id=7,
            channel=channel,
            revision=state["revision"],
        )
        assert result["channel"] == channel and calls == [(channel, True)]
        assert len(saved) == 1
        root = ET.fromstring(saved[0][2])
        assert root.find("devecgs/DevECG[@index='3']").get("long-address") == "ABCDEF"


async def test_dali_workspace_mcp_uses_revision_and_shared_operations(
    tmp_path, monkeypatch
):
    import asyncio
    from concurrent.futures import Future
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    root = Path(__file__).parents[5]
    data = (root / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat").read_bytes()
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    gateway = SimpleNamespace(
        node_id=7,
        individual_address="1.1.20",
        app=SimpleNamespace(id="M-00EF_A-DA11-22-A545"),
        binary_data=[SimpleNamespace(name="Dalie64-Backup-Store", data=data)],
    )
    monkeypatch.setattr(project, "find_device_by_node_id", lambda _: gateway)
    monkeypatch.setattr(type(project), "devices", property(lambda _: [gateway]))
    monkeypatch.setattr(
        project, "get_device_info", lambda _: SimpleNamespace(order_number="")
    )
    monkeypatch.setattr(ctx.api.connection, "_xknx", object())
    commissioner = SimpleNamespace(
        test_scene=AsyncMock(),
        read_inputs=AsyncMock(return_value=()),
        test_template_command=AsyncMock(),
    )
    calls = []
    saved = []

    def run_dali(device, op, *, channel=0, writes=True):
        op.validate_device(device)
        calls.append(writes)
        future = Future()
        future.set_result(asyncio.run(op(commissioner)))
        return future

    monkeypatch.setattr(ctx.api.connection, "run_dali", run_dali)
    monkeypatch.setattr(
        project, "apply_e64pro_readback", lambda *args: saved.append(args)
    )
    async with Client(build_server(ctx)) as client:
        revision = e64pro.revision(data)
        await _data(
            client,
            "connection_dali_workspace",
            node_id=7,
            revision=revision,
            action="test",
            section="scenes",
            index=15,
        )
        commissioner.test_scene.assert_awaited_once_with(15)
        await _data(
            client,
            "connection_dali_workspace",
            device_address="1.1.20",
            revision=revision,
            action="read",
            section="inputs",
        )
        assert calls == [True, False] and len(saved) == 1
        await _data(
            client,
            "connection_dali_workspace",
            device_address="1.1.20",
            revision=revision,
            action="test",
            section="templates",
            index=0,
            row=0,
            test_group=15,
        )
        args, kwargs = commissioner.test_template_command.await_args
        assert args[0].index == 0 and args[1] == 0 and kwargs == {"group": 15}
        assert calls == [True, False, True] and len(saved) == 1
        for action, section, group in [
            ("test", "templates", 16),
            ("read", "inputs", 0),
        ]:
            with pytest.raises(Exception, match="unavailable"):
                await _data(
                    client,
                    "connection_dali_workspace",
                    node_id=7,
                    revision=revision,
                    action=action,
                    section=section,
                    test_group=group,
                )
        for action, rev in [
            ("test", "stale"),
            ("replace", revision),
            ("restore", revision),
        ]:
            with pytest.raises(Exception, match=r"revision|use connection"):
                await _data(
                    client,
                    "connection_dali_workspace",
                    node_id=7,
                    revision=rev,
                    action=action,
                )
        assert len(calls) == 3


@pytest.mark.parametrize(
    "app_id", ["M-00EF_A-DA11-22-A545", "M-0083_A-0153-21-8829-O00EF"]
)
async def test_e64pro_mcp_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str
) -> None:
    root = Path(__file__).parents[5]
    sample = parse_application_xml(
        (root / "packages/download/tests/fixtures/powertool/21.xml").read_bytes(),
        "M-0007",
    )[0]
    app = Application(
        replace(sample.program, id=app_id), sample.version, app_id.split("_")[0]
    )
    data = (root / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat").read_bytes()
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    try:
        node_id = project.add_device("P-1", "HP-1", "e64 Pro", app)
        assert node_id is not None
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        project.persist_device_blob(device, "Dalie64-Backup-Store", data)
        async with Client(build_server(ctx)) as client:
            initial: Any = await _data(client, "project_e64pro_read", node_id=node_id)
            assert "TplCmd" in initial["xml"]
            edit = {
                "section": "templates",
                "slot": "0",
                "action": "set",
                "row": 0,
                "field": "weekdays",
                "value": "0111111",
            }
            await _data(
                client,
                "project_e64pro_edit",
                node_id=node_id,
                revision=initial["revision"],
                **edit,
            )
            with pytest.raises(Exception, match="revision changed"):
                await _data(
                    client,
                    "project_e64pro_edit",
                    node_id=node_id,
                    revision=initial["revision"],
                    **edit,
                )
            updated: Any = await _data(client, "project_e64pro_read", node_id=node_id)
            before = project.cursor
            ops = [
                {
                    "op": "edit_e64pro",
                    "params": {
                        "node_id": node_id,
                        "revision": updated["revision"],
                        "edits": [
                            dict(edit, field="time", value="07:15"),
                            dict(edit, value="0011111"),
                        ],
                    },
                }
            ]
            await _data(client, "project_batch", operations=ops)
            assert project.cursor == before + 1
            device = project.find_device_by_node_id(node_id)
            assert device is not None
            entry = e64pro.backup(device)
            assert entry is not None
            row = e64pro.document(entry[1]).find("templates/Tpl/Commands/TplCmd")
            assert row is not None
            assert (row.attrib["time"], row.attrib["weekdays"]) == ("07:15", "0011111")
            project.undo()
            undone = await _data(client, "project_e64pro_read", node_id=node_id)
            assert undone == updated
            xml = ET.fromstring(updated["xml"])
            scene = xml.find("scenes/Scene")
            assert scene is not None
            scene.set("description", "Imported scene")
            path = tmp_path / "configuration.xml"
            path.write_text(ET.tostring(xml, encoding="unicode"))
            before = project.cursor
            with pytest.raises(Exception, match="exactly one"):
                await _data(
                    client,
                    "project_e64pro_import",
                    node_id=node_id,
                    revision=updated["revision"],
                    path=str(path),
                    xml=path.read_text(),
                )
            with pytest.raises(Exception, match="exactly one"):
                await _data(
                    client,
                    "project_e64pro_import",
                    node_id=node_id,
                    revision=updated["revision"],
                )
            revision = await _data(
                client,
                "project_e64pro_import",
                node_id=node_id,
                revision=updated["revision"],
                path=str(path),
            )
            imported: Any = await _data(client, "project_e64pro_read", node_id=node_id)
            assert imported["revision"] == revision
            assert "Imported scene" in imported["xml"]
            exported: Any = await _data(
                client, "project_e64pro_read", node_id=node_id, as_export=True
            )
            assert exported["revision"] == revision
            assert exported["xml"] == project.export_e64pro(project.devices[0]).decode(
                "utf-8"
            )
            assert project.cursor == before + 1
            project.undo()
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id) == updated
            )

            latest = await _data(client, "project_e64pro_read", node_id=node_id)
            before_calls = project.cursor
            await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_e64pro",
                        "params": {
                            "node_id": node_id,
                            "revision": latest["revision"],
                            "edits": [
                                {
                                    "section": "templates",
                                    "slot": "0",
                                    "action": "set",
                                    "row": 0,
                                    "field": "func",
                                    "value": "CallEffect",
                                },
                                {
                                    "section": "templates",
                                    "slot": "0",
                                    "action": "set",
                                    "row": 0,
                                    "field": "value",
                                    "value": "15",
                                },
                                {
                                    "section": "templates",
                                    "slot": "0",
                                    "action": "set",
                                    "row": 0,
                                    "field": "scaleMode",
                                    "value": "ScaleNoneEffectStart",
                                },
                            ],
                        },
                    }
                ],
            )
            latest = await _data(client, "project_e64pro_read", node_id=node_id)
            command = ET.fromstring(latest["xml"]).find("templates/Tpl/Commands/TplCmd")
            assert (
                command.get("func"),
                command.get("value"),
                command.get("scaleMode"),
            ) == ("CallEffect", "15", "ScaleNoneEffectStart")
            assert project.cursor == before_calls + 1
            project.undo()

            for section in ("scenes", "effects", "templates"):
                slot_xml = await _data(
                    client,
                    "project_e64pro_export_slot",
                    node_id=node_id,
                    section=section,
                    slot="0",
                )
                slot_file = tmp_path / f"{section}.xml"
                slot_file.write_text(slot_xml)
                before_import = project.cursor
                await _data(
                    client,
                    "project_e64pro_import_slot",
                    node_id=node_id,
                    section=section,
                    slot="1",
                    revision=updated["revision"],
                    path=str(slot_file),
                )
                assert project.cursor == before_import + 1
                assert project.history()[0].display_text
                project.undo()
                assert (
                    await _data(client, "project_e64pro_read", node_id=node_id)
                    == updated
                )

            await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_e64pro",
                        "params": {
                            "node_id": node_id,
                            "revision": updated["revision"],
                            "edits": [
                                {
                                    "section": "groups",
                                    "slot": "0",
                                    "action": "description",
                                    "value": "x" * 60,
                                },
                                {
                                    "section": "ecgs",
                                    "slot": "0",
                                    "action": "description",
                                    "value": "Lamp",
                                },
                            ],
                        },
                    }
                ],
            )
            descriptions = await _data(client, "project_e64pro_read", node_id=node_id)
            assert (
                f'description="{"x" * 60}"' in descriptions["xml"]
                and 'description="Lamp"' in descriptions["xml"]
            )
            before = project.cursor
            with pytest.raises(Exception, match="60"):
                await _data(
                    client,
                    "project_e64pro_edit",
                    node_id=node_id,
                    revision=descriptions["revision"],
                    section="groups",
                    slot="0",
                    action="description",
                    value="x" * 61,
                )
            assert project.cursor == before
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id)
                == descriptions
            )
            project.undo()
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id) == updated
            )

            from concurrent.futures import Future

            descriptions_xml = await _data(
                client,
                "project_e64pro_export_descriptions",
                node_id=node_id,
                section="groups",
            )
            assert ET.fromstring(descriptions_xml).tag == "GRP_TEXT"
            cursor = project.cursor
            description_edit = {
                "section": "groups",
                "slot": "",
                "action": "import_descriptions",
                "field": "txt",
                "value": "Imported group\n''\n",
            }
            revision = await _data(
                client,
                "project_e64pro_edit",
                node_id=node_id,
                revision=updated["revision"],
                **description_edit,
            )
            assert project.cursor == cursor + 1
            text = await _data(
                client,
                "project_e64pro_export_descriptions",
                node_id=node_id,
                section="groups",
                format="txt",
            )
            assert text.startswith("Imported group\r\n''\r\n")
            with pytest.raises(Exception, match="revision changed"):
                await _data(
                    client,
                    "project_e64pro_edit",
                    node_id=node_id,
                    revision=updated["revision"],
                    **description_edit,
                )
            await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_e64pro",
                        "params": {
                            "node_id": node_id,
                            "revision": revision,
                            "edits": [
                                {
                                    "section": "templates",
                                    "slot": "0",
                                    "action": "insert",
                                    "row": 0,
                                },
                                {
                                    "section": "templates",
                                    "slot": "0",
                                    "action": "sort_function",
                                },
                                {
                                    "section": "templates",
                                    "slot": "0",
                                    "action": "clear",
                                },
                                {
                                    "section": "groups",
                                    "slot": "",
                                    "action": "clear_descriptions",
                                },
                            ],
                        },
                    }
                ],
            )
            assert project.cursor == cursor + 2
            cleared = ET.fromstring(
                (await _data(client, "project_e64pro_read", node_id=node_id))["xml"]
            )
            assert not cleared.findall("templates/Tpl/Commands/TplCmd")
            assert all(
                not item.get("description", "") for item in cleared.findall("groups/*")
            )
            project.undo()
            project.undo()
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id) == updated
            )

            current = project.find_device_by_node_id(node_id)
            input_config = ET.fromstring(updated["xml"])
            logical = input_config.find("gis/GenInput/Instances/EtsInstance")
            assert logical is not None
            logical.set("type", "0")
            logical.set("ref-idx", "-1")
            logical.set("origin", "-1")
            physical = input_config.find("inputs")
            if physical is None:
                physical = ET.SubElement(input_config, "inputs")
            parent = ET.SubElement(
                physical, "DevInput", index="0", noi="1", **{"start-index": "10"}
            )
            instances = ET.SubElement(parent, "Instances")
            ET.SubElement(
                instances,
                "DevInputInstance",
                index="10",
                number="0",
                type="ValueInSensor",
                target="-1",
                **{"ets-index": "255", "ets-detail": "0"},
            )
            project.persist_device_blob(
                current,
                "Dalie64-Backup-Store",
                ET.tostring(input_config, encoding="unicode").encode("utf-16le"),
            )
            initial_inputs = await _data(client, "project_e64pro_read", node_id=node_id)
            await _data(
                client,
                "project_e64pro_edit",
                node_id=node_id,
                revision=initial_inputs["revision"],
                section="gis",
                slot="0",
                action="assign",
                row=0,
                index="10",
            )
            assigned = await _data(client, "project_e64pro_read", node_id=node_id)
            assigned_xml = ET.fromstring(assigned["xml"])
            assert (
                assigned_xml.find("gis/GenInput/Instances/EtsInstance").get("ref-idx")
                == "10"
            )
            assert (
                assigned_xml.find("inputs/DevInput/Instances/DevInputInstance").get(
                    "ets-index"
                )
                == "2"
            )
            project.undo()
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id)
                == initial_inputs
            )
            project.undo()
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id) == updated
            )

            from xknxeditor.dali.report import DiagnosticReport, FailureSummary

            report = DiagnosticReport(
                "2026-11-20T12:00:00+00:00", FailureSummary.decode(bytes(10)), ()
            )
            calls = []

            def run_report(device, op, *, channel, writes):
                calls.append((channel, writes))
                future = Future()
                future.set_result(report)
                return future

            monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
            monkeypatch.setattr(ctx.api.connection, "run_dali", run_report)
            # Give the device an address so it can be used by a bus operation.
            monkeypatch.setattr(
                project.find_device_by_node_id(node_id), "individual_address", "1.1.1"
            )
            report_result = await _data(
                client, "connection_dali_report", node_id=node_id
            )
            assert report_result["summary"]["lamps"] == 0
            assert calls == [(0, False)]
            cached = await _data(
                client, "connection_dali_report", node_id=node_id, refresh=False
            )
            assert cached == report_result and calls == [(0, False)]

            capacity = ET.fromstring(updated["xml"])
            templates = capacity.findall("templates/Tpl")
            for template in templates:
                commands = template.find("Commands")
                if commands is not None:
                    commands.clear()
            commands = templates[0].find("Commands")
            if commands is None:
                commands = ET.SubElement(templates[0], "Commands")
            for _ in range(299):
                ET.SubElement(
                    commands,
                    "TplCmd",
                    func="SetValue",
                    value="0",
                    time="00:00",
                    weekdays="1111111",
                    fadeIn="VFadeIn0",
                )
            await _data(
                client,
                "project_e64pro_import",
                node_id=node_id,
                revision=updated["revision"],
                xml=ET.tostring(capacity, encoding="unicode"),
            )
            limited = await _data(client, "project_e64pro_read", node_id=node_id)
            before = project.cursor
            add = {"section": "templates", "slot": "0", "action": "add"}
            copy = dict(add, action="copy", row=0)
            rejected = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_e64pro",
                        "params": {
                            "node_id": node_id,
                            "revision": limited["revision"],
                            "edits": [add, copy],
                        },
                    }
                ],
            )
            assert rejected["failed"] == 1
            assert rejected["results"][0]["status"] == "error"
            assert "At most 300" in rejected["results"][0]["error"]
            assert project.cursor == before
            assert (
                await _data(client, "project_e64pro_read", node_id=node_id) == limited
            )
            await _data(
                client,
                "project_e64pro_edit",
                node_id=node_id,
                revision=limited["revision"],
                **add,
            )
            full = await _data(client, "project_e64pro_read", node_id=node_id)
            before = project.cursor
            with pytest.raises(Exception, match="At most 300"):
                await _data(
                    client,
                    "project_e64pro_edit",
                    node_id=node_id,
                    revision=full["revision"],
                    **copy,
                )
            too_many = ET.fromstring(full["xml"])
            commands = too_many.find("templates/Tpl/Commands")
            assert commands is not None
            ET.SubElement(commands, "TplCmd", func="SetValue", value="0")
            with pytest.raises(Exception, match="At most 300"):
                await _data(
                    client,
                    "project_e64pro_import",
                    node_id=node_id,
                    revision=full["revision"],
                    xml=ET.tostring(too_many, encoding="unicode"),
                )
            assert project.cursor == before
            assert await _data(client, "project_e64pro_read", node_id=node_id) == full
    finally:
        project.close()


async def test_version_1_of_the_mdt_pro64_gets_no_e64pro_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Its layout is unknown, so nothing is imported for it or sent to it.
    root = Path(__file__).parents[5]
    sample = parse_application_xml(
        (root / "packages/download/tests/fixtures/powertool/21.xml").read_bytes(),
        "M-0007",
    )[0]
    app = Application(
        replace(sample.program, id="M-0083_A-0153-10-297A-O00EF"),
        sample.version,
        "M-0083",
    )
    data = (root / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat").read_bytes()
    xml = e64pro.export_configuration(data).decode("utf-8")
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    monkeypatch.setattr(ctx.api.connection, "_xknx", object())
    try:
        node_id = project.add_device("P-1", "HP-1", "Pro64", app)
        assert node_id is not None
        before = project.cursor
        async with Client(build_server(ctx)) as client:
            with pytest.raises(Exception, match="unavailable"):
                await _data(client, "project_e64pro_import", node_id=node_id, xml=xml)
            for tool, options in (
                ("connection_dali_scan", {}),
                ("connection_dali_identify", {"action": "on"}),
                ("connection_dali_installation", {"installation": "new"}),
                ("connection_dali_installation", {"installation": "post"}),
                ("connection_dali_replace", {"revision": ""}),
            ):
                with pytest.raises(Exception, match="not a DALI gateway"):
                    await _data(client, tool, node_id=node_id, **options)
        assert project.cursor == before
        device = project.find_device_by_node_id(node_id)
        assert device is not None and not device.binary_data
    finally:
        project.close()


_GC16 = ("DaliGC16-Backup-Store", "DaliGC16-Backup-Store.1")


@pytest.mark.parametrize(
    ("app_id", "editable"),
    [
        ("M-0083_A-0154-40-0000", True),
        ("M-0064_A-7313-11-A4B6", False),
        ("M-00EF_A-DA23-11-6593", False),
        ("M-00B6_A-DA23-11-18C6-O00EF", False),
        ("M-019C_A-C030-11-DF04-O00EF", False),
        ("M-019C_A-C030-40-B402-O00EF", False),
    ],
)
async def test_scenes_of_a_gateway_with_two_channels_are_planned(
    tmp_path, monkeypatch, app_id, editable
):
    from xknxeditor.app.plugins.recover.tests.dali_recover_support import _application

    app = _application(app_id, 2)
    fixtures = Path(__file__).parents[5] / "packages/dali/tests/fixtures"
    saved = [
        (fixtures / f"mdt_dali_backup_{name}.dat").read_bytes()
        for name in ("ch0_colour", "ch1")
    ]
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    try:
        node_id = project.add_device("P-1", "HP-1", "Gateway", app)
        for name, data in zip(_GC16, saved, strict=True):
            project.persist_device_blob(project.devices[0], name, data)

        def stored() -> list[bytes | None]:
            return [project.device_binary_data(project.devices[0], n) for n in _GC16]

        gateway = {"node_id": node_id, "channel": 1}
        async with Client(build_server(ctx)) as client:
            state: Any = await _data(client, "project_e64pro_read", **gateway)
            assert state["channels"] == [0, 1]
            assert state["editable"] is editable
            # By its parameter group 1 has a colour temperature; nothing tells of group 3.
            assert state["group_colours"]["0"] == ["2"]
            assert state["group_colours"]["2"] == []
            first: Any = await _data(client, "project_e64pro_read", node_id=node_id)
            assert first["revision"] == e64pro.revision(saved[0])
            with pytest.raises(Exception, match="not supported"):
                await _data(client, "project_e64pro_read", as_export=True, **gateway)
            add = {
                "section": "scenes",
                "slot": "3",
                "action": "add",
                "target": "groups",
                "index": "0",
            }
            call = {**gateway, "revision": state["revision"]}
            if not editable:
                with pytest.raises(Exception, match="not supported"):
                    await _data(client, "project_e64pro_edit", **call, **add)
                assert stored() == saved
                return
            # The revision of one channel does not open the other.
            with pytest.raises(Exception, match="revision changed"):
                await _data(
                    client, "project_e64pro_edit", **{**call, "channel": 0}, **add
                )
            revision: Any = await _data(client, "project_e64pro_edit", **call, **add)
            one, two = stored()
            assert one == saved[0] and two is not None
            assert e64pro.revision(two) == revision
            cursor = project.cursor
            colour = {"section": "scenes", "slot": "3", "row": 0}
            edits = [
                {**colour, "action": "colour", "field": "2", "value": "2700"},
                {**colour, "action": "set", "field": "value", "value": "80"},
            ]
            params = {**gateway, "revision": revision, "edits": edits}
            operations = [{"op": "edit_e64pro", "params": params}]
            await _data(client, "project_batch", operations=operations)
            assert project.cursor == cursor + 1
            one, planned = stored()
            assert one == saved[0] and planned is not None
            item = e64pro.document(planned, e64pro.GC16).find(
                "scenes/Scene[@index='3']/SceneItem"
            )
            assert item is not None
            assert (item.get("color"), item.get("value")) == ("2700", "80")
    finally:
        project.close()


async def test_the_time_control_of_a_gateway_with_two_channels_is_planned(
    tmp_path, monkeypatch
):
    from xknxeditor.app.plugins.recover.tests.dali_recover_support import _application

    app = _application("M-0083_A-0154-40-0000", 2)
    fixtures = Path(__file__).parents[5] / "packages/dali/tests/fixtures"
    saved = [
        (fixtures / f"mdt_dali_backup_{name}.dat").read_bytes()
        for name in ("ch0_colour", "ch1")
    ]
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    try:
        node_id = project.add_device("P-1", "HP-1", "Gateway", app)
        for name, data in zip(_GC16, saved, strict=True):
            project.persist_device_blob(project.devices[0], name, data)
        gateway = {"node_id": node_id, "channel": 1}
        slot = {"section": "templates", "slot": "2"}
        member = {**slot, "action": "member", "target": "groups", "value": "True"}
        async with Client(build_server(ctx)) as client:
            state: Any = await _data(client, "project_e64pro_read", **gateway)
            assert "ColourXY" in state["template_functions"]["2"]
            unknown = {"CallEffect", "CallScene", "ColourHSVW"}
            assert not unknown & set(state["template_functions"]["2"])
            cursor = project.cursor
            edits = [
                {**member, "index": "0"},
                {**slot, "action": "add"},
                {**slot, "action": "set", "row": 0, "field": "time", "value": "06:45"},
                {**slot, "action": "copy", "row": 0},
                {
                    **slot,
                    "action": "set",
                    "row": 1,
                    "field": "func",
                    "value": "ColourTemp",
                },
            ]
            params = {**gateway, "revision": state["revision"], "edits": edits}
            operations = [{"op": "edit_e64pro", "params": params}]
            await _data(client, "project_batch", operations=operations)
            assert project.cursor == cursor + 1
            state = await _data(client, "project_e64pro_read", **gateway)
            # By its parameter the member has a colour temperature and nothing else.
            functions = state["template_functions"]["2"]
            assert [f for f in functions if f.startswith("Colour")] == ["ColourTemp"]
            call = {**gateway, **slot, "revision": state["revision"], "row": 0}
            with pytest.raises(Exception, match="color"):
                await _data(
                    client,
                    "project_e64pro_edit",
                    **call,
                    action="set",
                    field="func",
                    value="ColourXY",
                )
            await _data(client, "project_e64pro_edit", **call, action="remove")
        one, two = (project.device_binary_data(project.devices[0], n) for n in _GC16)
        assert one == saved[0] and two is not None
        template = e64pro.document(two, e64pro.GC16).findall("templates/Tpl")[2]
        assert [dict(e.attrib) for e in template.iter("TplItem")] == [
            {"itemtype": "Dali.DcaApp.Group", "itemindex": "0"}
        ]
        assert [dict(e.attrib) for e in template.iter("TplCmd")] == [
            {
                "func": "ColourTemp",
                "value": "3000",
                "fadeIn": "CFadeIn1",
                "time": "06:45",
                "weekdays": "1111111",
            }
        ]
    finally:
        project.close()


@pytest.mark.parametrize(
    "app_id",
    [
        "M-0064_A-7311-21-35AD-O00EF",
        "M-006C_A-C031-21-DA28-O00EF",
        "M-019C_A-C031-21-9348-O00EF",
        "M-0077_A-DA11-21-A287-O00EF",
    ],
)
async def test_a_read_only_gateway_like_the_p64_is_not_changed_over_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str
) -> None:
    import asyncio
    from concurrent.futures import Future
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from xknxeditor.app.plugins.recover.tests.dali_recover_support import _application

    app = _application(app_id, 1)
    data = (
        Path(__file__).parents[5]
        / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat"
    ).read_bytes()
    ctx = _build_ctx(tmp_path)
    project, service = ctx.api.project, ctx.api.connection
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    monkeypatch.setattr(service, "_xknx", object())
    commissioner = SimpleNamespace(
        maintenance=AsyncMock(return_value={"names": ["Hall", *([""] * 15)]}),
        read_inputs=AsyncMock(return_value=()),
    )
    run_dali = service.run_dali

    def run(device: Any, op: Any, *, channel: int = 0, writes: bool = True) -> Any:
        if writes:  # the real service, which has to refuse it
            return run_dali(device, op, channel=channel, writes=writes)
        future: Future[Any] = Future()
        future.set_result(asyncio.run(op(commissioner)))
        return future

    monkeypatch.setattr(service, "run_dali", run)
    try:
        node_id = project.add_device("P-1", "HP-1", "Gateway", app)
        assert node_id is not None
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        assert project.set_device_individual_address(
            node_id, device.individual_address, "1.1.20"
        )
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        project.persist_device_blob(device, "Dalie64-Backup-Store", data)
        cursor = project.cursor
        path = tmp_path / "slot.xml"
        async with Client(build_server(ctx)) as client:
            state: Any = await _data(client, "project_e64pro_read", node_id=node_id)
            assert state["editable"] is False
            export: Any = await _data(
                client, "project_e64pro_read", node_id=node_id, as_export=True
            )
            call = {"node_id": node_id, "revision": state["revision"]}
            description = {
                "section": "groups",
                "slot": "0",
                "action": "description",
                "value": "Hall",
            }
            edits = (
                {"section": "effects", "slot": "0", "action": "clear"},
                {"section": "gis", "slot": "0", "action": "assign", "row": 0},
                {
                    "section": "groups",
                    "slot": "",
                    "action": "import_descriptions",
                    "field": "txt",
                    "value": "Hall",
                },
                description,
            )
            for edit in edits:
                with pytest.raises(Exception, match="not supported"):
                    await _data(client, "project_e64pro_edit", **call, **edit)
            for section in ("scenes", "effects", "templates"):
                xml: Any = await _data(
                    client,
                    "project_e64pro_export_slot",
                    node_id=node_id,
                    section=section,
                    slot="0",
                )
                path.write_text(xml, encoding="utf-8")
                with pytest.raises(Exception, match="not supported"):
                    await _data(
                        client,
                        "project_e64pro_import_slot",
                        **call,
                        section=section,
                        slot="1",
                        path=str(path),
                    )
            with pytest.raises(Exception, match="not supported"):
                await _data(client, "project_e64pro_import", **call, xml=export["xml"])
            operation = {
                "op": "edit_e64pro",
                "params": {**call, "edits": [description]},
            }
            try:
                batch: Any = await _data(
                    client, "project_batch", operations=[operation]
                )
            except Exception as exc:
                batch = exc
            assert "not supported" in str(batch)

            # Over the bus: whatever writes is refused, what is read is not saved.
            for tool, options in (
                ("connection_dali_program_configuration", {}),
                ("connection_dali_replace", {}),
                *(
                    (
                        "connection_dali_workspace",
                        {"action": action, "section": section},
                    )
                    for action, section in (
                        ("write", "scenes"),
                        ("write", "effects"),
                        ("write", "templates"),
                        ("write", "inputs"),
                        ("test", "scenes"),
                        ("start", "effects"),
                        ("stop", "effects"),
                        ("discover", "inputs"),
                        ("identify", "inputs"),
                        ("function", "ecgs"),
                        ("inhibit", "ecgs"),
                        ("write_names", "groups"),
                        ("write_memory", "mds"),
                    )
                ),
            ):
                with pytest.raises(Exception, match="only read this DALI"):
                    await _data(client, tool, **call, **options)
            for section in ("scenes", "effects", "templates"):
                with pytest.raises(Exception, match="not supported"):
                    await _data(
                        client,
                        "connection_dali_workspace",
                        **call,
                        action="read",
                        section=section,
                    )
            result: Any = await _data(
                client,
                "connection_dali_workspace",
                **call,
                action="read_names",
                section="groups",
            )
            assert result["names"][0] == "Hall"
            result = await _data(
                client,
                "connection_dali_workspace",
                **call,
                action="read",
                section="inputs",
            )
            assert result == {"devices": []}
        assert project.cursor == cursor
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        assert project.device_binary_data(device, "Dalie64-Backup-Store") == data
    finally:
        project.close()


@pytest.mark.parametrize("batch", [False, True])
async def test_a_gateway_without_saved_data_is_planned(tmp_path, monkeypatch, batch):
    from xknxeditor.app.plugins.recover.tests.dali_recover_support import _application

    app = _application("M-0083_A-0154-40-0000", 2)
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    # Of the class, as a preview works on a copy of the project.
    monkeypatch.setattr(type(project), "_resolve_app", lambda *args: app)
    monkeypatch.setattr(type(project), "_application_source", lambda *args: None)
    try:
        node_id = project.add_device("P-1", "HP-1", "Gateway", app)
        gateway = {"node_id": node_id, "channel": 1}
        cursor = project.cursor
        async with Client(build_server(ctx)) as client:
            state: Any = await _data(client, "project_e64pro_read", **gateway)
            assert (state["saved"], state["channels"]) == (False, [0, 1])
            assert state["editable"] and state["group_colours"]["0"] == ["2"]
            assert "<SceneItem" not in state["xml"] and "<TplCmd" not in state["xml"]
            assert project.cursor == cursor
            assert not project.devices[0].binary_data
            with pytest.raises(Exception, match="No saved DALI"):
                await _data(
                    client,
                    "connection_dali_program_configuration",
                    revision=state["revision"],
                    node_id=node_id,
                )
            edit = {"section": "templates", "slot": "0", "action": "add"}
            call = {**gateway, "revision": state["revision"]}
            if batch:
                params = {**call, "edits": [edit]}
                operations = [{"op": "edit_e64pro", "params": params}]
                # The preview starts from the same data, on its own copy of the project.
                shown: Any = await _data(
                    client, "project_batch", operations=operations, dry_run=True
                )
                assert shown["valid"], shown
                assert project.cursor == cursor
                assert not project.devices[0].binary_data
                await _data(client, "project_batch", operations=operations)
            else:
                await _data(client, "project_e64pro_edit", **call, **edit)
            assert project.cursor == cursor + 1
            state = await _data(client, "project_e64pro_read", **gateway)
            assert state["saved"] and state["xml"].count("<TplCmd") == 1
            other: Any = await _data(client, "project_e64pro_read", node_id=node_id)
            assert other["saved"] is False
            assert [e.name for e in project.devices[0].binary_data] == [_GC16[1]]
            with pytest.raises(Exception, match="revision changed"):
                await _data(client, "project_e64pro_edit", **call, **edit)
    finally:
        project.close()
