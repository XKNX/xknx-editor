from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from xknxeditor.namespaces.intermediate.ld_ctrl_proc_type_t import LdCtrlProcType
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)
from xknxeditor.namespaces.intermediate.master_data_t import MasterData
from xknxeditor.namespaces.intermediate.procedure_type_t import ProcedureType
from xknxeditor.namespaces.intermediate.resource_access_t import ResourceAccess

_MASK = "MV-0705"


def _application(style: LoadProcedureStyle, *fragments: object) -> object:
    return SimpleNamespace(
        load_procedure_style=style,
        load_procedures=LoadProcedures(load_procedure=list(fragments)),  # type: ignore[arg-type]
        program=SimpleNamespace(mask_version=_MASK),
    )


def _master_with_default(*controls: object) -> MasterData:
    default = SimpleNamespace(
        procedure_type=ProcedureType.LOAD,
        procedure_sub_type=LdCtrlProcType.ALL,
        access=[ResourceAccess.REMOTE],
        choice=list(controls),
    )
    mask = SimpleNamespace(
        id=_MASK,
        hawk_configuration_data=[
            SimpleNamespace(
                interface_objects=None,
                legacy_version=None,
                procedures=SimpleNamespace(procedure=[default]),
            )
        ],
    )
    return cast(
        "MasterData",
        SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask])),
    )


def _fragment(merge_id: int, *controls: object) -> LoadProceduresLoadProcedure:
    return LoadProceduresLoadProcedure(merge_id=merge_id, choice=list(controls))  # type: ignore[arg-type]
