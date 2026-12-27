from __future__ import annotations

from xknxeditor.namespaces.intermediate import ApplicationProgram
from xknxeditor.namespaces.intermediate.application_program_static_t import (
    ApplicationProgramStatic,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_code import (
    ApplicationProgramStaticCode,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_code_absolute_segment import (
    ApplicationProgramStaticCodeAbsoluteSegment,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameter_types import (
    ApplicationProgramStaticParameterTypes,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameters import (
    ApplicationProgramStaticParameters,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_parameter import (
    ApplicationProgramStaticParametersParameter,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_union import (
    ApplicationProgramStaticParametersUnion,
)
from xknxeditor.namespaces.intermediate.application_program_type_t import (
    ApplicationProgramType,
)
from xknxeditor.namespaces.intermediate.io_tpoint_parameter_t import IoPointParameter
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
from xknxeditor.namespaces.intermediate.parameter_type_t import ParameterType
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
    ParameterTypeTypeNumber,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number_type import (
    ParameterTypeTypeNumberType,
)
from xknxeditor.namespaces.intermediate.property_parameter_t import PropertyParameter
from xknxeditor.namespaces.intermediate.union_parameter_t import UnionParameter
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

_PT_ID = "PT1"
_SEG_ID = "SEG1"


def _num_type(size_in_bit: int = 8) -> ParameterTypeTypeNumber:
    return ParameterTypeTypeNumber(
        size_in_bit=size_in_bit,
        type_value=ParameterTypeTypeNumberType.UNSIGNED_INT,
        min_inclusive=0,
        max_inclusive=(1 << size_in_bit) - 1,
    )


def _param_type(size_in_bit: int = 8) -> ParameterType:
    return ParameterType(id=_PT_ID, name="T", choice=_num_type(size_in_bit))


def _segment(
    size: int = 8, data: bytes | None = None
) -> ApplicationProgramStaticCodeAbsoluteSegment:
    return ApplicationProgramStaticCodeAbsoluteSegment(
        id=_SEG_ID, size=size, address=0, data=data
    )


def _param(
    param_id: str,
    choice: MemoryParameter | PropertyParameter | IoPointParameter | None,
    value: str = "0",
) -> ApplicationProgramStaticParametersParameter:
    return ApplicationProgramStaticParametersParameter(
        id=param_id, name="", text="", parameter_type=_PT_ID, value=value, choice=choice
    )


def _union_param(
    param_id: str, offset: int, value: str, default: bool = False
) -> UnionParameter:
    return UnionParameter(
        id=param_id,
        name="",
        text="",
        parameter_type=_PT_ID,
        value=value,
        offset=offset,
        bit_offset=0,
        default_union_parameter=default,
    )


def _app(
    params: list[
        ApplicationProgramStaticParametersParameter
        | ApplicationProgramStaticParametersUnion
    ],
    seg_size: int = 8,
    seg_data: bytes | None = None,
    pt_size: int = 8,
) -> tuple[ApplicationProgram, ApplicationIndexer]:
    app = ApplicationProgram(
        id="APP",
        name="",
        application_number=1,
        application_version=1,
        program_type=ApplicationProgramType.APPLICATION_PROGRAM,
        mask_version="BV20",
        load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
        pei_type=0,
        default_language="en",
        dynamic_table_management=False,
        linkable=False,
        static=ApplicationProgramStatic(
            code=ApplicationProgramStaticCode(
                absolute_segment=[_segment(seg_size, seg_data)]
            ),
            parameter_types=ApplicationProgramStaticParameterTypes(
                parameter_type=[_param_type(pt_size)]
            ),
            parameters=ApplicationProgramStaticParameters(choice=params),
        ),
    )
    return app, ApplicationIndexer(app)
