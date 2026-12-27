from packages.vendor.tests.smarttouch_fixtures import S as SYNTHETIC
from packages.vendor.tests.smarttouch_fixtures import synthetic_xml
from xknxeditor.app.plugins.project.tests.smarttouch_support import APP_ID

CONTROL = f"{APP_ID}_MD-1"
APP_OBJECT = f"{APP_ID}_O-1_R-1"


def _object(object_id: str) -> str:
    return (
        f'<ComObject Id="{object_id}" Name="O" Text="O" Number="1" FunctionText="f" '
        'ObjectSize="1 Bit" DatapointType="DPST-1-1" ReadFlag="Disabled" '
        'WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" '
        'UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
    )


def objects_xml() -> str:
    """The synthetic application with a group object of its own (in the system settings)
    and one of each switch control."""
    xml = synthetic_xml().decode().replace(SYNTHETIC, APP_ID)
    xml = xml.replace('RefId="M-00FA"', 'RefId="M-0007"')
    end = xml.index("</ParameterRefs>") + len("</ParameterRefs>")
    xml = (
        xml[:end]
        + f"<ComObjectTable>{_object(f'{APP_ID}_O-1')}</ComObjectTable><ComObjectRefs>"
        f'<ComObjectRef Id="{APP_OBJECT}" RefId="{APP_ID}_O-1" /></ComObjectRefs>'
        + xml[end:]
    )
    start = xml.index(f'<ModuleDef Id="{CONTROL}"')
    end = xml.index("</ParameterRefs>", start) + len("</ParameterRefs>")
    xml = (
        xml[:end]
        + f"<ComObjects>{_object(f'{CONTROL}_O-2')}</ComObjects><ComObjectRefs>"
        f'<ComObjectRef Id="{CONTROL}_O-2_R-3" RefId="{CONTROL}_O-2" /></ComObjectRefs>'
        + xml[end:]
    )
    dynamic = xml.index("<Dynamic>", start)
    switch = xml.index('<when test="1">', dynamic) + len('<when test="1">')
    xml = xml[:switch] + f'<ComObjectRefRef RefId="{CONTROL}_O-2_R-3" />' + xml[switch:]
    settings = xml.index('Text="Settings 4400"')
    block = xml.index('Text="Settings">', settings) + len('Text="Settings">')
    xml = xml[:block] + f'<ComObjectRefRef RefId="{APP_OBJECT}" />' + xml[block:]
    return xml
