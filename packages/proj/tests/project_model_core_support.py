from __future__ import annotations

from types import SimpleNamespace
from typing import Any

TOOL = "XKNX Editor 1.2.3"


_APP = "M-0001_A-0001-01-0000"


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
