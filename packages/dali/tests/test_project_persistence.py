"""Byte/shape tests for the MDT DALI ``DaliGC16-Backup-Store`` serializer.

Verifies the document invariants:
    - UTF-16LE encoding, no XML declaration, no BOM
    - fixed container counts (16 groups, 64 devecgs, 64 ecgs, 16 scenes, 16 templates)
    - attribute shapes (hex long address, "True"/"False" booleans, raw-integer fade time)
    - channel-N BinaryData name suffix
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest

from xknxeditor.dali.model import (
    MAX_ECG,
    MAX_GROUP,
    MAX_SCENES,
    DaliBusState,
    EcgState,
    Scene,
    SceneValue,
    Template,
    TemplateCommand,
)
from xknxeditor.dali.project_persistence import (
    BACKUP_STORE_BASE_NAME,
    backup_store_name,
    build_backup_store_xml,
)


def _parse(payload: bytes) -> ET.Element:
    text = payload.decode("utf-16-le")
    return ET.fromstring(text)


def _empty_state(channel: int = 0) -> DaliBusState:
    return DaliBusState(channel=channel)


@pytest.mark.parametrize("level,percent", [(0, 0), (128, 50), (254, 100), (255, 100)])
def test_bus_scene_levels_are_saved_as_percentages(level, percent):
    root = _parse(
        build_backup_store_xml(
            state=_empty_state(),
            scenes=[Scene(0, values=[SceneValue(0, 0, level)])],
            individual_address="1.1.5",
        )
    )
    item = root.find("scenes/Scene/SceneItem")
    assert item is not None and item.get("value") == str(percent)


def test_backup_store_name_channel_suffix() -> None:
    assert backup_store_name(0) == BACKUP_STORE_BASE_NAME
    assert backup_store_name(1) == f"{BACKUP_STORE_BASE_NAME}.1"
    assert backup_store_name(3) == f"{BACKUP_STORE_BASE_NAME}.3"


def test_payload_is_utf16_le_without_declaration_or_bom() -> None:
    payload = build_backup_store_xml(
        state=_empty_state(), individual_address="1.1.5", project_name="P"
    )
    # UTF-16LE encoding of "<device" starts with "<" (0x3C 0x00).
    assert payload[:2] == b"<\x00"
    assert not payload.startswith(b"\xff\xfe") and not payload.startswith(b"\xfe\xff")
    text = payload.decode("utf-16-le")
    assert not text.startswith("<?xml")


def test_root_header_attributes() -> None:
    payload = build_backup_store_xml(
        state=_empty_state(),
        individual_address="1.1.5",
        project_name="MyProj",
        can_restore=False,
        dca_version="3.9.2.0",
    )
    root = _parse(payload)
    assert root.tag == "device"
    assert root.attrib == {
        "CanRestore": "False",
        "IndividualAddress": "1.1.5",
        "Project": "MyProj",
        "type": "gc16",
        "version": "3.9.2.0",
    }


def test_container_counts_are_fixed() -> None:
    payload = build_backup_store_xml(state=_empty_state(), individual_address="1.1.5")
    root = _parse(payload)
    assert len(root.findall("groups/Group")) == MAX_GROUP == 16
    assert len(root.findall("devecgs/DevECG")) == MAX_ECG == 64
    assert len(root.findall("ecgs/ECG")) == MAX_ECG == 64
    assert len(root.findall("scenes/Scene")) == MAX_SCENES == 16


def test_container_order_is_groups_devecgs_ecgs_scenes_templates() -> None:
    payload = build_backup_store_xml(state=_empty_state(), individual_address="1.1.5")
    root = _parse(payload)
    assert [el.tag for el in root] == [
        "groups",
        "devecgs",
        "ecgs",
        "scenes",
        "templates",
    ]


def test_templates_omitted_when_empty_and_appended_last_when_present() -> None:
    tpl = Template(
        index=0,
        mode=1,
        overwritable=True,
        groups=(0, 3),
        ecgs=(5,),
        commands=[
            TemplateCommand(
                func=4,
                hour=6,
                minute=30,
                value=(3000).to_bytes(4, "little"),
                fade_time=7,
                weekdays=0b0111111,
            )
        ],
    )
    with_tpl = build_backup_store_xml(
        state=_empty_state(),
        templates=[tpl],
        individual_address="1.1.5",
    )
    without_tpl = build_backup_store_xml(
        state=_empty_state(), individual_address="1.1.5"
    )
    # ``<templates>`` is always emitted on MDT (fixed 16 slots). An empty-template call still
    # produces the container with all 16 default slots.
    assert _parse(with_tpl).find("templates") is not None
    assert _parse(without_tpl).find("templates") is not None
    assert len(_parse(without_tpl).findall("templates/Tpl")) == 16
    root = _parse(with_tpl)
    assert [el.tag for el in root] == [
        "groups",
        "devecgs",
        "ecgs",
        "scenes",
        "templates",
    ]
    cmd = root.find("templates/Tpl[@index='0']/Commands/TplCmd")
    assert cmd is not None
    assert cmd.attrib["func"] == "ColourTemp"
    assert cmd.attrib["time"] == "06:30"
    assert cmd.attrib["value"] == "3000"
    assert cmd.attrib["fadeIn"] == "CFadeIn5"  # colour func -> C prefix, in seconds
    assert cmd.attrib["weekdays"] == "0111111"


@pytest.mark.parametrize(
    ("mask", "expected"),
    [
        (0x01, "0000001"),
        (0x02, "0000010"),
        (0x04, "0000100"),
        (0x08, "0001000"),
        (0x10, "0010000"),
        (0x20, "0100000"),
        (0x40, "1000000"),
        (0x1F, "0011111"),
        (0x60, "1100000"),
        (0x00, "0000000"),
        (0x7F, "1111111"),
        (0x81, "0000001"),
    ],
)
def test_template_weekdays_preserve_mask_in_xml(mask: int, expected: str) -> None:
    tpl = Template(
        index=0,
        commands=[TemplateCommand(func=1, hour=7, minute=15, weekdays=mask)],
    )
    payload = build_backup_store_xml(
        state=_empty_state(), templates=[tpl], individual_address="1.1.5"
    )
    cmd = _parse(payload).find("templates/Tpl/Commands/TplCmd")
    assert cmd is not None
    assert cmd.attrib["weekdays"] == expected
    assert int(cmd.attrib["weekdays"], 2) == mask & 0x7F


def test_tpl_value_func_uses_v_fade_prefix() -> None:
    tpl = Template(
        index=0,
        mode=0,
        groups=(),
        ecgs=(),
        commands=[
            TemplateCommand(
                func=0, hour=12, minute=0, value=b"\x05\x00\x00\x00", fade_time=3
            )
        ],
    )
    payload = build_backup_store_xml(
        state=_empty_state(), templates=[tpl], individual_address="1.1.5"
    )
    cmd = _parse(payload).find("templates/Tpl/Commands/TplCmd")
    assert cmd is not None
    assert cmd.attrib["fadeIn"] == "VFadeIn3"


def test_devecg_long_address_is_uppercase_6_hex() -> None:
    ecg = EcgState(slot=0, present=True, ecg_type=0, long_address=0x1A2B3C)
    state = DaliBusState(channel=0, ecgs=[ecg])
    payload = build_backup_store_xml(state=state, individual_address="1.1.5")
    first = _parse(payload).find("devecgs/DevECG[@index='0']")
    assert first is not None
    assert first.attrib["long-address"] == "1A2B3C"
    assert first.attrib["short-address"] == "255"


def test_devecg_absent_slot_defaults() -> None:
    payload = build_backup_store_xml(state=_empty_state(), individual_address="1.1.5")
    first = _parse(payload).find("devecgs/DevECG[@index='0']")
    assert first is not None
    assert first.attrib["groupindex"] == "255"
    assert first.attrib["short-address"] == "255"
    assert first.attrib["long-address"] == "FFFFFF"
    assert first.attrib["type"] == "-1"


def test_scene_fade_name_and_item_targets() -> None:
    scene = Scene(
        index=0,
        fade_time=3,
        knx_scene=7,
        values=[
            SceneValue(scene=0, target_index=0, level=200),  # group target
            SceneValue(scene=0, target_index=16, level=128),  # ECG target (index 0)
            SceneValue(
                scene=0, target_index=5, level=255, color=b"\x11\x22\x33\x44"
            ),  # coloured group
        ],
    )
    payload = build_backup_store_xml(
        state=_empty_state(), scenes=[scene], individual_address="1.1.5"
    )
    first_scene = _parse(payload).find("scenes/Scene[@index='0']")
    assert first_scene is not None
    # MDT stores fadeTime as the raw integer, not as the "CFadeInN" enum name.
    assert first_scene.attrib["fadeTime"] == "3"
    assert first_scene.attrib["knxScene"] == "7"
    assert first_scene.attrib["isDirty"] == "False"
    items = first_scene.findall("SceneItem")
    assert len(items) == 3
    assert items[0].attrib["itemtype"] == "Dali.DcaApp.Group"
    assert items[0].attrib["itemindex"] == "0"
    assert items[1].attrib["itemtype"] == "Dali.DcaApp.ECG"
    assert items[1].attrib["itemindex"] == "0"
    assert items[2].attrib["color"] == "17;34;51;68"
    assert items[2].attrib["color-type"] == "8"  # the type is not known: RGBW


def test_templates_always_16_slots_even_when_empty() -> None:
    payload = build_backup_store_xml(state=_empty_state(), individual_address="1.1.5")
    tpls = _parse(payload).findall("templates/Tpl")
    # Verified against the real MDT .knxproj export: all 16 slots are materialised.
    assert len(tpls) == 16
    for i, tpl in enumerate(tpls):
        assert tpl.attrib["index"] == str(i)
        assert tpl.attrib["mode"] == "Disabled"
        assert tpl.attrib["isOverwritable"] == "False"
        assert tpl.find("Members") is not None
        assert tpl.find("Commands") is not None


def test_populated_template_slot_keeps_members_and_commands() -> None:
    tpl = Template(
        index=2,
        mode=1,
        overwritable=True,
        groups=(0, 3),
        ecgs=(5,),
        commands=[
            TemplateCommand(
                func=4,
                hour=6,
                minute=30,
                value=(3000).to_bytes(4, "little"),
                fade_time=7,
                weekdays=0b0111111,
            )
        ],
    )
    payload = build_backup_store_xml(
        state=_empty_state(),
        templates=[tpl],
        individual_address="1.1.5",
    )
    root = _parse(payload)
    all_tpls = root.findall("templates/Tpl")
    assert len(all_tpls) == 16
    populated = root.find("templates/Tpl[@index='2']")
    assert populated is not None
    assert populated.attrib["mode"] == "Enabled"
    cmd = populated.find("Commands/TplCmd")
    assert cmd is not None
    assert cmd.attrib["func"] == "ColourTemp"
    assert cmd.attrib["time"] == "06:30"
    assert cmd.attrib["value"] == "3000"
    assert cmd.attrib["fadeIn"] == "CFadeIn5"
    assert cmd.attrib["weekdays"] == "0111111"


def test_commissioning_flag_derived_from_presence_and_binding() -> None:
    state = DaliBusState(
        channel=0,
        ecgs=[
            EcgState(slot=0, present=True, ecg_type=6, ets_ecg_index=5, group_index=3),
            EcgState(slot=1, present=True, ecg_type=0),  # present but unassigned
            EcgState(slot=2, present=False, ecg_type=0),  # absent
        ],
    )
    payload = build_backup_store_xml(state=state, individual_address="1.1.5")
    ecgs = {el.attrib["index"]: el for el in _parse(payload).findall("ecgs/ECG")}
    assert ecgs["5"].attrib["flags"] == "4"
    assert ecgs["5"].attrib["short-address"] == "0"
    assert ecgs["5"].attrib["type"] == "6"
    assert ecgs["0"].attrib["flags"] == "0"
    assert ecgs["1"].attrib["flags"] == "0"
    assert ecgs["2"].attrib["flags"] == "0"
    physical = _parse(payload).find("devecgs/DevECG[@index='0']")
    assert physical.attrib["short-address"] == "5"


@pytest.mark.parametrize("mode", ["build", "merge"])
@pytest.mark.parametrize("group,flag", [(3, "4"), (16, "4"), (32, "1")])
def test_backup_builders_share_logical_mapping_and_commissioned_flags(
    mode, group, flag
):
    from xknxeditor.dali.project_persistence import merge_commissioning_blob

    state = DaliBusState(
        0,
        ecgs=[
            EcgState(5, present=True, ecg_type=6, ets_ecg_index=9, group_index=group)
        ],
    )
    if mode == "build":
        data = build_backup_store_xml(state=state, individual_address="1.1.5")
    else:
        data = merge_commissioning_blob(
            existing=None,
            state=state,
            assignments=[],
            scenes=[],
            individual_address="1.1.5",
        )
    root = _parse(data)
    assert root.find("devecgs/DevECG[@index='5']").get("short-address") == "9"
    logical = root.find("ecgs/ECG[@index='9']")
    assert logical.get("short-address") == "5"
    assert logical.get("groupindex") == str(group)
    assert logical.get("flags") == flag
    untouched = root.find("ecgs/ECG[@index='5']")
    assert untouched.get("short-address") == "255"
    assert untouched.get("flags") == "0"


def _gateway_scene(index: int, level: int) -> Scene:
    return Scene(
        index=index,
        fade_time=3,
        knx_scene=index + 11,
        values=[SceneValue(scene=index, target_index=2, level=level)],
    )


def test_a_new_merged_blob_takes_the_gateway_scenes_and_version() -> None:
    from xknxeditor.dali.project_persistence import merge_commissioning_blob

    data = merge_commissioning_blob(
        existing=None,
        state=_empty_state(),
        assignments=[],
        scenes=[],
        individual_address="1.1.5",
        dca_version="4.0.0.0",
        gateway_scenes=[_gateway_scene(4, 255)],
    )
    root = _parse(data)
    assert root.get("version") == "4.0.0.0"
    scene = root.find("scenes/Scene[@index='4']")
    assert scene.get("knxScene") == "15"
    item = scene.find("SceneItem")
    assert (item.get("itemindex"), item.get("value")) == ("2", "100")
    # Scenes the gateway did not return keep the defaults.
    assert root.find("scenes/Scene[@index='5']").findall("SceneItem") == []


def test_an_existing_blob_keeps_its_scenes_and_version() -> None:
    from xknxeditor.dali.project_persistence import merge_commissioning_blob

    existing = build_backup_store_xml(
        state=_empty_state(),
        scenes=[_gateway_scene(4, 128)],
        individual_address="1.1.5",
        dca_version="4.0.0.0",
    )
    data = merge_commissioning_blob(
        existing=existing,
        state=_empty_state(),
        assignments=[],
        scenes=[],
        individual_address="1.1.5",
        gateway_scenes=[_gateway_scene(4, 255)],
    )
    root = _parse(data)
    assert root.get("version") == "4.0.0.0"
    item = root.find("scenes/Scene[@index='4']/SceneItem")
    assert item.get("value") == "50"


def test_a_blob_keeps_the_version_its_app_wrote() -> None:
    """Eelectron's app writes the gc16 layout as version 4.0.0.0. A merge or a patch of such a
    blob keeps that version, and a merge with nothing to change returns the blob as it was."""
    from xknxeditor.dali.backup_store import BackupStore, dump_backup_store
    from xknxeditor.dali.model import EcgAssignment
    from xknxeditor.dali.project_persistence import (
        merge_commissioning_blob,
        patch_assignments_in_blob,
        patch_scene_levels_in_blob,
    )

    store = BackupStore.defaults(
        individual_address="1.1.5", project="Demo", version="4.0.0.0"
    )
    store.groups[0].description = "Hall"
    original = dump_backup_store(store)

    unchanged = merge_commissioning_blob(
        existing=original,
        state=_empty_state(),
        assignments=[],
        scenes=[],
        individual_address="1.1.5",
    )
    assert unchanged == original

    assignment = EcgAssignment(slot=3, ets_index=0, group_index=2)
    merged = merge_commissioning_blob(
        existing=original,
        state=_empty_state(),
        assignments=[assignment],
        scenes=[],
        individual_address="1.1.5",
    )
    patched = patch_assignments_in_blob(original, [assignment])
    scenes = patch_scene_levels_in_blob(
        original, [Scene(0, values=[SceneValue(0, 0, 128)])]
    )
    for blob in (merged, patched, scenes):
        assert blob != original
        assert _parse(blob).get("version") == "4.0.0.0"


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize(
    ("func", "value", "fade_time"),
    [
        (1, bytes((128, 0, 0, 0)), 5),  # a level
        (16, bytes((255, 0, 0, 0)), 200),  # the level when switched on
        (17, bytes((3, 0, 0, 0)), 0),  # a scene
        (4, (3000).to_bytes(4, "little"), 7),  # a colour temperature
        (5, bytes((1, 2, 3, 4)), 0),  # XY
        (6, bytes((1, 2, 3, 4)), 15),  # RGBW
        (9, bytes((1, 2, 3, 4)), 9),  # HSV and white
    ],
)
def test_the_gateway_templates_of_a_new_blob_are_programmed_as_they_were_read(
    mode: int, func: int, value: bytes, fade_time: int
) -> None:
    from xknxeditor.dali.configuration import compile_configuration
    from xknxeditor.dali.project_persistence import merge_commissioning_blob
    from xknxeditor.dali.verification import verify_templates

    read = [Template(index, mode=1) for index in range(16)]
    read[3] = Template(
        3,
        mode,
        True,
        groups=(2,),
        ecgs=(9,),
        commands=[TemplateCommand(func, 6, 30, value, fade_time, 0b0011111)],
    )
    blob = merge_commissioning_blob(
        existing=None,
        state=_empty_state(),
        assignments=[],
        scenes=[],
        individual_address="1.1.5",
        gateway_templates=read,
    )
    saved = compile_configuration(blob).templates
    verify_templates(read, saved)
    assert saved[3] == read[3]


def test_a_colour_fade_time_a_backup_cannot_hold_is_refused() -> None:
    from xknxeditor.dali.connection import DaliCommissioningError

    action = TemplateCommand(4, 6, 30, (3000).to_bytes(4, "little"), 2, 127)
    with pytest.raises(DaliCommissioningError, match="colour fade time"):
        build_backup_store_xml(
            state=_empty_state(),
            templates=[Template(0, commands=[action])],
            individual_address="1.1.5",
        )


def test_an_ecg_that_gets_a_group_is_no_member_of_a_template_in_a_new_blob() -> None:
    """The gateway keeps its member bit, but an ECG of a group must not be programmed as one."""
    from xknxeditor.dali.configuration import compile_configuration
    from xknxeditor.dali.model import EcgAssignment
    from xknxeditor.dali.project_persistence import merge_commissioning_blob

    # On the scan ECG 3 is single and ECG 4 is in group 2; the operation swaps this.
    state = _empty_state()
    state.ecgs = [
        EcgState(3, True, 6, ets_ecg_index=3, group_index=16),
        EcgState(4, True, 6, ets_ecg_index=4, group_index=2),
    ]
    action = TemplateCommand(1, 7, 0, bytes((255, 0, 0, 0)), 0, 127)
    blob = merge_commissioning_blob(
        existing=None,
        state=state,
        assignments=[EcgAssignment(3, 3, 5), EcgAssignment(4, 4, 16)],
        scenes=[],
        individual_address="1.1.5",
        gateway_templates=[Template(0, 1, groups=(1,), ecgs=(3, 4), commands=[action])],
    )
    template = compile_configuration(blob).templates[0]
    assert (template.groups, template.ecgs) == ((1,), (4,))
    assert template.commands == [action]


def test_a_gateway_without_a_scene_map_keeps_the_default_scene_numbers() -> None:
    """Number 0, as such scenes are read, would take every scene from its KNX scene."""
    from xknxeditor.dali.configuration import compile_configuration

    read = [Scene(index, knx_mapping_available=False) for index in range(16)]
    blob = build_backup_store_xml(
        state=_empty_state(), scenes=read, individual_address="1.1.5"
    )
    scenes = compile_configuration(blob).scenes
    assert [scene.knx_scene for scene in scenes] == list(range(1, 17))


@pytest.mark.parametrize(
    ("scene", "expected"),
    [
        (Scene(4, knx_scene=0), "0"),  # taken from its KNX scene
        (Scene(4, knx_scene=30), "30"),
        # Read from a gateway without a scene map: number 0 says nothing.
        (Scene(4, knx_scene=0, knx_mapping_available=False), "15"),
    ],
)
def test_a_scene_edit_sets_the_knx_scene(scene: Scene, expected: str) -> None:
    from xknxeditor.dali.project_persistence import merge_commissioning_blob

    existing = build_backup_store_xml(
        state=_empty_state(),
        scenes=[_gateway_scene(4, 128), _gateway_scene(5, 128)],
        individual_address="1.1.5",
    )
    root = _parse(
        merge_commissioning_blob(
            existing=existing,
            state=_empty_state(),
            assignments=[],
            scenes=[scene],
            individual_address="1.1.5",
        )
    )
    edited, other = (root.find(f"scenes/Scene[@index='{i}']") for i in (4, 5))
    assert edited is not None and edited.get("knxScene") == expected
    assert other is not None and other.get("knxScene") == "16"
