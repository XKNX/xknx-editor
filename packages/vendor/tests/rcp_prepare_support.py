from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_task_segment_t import LdCtrlTaskSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.prod import parse_application_xml


def applications(manufacturer="M-0007", family="6136", version=0x22):
    from xknxeditor.namespaces.intermediate.load_procedure_style_t import (
        LoadProcedureStyle,
    )
    from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
    from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
        LoadProceduresLoadProcedure,
    )

    result = []
    for second in (False, True):
        number = "6136" if second else family
        revision = version + int(second)
        mask = "17B0" if not second and family == "6936" else "07B0"
        program_type = "PeiProgram" if second else "ApplicationProgram"
        xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>
          <Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
            <ApplicationProgram Id="{manufacturer}_A-{number}-{revision:02X}-0000"
             ApplicationNumber="{int(number, 16)}" ApplicationVersion="{revision}"
             ProgramType="{program_type}" MaskVersion="MV-{mask}" Name="Panel"
             LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
             DynamicTableManagement="true" Linkable="false"><Static/><Dynamic/>
            </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
        app = parse_application_xml(xml.encode(), manufacturer)[0]
        app.program.load_procedure_style = LoadProcedureStyle.PRODUCT_PROCEDURE
        indices = (4,) if second else (1, 2, 3)
        commands = [LdCtrlUnload(lsm_idx=i) for i in reversed(indices)]
        for index in indices:
            address, size = {
                1: (0x4000, 4096),
                2: (0x5000, 16384),
                3: (0x9000, 28160),
                4: (0x1000, 29),
            }[index]
            commands.extend(
                (
                    LdCtrlLoad(lsm_idx=index),
                    LdCtrlAbsSegment(
                        lsm_idx=index,
                        seg_type=0,
                        address=address,
                        size=size,
                        access=48,
                        mem_type=3,
                        seg_flags=128,
                    ),
                )
            )
            if index in (3, 4):
                commands.append(LdCtrlTaskSegment(lsm_idx=index, address=address))
            commands.append(LdCtrlLoadCompleted(lsm_idx=index))
        app.program.static.load_procedures = LoadProcedures(
            load_procedure=[LoadProceduresLoadProcedure(choice=commands)]
        )
        result.append(app)
    return result
