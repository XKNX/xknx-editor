"""Regression tests for the vendor-mapped plugin-parameter viewer.

Covers mapping-file validity (every JSON parses, every regex compiles), module-instance refs
resolving via the template fallback, and the ``_K_``/``_Allg_`` Insta namespace landing in named
sections rather than the Other bucket.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app import plugin_params
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_params import (
    _MAPPINGS_DIR,
    _enum_choices,
    _load_mapping,
    _module_text_args,
    _resolve_placeholders,
    collect_from_device,
    collection_item_id,
    mapping_for,
    mapping_for_device,
)
from xknxeditor.namespaces.intermediate import ParameterInstanceRef
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.application import Application


def test_every_mapping_file_loads() -> None:
    _load_mapping.cache_clear()
    assert _MAPPINGS_DIR.is_dir()
    files = sorted(_MAPPINGS_DIR.glob("*.json"))
    assert files, "no mapping files"
    for path in files:
        mapping = _load_mapping(str(path))
        assert mapping.app_id_prefixes or mapping.plugin_ids
        assert mapping.title
        # A mapping either groups the device's parameters (patterns) or only surfaces a vendor
        # blob (blob_reader); at least one must be present to be useful.
        assert mapping.patterns or mapping.blob_reader or mapping.provider, (
            f"{path.name} has neither section patterns nor a blob reader"
        )
        for pattern in mapping.patterns:
            # Ensure the label placeholders stay in sync with the capture groups.
            label = pattern.label
            captured_slots = {f"{{{i}}}" for i in range(1, 10)}
            for slot in captured_slots:
                if slot in label:
                    group_num = int(slot.strip("{}"))
                    assert group_num <= pattern.regex.groups, (
                        f"{path.name} pattern {pattern.regex.pattern!r} references {slot} "
                        f"but has only {pattern.regex.groups} groups"
                    )


def _write_mapping(directory: Path, title: str) -> None:
    directory.mkdir()
    (directory / "vendor.json").write_text(
        json.dumps({"app_id_prefix": "M-FFFF_A-0001", "title": title}),
        encoding="utf-8",
    )


def test_mapping_files_are_listed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_mapping(tmp_path / "mappings", "Vendor")
    monkeypatch.setattr(plugin_params, "_MAPPINGS_DIR", tmp_path / "mappings")
    listed: list[Path] = []
    glob = Path.glob

    def counted(self: Path, pattern: str) -> Any:
        listed.append(self)
        return glob(self, pattern)

    monkeypatch.setattr(Path, "glob", counted)
    program = SimpleNamespace(static=SimpleNamespace(extension=None))
    for number in ("0001", "0002", "0003"):
        app = SimpleNamespace(id=f"M-FFFF_A-{number}-10-0000", program=program)
        mapping = mapping_for_device(cast(Device, SimpleNamespace(app=app)))
        assert (mapping is not None) == (number == "0001")
    assert listed == [tmp_path / "mappings"]


def test_another_mappings_directory_is_listed_anew(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_id = "M-FFFF_A-0001-10-0000"
    assert mapping_for(app_id) is None
    for title in ("First", "Second"):
        _write_mapping(tmp_path / title, title)
        monkeypatch.setattr(plugin_params, "_MAPPINGS_DIR", tmp_path / title)
        mapping = mapping_for(app_id)
        assert mapping is not None and mapping.title == title
    monkeypatch.setattr(plugin_params, "_MAPPINGS_DIR", tmp_path / "missing")
    assert mapping_for(app_id) is None
    monkeypatch.undo()
    assert mapping_for(app_id) is None
    assert mapping_for("M-0008_A-C030-21-AA50-O000A") is not None


def test_mapping_for_resolves_oem_sibling() -> None:
    _load_mapping.cache_clear()
    # The Insta platform mapping covers all gateways Insta makes, also for other brands, under one JSON.
    m_gira = mapping_for("M-0008_A-C030-21-AA50-O000A")
    m_hager = mapping_for("M-0009_A-E80A-22-7594-O000A")
    m_feller = mapping_for("M-001E_A-C030-22-BDB1-O000A")
    m_elsner = mapping_for("M-00C9_A-10CB-11-3754-O000A")
    assert m_gira is not None and m_hager is not None
    assert m_gira is m_hager is m_feller is m_elsner
    for app_id in (
        "M-000A_A-C030-2A-3E2B",
        "M-021B_A-C031-2A-3F10-O000A",
        "M-00A0_A-C030-22-EB00-O000A",
        "M-0346_A-C031-22-F207-O000A",
    ):
        assert mapping_for(app_id) is m_gira


@dataclass
class _StubParam:
    id: str
    name: str
    value: str = ""
    text: str = ""
    access: Any = None
    parameter: Any = None


@dataclass
class _StubModuleDefs:
    module_def: list[Any] = field(default_factory=list)


MODULE_FIXTURE = Path(__file__).parent / "fixtures/dali_module_parameters.xml"
APP = "M-0083_A-0153-21-0000"


def module_device() -> Device:
    app = parse_application_xml(MODULE_FIXTURE.read_bytes(), "M-0083")[0]
    return Device(node_id=1, name="DALI", app=app, individual_address="1.1.1")


def test_all_module_defaults_and_nested_instances_are_listed() -> None:
    device = module_device()
    mapping = mapping_for(APP)
    assert mapping is not None and device.dynamic_ui is not None
    rows = {
        p.ref_id: p for s in collect_from_device(device, mapping) for p in s.parameters
    }
    assert set(rows) == set(device.dynamic_ui.parameter_ref_ids())
    assert len(rows) == 11
    for n in (1, 2):
        prefix = f"{APP}_MD-1_M-1_MI-{n}"
        mode = rows[f"{prefix}_P-1_R-1"]
        assert mode.value == mode.default_value == "8"
        assert mode.name == "DCA1-Mode"
        assert mode.label == f"[{n}] Group 3 Mode"
        assert mode.section == "DCA Channel 1"
        assert mode.writable
        assert not rows[f"{prefix}_P-1_R-2"].writable
        assert rows[f"{prefix}_P-1_R-2"].value == "12"
        assert not rows[f"{prefix}_P-3_R-4"].writable
        assert rows[f"{prefix}_P-2_R-3"].value == ""
        nested = [p for r, p in rows.items() if r.startswith(prefix + "_SM-")]
        assert len(nested) == 1 and nested[0].value == "2"
        assert nested[0].label.endswith("Input 7 Level")
    assert rows[f"{APP}_P-1_R-1"].value == ""
    assert device.parameter_instance_refs == []


def test_module_values_follow_live_edits_without_overwriting_other_instances() -> None:
    device = module_device()
    first = f"{APP}_MD-1_M-1_MI-1_P-1_R-1"
    second = f"{APP}_MD-1_M-1_MI-2_P-1_R-1"
    device.parameter_instance_refs = [ParameterInstanceRef(ref_id=first, value="9")]
    device.release_dynamic_ui()
    mapping = mapping_for(APP)
    assert mapping is not None
    rows = {
        p.ref_id: p for s in collect_from_device(device, mapping) for p in s.parameters
    }
    assert rows[first].value == "9"
    device.set_param_value(first, "10")
    rows = {
        p.ref_id: p for s in collect_from_device(device, mapping) for p in s.parameters
    }
    assert rows[first].value == "10"
    assert rows[first].default_value == "8"
    assert rows[second].value == "8"


def test_static_parameters_without_dynamic_tree_remain_available() -> None:
    device = module_device()
    assert device.app is not None
    app = device.app
    device = replace(
        device,
        app=Application(replace(app.program, dynamic=None), app.version, "M-0083"),
    )
    mapping = mapping_for(APP)
    assert mapping is not None
    rows = [p for s in collect_from_device(device, mapping) for p in s.parameters]
    assert len(rows) == 1
    assert rows[0].ref_id == f"{APP}_P-1_R-1"
    assert rows[0].default_value == rows[0].value == ""


def test_insta_k_prefix_lands_in_channel_section() -> None:
    _load_mapping.cache_clear()
    mapping = mapping_for("M-000A_A-C02F-22-BB9A")
    assert mapping is not None
    hit = mapping.match("_K_A_Bezeichnung")
    assert hit is not None
    label, _ = hit
    assert label == "Channel A"


def test_mapping_directory_lives_next_to_module() -> None:
    # Guard against accidental moves of the mapping bundle, which would silently disable every
    # Plugin Config tab (mapping_for() would return None for every device).
    assert _MAPPINGS_DIR.is_dir()
    assert _MAPPINGS_DIR.name == "plugin_mappings"
    assert _MAPPINGS_DIR.parent == Path(plugin_params.__file__).parent


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-v"])


@dataclass
class _StubEnumEntry:
    value: int
    text: str
    display_order: int | None = None


@dataclass
class _StubRestriction:
    enumeration: list[Any] = field(default_factory=list)


@dataclass
class _StubParameterType:
    id: str
    choice: Any = None


def test_enum_choices_resolves_label_pairs() -> None:
    pt = _StubParameterType(
        id="PT-ColourControlType",
        choice=_StubRestriction(
            enumeration=[
                _StubEnumEntry(value=0, text="none"),
                _StubEnumEntry(value=3, text="RGBW Colour"),
                _StubEnumEntry(value=1, text="Colour Temperature", display_order=1),
            ]
        ),
    )
    param = _StubParam(id="P-1", name="DCA1-CC-ColourControlType")
    param.parameter_type = pt.id  # type: ignore[attr-defined]
    choices = _enum_choices(param, {pt.id: pt})
    # value 3 maps to its label; the panel renders a dropdown seeded by the stored "3".
    assert ("3", "RGBW Colour") in choices
    assert ("0", "none") in choices


def test_enum_choices_empty_for_non_enum() -> None:
    pt = _StubParameterType(id="PT-Number", choice=_StubRestriction(enumeration=[]))
    param = _StubParam(id="P-2", name="DEV-Foo")
    param.parameter_type = pt.id  # type: ignore[attr-defined]
    assert _enum_choices(param, {pt.id: pt}) == ()
    # Unknown type id -> no choices, no crash.
    assert _enum_choices(param, {}) == ()


def test_resolve_placeholders_substitutes_and_strips() -> None:
    assert (
        _resolve_placeholders("Group {{GRP_NO}}, Description", {"GRP_NO": "3"})
        == "Group 3, Description"
    )
    # A placeholder with no argument is dropped rather than shown raw.
    assert "{{" not in _resolve_placeholders("Group {{GRP_NO}}, X", {})
    # No placeholder -> unchanged.
    assert _resolve_placeholders("Plain label", {}) == "Plain label"


@dataclass
class _StubArg:
    id: str
    name: str


@dataclass
class _StubArgs:
    argument: list[Any] = field(default_factory=list)


@dataclass
class _StubMdefWithArgs:
    arguments: Any = None


@dataclass
class _StubProgramArgs:
    module_defs: Any = None


class _StubDeviceArgs:
    def __init__(self, args: dict[str, list[tuple[str, str]]]) -> None:
        self._args = args

    def get_module_instance_arguments(self) -> dict[str, list[tuple[str, str]]]:
        return self._args


def test_module_text_args_maps_allocator_name_to_value() -> None:
    # The module def declares GRP_NO with its full app-prefixed id; the resolved instance args
    # come back keyed relative to the module ("MD-1_A-3"). _module_text_args must bridge both.
    program = _StubProgramArgs(
        module_defs=_StubModuleDefs(
            module_def=[
                _StubMdefWithArgs(
                    arguments=_StubArgs(
                        argument=[_StubArg(id="M-0083_A-0154_MD-1_A-3", name="GRP_NO")]
                    )
                )
            ]
        )
    )
    device = _StubDeviceArgs({"MD-1_M-2_MI-3": [("MD-1_A-3", "3")]})
    result = _module_text_args(cast(Any, device), program)
    assert result == {"MD-1_M-2_MI-3": {"GRP_NO": "3"}}


def test_module_text_args_empty_when_no_instances() -> None:
    device = _StubDeviceArgs({})
    assert _module_text_args(cast(Any, device), _StubProgramArgs()) == {}


@pytest.mark.parametrize(
    "app_id",
    [
        "M-0007_A-6323-01-0001",
        "M-0007_A-6325-01-0001",
        "M-0002_A-6322-01-0001",
        "M-0002_A-6323-01-0001",
        "M-0002_A-6325-01-0001",
    ],
)
def test_triton_mapping_matches_only_lcd_apps(app_id: str) -> None:
    from xknxeditor.app.plugin_params import mapping_for
    from xknxeditor.vendor.triton import device_type_from_app_id

    mapping = mapping_for(app_id)
    assert mapping is not None and mapping.blob_reader == "triton_lcd"
    assert not mapping.patterns
    assert device_type_from_app_id(app_id) is not None


@pytest.mark.parametrize(
    "app_id",
    [
        "M-0007_A-6322-01-0001",
        "M-0007_A-63250-01-0001",
        "M-0007_A-6136-01-0001",
        "M-FFFF_A-6325-01-0001",
    ],
)
def test_triton_mapping_does_not_claim_other_apps(app_id: str) -> None:
    from xknxeditor.app.plugin_params import mapping_for
    from xknxeditor.vendor.triton import device_type_from_app_id

    mapping = mapping_for(app_id)
    assert mapping is None or mapping.blob_reader != "triton_lcd"
    assert device_type_from_app_id(app_id) is None


def test_module_only_application_and_raw_mapping_names() -> None:
    source = MODULE_FIXTURE.read_text()
    source = source.replace('Name="DCA1-Mode"', 'Name="ch[{{ChannelNum}}].ecg[3].mode"')
    app = parse_application_xml(source.encode(), "M-0083")[0]
    assert app.program.static is not None
    program = replace(
        app.program,
        static=replace(app.program.static, parameters=None, parameter_refs=None),
    )
    device = Device(
        node_id=1,
        name="DALI",
        app=Application(program, app.version, "M-0083"),
        individual_address="1.1.1",
    )
    mapping = mapping_for("M-0071_A-3391-30-0000")
    assert mapping is not None
    rows = [p for s in collect_from_device(device, mapping) for p in s.parameters]
    assert len(rows) == 10
    mode = next(p for p in rows if p.ref_id.endswith("MI-1_P-1_R-1"))
    assert mode.section == "Channel - ECG 3"
    assert mode.label == "[1] Group 3 Mode"
    assert device.app is not None
    ref = device.app.tree_builder().idx.parameter_refs[f"{APP}_MD-1_P-1_R-1"]
    assert ref.text == "Group {{GRP_NO}} Mode"


def test_eelectron_dali_gateway_shares_the_p64_mapping() -> None:
    _load_mapping.cache_clear()
    mapping = mapping_for("M-006C_A-C030-40-CD03-O00EF")
    assert mapping is not None
    assert mapping is mapping_for("M-0083_A-0154-40-0F69")
    assert mapping.blob_reader == "dali_backup"
    # Its two channels each have their template parameters, told apart by a leading number.
    assert mapping.match("2PROP-TEMPLATE_MODE.3") == (
        "Property Templates (Channel 2)",
        14,
    )
    assert mapping.match("PROP-TEMPLATE_MODE.3") == ("Property Templates", 13)


def test_collection_ids_accept_named_bare_and_missing_labels() -> None:
    assert collection_item_id("#17: Hall: west") == "17"
    assert collection_item_id("  A7 ") == "A7"
    assert collection_item_id("  ") == ""


@pytest.mark.parametrize(
    ("app_id", "editable"),
    [
        ("M-0083_A-0154-40-0F69-O00EF", True),  # MDT
        ("M-0064_A-7313-40-94C6-O00EF", True),  # Schneider
        ("M-0064_A-7313-11-A4B6-O00EF", False),  # its older version: only read so far
        ("M-0064_A-7312-40-C823-O00EF", False),  # Schneider 1-ch v4.0: only read so far
        ("M-0064_A-7312-11-E511-O00EF", False),  # Schneider 1-ch v1.1: only read so far
        ("M-0064_A-7312-10-5233-O00EF", False),  # Schneider 1-ch v1.0: unverified
        ("M-000C_A-7309-10-0000", False),  # Merten: the same mapping
        ("M-0083_A-0153-21-8829-O00EF", True),  # MDT Pro64
        ("M-0083_A-0153-10-297A-O00EF", False),  # its version 1: layout unknown
        ("M-0048_A-DA11-21-9400-O00EF", True),  # Theben P64: shares the mapping
        ("M-0048_A-DA22-21-9D41-O00EF", False),  # Theben S64 V2: only read so far
        ("M-0048_A-DA23-21-174E-O00EF", False),  # Theben S128 V2: only read so far
        ("M-00EF_A-DA22-11-9CCD", False),  # IPAS, one line: only read so far
        ("M-00EF_A-DA23-11-6593", False),  # IPAS, two lines: only read so far
        ("M-00B6_A-DA22-11-489B-O00EF", False),  # Ekinex, one line: only read so far
        ("M-00B6_A-DA23-11-18C6-O00EF", False),  # Ekinex, two lines: only read so far
        (
            "M-019C_A-C030-11-DF04-O00EF",
            False,
        ),  # Johnson Controls, two lines, v1.1: only read so far
        (
            "M-019C_A-C02F-40-462D-O00EF",
            False,
        ),  # Johnson Controls, one line: only read so far
        (
            "M-019C_A-C030-40-B402-O00EF",
            False,
        ),  # Johnson Controls, two lines: only read so far
        ("M-006C_A-C02F-40-06FB-O00EF", False),  # Eelectron, one line: only read so far
        ("M-0064_A-7311-21-35AD-O00EF", False),
        ("M-006C_A-C031-21-DA28-O00EF", False),
        ("M-019C_A-C031-21-9348-O00EF", False),
        ("M-0077_A-DA11-21-A287-O00EF", False),
    ],
)
def test_saved_dali_data_of_an_unverified_gateway_is_shown_but_not_editable(
    app_id: str, editable: bool
) -> None:
    data = (Path(__file__).parent / "fixtures" / "dali_gc16_backup.dat").read_bytes()
    device = SimpleNamespace(
        app=SimpleNamespace(id=app_id),
        binary_data=[SimpleNamespace(name="DaliGC16-Backup-Store.1", data=data)],
    )
    mapping = mapping_for(app_id)
    assert mapping is not None
    # Without the patterns only the saved data is read, which needs no application.
    sections = collect_from_device(cast(Device, device), replace(mapping, patterns=()))
    assert any("(Channel 2)" in s.section for s in sections)
    assert any(p.writable for s in sections for p in s.parameters) is editable
    # A row that is only shown has the choice's label, not its code.
    fade = next(
        p for s in sections for p in s.parameters if p.label.endswith("Fade time")
    )
    assert fade.value == ("0" if editable else "1 s")
