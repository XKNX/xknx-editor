from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.dali.gira import (
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    UNUSED_TYPE_BYTE,
    encode_ibn_b64,
)
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    UNASSIGNED_LONG_ADDRESS,
)


def _fake_gira_device(
    app_id: str = "M-0008_A-C030-22-8D1A-O000A",
    *,
    line: int = 0,
    with_sensors: bool = True,
) -> tuple[Any, dict[str, str]]:
    prefix = f"_IBN_S{line + 1}_"
    param_names = {
        f"R_{line}_1": f"{prefix}Projekt ID",
        f"R_{line}_2": f"{prefix}Langadressen",
        f"R_{line}_3": f"{prefix}Gruppenzuordnungen",
        f"R_{line}_4": f"{prefix}Gerätetypen",
        f"R_{line}_5": f"{prefix}Gerätetypen Sub",
    }
    if with_sensors:
        param_names.update(
            {
                f"R_{line}_6": f"{prefix}Sensoren Langadressen",
                f"R_{line}_7": f"{prefix}Sensoren Instanztypen",
                f"R_{line}_8": f"{prefix}Sensoren Subinfo",
            }
        )
    # Include a non-top-level module ref that must be ignored by resolve_ibn_refs.
    param_names["M_R_99"] = f"{prefix}Langadressen"

    pid_raw = bytes([26, 10, 18, 12, 29, 49])
    la_raw = encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63)
    grp_raw = encode_group_assignments({1: (0,)})
    dt_raw = encode_device_types_table([[8]] + [[]] * 63)
    sub_raw = encode_device_types_table([[2]] + [[]] * 63)

    values: dict[str, str] = {
        f"R_{line}_1": encode_ibn_b64(pid_raw),
        f"R_{line}_2": encode_ibn_b64(la_raw),
        f"R_{line}_3": encode_ibn_b64(grp_raw),
        f"R_{line}_4": encode_ibn_b64(dt_raw),
        f"R_{line}_5": encode_ibn_b64(sub_raw),
        "M_R_99": encode_ibn_b64(b"\xff" * (MAX_ECG_PER_LINE * 3)),
    }
    if with_sensors:
        values[f"R_{line}_6"] = encode_ibn_b64(
            encode_long_addresses(
                [UNASSIGNED_LONG_ADDRESS] * MAX_CONTROL_DEVICES_PER_LINE
            )
        )
        values[f"R_{line}_7"] = encode_ibn_b64(
            bytes(
                [UNUSED_TYPE_BYTE]
                * (MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE)
            )
        )
        values[f"R_{line}_8"] = encode_ibn_b64(
            bytes(MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2)
        )

    parameter_refs = {k: SimpleNamespace(ref_id=f"P_{k}") for k in param_names}
    parameters = {f"P_{k}": SimpleNamespace(name=v) for k, v in param_names.items()}
    ref_owner = {k: ("MD-1" if k == "M_R_99" else None) for k in param_names}

    indexer = SimpleNamespace(
        parameter_refs=parameter_refs,
        parameters=parameters,
        ref_owner=ref_owner,
        default_value=lambda _local: None,
    )
    dynamic_ui = SimpleNamespace(
        indexer=indexer,
        parameter_ref_ids=lambda: list(param_names.keys()),
        local_ref_id=lambda full: full,
        get_parameter_ref=lambda full: values.get(full),
    )
    device = SimpleNamespace(
        node_id=30,
        individual_address="1.1.30",
        name="DALI Gateway",
        app=SimpleNamespace(id=app_id),
        dynamic_ui=dynamic_ui,
        get_ui=lambda: [],
        get_visible_com_objects=lambda: [],
    )
    return device, values


def _project_svc(
    device: Any, values: dict[str, str]
) -> tuple[Any, list[tuple[list[tuple[str, str]], str, str | None]]]:
    recorded: list[tuple[list[tuple[str, str]], str, str | None]] = []

    def edit_params(
        _dev: Any,
        patch: list[tuple[str, str]],
        *,
        mode: str = "edit",
        label: str | None = None,
    ) -> dict[str, Any]:
        recorded.append((patch, mode, label))
        for k, v in patch:
            values[k] = v
        svc.revision += 1
        return {}

    svc = SimpleNamespace(
        generation=1,
        revision=1,
        dali_lamps=LampNumbers(),
        reading=lambda: nullcontext(True),
        find_device_by_node_id=lambda nid: device if nid == 30 else None,
        edit_params=edit_params,
        pending_downloads=lambda: {30: ("parameters",)} if recorded else {},
    )
    return svc, recorded


def _configured_device() -> tuple[Any, dict[str, str]]:
    device, values = _fake_gira_device(line=0)
    idx = device.dynamic_ui.indexer

    extra_params = {
        "R_MODE": ("_Allg_S1_Adressierungsart", "90074", None),
        "R_COMPAT": ("_IBN_S1_Kompatibilitaetsmodus", "90021", None),
        "R_ADAPT": ("_IBN_S1_Helligkeit", "90023", None),
        "R_MULTI": ("_IBN_S1_Mehrfachzuordnung", "90025", None),
        "R_SC_EN": ("_Allg_S1_Szenen_A_Freigabe", "500000", None),
        "R_SC_CNT": ("_Allg_S1_Szenen_A_Anzahl Szenen", "500080", None),
        "R_SC1_NAME": ("_Allg_S1_Szenen_A_Bezeichnung", "500101", None),
        "R_SC1_NUM": ("_Allg_S1_Szenen_Sz1_Szenennummer", "500102", None),
        "R_SC2_NAME": ("_Allg_S1_Szenen_A_Bezeichnung", "500201", None),
        "R_SC2_NUM": ("_Allg_S1_Szenen_Sz2_Szenennummer", "500202", None),
        "R_SENS_1": ("_IBN_Sensoren Bezeichnung", "410205", None),
        "MD-1_P-9_R-11": ("_K_A_Bezeichnung", None, "MD-1"),
        "MD-1_P-277_R-429": ("_K_A_Gruppentyp", "90002", "MD-1"),
        "MD-1_P-274_R-426": ("_K_A_Ger\u00e4tetyp_mit DT8", None, "MD-1"),
        "R_SA_1": ("_Allg_S1_E1_Kurzadresse", "90101", None),
        "R_SA_2": ("_Allg_S1_E2_Kurzadresse", "90201", None),
    }
    for ref_id, (name, tag, owner) in extra_params.items():
        idx.parameter_refs[ref_id] = SimpleNamespace(ref_id=f"P_{ref_id}", tag=tag)
        idx.parameters[f"P_{ref_id}"] = SimpleNamespace(name=name)
        idx.ref_owner[ref_id] = owner

    values.update(
        {
            "R_MODE": "3",  # GROUPS_16_AND_DEVICES
            "R_COMPAT": "1",
            "R_ADAPT": "0",
            "R_MULTI": "1",
            "R_SC_EN": "1",
            "R_SC_CNT": "2",
            "R_SC1_NAME": "Verlassen",
            "R_SC1_NUM": "1",
            "R_SC2_NAME": "Nacht",
            "R_SC2_NUM": "12",
            "R_SENS_1": "Hallway",
            "MD-1_M-4_MI-1_P-9_R-11": "Bad",
            "MD-1_M-4_MI-1_P-277_R-429": "1",  # TW
            "MD-1_M-4_MI-2_P-9_R-11": "Accent",
            "MD-1_M-4_MI-2_P-277_R-429": "3",  # RGBW
            "MD-1_M-4_MI-10_P-9_R-11": "Mirror Spot",
            "MD-1_M-4_MI-10_P-274_R-426": "6",  # DT8 Tc
            "R_SA_1": "10",  # SA 9
            "MD-1_M-4_MI-11_P-9_R-11": "Step Light",
            "MD-1_M-4_MI-11_P-274_R-426": "254",  # Universal
            "R_SA_2": "5",  # SA 4
        }
    )
    device.app = SimpleNamespace(
        id="M-0008_A-C030-22-8D1A-O000A",
        program=SimpleNamespace(
            module_defs=SimpleNamespace(
                module_def=[
                    SimpleNamespace(id="MD-1", name="ModuleDef_S1_GruppeGer\u00e4t")
                ]
            )
        ),
    )
    device.dynamic_ui.get_module_instances = lambda: [
        ("MD-1_M-4_MI-1", "MD-1"),
        ("MD-1_M-4_MI-2", "MD-1"),
        ("MD-1_M-4_MI-10", "MD-1"),
        ("MD-1_M-4_MI-11", "MD-1"),
    ]
    device.dynamic_ui.get_module_instance_arguments = lambda: {
        "MD-1_M-4_MI-1": [("MD-1_A-3", "1"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-2": [("MD-1_A-3", "17"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-10": [("MD-1_A-3", "1"), ("MD-1_A-7", "1")],
        "MD-1_M-4_MI-11": [("MD-1_A-3", "2"), ("MD-1_A-7", "1")],
    }

    return device, values
