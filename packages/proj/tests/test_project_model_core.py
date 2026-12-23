"""Test the project model produced from core project rows and application digests."""

from __future__ import annotations

import dataclasses
import gzip
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.namespaces.intermediate.allocator_t import Allocator
from xknxeditor.namespaces.intermediate.application_program_channel_t import (
    ApplicationProgramChannel,
    ComObjectParameterBlock,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_bus_interfaces_bus_interface import (
    ApplicationProgramStaticBusInterfacesBusInterface as BusInterface,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_bus_interfaces_bus_interface_access_type import (
    ApplicationProgramStaticBusInterfacesBusInterfaceAccessType as AccessType,
)
from xknxeditor.namespaces.intermediate.com_object_ref_t import ComObjectRef
from xknxeditor.namespaces.intermediate.com_object_security_requirements_t import (
    ComObjectSecurityRequirements as Requirement,
)
from xknxeditor.namespaces.intermediate.enable_t import Enable
from xknxeditor.namespaces.intermediate.module_t_numeric_arg import ModuleNumericArg
from xknxeditor.prod import parse_cache
from xknxeditor.prod.application import Application, ApplicationSource
from xknxeditor.proj.core import application_digest as digests
from xknxeditor.proj.core.application_digest import (
    ApplicationDigest,
    ArgumentDef,
    BlockDef,
    BusInterfaceDef,
    ChannelDef,
    ObjectDef,
    SecurityDigest,
    digest_program,
    digest_security,
)
from xknxeditor.proj.core.project_model import (
    _Builder,  # pyright: ignore[reportPrivateUsage]
    _DeviceContext,  # pyright: ignore[reportPrivateUsage]
)

TOOL = "XKNX Editor 1.2.3"


def test_fixture_project_model_builds_without_gui_imports(tmp_path: Path) -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path

class ForbidEditor:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "editor_gui" or fullname.startswith("editor_gui."):
            raise AssertionError(fullname)

sys.meta_path.insert(0, ForbidEditor())
from packages.proj.tests.project_model_fixture import fixture_model, knxproj_fixture
from xknxproject import XKNXProj

source = knxproj_fixture()
model = fixture_model(source, Path(sys.argv[1]), tool_version="XKNX Editor 1.2.3")
expected = XKNXProj(source).parse()
assert model["communication_objects"]
assert model["communication_objects"] == expected["communication_objects"]
assert model["devices"].keys() == expected["devices"].keys()
""",
            str(tmp_path / "project.xknx"),
        ],
        check=True,
    )


def test_semantics_of_references_and_channels_are_read() -> None:
    program = SimpleNamespace(
        id="M-0001_A-0001-01-0000",
        static=SimpleNamespace(
            bus_interfaces=None,
            com_object_table=None,
            allocators=None,
            com_object_refs=SimpleNamespace(
                com_object_ref=[
                    ComObjectRef(
                        id="M-0001_A-0001-01-0000_O-1_R-1",
                        ref_id="M-0001_A-0001-01-0000_O-1",
                        semantics="knx:dpa.417.52 knx:dpa.417.51 knx:dpa.417.52",
                    ),
                    ComObjectRef(
                        id="M-0001_A-0001-01-0000_O-2_R-2",
                        ref_id="M-0001_A-0001-01-0000_O-2",
                    ),
                ]
            ),
        ),
        dynamic=[
            ApplicationProgramChannel(
                id="M-0001_A-0001-01-0000_CH-1",
                name="Light",
                number="1",
                text="Light {{0}}",
                semantics="knx:fb.417",
            )
        ],
        module_defs=None,
    )

    digest = digest_program(program)  # pyright: ignore[reportArgumentType]

    refs = digest.refs
    assert refs["M-0001_A-0001-01-0000_O-1_R-1"].dpas == ("417.52", "417.51")
    assert refs["M-0001_A-0001-01-0000_O-2_R-2"].dpas is None
    channel = digest.channels["M-0001_A-0001-01-0000_CH-1"]
    assert channel.functional_blocks == ("417",)
    assert channel.text == "Light {{0}}"


# --- the builder on rows of its own ---------------------------------------------------------

_APP = "M-0001_A-0001-01-0000"


def _object(**values: Any) -> ObjectDef:
    defaults: dict[str, Any] = {
        "name": None,
        "text": None,
        "function_text": None,
        "object_size": "1 Bit",
        "flags": (None,) * 6,
        "datapoint_types": "",
    }
    return ObjectDef(**{**defaults, **values})


def _com_object(
    id: int, instance: str, *, channel: str | None = None, ga: int = 1
) -> Any:
    return SimpleNamespace(
        id=id,
        device_id=1,
        ref_id=f"{_APP}_{instance}",
        instance_ref_id=instance,
        channel_id=channel,
        read_flag=None,
        write_flag=True,
        communication_flag=True,
        transmit_flag=None,
        update_flag=None,
        read_on_init_flag=None,
        text_override=None,
        function_text_override=None,
        description_override=None,
        datapoint_type_override=None,
        links=(SimpleNamespace(id=id, group_address_id=ga, is_sending=True),),
    )


def _source(**changes: Any) -> Any:
    device = SimpleNamespace(
        id=1,
        segment_id=1,
        address=7,
        name="Dimmer",
        product_name="Dimming actuator",
        order_number="",
        description="",
        manufacturer_name="",
        product_ref_id="M-0001_H-1_P-1",
        hardware2program_ref_id="M-0001_H-1_HP-1",
        application_program_ref_id=_APP,
        puid=None,
        space_id=None,
        serial_number="",
        last_download=None,
        individual_address_loaded=True,
        application_program_loaded=True,
        communication_part_loaded=True,
        medium_config_loaded=True,
        parameters_loaded=True,
        group_object_tree=(
            '<GroupObjectTree><Nodes><Node Type="Channel" RefId="CH-1" '
            'GroupObjectInstances="O-1_R-1" /></Nodes></GroupObjectTree>'
        ),
        module_instances=[
            SimpleNamespace(
                instance_id="MD-1_M-1_MI-2",
                ref_id="MD-1_M-1",
                arguments=[{"ref_id": "MD-1_A-1", "value": "B"}],
            )
        ],
    )
    values: dict[str, Any] = {
        "project": SimpleNamespace(
            id="P-0001",
            original_project_id="",
            name="Home",
            last_modified="",
            group_address_style="ThreeLevel",
            guid="guid",
            schema_version="23",
        ),
        "areas": [SimpleNamespace(id=1, address=1, name="Area", description="")],
        "lines": [
            SimpleNamespace(id=1, area_id=1, address=1, name="Line", description="")
        ],
        "segments": [SimpleNamespace(id=1, line_id=1, number=0, medium_type="MT-0")],
        "devices": [device],
        "com_objects": [
            _com_object(1, "O-1_R-1", channel="CH-1"),
            _com_object(2, "O-2_R-2", channel="CH-1"),
            _com_object(3, "MD-1_M-1_MI-2_O-3-0_R-3", channel="MD-1_M-1_MI-2_CH-2"),
        ],
        "parameters": {1: {f"{_APP}_MD-1_M-1_MI-2_P-4_R-4": "Hall"}},
        "group_ranges": [],
        "group_addresses": [
            SimpleNamespace(
                id=1,
                group_range_id=1,
                address=2049,
                name="Secure",
                datapoint_type=None,
                description="",
                comment="",
                puid=None,
                source_id="",
            )
        ],
        "spaces": [],
        "functions": [],
        "keyed": {1},
        "trades": [],
    }
    values.update(changes)
    return SimpleNamespace(**values)


_DIGEST = ApplicationDigest(
    application_id=_APP,
    objects={
        f"{_APP}_O-1": _object(name="Switch", text="Output", number=1),
        f"{_APP}_O-2": _object(name="Status", text="Output", number=2),
        f"{_APP}_MD-1_O-3-0": _object(
            name="Button", text="Button {{ChNo}}", number=1, base_number="A-2"
        ),
    },
    refs={
        f"{_APP}_O-1_R-1": _object(ref_id=f"{_APP}_O-1", dpas=("418.62",)),
        f"{_APP}_O-2_R-2": _object(ref_id=f"{_APP}_O-2"),
        f"{_APP}_MD-1_O-3-0_R-3": _object(
            ref_id=f"{_APP}_MD-1_O-3-0",
            text="{{0:Button}} {{ChNo}}",
            text_parameter_ref_id=f"{_APP}_MD-1_P-4_R-4",
        ),
    },
    channels={
        f"{_APP}_CH-1": ChannelDef(
            name="Channel A",
            text="Dimmer A",
            text_parameter_ref_id=None,
            functional_blocks=("418",),
        ),
        f"{_APP}_MD-1_CH-2": ChannelDef(
            name="Buttons",
            text="Buttons {{ChNo}}",
            text_parameter_ref_id=None,
            functional_blocks=None,
        ),
    },
    arguments={
        f"{_APP}_MD-1_A-1": ArgumentDef(name="ChNo", allocates=None, computed=False)
    },
)


def _build(source: Any) -> Any:
    builder = _Builder(source, {1: _DIGEST}, {3: 21})
    return builder.build(tool_version=TOOL, language_code=None)


def test_a_channel_holds_the_objects_its_tree_lists_and_those_stored_for_it() -> None:
    model = _build(_source())

    channels = model["devices"]["1.1.7"]["channels"]
    assert channels["CH-1"]["name"] == "Dimmer A"
    assert channels["CH-1"]["functional_blocks"] == ["418"]
    assert channels["CH-1"]["communication_object_ids"] == [
        "1.1.7/O-1_R-1",
        "1.1.7/O-2_R-2",
    ]
    assert channels["MD-1_M-1_MI-2_CH-2"]["name"] == "Buttons B"


@pytest.mark.parametrize(
    ("comment", "text"),
    [
        (r"{\rtf1\ansi\ansicpg1252 K\'fcche}", "Küche"),
        # What striprtf cannot read: a byte the code page does not have, a character set Python
        # does not know, a control word without its number.
        (r"{\rtf1\ansi\ansicpg1252 K\'fcche \'81}", "Küche \ufffd"),
        (
            r"{\rtf1\ansi{\fonttbl{\f0\fcharset78 Osaka;}}\f0 K\'fcche &amp; Bad}",
            "Küche & Bad",
        ),
        (r"{\rtf1\ansi\uc K\'fcche}", "Küche"),
        # An emoji is stored as two surrogates, which JSON in UTF-8 cannot hold.
        (r"{\rtf1\ansi\uc1 \u-10179?\u-8704?}", "\U0001f600"),
    ],
)
def test_every_comment_of_a_group_address_or_range_is_given_as_text(
    comment: str, text: str
) -> None:
    source = _source()
    source.group_addresses[0].comment = comment
    source.group_ranges = [
        SimpleNamespace(
            id=1,
            parent_id=None,
            name="Main",
            range_start=2048,
            range_end=4095,
            comment=comment,
        )
    ]

    model = _build(source)

    (address,) = model["group_addresses"].values()
    (group_range,) = model["group_ranges"].values()
    assert address["comment"] == text
    assert group_range["comment"] == text


def test_a_device_without_a_stored_tree_gets_its_channels_from_its_objects() -> None:
    source = _source()
    source.devices[0].group_object_tree = ""

    channels = _build(source)["devices"]["1.1.7"]["channels"]

    assert channels["CH-1"]["communication_object_ids"] == [
        "1.1.7/O-1_R-1",
        "1.1.7/O-2_R-2",
    ]
    assert channels["MD-1_M-1_MI-2_CH-2"]["communication_object_ids"] == [
        "1.1.7/MD-1_M-1_MI-2_O-3-0_R-3"
    ]


def test_module_instances_without_stored_arguments_take_the_evaluated_ones() -> None:
    # As the export writes them: a device added in the editor stores its instances with the
    # application's id and without arguments.
    key = "1.1.7/MD-1_M-1_MI-2_O-3-0_R-3"
    source = _source()
    instance = source.devices[0].module_instances[0]
    instance.instance_id = f"{_APP}_MD-1_M-1_MI-2"
    instance.arguments = []
    evaluated = {1: {f"{_APP}_MD-1_M-1_MI-2": [(f"{_APP}_MD-1_A-1", "C")]}}

    model = _Builder(source, {1: _DIGEST}, {3: 21}, None, evaluated).build(
        tool_version=TOOL, language_code=None
    )
    assert model["communication_objects"][key]["text"] == "Hall C"

    # An instance only the evaluation has.
    source.devices[0].module_instances = []
    model = _Builder(source, {1: _DIGEST}, {3: 21}, None, evaluated).build(
        tool_version=TOOL, language_code=None
    )
    assert model["communication_objects"][key]["text"] == "Hall C"

    # Stored arguments win.
    model = _build(_source())
    assert model["communication_objects"][key]["text"] == "Hall B"


def test_an_object_of_a_module_instance_takes_its_arguments_and_text_parameter() -> (
    None
):
    model = _build(_source())

    com_object = model["communication_objects"]["1.1.7/MD-1_M-1_MI-2_O-3-0_R-3"]
    assert com_object["text"] == "Hall B"
    assert com_object["name"] == "Button"
    assert com_object["number"] == 21
    assert com_object["module_def"] == {"definition": "MD-1", "root_number": 1}
    assert com_object["text_parameter"] == {
        "identifier": "MD-1_M-1_MI-2_P-4_R-4",
        "value": "Hall",
    }
    assert com_object["dpts"] == [{"main": 1, "sub": None}]


def test_an_object_takes_the_semantics_of_its_reference() -> None:
    model = _build(_source())

    assert model["communication_objects"]["1.1.7/O-1_R-1"]["dpas"] == ["418.62"]
    assert model["communication_objects"]["1.1.7/O-2_R-2"]["dpas"] is None


def test_an_object_of_a_submodule_instance_is_of_the_submodule_definition() -> None:
    # A submodule instance is named after the instance it is in: the object belongs to the
    # innermost instance its id names, whatever their order.
    room, display = "MD-1_M-1_MI-2", "MD-1_M-1_MI-2_SM-1_M-1_MI-2-1"
    for order in ([room, display], [display, room]):
        context = SimpleNamespace(module_arguments=[(i, []) for i in order])
        definition = _Builder._module_definition  # pyright: ignore[reportPrivateUsage]
        assert definition(context, f"{display}_SM-1_O-3-0_R-1") == "MD-1_SM-1"  # type: ignore[arg-type]
        assert definition(context, f"{room}_O-3-0_R-3") == "MD-1"  # type: ignore[arg-type]


def test_a_group_address_with_a_key_is_data_secure() -> None:
    model = _build(_source())
    assert model["group_addresses"]["1/0/1"]["data_secure"] is True
    assert model["group_addresses"]["1/0/1"]["identifier"] == "GA-x1"

    model = _build(_source(keyed=set()))
    assert model["group_addresses"]["1/0/1"]["data_secure"] is False


def test_objects_the_tree_does_not_list_go_to_their_stored_channel() -> None:
    # O-1_R-1 is in a folder directly under the device: in no channel. O-2_R-2 is in no node of
    # the tree: a channel node of its own. O-3 goes into its channel's empty node in the folder.
    source = _source()
    source.devices[0].group_object_tree = (
        '<GroupObjectTree><Nodes><Node Type="Folder" RefId="PB-1" Text="General" '
        'GroupObjectInstances="O-1_R-1"><Nodes>'
        '<Node Type="Channel" RefId="MD-1_M-1_MI-2_CH-2" />'
        "</Nodes></Node></Nodes></GroupObjectTree>"
    )
    source.com_objects[0].channel_id = None

    model = _build(source)

    device = model["devices"]["1.1.7"]
    assert device["group_object_tree"] == [
        {
            "type": "Folder",
            "identifier": "PB-1",
            "name": "General",
            "communication_object_ids": ["1.1.7/O-1_R-1"],
            "nodes": [
                {
                    "type": "Channel",
                    "identifier": "MD-1_M-1_MI-2_CH-2",
                    "name": "Buttons B",
                    "communication_object_ids": ["1.1.7/MD-1_M-1_MI-2_O-3-0_R-3"],
                    "nodes": [],
                }
            ],
        },
        {
            "type": "Channel",
            "identifier": "CH-1",
            "name": "Dimmer A",
            "communication_object_ids": ["1.1.7/O-2_R-2"],
            "nodes": [],
        },
    ]
    assert list(device["channels"]) == ["MD-1_M-1_MI-2_CH-2", "CH-1"]
    objects = model["communication_objects"]
    assert objects["1.1.7/O-1_R-1"]["channel"] is None
    assert objects["1.1.7/O-2_R-2"]["channel"] == "CH-1"


def test_a_folder_is_named_by_its_parameter_block() -> None:
    source = _source()
    source.devices[0].group_object_tree = (
        '<GroupObjectTree><Nodes><Node Type="Channel" RefId="CH-1"><Nodes>'
        '<Node Type="Folder" RefId="MD-1_M-1_MI-2_PB-5" GroupObjectInstances="O-1_R-1" />'
        '<Node Type="Folder" RefId="PB-6" GroupObjectInstances="O-2_R-2" />'
        "</Nodes></Node></Nodes></GroupObjectTree>"
    )
    digest = dataclasses.replace(
        _DIGEST,
        blocks={
            f"{_APP}_MD-1_PB-5": BlockDef(
                name="Keys",
                text="Keys {{ChNo}}: {{0:none}}",
                text_parameter_ref_id=f"{_APP}_MD-1_P-4_R-4",
            ),
            # Only a text parameter that is not set: the block's name.
            f"{_APP}_PB-6": BlockDef(
                name="Spare", text="{{0}}", text_parameter_ref_id=None
            ),
        },
    )

    model = _Builder(source, {1: digest}, {3: 21}).build(
        tool_version=TOOL, language_code=None
    )

    channel, module_channel = model["devices"]["1.1.7"]["group_object_tree"]
    assert [node["name"] for node in channel["nodes"]] == ["Keys B: Hall", "Spare"]
    assert module_channel["identifier"] == "MD-1_M-1_MI-2_CH-2"
    # The objects of its folders are the channel's.
    assert model["devices"]["1.1.7"]["channels"]["CH-1"][
        "communication_object_ids"
    ] == ["1.1.7/O-1_R-1", "1.1.7/O-2_R-2"]


def _allocating(**changes: Any) -> ApplicationDigest:
    """:data:`_DIGEST` with ``ChNo`` drawn from the allocator ``L-1`` (start 100, 10 each)."""
    argument: dict[str, Any] = {
        "name": "ChNo",
        "allocates": 10,
        "computed": True,
        "allocator": True,
    }
    return dataclasses.replace(
        _DIGEST,
        arguments={f"{_APP}_MD-1_A-1": ArgumentDef(**{**argument, **changes})},
        allocators={f"{_APP}_L-1": 100},
        allocator_modules={f"{_APP}_L-1": 1},
    )


def _arguments(
    digest: ApplicationDigest, value: str, instance: str = "MD-1_M-1_MI-3"
) -> dict[str, str]:
    context = _DeviceContext(
        row=SimpleNamespace(),  # type: ignore[arg-type]
        ia="1.1.7",
        application=_APP,
        digest=digest,
        parameters={},
        module_arguments=[(instance, [(f"{_APP}_MD-1_A-1", value)])],
    )
    return context.arguments_for(f"{instance}_O-3-0_R-3")


def test_an_allocated_module_argument_takes_its_instance_s_value() -> None:
    # The third instance: start + 2 * Allocates; a stored number as it is.
    assert _arguments(_allocating(), "L-1") == {"ChNo": "120"}
    assert _arguments(_allocating(), "42") == {"ChNo": "42"}
    source = _source()
    source.devices[0].module_instances[0].arguments[0]["value"] = "L-1"
    model = _Builder(source, {1: _allocating()}, {3: 21}).build(
        tool_version=TOOL, language_code=None
    )
    text = model["communication_objects"]["1.1.7/MD-1_M-1_MI-2_O-3-0_R-3"]["text"]
    assert text == "Hall 110"


def test_a_module_argument_without_an_allocated_value_keeps_its_placeholder() -> None:
    # Several modules draw from the allocator, an unknown allocator, an offset to a base
    # value, an argument of a submodule.
    several = dataclasses.replace(_allocating(), allocator_modules={f"{_APP}_L-1": 2})
    assert _arguments(several, "L-1") == {}
    assert _arguments(_allocating(), "L-2") == {}
    assert _arguments(_allocating(base_value=True), "L-1") == {}
    assert _arguments(_allocating(base_value=True, allocator=False), "7") == {}
    assert _arguments(_allocating(), "L-1", "MD-1_M-1_MI-3_SM-1_M-1_MI-3-1") == {}
    assert _arguments(_allocating(allocates=None), "L-1") == {}


@pytest.mark.parametrize(
    ("value", "allocator_users", "allocates", "expected"),
    [
        # A number as it is.
        ("42", 2, 10, 43),
        # The allocator's start plus Allocates per instance before the second, also when
        # two modules draw from it.
        ("L-1", 2, 10, 111),
        ("L-1", 1, 10, 111),
        # Without Allocates, or of an allocator the program lacks: the root number.
        ("L-1", 1, None, 1),
        ("L-2", 1, 10, 1),
    ],
)
def test_module_number_fallback_follows_xknxproject_s_rule(
    value: str,
    allocator_users: int,
    allocates: int | None,
    expected: int,
) -> None:
    source = _source()
    source.devices[0].module_instances[0].arguments[0]["value"] = value
    object_id = f"{_APP}_MD-1_O-3-0"
    digest = dataclasses.replace(
        _allocating(allocates=allocates),
        objects={
            **_DIGEST.objects,
            object_id: dataclasses.replace(
                _DIGEST.objects[object_id], base_number=f"{_APP}_MD-1_A-1"
            ),
        },
        allocator_modules={f"{_APP}_L-1": allocator_users},
    )
    model = _Builder(source, {1: digest}, {}).build(
        tool_version=TOOL, language_code=None
    )
    co = model["communication_objects"]["1.1.7/MD-1_M-1_MI-2_O-3-0_R-3"]
    assert co["number"] == expected


def test_a_submodule_s_base_number_adds_its_base_value() -> None:
    channel = "MD-1_M-1_MI-3"
    sub = f"{channel}_SM-1_M-1_MI-3-1-2"
    digest = dataclasses.replace(
        _DIGEST,
        arguments={
            f"{_APP}_MD-1_A-1": ArgumentDef(
                name="Base", allocates=10, computed=True, allocator=True
            ),
            f"{_APP}_MD-1_SM-1_A-1": ArgumentDef(
                name="Offset",
                allocates=1,
                computed=True,
                allocator=True,
                base_value=True,
                base_value_ref=f"{_APP}_MD-1_A-1",
            ),
        },
        allocators={f"{_APP}_L-1": 100, f"{_APP}_MD-1_L-1": 2},
    )

    def base(channel_value: str | None, sub_value: str) -> int:
        instances = [(sub, [(f"{_APP}_MD-1_SM-1_A-1", sub_value)])]
        if channel_value is not None:
            instances.append((channel, [(f"{_APP}_MD-1_A-1", channel_value)]))
        context = _DeviceContext(
            row=SimpleNamespace(),  # type: ignore[arg-type]
            ia="1.1.7",
            application=_APP,
            digest=digest,
            parameters={},
            module_arguments=instances,
        )
        return context.object_number_base(
            f"{sub}_SM-1_O-1_R-1", f"{_APP}_MD-1_SM-1_A-1"
        )

    # The third channel's base (100 + 2 * 10) plus the second input's (2 + 1).
    assert base("L-1", "MD-1_L-1") == 120 + 3
    # The channel's base as a number; the submodule's own number as it is.
    assert base("40", "MD-1_L-1") == 40 + 3
    assert base("L-1", "7") == 7
    # Without the channel's instance only the submodule's own allocation counts.
    assert base(None, "MD-1_L-1") == 3


def test_trades_of_the_rows() -> None:
    def trade(id: int, parent: int | None, order: int, *devices: int) -> Any:
        return SimpleNamespace(
            id=id,
            parent_id=parent,
            order=order,
            source_id="" if id == 3 else f"P-0001-0_T-{id}",
            name=f"Trade {id}",
            number="",
            description="",
            puid=None,
            devices=[
                SimpleNamespace(id=i, device_id=d, order=i)
                for i, d in enumerate(devices)
            ],
        )

    # Trade 2 lists the device after its sub-trade 3 does; a device on no line is left out.
    model = _build(
        _source(trades=[trade(1, None, 1), trade(2, None, 0, 1, 9), trade(3, 2, 0, 1)])
    )

    assert [t["identifier"] for t in model["trades"]] == [
        "P-0001-0_T-2",
        "P-0001-0_T-1",
    ]
    assert model["trades"][0]["devices"] == ["1.1.7"]
    assert model["trades"][0]["trades"][0]["identifier"] == "T-x3"
    assert model["devices"]["1.1.7"]["trade_id"] == "T-x3"


def test_the_digest_holds_blocks_allocators_and_how_arguments_are_computed() -> None:
    module = SimpleNamespace(
        arguments=SimpleNamespace(
            argument=[
                SimpleNamespace(id=f"{_APP}_MD-1_A-1", name="ChNo", allocates=10),
                SimpleNamespace(id=f"{_APP}_MD-1_A-2", name="Base", allocates=None),
                SimpleNamespace(id=f"{_APP}_MD-1_A-3", name="Plain", allocates=None),
            ]
        ),
        static=SimpleNamespace(
            bus_interfaces=None,
            com_objects=None,
            com_object_refs=None,
            allocators=SimpleNamespace(
                allocator=[
                    Allocator(id=f"{_APP}_MD-1_L-2", name="M", start=5, max_inclusive=9)
                ]
            ),
        ),
        dynamic=[
            ModuleNumericArg(ref_id=f"{_APP}_MD-1_A-1", allocator_ref_id=f"{_APP}_L-1"),
            ModuleNumericArg(ref_id=f"{_APP}_MD-1_A-1", allocator_ref_id=f"{_APP}_L-1"),
            ModuleNumericArg(ref_id=f"{_APP}_MD-1_A-2", base_value="A-1"),
            ModuleNumericArg(ref_id=f"{_APP}_MD-1_A-3", value=3),
        ],
        sub_module_defs=None,
    )
    program = SimpleNamespace(
        id=_APP,
        static=SimpleNamespace(
            bus_interfaces=None,
            com_object_table=None,
            com_object_refs=None,
            allocators=SimpleNamespace(
                allocator=[
                    Allocator(id=f"{_APP}_L-1", name="L", start=100, max_inclusive=200)
                ]
            ),
        ),
        dynamic=[
            ComObjectParameterBlock(
                id=f"{_APP}_PB-1",
                name="Block",
                text="General",
                text_parameter_ref_id=f"{_APP}_P-1_R-1",
            )
        ],
        module_defs=SimpleNamespace(module_def=[module]),
    )

    digest = digest_program(program)  # pyright: ignore[reportArgumentType]

    assert digest.blocks == {
        f"{_APP}_PB-1": BlockDef(
            name="Block", text="General", text_parameter_ref_id=f"{_APP}_P-1_R-1"
        )
    }
    assert digest.allocators == {f"{_APP}_L-1": 100, f"{_APP}_MD-1_L-2": 5}
    assert digest.allocator_modules == {f"{_APP}_L-1": 2}
    chno, base, plain = (digest.arguments[f"{_APP}_MD-1_A-{i}"] for i in (1, 2, 3))
    assert (chno.computed, chno.allocator, chno.base_value) == (True, True, False)
    assert (base.computed, base.allocator, base.base_value) == (True, False, True)
    assert (plain.computed, plain.allocator, plain.base_value) == (False, False, False)


def test_the_digest_holds_the_bus_interfaces_in_order() -> None:
    # The security domains read them: with the digest cached, no program has to be loaded.
    program = SimpleNamespace(
        id=_APP,
        static=SimpleNamespace(
            com_object_table=None,
            com_object_refs=None,
            allocators=None,
            bus_interfaces=SimpleNamespace(
                bus_interface=[
                    BusInterface(
                        id=f"{_APP}_BI-2",
                        address_index=1,
                        access_type=AccessType.TUNNELING,
                    ),
                    BusInterface(
                        id=f"{_APP}_BI-1",
                        address_index=0,
                        access_type=AccessType.INTERNAL,
                    ),
                ]
            ),
        ),
        dynamic=None,
        module_defs=None,
    )

    digest = digest_program(program)  # pyright: ignore[reportArgumentType]

    assert digest.bus_interfaces == (
        BusInterfaceDef(f"{_APP}_BI-2", "Tunneling", 1),
        BusInterfaceDef(f"{_APP}_BI-1", "Internal", 0),
    )
    program.static.bus_interfaces = None
    assert digest_program(program).bus_interfaces == ()  # pyright: ignore[reportArgumentType]


def _security_program() -> Any:
    """A program with objects of its own and of a module within a module."""

    def objects(prefix: str, *values: dict[str, Any]) -> list[Any]:
        unset = dict.fromkeys(
            f"{name}_flag" for name in digests.FLAG_NAMES if name != "communication"
        )
        return [
            SimpleNamespace(
                **{
                    "id": f"{prefix}_O-{number}",
                    "communication_flag": Enable.ENABLED,
                    "security_required": Requirement.NONE,
                }
                | unset
                | value
            )
            for number, value in enumerate(values, start=1)
        ]

    def refs(prefix: str, *values: dict[str, Any]) -> Any:
        return SimpleNamespace(
            com_object_ref=[
                ComObjectRef(
                    id=f"{prefix}_O-{value['object']}_R-{number}",
                    ref_id=f"{prefix}_O-{value.pop('object')}",
                    **value,
                )
                for number, value in enumerate(values, start=1)
            ]
        )

    def module(module_id: str, subs: list[Any], *requirements: Requirement) -> Any:
        return SimpleNamespace(
            static=SimpleNamespace(
                com_objects=SimpleNamespace(
                    com_object=objects(
                        module_id, *({"security_required": r} for r in requirements)
                    )
                ),
                com_object_refs=refs(module_id, {"object": 1}),
            ),
            sub_module_defs=SimpleNamespace(module_def=subs) if subs else None,
        )

    sub = module(f"{_APP}_MD-1_SM-1", [], Requirement.AUTH)
    return SimpleNamespace(
        id=_APP,
        static=SimpleNamespace(
            com_object_table=SimpleNamespace(
                com_object=objects(
                    _APP,
                    {
                        "transmit_flag": Enable.ENABLED,
                        "security_required": Requirement.AUTH_AND_CONF,
                    },
                )
            ),
            com_object_refs=refs(
                _APP,
                {"object": 1},
                {
                    "object": 1,
                    "transmit_flag": Enable.DISABLED,
                    "read_flag": Enable.ENABLED,
                    "security_required": Requirement.NONE,
                },
                # Of an object the program does not have.
                {"object": 9, "read_on_init_flag": Enable.ENABLED},
            ),
        ),
        module_defs=SimpleNamespace(
            module_def=[
                module(f"{_APP}_MD-1", [sub], Requirement.NONE),
                module(f"{_APP}_MD-2", [], Requirement.NONE),
            ]
        ),
    )


def _set_flags(digest: SecurityDigest, ref_id: str) -> set[str]:
    return {name for name, value in digest.flags(ref_id).items() if value}


def test_the_security_digest_puts_a_ref_over_its_object() -> None:
    digest = digest_security(_security_program())
    assert _set_flags(digest, f"{_APP}_O-1_R-1") == {"communication", "transmit"}
    assert digest.requires_security(f"{_APP}_O-1_R-1")
    assert _set_flags(digest, f"{_APP}_O-1_R-2") == {"communication", "read"}
    assert not digest.requires_security(f"{_APP}_O-1_R-2")
    assert _set_flags(digest, f"{_APP}_O-9_R-3") == {"read_on_init"}
    assert not digest.requires_security(f"{_APP}_O-9_R-3")


def test_the_security_digest_knows_module_instances_and_unknown_objects() -> None:
    digest = digest_security(_security_program())
    assert set(digest.refs) >= {f"{_APP}_MD-1_O-1_R-1", f"{_APP}_MD-1_SM-1_O-1_R-1"}
    assert digest.requires_security(f"{_APP}_MD-1_SM-1_O-1_R-1")
    assert _set_flags(digest, f"{_APP}_MD-1_M-1_MI-1_O-1_R-1") == {"communication"}
    # By the end of its id, as an object of the program itself comes first.
    assert digest.requires_security(f"{_APP}_MD-1_M-1_MI-1_O-1_R-1")
    assert digest.flags("M-9_A-9_O-9_R-9") == {}
    assert not digest.requires_security("M-9_A-9_O-9_R-9")


@pytest.fixture
def digest_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Application, ApplicationDigest, list[object]]:
    source = ApplicationSource("a" * 64, "de-DE,en-US", tmp_path)
    app = Application.unloaded(
        _APP,
        "App",
        "1",
        "M-0001",
        lambda: pytest.fail("unexpected loader"),
        source=source,
    )
    digest = dataclasses.replace(
        _DIGEST,
        refs={
            "absent": _object(text=None, function_text="", dpas=None),
            "empty": _object(text="", function_text=None, dpas=()),
        },
        channels={"CH": ChannelDef("Channel", None, "", ())},
        arguments={"A": ArgumentDef("Base", 0, True, allocator=True)},
        allocators={"L": 0},
        allocator_modules={"L": 1},
        blocks={"PB": BlockDef(None, "", None)},
        bus_interfaces=(BusInterfaceDef("BI-1", "Tunneling", 1),),
    )
    extracted: list[object] = []

    def extract(program: object) -> ApplicationDigest:
        extracted.append(program)
        return digest

    monkeypatch.setattr(digests, "_cache", {})
    monkeypatch.setattr(Application, "program", property(lambda _: object()))
    monkeypatch.setattr(digests, "digest_program", extract)
    return app, digest, extracted


def test_programs_without_a_content_hash_do_not_share_digests(
    digest_cache: tuple[Application, ApplicationDigest, list[object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two programs with the same ID and version but no archive hash (or no valid one) can
    # differ: each gets its own digest, and none is kept.
    app, digest, _ = digest_cache
    other = dataclasses.replace(digest, allocators={"L-1": 99})
    monkeypatch.setattr(digests, "digest_program", lambda program: program)
    for source in (None, ApplicationSource("unknown", "en", Path())):
        first = SimpleNamespace(
            id=app.id, version=app.version, source=source, program=digest
        )
        second = SimpleNamespace(
            id=app.id, version=app.version, source=source, program=other
        )
        assert digests.application_digest(first, "en") is digest
        assert digests.application_digest(second, "en") is other
    assert digests._cache == {}  # pyright: ignore[reportPrivateUsage]


def test_digest_disk_round_trip(
    digest_cache: tuple[Application, ApplicationDigest, list[object]],
) -> None:
    app, digest, extracted = digest_cache
    assert digests.application_digest(app, "de-DE,en-US") == digest
    digests._cache.clear()  # pyright: ignore[reportPrivateUsage]
    restored = digests.application_digest(app, "de-DE,en-US")
    assert restored == digest
    assert restored is not digest
    assert len(extracted) == 1


@pytest.mark.parametrize(
    "changed", ["language", "content", "version", "schema", "parser"]
)
def test_digest_cache_key_separates_entries(
    digest_cache: tuple[Application, ApplicationDigest, list[object]],
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    app, digest, extracted = digest_cache
    assert digests.application_digest(app, "de-DE,en-US") == digest
    assert app.source is not None
    if changed == "language":
        language = "en-US,de-DE"
        app.source = dataclasses.replace(app.source, language=language)
    elif changed == "content":
        app.source = dataclasses.replace(app.source, archive_hash="b" * 64)
    elif changed == "version":
        app.version = "2"
    elif changed == "schema":
        monkeypatch.setattr(digests, "_DIGEST_VERSION", 0)
    else:
        monkeypatch.setattr(parse_cache, "CACHE_VERSION", "parser-fix")
    assert app.source.language is not None
    assert digests.application_digest(app, app.source.language) == digest
    assert len(extracted) == 2
    assert len(list(app.source.cache_dir.rglob("*.json.gz"))) == 2


@pytest.mark.parametrize("damage", ["truncated", "gzip", "wrong key", "wrong field"])
def test_invalid_digest_is_replaced(
    digest_cache: tuple[Application, ApplicationDigest, list[object]], damage: str
) -> None:
    app, digest, extracted = digest_cache
    assert app.source is not None
    assert digests.application_digest(app, "de-DE,en-US") == digest
    (path,) = app.source.cache_dir.rglob("*.json.gz")
    original = path.read_bytes()
    if damage == "truncated":
        path.write_bytes(original[:-4])
    elif damage == "gzip":
        path.write_bytes(b"not gzip")
    else:
        entry = json.loads(gzip.decompress(original))
        if damage == "wrong key":
            entry["key"][0] = -1
        else:
            entry["digest"]["refs"]["empty"]["text"] = False
        path.write_bytes(gzip.compress(json.dumps(entry).encode()))
    digests._cache.clear()  # pyright: ignore[reportPrivateUsage]
    assert digests.application_digest(app, "de-DE,en-US") == digest
    assert len(extracted) == 2
    digests._cache.clear()  # pyright: ignore[reportPrivateUsage]
    assert digests.application_digest(app, "de-DE,en-US") == digest
    assert len(extracted) == 2


@pytest.fixture
def secure_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, list[int]]:
    """An application whose program is made when it is loaded, and the loads so far."""
    program, loads = _security_program(), list[int]()

    class Loading:
        id = _APP
        version = "1"
        source = ApplicationSource("a" * 64, "de-DE,en-US", tmp_path / "cache")

        @property
        def program(self) -> Any:
            loads.append(1)
            return program

    monkeypatch.setattr(digests, "_security_cache", {})
    return Loading(), loads


@pytest.mark.parametrize("damage", [None, "truncated", "wrong field", "other program"])
def test_the_security_digest_is_read_from_the_program_once(
    secure_app: tuple[Any, list[int]], damage: str | None
) -> None:
    app, loads = secure_app
    digest = digests.security_digest(app)
    assert digests.security_digest(app) is digest
    assert len(loads) == 1
    (path,) = app.source.cache_dir.rglob("*.json.gz")
    if damage == "truncated":
        path.write_bytes(path.read_bytes()[:-4])
    elif damage is not None:
        entry = json.loads(gzip.decompress(path.read_bytes()))
        if damage == "wrong field":
            entry["digest"]["refs"][f"{_APP}_O-1_R-1"] = "5"
        else:
            entry["digest"]["application_id"] = "M-0001_A-0002-01-0000"
        path.write_bytes(gzip.compress(json.dumps(entry).encode()))
    # Started again: from the disk, and from the program only when that is damaged.
    for _ in range(2):
        digests._security_cache.clear()  # pyright: ignore[reportPrivateUsage]
        assert digests.security_digest(app) == digest
    assert len(loads) == (1 if damage is None else 2)


def test_the_security_digest_works_without_a_cache_folder(
    secure_app: tuple[Any, list[int]],
) -> None:
    # A file is where the folder should be, as good as a folder that cannot be written.
    app, loads = secure_app
    app.source.cache_dir.write_text("")
    digest = digests.security_digest(app)
    assert digest.requires_security(f"{_APP}_O-1_R-1")
    assert digests.security_digest(app) is digest
    assert len(loads) == 1


def test_a_product_imported_again_has_a_security_digest_of_its_own(
    secure_app: tuple[Any, list[int]],
) -> None:
    app, loads = secure_app
    assert digests.security_digest(app).requires_security(f"{_APP}_O-1_R-1")
    app.program.static.com_object_table.com_object[
        0
    ].security_required = Requirement.NONE
    loads.clear()
    app.source = dataclasses.replace(app.source, archive_hash="b" * 64)
    assert not digests.security_digest(app).requires_security(f"{_APP}_O-1_R-1")
    assert len(loads) == 1


def test_concurrent_digest_writes_replace_whole_files(
    digest_cache: tuple[Application, ApplicationDigest, list[object]],
) -> None:
    app, digest, _ = digest_cache
    path, key = digests._cache_entry(app, "de-DE,en-US")  # pyright: ignore[reportPrivateUsage]
    assert path is not None
    alternate = dataclasses.replace(digest, allocators={"L": 5})

    def write(value: ApplicationDigest) -> ApplicationDigest | None:
        digests._write_digest(path, key, value)  # pyright: ignore[reportPrivateUsage]
        return digests._read_digest(path, key)  # pyright: ignore[reportPrivateUsage]

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(
            result in (digest, alternate)
            for result in pool.map(write, [digest, alternate] * 8)
        )
    assert list(path.parent.iterdir()) == [path]


def test_a_step_refused_by_another_open_file_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Windows refuses to replace or open a file another thread has open for a moment.
    monkeypatch.setattr(digests.time, "sleep", lambda _seconds: None)
    refusals = [PermissionError(13, "sharing violation")] * 2

    def step() -> str:
        if refusals:
            raise refusals.pop()
        return "done"

    assert digests._shared(step) == "done"  # pyright: ignore[reportPrivateUsage]

    def always() -> str:
        raise PermissionError(13, "sharing violation")

    with pytest.raises(PermissionError):
        digests._shared(always)  # pyright: ignore[reportPrivateUsage]
