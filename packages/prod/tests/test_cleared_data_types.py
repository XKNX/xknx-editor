"""A ComObjectRef with an empty DatapointType has no data type, whatever its ComObject has; one
without the attribute has that of its ComObject."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.prod import parse_application_xml, parse_cache
from xknxeditor.prod.heal import cleared_data_types, heal_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui import UiComObject, UiNode, UiParameterBlock, UiTab

_APP = "M-00FA_A-0008-01-0000"
_FLAGS = (
    'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" '
    'TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
)
_NONE = ()
_PERCENT = ("5.1",)
_SWITCH = ("1.1",)
# What a ComObjectRef says of its type, and the types it has then: its ComObject has 5.001.
_CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "missing": ("", _PERCENT),
    "empty": ('DatapointType=""', _NONE),
    "single quotes": ("DatapointType=''", _NONE),
    "blanks": ('DatapointType = " \t\n "', _NONE),
    "another size": ('ObjectSize="1 Bit" DatapointType=""', _NONE),
    "a type": ('ObjectSize="1 Bit" DatapointType="DPST-1-1"', _SWITCH),
    "a leading blank": ('ObjectSize="1 Bit" DatapointType=" DPST-1-1"', _SWITCH),
    # Only the attribute itself counts, not a text that looks like it.
    "in a text": ("""Text='a > b DatapointType=""'""", _PERCENT),
    "behind a text": ("""Text='a > b' DatapointType=''""", _NONE),
}


def _objects(prefix: str, table: str) -> str:
    refs = "".join(
        f'<ComObjectRef {said} Id="{prefix}_O-1_R-{n}" RefId="{prefix}_O-1" />'
        for n, (said, _) in enumerate(_CASES.values(), 1)
    )
    return (
        f'<{table}><ComObject Id="{prefix}_O-1" Name="O" Text="O" Number="1" '
        f'FunctionText="F" ObjectSize="1 Byte" DatapointType="DPST-5-1" {_FLAGS} />'
        f"</{table}><ComObjectRefs>{refs}</ComObjectRefs>"
    )


def _shown(prefix: str) -> str:
    return "".join(
        f'<ComObjectRefRef RefId="{prefix}_O-1_R-{n}" />'
        for n in range(1, len(_CASES) + 1)
    )


def _xml(schema: str) -> bytes:
    module, sub = f"{_APP}_MD-1", f"{_APP}_MD-1_SM-1"
    modules = placed = ""
    # Modules came with schema 20.
    if schema == "20":
        modules = f"""<ModuleDefs><ModuleDef Id="{module}" Name="M">
<Static>{_objects(module, "ComObjects")}</Static>
<SubModuleDefs><ModuleDef Id="{sub}" Name="S">
<Static>{_objects(sub, "ComObjects")}</Static>
<Dynamic><ParameterBlock Id="{sub}_PB-1" Text="S">{_shown(sub)}</ParameterBlock></Dynamic>
</ModuleDef></SubModuleDefs>
<Dynamic><ParameterBlock Id="{module}_PB-1" Text="M">{_shown(module)}</ParameterBlock>
<Module Id="{sub}_M-1" RefId="{sub}" /></Dynamic>
</ModuleDef></ModuleDefs>"""
        placed = f'<Module Id="{module}_M-1" RefId="{module}" />'
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/{schema}" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{_APP}" ApplicationNumber="8" ApplicationVersion="1"
 ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Types"
 LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
 DynamicTableManagement="false" Linkable="false">
<Static>{_objects(_APP, "ComObjectTable")}</Static>{modules}
<Dynamic><ChannelIndependentBlock>
<ParameterBlock Id="{_APP}_PB-1" Text="General">{_shown(_APP)}</ParameterBlock>{placed}
</ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>
""".encode()


def _prefixes(schema: str) -> list[str]:
    return [_APP, *([f"{_APP}_MD-1", f"{_APP}_MD-1_SM-1"] if schema == "20" else [])]


def _group_objects(nodes: list[UiNode]) -> list[UiComObject]:
    found: list[UiComObject] = []
    for node in nodes:
        if isinstance(node, UiComObject):
            found.append(node)
        elif isinstance(node, (UiTab, UiParameterBlock)):
            found.extend(_group_objects(node.children))
    return found


@pytest.mark.parametrize("schema", ["11", "14", "20"])
def test_an_empty_type_is_none_and_a_missing_one_that_of_the_object(
    schema: str,
) -> None:
    (app,) = parse_application_xml(_xml(schema), "M-00FA")
    ui = DynamicUI(app.program)
    wanted = {
        f"{prefix}_O-1_R-{n}": codes
        for prefix in _prefixes(schema)
        for n, (_, codes) in enumerate(_CASES.values(), 1)
    }

    shown = {ui.local_ref_id(co.ref_id): co.dpt_codes for co in _group_objects(ui.ui())}
    assert shown == wanted
    declared = {str(o["ref_id"]): o["dpt"] for o in ui.declared_com_objects()}
    assert declared == {ref: list(codes) for ref, codes in wanted.items()}


def test_the_product_data_is_not_changed_for_it() -> None:
    xml = _xml("20")
    assert heal_application_xml(xml) is xml
    assert len(cleared_data_types(xml)) == 3 * sum(
        codes == _NONE for _, codes in _CASES.values()
    )


def test_only_group_object_references_are_looked_at() -> None:
    xml = (
        b'<KNX><ComObject Id="a" DatapointType="" />'
        b'<ComObjectRefs Id="b" DatapointType="" />'
        b'<ComObjectRef DatapointType="" />'
        b'<ComObjectRef DatapointType="" Id=" c " /></KNX>'
    )
    assert cleared_data_types(xml) == {"c"}
    # Not in a tag at all.
    assert cleared_data_types(b'DatapointType=""') == frozenset()


def test_an_entry_an_older_editor_cached_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entries of cache version 8 hold the type of the ComObject."""
    xml = _xml("20")
    with monkeypatch.context() as older:
        older.setattr(parse_cache, "CACHE_VERSION", "8")
        older.setattr("xknxeditor.prod.heal.cleared_data_types", lambda _xml: None)
        parse_application_xml(xml, "M-00FA", cache_dir=tmp_path)
        assert list(tmp_path.glob("ir_8_*.pkl"))

    for _ in range(2):  # parsed, then from the cache
        (app,) = parse_application_xml(xml, "M-00FA", cache_dir=tmp_path)
        objects = _group_objects(DynamicUI(app.program).ui())
        assert objects[1].dpt_codes == _NONE
