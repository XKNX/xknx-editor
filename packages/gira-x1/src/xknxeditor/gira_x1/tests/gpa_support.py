"""A small made-up Gira project (.gpa) with one running logic page and one parked page.

Page "Kitchen": a telegram on 1/2/1 (switch) is inverted and sent on 1/2/3 (light).
Page "Drafts" is on no device, so it never runs; its gate is not connected.

Beside the logic: the tile "Kitchen Light" in the room Ground floor / Kitchen, trade Lights,
seen by the user Owner; its slot OnOff is linked to the light, its slot Status to nothing. A
timer switches the switch at 08:00 on weekdays. "Hall Light" (1.001) and "Hall Brightness"
(5.001) share 1/2/5, and nothing uses them.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

PROJECT = "11111111-0000-4000-8000-000000000001"
PART = "11111111-0000-4000-8000-000000000002"
DEVICE = "11111111-0000-4000-8000-000000000003"
SUB = "11111111-0000-4000-8000-000000000004"
CHANNEL = "11111111-0000-4000-8000-000000000005"
SWITCH = "11111111-0000-4000-8000-000000000006"
LIGHT = "11111111-0000-4000-8000-000000000007"
APP = "11111111-0000-4000-8000-000000000010"
LOGIC = "11111111-0000-4000-8000-000000000011"
LIBRARY_DATAPOINT = "11111111-0000-4000-8000-0000000000a0"
LIBRARY_GATES = "11111111-0000-4000-8000-0000000000a1"
KITCHEN = "11111111-0000-4000-8000-000000000020"
DRAFTS = "11111111-0000-4000-8000-000000000021"
EVENT, GATE, ACTION, LOOSE = (
    f"11111111-0000-4000-8000-00000000003{i}" for i in range(4)
)
EMPTY = "00000000-0000-0000-0000-000000000000"
HALL_LIGHT = "11111111-0000-4000-8000-000000000008"
HALL_BRIGHTNESS = "11111111-0000-4000-8000-000000000009"
TIMER = "11111111-0000-4000-8000-00000000000a"
PLACES, GROUND_FLOOR, KITCHEN_ROOM, HALL_ROOM = (
    f"11111111-0000-4000-8000-00000000005{i}" for i in range(4)
)
TRADES, LIGHTS = (f"11111111-0000-4000-8000-00000000006{i}" for i in range(2))
OWNER, SYSTEM_USER = (f"11111111-0000-4000-8000-00000000007{i}" for i in range(2))
TILE, SLOT_ON_OFF, SLOT_STATUS = (
    f"11111111-0000-4000-8000-00000000008{i}" for i in range(3)
)
LINK_LIGHT, LINK_ROOM, LINK_TRADE, LINK_USER = (
    f"11111111-0000-4000-8000-00000000009{i}" for i in range(4)
)
CHANGE = "11111111-0000-4000-8000-0000000000b0"
LIGHT_URN = "urn:gds:dp:X1.Sub:KnxGa:KitchenLight"

# Raw values of 1/2/1, 1/2/3 and 1/2/5.
SWITCH_ADDRESS = (1 << 11) | (2 << 8) | 1
LIGHT_ADDRESS = (1 << 11) | (2 << 8) | 3
HALL_ADDRESS = (1 << 11) | (2 << 8) | 5

_HEAD = '<conf:{0} xmlns:conf="http://service.schema.gira.de/configuration">'


def _entity(kind: str, entity_id: str, name: str, body: str = "") -> bytes:
    return (
        _HEAD.format(kind)
        + f"<conf:EntityId>{entity_id}</conf:EntityId><conf:EntityName>{name}</conf:EntityName>"
        + f"<conf:Created>2026-01-01T10:00:00.1Z</conf:Created>{body}</conf:{kind}>"
    ).encode()


def _node(
    node_id: str,
    kind: str,
    name: str,
    library: str,
    inputs: list[str],
    output: bool | None,
) -> bytes:
    """``output``: whether its output is connected; None for a node without one."""
    outs = "" if output is None else _port("Output", output)
    return _entity(
        "LogicNode",
        node_id,
        "LogicNode",
        f"<conf:Type>{kind}</conf:Type><conf:NodeName>{name}</conf:NodeName>"
        "<conf:Version>1.0.0</conf:Version>"
        f"<conf:FileContainerId>{library}</conf:FileContainerId>"
        f"<conf:Inputs>{''.join(inputs)}</conf:Inputs><conf:Outputs>{outs}</conf:Outputs>"
        "<conf:IsConverter>False</conf:IsConverter>",
    )


def _port(name: str, connected: bool) -> str:
    return (
        f'<conf:Parameter IsNull="TRUE" Name="{name}" EffectivePortType="BINARY" '
        f'IsConnected="{connected}" />'
    )


def _connection(connection_id: str, source: str, target: str) -> bytes:
    return _entity(
        "LogicConnection",
        connection_id,
        "LogicConnection",
        f"<conf:From>{source}</conf:From><conf:To>{target}</conf:To>"
        "<conf:FromName>Output</conf:FromName><conf:ToName>Input</conf:ToName>",
    )


def _datapoint(
    entity_id: str, name: str, address: int, dpt: str = "1.001", read: int = 0
) -> bytes:
    return _entity(
        "KnxDataPoint",
        entity_id,
        name,
        f"<conf:LogicalName>{name.replace(' ', '')}</conf:LogicalName>"
        "<conf:LastModified>2026-01-01T10:00:00.1Z</conf:LastModified>"
        "<conf:ValueTypeUrn>de.gira.schema.valuetypes.Binary</conf:ValueTypeUrn>"
        "<conf:DataPointTypeUrn>de.gira.schema.datapoints.Binary</conf:DataPointTypeUrn>"
        f"<conf:DataTypeKnxString>{dpt}</conf:DataTypeKnxString>"
        "<conf:ReadOperation>true</conf:ReadOperation>"
        "<conf:WriteOperation>true</conf:WriteOperation>"
        "<conf:EventOperation>true</conf:EventOperation>"
        f"<conf:ReadGroupAddress>{read}</conf:ReadGroupAddress>"
        f"<conf:WriteGroupAddress>{address}</conf:WriteGroupAddress>",
    )


def _place(entity_id: str, name: str, kind: str, subtype: str = "") -> bytes:
    return _entity(
        "TypedElement",
        entity_id,
        name,
        f"<conf:Type>{kind}</conf:Type><conf:Subtype>{subtype}</conf:Subtype>",
    )


def _link(uaid: str, uid: str, *sides: tuple[str, str, str]) -> dict[str, bytes]:
    """Both files of a link, as GPA stores it: one under each record (path, category, folder)."""
    ends = "".join(
        f'<End href="{path}" cat="{cat}" uid="{path.rsplit("$", 1)[1]}" sortindex="" />'
        for path, cat, _ in sides
    )
    files: dict[str, bytes] = {}
    for path, _, folder in sides:
        self_url = f"{path}/{folder}/${uid}"
        files[self_url + ".assoc"] = (
            '<?xml version="1.0" encoding="utf-8"?><Association '
            'xmlns="http://service.schema.gira.de/configuration" '
            f'uaid="{uaid}" uid="{uid}" selfurl="{self_url}" removable="true">{ends}'
            "</Association>"
        ).encode()
    return files


def gpa() -> bytes:
    project = f"projects/${PROJECT}"
    channel = (
        f"/projectparts/${PART}/devices/${DEVICE}/subdevices/${SUB}/channels/${CHANNEL}"
    )
    app = f"{project}/applications/${APP}"
    logic = f"{app}/logic/${LOGIC}"
    kitchen = f"{logic}/logicpages/${KITCHEN}"
    drafts = f"{logic}/logicpages/${DRAFTS}"

    def bound(datapoint: str) -> str:
        path = f"{channel}/knxdatapoints/${datapoint}"
        return f'<conf:Parameter Type="datapoint" EntityId="{path}" Name="datapoint" />'

    places = f"{project}/typedelements/${PLACES}"
    floor = f"{places}/typedelements/${GROUND_FLOOR}"
    kitchen_room = f"{floor}/typedelements/${KITCHEN_ROOM}"
    trades = f"{project}/typedelements/${TRADES}"
    lights = f"{trades}/typedelements/${LIGHTS}"
    owner = f"{project}/users/${OWNER}"
    tile = f"{project}/channelviews/${TILE}"
    on_off = f"{tile}/datapointviews/${SLOT_ON_OFF}"
    light = f"{project}{channel}/knxdatapoints/${LIGHT}"
    timer = f"{project}/projectparts/${PART}/devices/${DEVICE}/subdevices/${SUB}/channels/${TIMER}"
    entries = {
        f"{project}.xml": _entity("Project", PROJECT, "Home"),
        f"{project}/projectparts/${PART}.xml": _entity(
            "ProjectPart", PART, "Server", "<conf:SystemType>X1</conf:SystemType>"
        ),
        f"{project}{channel}/knxdatapoints/${HALL_LIGHT}.xml": _datapoint(
            HALL_LIGHT, "Hall Light", HALL_ADDRESS
        ),
        f"{project}{channel}/knxdatapoints/${HALL_BRIGHTNESS}.xml": _datapoint(
            HALL_BRIGHTNESS, "Hall Brightness", 0, "5.001", read=HALL_ADDRESS
        ),
        f"{places}.xml": _place(PLACES, "Building and devices", "Location"),
        f"{floor}.xml": _place(GROUND_FLOOR, "Ground floor", "Location", "Floor"),
        f"{kitchen_room}.xml": _place(KITCHEN_ROOM, "Kitchen", "Location", "Room"),
        f"{floor}/typedelements/${HALL_ROOM}.xml": _place(
            HALL_ROOM, "Hall", "Location", "Room"
        ),
        f"{trades}.xml": _place(TRADES, "Trades", "Trade"),
        f"{lights}.xml": _place(LIGHTS, "Lights", "Trade"),
        f"{owner}.xml": _entity(
            "User", OWNER, "Owner", "<conf:Password>not-to-be-read</conf:Password>"
        ),
        f"{project}/users/${SYSTEM_USER}.xml": _entity(
            "User", SYSTEM_USER, "System", "<conf:BuiltInType>System</conf:BuiltInType>"
        ),
        f"{tile}.xml": _entity(
            "ChannelView",
            TILE,
            "Kitchen Light",
            "<conf:LastModified>2026-01-01T10:00:00.1Z</conf:LastModified>"
            "<conf:LogicalName>Switch-1</conf:LogicalName>"
            "<conf:Urn>de.gira.schema.functions.Switch</conf:Urn>"
            "<conf:ChannelTypeId>de.gira.schema.channels.Switch</conf:ChannelTypeId>"
            "<conf:FullName>Kitchen Light</conf:FullName><conf:IconId>light</conf:IconId>"
            '<conf:FunctionParameters ParameterSet="Visu"><Description index="1" '
            'label="Description" type="string" defaultValue="" xmlns="" />'
            '<ShowStatus index="2" label="Show status" type="bool" defaultValue="True" '
            'xmlns="">True</ShowStatus></conf:FunctionParameters>',
        ),
        f"{on_off}.xml": _entity(
            "DataPointView",
            SLOT_ON_OFF,
            "OnOff",
            "<conf:DataPointTypeUrn>de.gira.schema.datapoints.Binary</conf:DataPointTypeUrn>"
            f"<conf:DataPointUrn>{LIGHT_URN}</conf:DataPointUrn>",
        ),
        f"{tile}/datapointviews/${SLOT_STATUS}.xml": _entity(
            "DataPointView",
            SLOT_STATUS,
            "Status",
            "<conf:DataPointTypeUrn>de.gira.schema.datapoints.Binary</conf:DataPointTypeUrn>"
            "<conf:DataPointUrn />",
        ),
        **_link(
            "cv2kd",
            LINK_LIGHT,
            (on_off, "datapointview", "knxdatapoints"),
            (light, "knxdatapoint", "datapointviews"),
        ),
        **_link(
            "l2cv",
            LINK_ROOM,
            (tile, "channelview", "locations"),
            (kitchen_room, "typedelement", "locationchannelviews"),
        ),
        **_link(
            "tr2cv",
            LINK_TRADE,
            (tile, "channelview", "trades"),
            (lights, "typedelement", "tradechannelviews"),
        ),
        **_link(
            "u2cv",
            LINK_USER,
            (tile, "channelview", "users"),
            (owner, "user", "channelviews"),
        ),
        f"{timer}.xml": _entity(
            "Channel",
            TIMER,
            "Morning",
            "<conf:ChannelTypeUrn>de.gira.schema.channels.FunctionTimer</conf:ChannelTypeUrn>"
            f'<conf:SceneDataPoint EntityId="{SWITCH}" />'
            "<conf:Timers><conf:Timer><conf:Enabled>true</conf:Enabled>"
            "<conf:Time>08:00:00</conf:Time><conf:WeekDays>MTWTF--</conf:WeekDays>"
            "<conf:Type>pointInTime</conf:Type><conf:Recurrence><conf:Type>weekly</conf:Type>"
            "</conf:Recurrence></conf:Timer></conf:Timers>",
        ),
        f"{project}/changes/${CHANGE}.xml": _entity(
            "Change",
            CHANGE,
            "Change",
            "<conf:Author>Installer</conf:Author><conf:Key>LogicPageChanged</conf:Key>",
        ),
        f"{project}/projectparts/${PART}/devices/${DEVICE}.xml": _entity(
            "Device", DEVICE, "X1"
        ),
        f"{project}{channel}/knxdatapoints/${SWITCH}.xml": _datapoint(
            SWITCH, "Kitchen Switch", SWITCH_ADDRESS
        ),
        f"{project}{channel}/knxdatapoints/${LIGHT}.xml": _datapoint(
            LIGHT, "Kitchen Light", LIGHT_ADDRESS
        ),
        f"{app}.xml": _entity("Application", APP, "Logic"),
        f"{logic}.xml": _entity("Logic", LOGIC, "Logic"),
        f"{app}/filecontainers/${LIBRARY_DATAPOINT}.xml": _entity(
            "FileContainer",
            LIBRARY_DATAPOINT,
            "FileContainer",
            "<conf:FileName>Lib.Datapoint</conf:FileName><conf:FileVersion>1.0.0</conf:FileVersion>",
        ),
        f"{app}/filecontainers/${LIBRARY_GATES}.xml": _entity(
            "FileContainer",
            LIBRARY_GATES,
            "FileContainer",
            "<conf:FileName>Lib.Gates</conf:FileName><conf:FileVersion>1.0.0</conf:FileVersion>",
        ),
        f"{kitchen}.xml": _entity(
            "Logicpage",
            KITCHEN,
            "Kitchen",
            f"<conf:LogicPageName>Kitchen</conf:LogicPageName><conf:DeviceId>{DEVICE}</conf:DeviceId>"
            "<conf:IsActive>True</conf:IsActive>",
        ),
        f"{drafts}.xml": _entity(
            "Logicpage",
            DRAFTS,
            "Drafts",
            f"<conf:LogicPageName>Drafts</conf:LogicPageName><conf:DeviceId>{EMPTY}</conf:DeviceId>"
            "<conf:IsActive>True</conf:IsActive>",
        ),
        f"{kitchen}/logicnodes/${EVENT}.xml": _node(
            EVENT,
            "Lib.DatapointEvent",
            "Switch",
            LIBRARY_DATAPOINT,
            [bound(SWITCH)],
            True,
        ),
        f"{kitchen}/logicnodes/${GATE}.xml": _node(
            GATE, "Lib.NotGate", "Invert", LIBRARY_GATES, [_port("Input", True)], True
        ),
        f"{kitchen}/logicnodes/${ACTION}.xml": _node(
            ACTION,
            "Lib.DatapointAction",
            "Light",
            LIBRARY_DATAPOINT,
            [bound(LIGHT), _port("Input", True)],
            None,
        ),
        f"{kitchen}/logicconnections/$11111111-0000-4000-8000-000000000040.xml": (
            _connection("11111111-0000-4000-8000-000000000040", EVENT, GATE)
        ),
        f"{kitchen}/logicconnections/$11111111-0000-4000-8000-000000000041.xml": (
            _connection("11111111-0000-4000-8000-000000000041", GATE, ACTION)
        ),
        f"{drafts}/logicnodes/${LOOSE}.xml": _node(
            LOOSE, "Lib.NotGate", "Draft", LIBRARY_GATES, [_port("Input", False)], False
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


INTERNAL = "11111111-0000-4000-8000-0000000000c0"
RESERVE_TIMER, EVENING = (f"11111111-0000-4000-8000-0000000000c{i}" for i in (1, 2))
LINK_INTERNAL, LINK_CHANNEL = (
    f"11111111-0000-4000-8000-0000000000c{i}" for i in (3, 4)
)
_CHANNELS = f"projects/${PROJECT}/projectparts/${PART}/devices/${DEVICE}/subdevices/${SUB}/channels"
STATUS_PATH = f"projects/${PROJECT}/channelviews/${TILE}/datapointviews/${SLOT_STATUS}"


def internal_datapoint() -> dict[str, bytes | None]:
    """The data point "Door State" of the X1 itself (no group address), linked to the slot
    Status."""
    path = f"{_CHANNELS}/${CHANNEL}/internaldatapoints/${INTERNAL}"
    return {
        f"{path}.xml": _entity("InternalDataPoint", INTERNAL, "Door State"),
        **_link(
            "cv2id",
            LINK_INTERNAL,
            (STATUS_PATH, "datapointview", "internaldatapoints"),
            (path, "internaldatapoint", "datapointviews"),
        ),
    }


def switch_times() -> dict[str, bytes | None]:
    """The timer "Evening" of the X1, 10 minutes after dusk but not before 18:00, which sends the
    light and Door State, and one of the timers the X1 keeps ready for its tiles, not set up."""
    return {
        f"{_CHANNELS}/${EVENING}.xml": _entity(
            "Channel",
            EVENING,
            "Evening",
            "<conf:ChannelTypeUrn>de.gira.schema.channels.SwitchTimeSet</conf:ChannelTypeUrn>"
            "<conf:Configuration><conf:SceneDataPoints>"
            f'<conf:SceneDataPoint EntityId="{LIGHT}" />'
            f'<conf:SceneDataPoint EntityId="{INTERNAL}" />'
            "</conf:SceneDataPoints><conf:Timers><conf:Timer><conf:Enabled>true</conf:Enabled>"
            "<conf:TimerType><conf:Type>dusk</conf:Type><conf:Offset>00:10:00</conf:Offset>"
            "<conf:Direction>after</conf:Direction><conf:AtEarliest>18:00:00</conf:AtEarliest>"
            "</conf:TimerType><conf:Recurrence><conf:Type>daily</conf:Type></conf:Recurrence>"
            "<conf:Validity><conf:Type>begin</conf:Type></conf:Validity></conf:Timer>"
            "</conf:Timers></conf:Configuration>",
        ),
        f"{_CHANNELS}/${RESERVE_TIMER}.xml": _entity(
            "Channel",
            RESERVE_TIMER,
            "Function-Timer-2",
            "<conf:ChannelTypeUrn>de.gira.schema.channels.FunctionTimer</conf:ChannelTypeUrn>"
            "<conf:Configuration><conf:SceneDataPoints /><conf:Timers /></conf:Configuration>",
        ),
    }


def channel_link() -> dict[str, bytes | None]:
    """The tile shows a channel of the X1, as the tile of an audio player does."""
    return {
        f"{_CHANNELS}/${CHANNEL}.xml": _entity("Channel", CHANNEL, "Audio-1"),
        **_link(
            "ch2cv",
            LINK_CHANNEL,
            (f"projects/${PROJECT}/channelviews/${TILE}", "channelview", "channels"),
            (f"{_CHANNELS}/${CHANNEL}", "channel", "channelviews"),
        ),
    }


# A .gpa protected by the password "secret" (zip -P): only its project record, "Locked".
LOCKED_GPA = (
    "UEsDBBQACQAIAJJun100t6cUeAAAAJ8AAAAPAAAAcHJvamVjdHMvJHAueG1sJfAiI/PSMKcbsFOER7UYsKEoLp+S"
    "fAnEdk5X6yk70baGmJ4gdCBG+YOCLhBWHE0CELleCl59i+VVVhnistzyPaQZeQLGmFylncc36l7bc93fqgLm+rtU"
    "IZB9qrcYLm76vvWe/WbAlPywXN4tFnELW77FWzJBvwzuUEsHCDS3pxR4AAAAnwAAAFBLAQIeAxQACQAIAJJun100"
    "t6cUeAAAAJ8AAAAPAAAAAAAAAAEAAACkgQAAAABwcm9qZWN0cy8kcC54bWxQSwUGAAAAAAEAAQA9AAAAtQAAAAAA"
)


def write_gpa(folder: Path) -> Path:
    path = folder / "home.gpa"
    path.write_bytes(gpa())
    return path


# Fixed parameters of a logic node that hold secrets, and one that does not.
SECRET_PARAMETERS = "".join(
    f'<conf:Parameter Name="{name}" IsNull="FALSE" Value="{value}" IsVisible="True" '
    f'EffectivePortType="{kind}" IsInput="False" />'
    for name, value, kind in (
        ("Password", "sample one, two", "STRING"),
        ("Url", "http://me:sample3@cam/?token=sample4", "STRING"),
        ("LicenseKey", "sample-5", "LICENSE"),
        ("ICSUri", "https://cal/ical/me/private-sample7/basic.ics", "STRING"),
        ("Threshold", "42", "STRING"),
    )
)


def write_gpa_with_secrets(folder: Path) -> Path:
    """The project with :data:`SECRET_PARAMETERS` in the node "Invert"."""
    path = folder / "secrets.gpa"
    with (
        zipfile.ZipFile(io.BytesIO(gpa())) as source,
        zipfile.ZipFile(path, "w") as target,
    ):
        for name in source.namelist():
            data = source.read(name)
            if name.endswith(f"/logicnodes/${GATE}.xml"):
                # A node that is copied needs its place on the page as well.
                place = "<conf:Location><conf:X>0</conf:X><conf:Y>0</conf:Y></conf:Location>"
                data = data.replace(
                    b"<conf:Inputs>",
                    f"{place}<conf:Inputs>{SECRET_PARAMETERS}".encode(),
                )
            target.writestr(name, data)
    return path
