from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)

if True:  # keep import used for typing without a runtime dependency cycle
    from xknxeditor.prod import Application


def _application(*controls: object) -> Application:
    """Wrap Load Controls into a minimal application stand-in."""
    procedure = LoadProceduresLoadProcedure(choice=list(controls))  # type: ignore[arg-type]
    load_procedures = LoadProcedures(load_procedure=[procedure])
    fake = SimpleNamespace(
        load_procedures=load_procedures,
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
        manufacturer_id="M-0072",
        program=SimpleNamespace(
            pei_type=1,
            application_number=1,
            application_version=1,
            mask_version="MV-0705",
        ),
    )
    return cast("Application", fake)
