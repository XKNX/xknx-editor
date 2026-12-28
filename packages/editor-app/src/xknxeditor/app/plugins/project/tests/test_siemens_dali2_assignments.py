"""Offline Siemens DALI-2 channel assignment reading, editing, validation and undo."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.siemens_dali2_assignments import BLOB_NAME, channel_label
from xknxeditor.prod import parse_application_xml


def build_siemens_dali2_app(
    *,
    twin: bool = False,
    version: str = "30",
    ecg_slots: int = 8,
    sensor_slots: int = 4,
    key_slots: int | None = None,
    channel_count: int = 4,
    brightness_count: int = 2,
    presence_count: int = 2,
    key_pair_count: int = 2,
    line_config: int = 1,
) -> Any:
    """Build a minimal Siemens DALI-2 application XML with real mapping parameter names & memory."""
    if key_slots is None:
        key_slots = 0 if version == "01" else 6
    app_id = f"M-0001_A-9A1{'C' if twin else 'B'}-{version}-ABCD"
    params: list[str] = []
    refs: list[str] = []
    ref_refs: list[str] = []
    offset = 0
    pid_num = 1

    def add_param(
        name: str,
        ptype: str,
        value: int,
        size_bytes: int,
        *,
        access: str = "ReadWrite",
    ) -> None:
        nonlocal offset, pid_num
        pid = f"{app_id}_P-{pid_num}"
        rid = f"{pid}_R-{pid_num}"
        pid_num += 1
        params.append(
            f'<Parameter Id="{pid}" Name="{name}" Text="{name}" '
            f'ParameterType="{app_id}_{ptype}" Value="{value}">'
            f'<Memory CodeSegment="{app_id}_RS-04-00000" Offset="{offset}" BitOffset="0" />'
            f"</Parameter>"
        )
        refs.append(f'<ParameterRef Id="{rid}" RefId="{pid}" Access="{access}" />')
        ref_refs.append(f'<ParameterRefRef RefId="{rid}" />')
        offset += size_bytes

    for line in range(2 if twin else 1):
        add_param(f"DaliLine.{line}.LineConfig", "PT-U8", line_config, 1)
        add_param(f"DaliLine.{line}.ChannelCount", "PT-U8", channel_count, 1)
        add_param(f"DaliLine.{line}.BrightnessSensCount", "PT-U8", brightness_count, 1)
        add_param(f"DaliLine.{line}.PresenceSensCount", "PT-U8", presence_count, 1)
        if key_slots > 0:
            add_param(f"DaliLine.{line}.KeyPairCount", "PT-U8", key_pair_count, 1)
        for slot in range(ecg_slots):
            add_param(
                f"DaliLine.{line}.EcgMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.EcgMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.EcgMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )
        for slot in range(sensor_slots):
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.InstanceNumber",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.Resolution",
                "PT-U8",
                255,
                1,
                access="None",
            )
        for slot in range(sensor_slots):
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.InstanceNumber",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )
        for slot in range(key_slots):
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.InstanceNumber",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )

    xml = f"""<KNX xmlns="http://knx.org/xml/project/20">
      <ManufacturerData><Manufacturer RefId="M-0001"><ApplicationPrograms>
        <ApplicationProgram Id="{app_id}" Name="DALI-2" ApplicationNumber="39452"
          ApplicationVersion="{int(version, 16)}" ProgramType="ApplicationProgram"
          MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0"
          DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
          MinEtsVersion="5.0">
          <Static>
            <Code><RelativeSegment Id="{app_id}_RS-04-00000" Name="Parameters"
              LoadStateMachine="4" Offset="0" Size="{offset}" /></Code>
            <ParameterTypes>
              <ParameterType Id="{app_id}_PT-U8" Name="U8">
                <TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="255" />
              </ParameterType>
              <ParameterType Id="{app_id}_PT-RND" Name="RND">
                <TypeNumber Type="unsignedInt" SizeInBit="32" minInclusive="0" maxInclusive="16777215" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>{"".join(params)}</Parameters>
            <ParameterRefs>{"".join(refs)}</ParameterRefs>
          </Static>
          <Dynamic><ChannelIndependentBlock>
            <ParameterBlock Id="{app_id}_PB-1" Name="Settings" Text="Settings">
              {"".join(ref_refs)}
            </ParameterBlock>
          </ChannelIndependentBlock></Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms></Manufacturer></ManufacturerData>
    </KNX>"""
    return parse_application_xml(xml.encode(), "M-0001")[0]


def _make_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: Any):
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.logger.service import LogService

    project = ProjectService(CatalogService(tmp_path / "catalog.db"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "siemens.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "DALI-2", app)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return project, device


def _cached_blob() -> bytes:
    payload = {
        "RuntimeDataEcgLine1": {
            "2": {
                "EcgName": "Desk",
                "MinDimmValue": "5",
                "TypeOfEcgList": [6],
                "SearchFlags": 0,
            }
        },
        "RuntimeDataSensorLine1": {
            "LineIndex": 0,
            "InterfaceId": 1,
            "FoundSensorsWithInstancesSortedByShortAddress": {
                "0": {
                    "ShortAddress": 0,
                    "Random": 0x123456,
                    "SearchFlags": 0,
                    "Version": 2,
                    "NameFromEts": "Multi",
                    "HasUnlinkedInstances": True,
                    "ListOfInstances": {
                        "0": {
                            "InstanceNumber": 0,
                            "InstanceType": {"InstanceNumber": 3},
                            "InstanceResolution": 1,
                            "NameFromEts": "",
                            "LinkedToSensorNumber": 255,
                            "PhysicalSensorNumber": 64,
                            "PhysicalSensorRandomAddress": 0x123456,
                            "PhysicalSensorSearchFlags": 0,
                        },
                        "1": {
                            "InstanceNumber": 1,
                            "InstanceType": {"InstanceNumber": 4},
                            "InstanceResolution": 12,
                            "NameFromEts": "",
                            "LinkedToSensorNumber": 255,
                            "PhysicalSensorNumber": 64,
                            "PhysicalSensorRandomAddress": 0x123456,
                            "PhysicalSensorSearchFlags": 0,
                        },
                        "2": {
                            "InstanceNumber": 2,
                            "InstanceType": {"InstanceNumber": 1},
                            "InstanceResolution": 1,
                            "NameFromEts": "",
                            "LinkedToSensorNumber": 255,
                            "PhysicalSensorNumber": 64,
                            "PhysicalSensorRandomAddress": 0x123456,
                            "PhysicalSensorSearchFlags": 0,
                        },
                    },
                }
            },
        },
    }
    return json.dumps(payload).encode()


def test_ecg_assign_group_move_unassign_memory_and_undo(tmp_path, monkeypatch):
    app = build_siemens_dali2_app(twin=False, version="30", channel_count=4)
    project, device = _make_project(tmp_path, monkeypatch, app)
    try:
        initial = project.siemens_dali2_assignments(device, 0)
        assert initial.writable is True
        assert initial.active_counts["ecg"] == 4
        assert initial.ecgs == ()

        # Assign two ECGs to the same channel (automatic DALI group).
        after1 = project.edit_siemens_dali2_assignment(
            device, "assign_ecg", short_address=2, channel=1, random_address=0x112233
        )
        assert len(after1.ecgs) == 1
        assert after1.ecgs[0].slot == 2
        assert after1.ecgs[0].channel == 1
        assert after1.ecgs[0].channel_idx == 0

        after2 = project.edit_siemens_dali2_assignment(
            device, "assign_ecg", short_address=5, channel=1, random_address=0x445566
        )
        assert [(e.short_address, e.channel) for e in after2.ecgs] == [(2, 1), (5, 1)]

        # Re-assigning the exact same values is a no-op (no extra undo step).
        cursor = project.cursor
        project.edit_siemens_dali2_assignment(
            device, "assign_ecg", short_address=2, channel=1, random_address=0x112233
        )
        assert project.cursor == cursor

        # Move ECG 2 to channel 3 without re-passing random_address.
        moved = project.edit_siemens_dali2_assignment(
            device, "assign_ecg", short_address=2, channel=3
        )
        ecg2 = next(e for e in moved.ecgs if e.short_address == 2)
        assert ecg2.channel == 3 and ecg2.channel_idx == 2
        assert ecg2.random_address == 0x112233

        # Check encoded parameter memory bytes directly.
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None
        mem = refreshed.encode_to_memory()[f"{app.id}_RS-04-00000"]
        # Header has 5 bytes (LineConfig, ChannelCount, BSensCount, PSensCount, KeyPairCount),
        # slot 2 starts at 5 + 2 * 6 = 17: SA(1) + Rnd(4 big-endian) + ChIdx(1).
        assert mem[17] == 2
        assert int.from_bytes(mem[18:22], "big") == 0x112233
        assert mem[22] == 2

        # Unassign ECG 2 -> resets slot 2 to defaults (255, 0xFFFFFF, 255).
        unassigned = project.edit_siemens_dali2_assignment(
            device, "unassign_ecg", short_address=2
        )
        assert [e.short_address for e in unassigned.ecgs] == [5]
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None
        mem_after = refreshed.encode_to_memory()[f"{app.id}_RS-04-00000"]
        assert mem_after[17] == 255
        assert int.from_bytes(mem_after[18:22], "big") == 0xFFFFFF
        assert mem_after[22] == 255

        # Undo restores ECG 2 on channel 3; redo removes it again.
        assert project.undo()
        assert any(
            e.short_address == 2 and e.channel == 3
            for e in project.siemens_dali2_assignments(device, 0).ecgs
        )
        assert project.redo()
        assert [
            e.short_address for e in project.siemens_dali2_assignments(device, 0).ecgs
        ] == [5]
    finally:
        project.close()


def test_sensor_assignments_sync_blob_and_enforce_conflicts(tmp_path, monkeypatch):
    app = build_siemens_dali2_app(
        twin=False,
        version="30",
        brightness_count=2,
        presence_count=2,
        key_pair_count=2,
    )
    project, device = _make_project(tmp_path, monkeypatch, app)
    try:
        project.persist_device_blob(device, BLOB_NAME, _cached_blob())
        state = project.siemens_dali2_assignments(device, 0)
        assert state.active_counts["key"] == 4
        assert [c.label for c in state.channels["key"]] == [
            "A PB 1-1",
            "A PB 1-2",
            "A PB 2-1",
            "A PB 2-2",
        ]
        assert len(state.cached_sensors) == 1

        # Wrong instance type against cached sensor is rejected before assignment.
        with pytest.raises(ValueError, match="DALI type"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="presence",
                short_address=0,
                instance_number=1,
                channel=2,
            )

        # Assign brightness instance 1 without explicit random_address or resolution -> resolved from cache.
        after_b = project.edit_siemens_dali2_assignment(
            device,
            "assign_sensor",
            kind="brightness",
            short_address=0,
            instance_number=1,
            channel=2,
        )
        assert len(after_b.brightness) == 1
        assert after_b.brightness[0].random_address == 0x123456
        assert after_b.brightness[0].resolution == 12
        assert after_b.brightness[0].channel == 2

        # Assign presence instance 0 and push-button instance 2 on the same physical device.
        project.edit_siemens_dali2_assignment(
            device,
            "assign_sensor",
            kind="presence",
            short_address=0,
            instance_number=0,
            channel=1,
        )
        project.edit_siemens_dali2_assignment(
            device,
            "assign_sensor",
            kind="key",
            short_address=0,
            instance_number=2,
            channel=3,
        )

        # Verify Dali2DcaBinaryData was kept in sync in the same undo steps.
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None
        blob = json.loads(project.device_binary_data(refreshed, BLOB_NAME) or b"{}")
        sensor0 = blob["RuntimeDataSensorLine1"][
            "FoundSensorsWithInstancesSortedByShortAddress"
        ]["0"]
        assert sensor0["ListOfInstances"]["0"]["LinkedToSensorNumber"] == 1
        assert sensor0["ListOfInstances"]["1"]["LinkedToSensorNumber"] == 2
        assert sensor0["ListOfInstances"]["2"]["LinkedToSensorNumber"] == 3
        assert sensor0["HasUnlinkedInstances"] is False

        # Re-assigning the same instance under a different kind is rejected.
        with pytest.raises(ValueError, match="already assigned as brightness"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="presence",
                short_address=0,
                instance_number=1,
                channel=2,
            )

        # Occupied sensor channel is rejected.
        with pytest.raises(ValueError, match="already assigned"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="presence",
                short_address=1,
                instance_number=0,
                channel=1,
                random_address=0x654321,
            )

        # Conflicting Rnd on same short_address (when another instance is mapped) is rejected.
        with pytest.raises(ValueError, match="already mapped"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="presence",
                short_address=0,
                instance_number=5,
                channel=2,
                random_address=0x654321,
            )

        # Unassign key instance 2 -> resets blob LinkedToSensorNumber to 255 & HasUnlinkedInstances=True.
        project.edit_siemens_dali2_assignment(
            device, "unassign_sensor", short_address=0, instance_number=2
        )
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None
        blob2 = json.loads(project.device_binary_data(refreshed, BLOB_NAME) or b"{}")
        sensor0_after = blob2["RuntimeDataSensorLine1"][
            "FoundSensorsWithInstancesSortedByShortAddress"
        ]["0"]
        assert sensor0_after["ListOfInstances"]["2"]["LinkedToSensorNumber"] == 255
        assert sensor0_after["HasUnlinkedInstances"] is True

        # Single undo restores both the KeyMapping parameter and the blob link!
        assert project.undo()
        assert len(project.siemens_dali2_assignments(device, 0).keys) == 1
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None
        blob3 = json.loads(project.device_binary_data(refreshed, BLOB_NAME) or b"{}")
        assert (
            blob3["RuntimeDataSensorLine1"][
                "FoundSensorsWithInstancesSortedByShortAddress"
            ]["0"]["ListOfInstances"]["2"]["LinkedToSensorNumber"]
            == 3
        )
    finally:
        project.close()


def test_twin_line2_is_read_only_and_v01_rejects_keys(tmp_path, monkeypatch):
    app = build_siemens_dali2_app(twin=True, version="01")
    project, device = _make_project(tmp_path, monkeypatch, app)
    try:
        line0 = project.siemens_dali2_assignments(device, 0)
        line1 = project.siemens_dali2_assignments(device, 1)
        assert line0.writable is True
        assert line0.capacities["key"] == 0
        assert line1.writable is False
        assert line1.writable_reason is not None and "Line 2" in line1.writable_reason

        # Line 2 rejects every write action without touching undo history.
        cursor = project.cursor
        with pytest.raises(ValueError, match="Line 2"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_ecg",
                line=1,
                short_address=0,
                channel=1,
                random_address=0x111111,
            )
        with pytest.raises(ValueError, match="Line 2"):
            project.edit_siemens_dali2_assignment(
                device, "unassign_ecg", line=1, short_address=0
            )
        with pytest.raises(ValueError, match="Line 2"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                line=1,
                kind="presence",
                short_address=0,
                instance_number=0,
                channel=1,
                random_address=0x222222,
            )
        assert project.cursor == cursor

        # Version 01 rejects key assignments cleanly.
        with pytest.raises(ValueError, match="not supported"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="key",
                short_address=0,
                instance_number=0,
                channel=1,
                random_address=0x222222,
            )
    finally:
        project.close()


def test_validation_guards_line_config_bools_and_single_instance_rnd_update(
    tmp_path, monkeypatch
):
    app = build_siemens_dali2_app(
        twin=False, version="30", line_config=2, channel_count=4, brightness_count=1
    )
    project, device = _make_project(tmp_path, monkeypatch, app)
    try:
        # Broadcast mode (LineConfig=2) blocks assign.
        assert project.siemens_dali2_assignments(device, 0).active_counts["ecg"] == 0
        with pytest.raises(ValueError, match="normal bus operation"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_ecg",
                short_address=0,
                channel=1,
                random_address=0x111111,
            )

        # Switch LineConfig to 1 (normal bus), assign, then switch back to 2 -> unassign still works!
        ref_lc = device.dynamic_ui.find_parameter_ref("name", "DaliLine.0.LineConfig")
        assert ref_lc is not None
        project.edit_params(device, [(ref_lc, "1")], mode="transfer")

        # Booleans rejected everywhere.
        with pytest.raises(ValueError, match="integer"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_ecg",
                short_address=True,  # type: ignore[arg-type]
                channel=1,
                random_address=0x111111,
            )
        with pytest.raises(ValueError, match="integer"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_ecg",
                short_address=0,
                channel=True,  # type: ignore[arg-type]
                random_address=0x111111,
            )

        # Brightness sensor requires resolution; presence rejects resolution.
        with pytest.raises(ValueError, match="resolution"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="brightness",
                short_address=1,
                instance_number=0,
                channel=1,
                random_address=0x222222,
            )
        with pytest.raises(ValueError, match="resolution"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="presence",
                short_address=1,
                instance_number=0,
                channel=1,
                random_address=0x222222,
                resolution=10,
            )

        # Assign brightness sensor, then replace its random_address (single mapped instance allowed).
        project.edit_siemens_dali2_assignment(
            device,
            "assign_sensor",
            kind="brightness",
            short_address=1,
            instance_number=0,
            channel=1,
            random_address=0x222222,
            resolution=12,
        )
        # Changing a brightness sensor's random_address without specifying resolution must NOT
        # silently inherit the old physical sensor's resolution.
        with pytest.raises(ValueError, match="resolution"):
            project.edit_siemens_dali2_assignment(
                device,
                "assign_sensor",
                kind="brightness",
                short_address=1,
                instance_number=0,
                channel=1,
                random_address=0x333333,
            )
        updated = project.edit_siemens_dali2_assignment(
            device,
            "assign_sensor",
            kind="brightness",
            short_address=1,
            instance_number=0,
            channel=1,
            random_address=0x333333,
            resolution=14,
        )
        assert updated.brightness[0].random_address == 0x333333
        assert updated.brightness[0].resolution == 14

        # Switch back to Broadcast mode -> unassigning stale sensor still works!
        project.edit_params(device, [(ref_lc, "2")], mode="transfer")
        cleared = project.edit_siemens_dali2_assignment(
            device, "unassign_sensor", short_address=1, instance_number=0
        )
        assert cleared.brightness == ()
        assert channel_label(0, "key", 4) == "A PB 2-2"
    finally:
        project.close()


def test_copy_paste_and_clone_do_not_copy_or_overwrite_physical_mappings(
    tmp_path, monkeypatch
):
    app = build_siemens_dali2_app(twin=True, version="30", channel_count=6)
    project, source = _make_project(tmp_path, monkeypatch, app)
    try:
        # Assign ECG on source line 1 and seed raw line 2 values on source & target.
        project.edit_siemens_dali2_assignment(
            source, "assign_ecg", short_address=1, channel=2, random_address=0x111111
        )
        source = project.find_device_by_node_id(source.node_id)
        assert source is not None and source.dynamic_ui is not None
        l2_sa = source.dynamic_ui.find_parameter_ref(
            "name", "DaliLine.1.EcgMapping.0.ShortAddress"
        )
        l2_rnd = source.dynamic_ui.find_parameter_ref(
            "name", "DaliLine.1.EcgMapping.0.Rnd"
        )
        l2_ch = source.dynamic_ui.find_parameter_ref(
            "name", "DaliLine.1.EcgMapping.0.ChannelIdx"
        )
        ch_count = source.dynamic_ui.find_parameter_ref(
            "name", "DaliLine.0.ChannelCount"
        )
        assert l2_sa and l2_rnd and l2_ch and ch_count
        project.edit_params(
            source,
            [(l2_sa, "3"), (l2_rnd, "222222"), (l2_ch, "4"), (ch_count, "8")],
            mode="transfer",
        )

        # Target has its own line 2 mapping that must stay untouched after paste.
        target_id = project.add_device("P-1", "HP-1", "Target", app)
        target = project.find_device_by_node_id(target_id)
        assert target is not None
        project.edit_params(
            target, [(l2_sa, "7"), (l2_rnd, "777777"), (l2_ch, "6")], mode="transfer"
        )

        clip = project.copy_device_config(source.node_id)
        assert clip is not None
        ok, _, _ = project.paste_device_config(target_id, clip)
        assert ok is True

        target_after = project.find_device_by_node_id(target_id)
        assert target_after is not None and target_after.dynamic_ui is not None
        assert target_after.dynamic_ui.get_value(ch_count) == "8"
        assert project.siemens_dali2_assignments(target_after, 0).ecgs == ()
        line2 = project.siemens_dali2_assignments(target_after, 1)
        assert [
            (e.short_address, e.random_address, e.channel_idx) for e in line2.ecgs
        ] == [(7, 777777, 6)]

        # Clone also copies logical parameters without physical mappings.
        (cloned_id,) = project.clone_device(source.node_id)
        cloned = project.find_device_by_node_id(cloned_id)
        assert cloned is not None and cloned.dynamic_ui is not None
        assert cloned.dynamic_ui.get_value(ch_count) == "8"
        assert project.siemens_dali2_assignments(cloned, 0).ecgs == ()
        assert project.siemens_dali2_assignments(cloned, 1).ecgs == ()
    finally:
        project.close()


def test_unknown_blob_instance_types_partial_slots_and_corrupt_counts(
    tmp_path, monkeypatch
):
    app = build_siemens_dali2_app(
        twin=False, version="30", channel_count=4, brightness_count=2
    )
    project, device = _make_project(tmp_path, monkeypatch, app)
    try:
        # Unknown instance type 2 with LinkedToSensorNumber=7 must survive sensor sync.
        payload = json.loads(_cached_blob())
        payload["RuntimeDataSensorLine1"][
            "FoundSensorsWithInstancesSortedByShortAddress"
        ]["0"]["ListOfInstances"]["9"] = {
            "InstanceNumber": 9,
            "InstanceType": {"InstanceNumber": 2},
            "InstanceResolution": 8,
            "NameFromEts": "Abs",
            "LinkedToSensorNumber": 7,
            "PhysicalSensorNumber": 64,
            "PhysicalSensorRandomAddress": 0x123456,
            "PhysicalSensorSearchFlags": 0,
        }
        project.persist_device_blob(device, BLOB_NAME, json.dumps(payload).encode())
        project.edit_siemens_dali2_assignment(
            device,
            "assign_sensor",
            kind="brightness",
            short_address=0,
            instance_number=1,
            channel=1,
        )
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None
        blob = json.loads(project.device_binary_data(refreshed, BLOB_NAME) or b"{}")
        assert (
            blob["RuntimeDataSensorLine1"][
                "FoundSensorsWithInstancesSortedByShortAddress"
            ]["0"]["ListOfInstances"]["9"]["LinkedToSensorNumber"]
            == 7
        )

        # Partially populated ECG slot (SA=5, ChannelIdx=255) is reused, not duplicated.
        ui = refreshed.dynamic_ui
        assert ui is not None
        sa_ref = ui.find_parameter_ref("name", "DaliLine.0.EcgMapping.3.ShortAddress")
        rnd_ref = ui.find_parameter_ref("name", "DaliLine.0.EcgMapping.3.Rnd")
        assert sa_ref and rnd_ref
        project.edit_params(
            refreshed, [(sa_ref, "5"), (rnd_ref, "111111")], mode="transfer"
        )
        after = project.edit_siemens_dali2_assignment(
            refreshed, "assign_ecg", short_address=5, channel=2, random_address=0x222222
        )
        assert [(e.slot, e.short_address, e.channel) for e in after.ecgs] == [(3, 5, 2)]

        # Corrupt/non-numeric ChannelCount or LineConfig disables channels rather than opening all slots.
        refreshed = project.find_device_by_node_id(device.node_id)
        assert refreshed is not None and refreshed.dynamic_ui is not None
        cc_ref = refreshed.dynamic_ui.find_parameter_ref(
            "name", "DaliLine.0.ChannelCount"
        )
        lc_ref = refreshed.dynamic_ui.find_parameter_ref(
            "name", "DaliLine.0.LineConfig"
        )
        assert cc_ref and lc_ref
        refreshed.apply_param_values({cc_ref: "bad"})
        assert project.siemens_dali2_assignments(refreshed, 0).active_counts["ecg"] == 0
        with pytest.raises(ValueError, match="No ECG channels"):
            project.edit_siemens_dali2_assignment(
                refreshed,
                "assign_ecg",
                short_address=0,
                channel=1,
                random_address=0x333333,
            )
        refreshed.apply_param_values({cc_ref: "999"})
        assert project.siemens_dali2_assignments(refreshed, 0).active_counts["ecg"] == 0
        with pytest.raises(ValueError, match="No ECG channels"):
            project.edit_siemens_dali2_assignment(
                refreshed,
                "assign_ecg",
                short_address=0,
                channel=1,
                random_address=0x333333,
            )
        refreshed.apply_param_values({cc_ref: "4", lc_ref: "bad"})
        assert project.siemens_dali2_assignments(refreshed, 0).active_counts["ecg"] == 0
        with pytest.raises(ValueError, match="normal bus operation"):
            project.edit_siemens_dali2_assignment(
                refreshed,
                "assign_ecg",
                short_address=0,
                channel=1,
                random_address=0x333333,
            )
    finally:
        project.close()
