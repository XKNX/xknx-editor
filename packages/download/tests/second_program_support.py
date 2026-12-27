from __future__ import annotations

from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.prod import Application

from .wire_audit_support import seeded_application

_PEI_DATA = bytes.fromhex("00000020")
_PEI_FRAGMENTS = """<LoadProcedures>
  <LoadProcedure MergeId="3">
    <LdCtrlRelSegment LsmIdx="5" Size="4" Mode="1" Fill="0" AppliesTo="full" />
    <LdCtrlRelSegment LsmIdx="5" Size="4" Mode="0" Fill="0" AppliesTo="par" />
  </LoadProcedure>
  <LoadProcedure MergeId="5">
    <LdCtrlWriteRelMem ObjIdx="5" Offset="0" Size="4" Verify="true" AppliesTo="full,par" />
  </LoadProcedure>
  <LoadProcedure MergeId="7">
    <LdCtrlLoadImageProp ObjIdx="5" PropId="27" />
  </LoadProcedure>
</LoadProcedures>"""


def _pei_program() -> Application:
    app, _ = seeded_application((5, 0, _PEI_DATA))
    app.program.application_number = 0x1234
    app.program.application_version = 0x43
    app.load_procedure_style = LoadProcedureStyle.MERGED_PROCEDURE  # type: ignore[misc]
    app.load_procedures = XmlParser().from_string(  # type: ignore[misc]
        _PEI_FRAGMENTS, LoadProcedures
    )
    return app
