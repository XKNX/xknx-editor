"""Small synthetic touch panels whose parameters have memory: a function table and a block per
page, control and module instance, laid out as :mod:`xknxeditor.vendor.smarttouch.recover`
describes it. One per family whose rules differ."""

import base64
from dataclasses import dataclass, replace
from functools import cache

from xknxeditor.prod import Application, parse_application_xml

BLOCK = 64
"""The size of a configuration block; the application's settings take the first one."""
OFF = b"\xff\xff"
ON = b"\xb0\x00"
SCENE = b"\xd0\x05"


@dataclass(frozen=True)
class Family:
    app: str
    pages: tuple[int, ...]
    functions: tuple[tuple[int, str | None, int], ...]
    """The channels of functions: number, the end of the name parameter's name, instances."""
    rooms: bool = False
    upright: tuple[int, ...] = ()
    """The page channels of a panel mounted upright."""
    page_layout: bool = False
    sizes: tuple[str, ...] = ()
    """The texts of ``ControlSize``."""
    little_endian: bool = False


_ALARMS = (5200, "ControlName", 2)
_LOGIC = (5100, "ChannelName", 2)

SMARTTOUCH_7 = Family(
    "M-0007_A-6136-32-0001",
    (1000, 10100, 10200),
    (_ALARMS, _LOGIC),
    rooms=True,
    sizes=("1 column", "2 columns"),
)
LITTLE_ENDIAN = replace(SMARTTOUCH_7, app="M-0007_A-6136-33-0001", little_endian=True)
SMARTTOUCH_10 = Family(
    "M-0007_A-6136-70-0001",
    (1000, 10100),
    (_LOGIC, (4300, "ControlName", 2), (5020, None, 3)),
    rooms=True,
    sizes=("1x1", "1x2", "2x1", "2x2"),
)
ROOMTOUCH = Family(
    "M-0007_A-4110-11-0001",
    (1000, 1100, 1200),
    (_LOGIC,),
    upright=(2000, 2100),
    page_layout=True,
)
FTS_DISPLAY = Family(
    "M-0007_A-4352-10-0001",
    (1000, 1100, 1200),
    (_LOGIC, (5020, None, 2)),
    page_layout=True,
)

CONTROLS = 3
"""The control slots of a page."""


def _restriction(
    app: str,
    key: str,
    name: str,
    *values: tuple[int, str, bytes | None],
    bits: int = 16,
) -> str:
    base = "Value" if values[0][2] is None else "BinaryValue"
    entries = "".join(
        f'<Enumeration Text="{text}" Value="{value}" Id="{app}_PT-{key}_EN-{value}"'
        + ("" if data is None else f' BinaryValue="{base64.b64encode(data).decode()}"')
        + " />"
        for value, text, data in values
    )
    return (
        f'<ParameterType Id="{app}_PT-{key}" Name="{name}">'
        f'<TypeRestriction Base="{base}" SizeInBit="{bits}">{entries}</TypeRestriction>'
        "</ParameterType>"
    )


def _types(family: Family) -> str:
    app = family.app
    number = (
        '<ParameterType Id="{0}_PT-{1}" Name="{1}"><TypeNumber SizeInBit="{2}" '
        'Type="unsignedInt" minInclusive="0" maxInclusive="{3}" /></ParameterType>'
    )
    text = (
        '<ParameterType Id="{0}_PT-{1}" Name="{1}"><TypeText SizeInBit="{2}" />'
        "</ParameterType>"
    )
    return "".join(
        (
            _restriction(
                app,
                "FRP",
                "Ext-PT-FRPFunctionCode",
                (0, "inactive", OFF),
                (1, "Page settings", ON),
            ),
            # The switch and the slider share a flag, as do both kinds of a function.
            _restriction(
                app,
                "CTRL",
                "Ext-PT-CtrlFunctionCode",
                (0, "inactive", OFF),
                (1, "Switch", ON),
                (4, "Dimmer slider", ON),
                (9, "Scene", SCENE),
            ),
            _restriction(
                app,
                "KIND",
                "Ext-PT-Functions",
                (0, "inactive", OFF),
                (1, "First kind", ON),
                (2, "Second kind", ON),
            ),
            _restriction(
                app,
                "DEFAULT",
                "Ext-PT-CtrlDefaultSize",
                (0, "inactive", b"\x00\x00"),
                (1, "Switch", b"\x01\x11"),
                (4, "Dimmer slider", b"\x01\x12"),
                (9, "Scene", b"\x04\x21"),
            ),
            _restriction(
                app,
                "SIZE",
                "Sizes",
                *((n, t, None) for n, t in enumerate(family.sizes or ("1",))),
                bits=8,
            ),
            number.format(app, "BIT", 8, 1),
            number.format(app, "LAYOUT", 8, 3),
            number.format(app, "N", 16, 65535),
            number.format(app, "LONG", 32, 65535),
            text.format(app, "NAME", 320),
            text.format(app, "SHORT", 208),
        )
    )


class _Section:
    """The static parameters and refs of the application or of a module definition."""

    def __init__(self, family: Family, prefix: str) -> None:
        self.app = family.app
        self.prefix = prefix
        self.count = 0
        self.parameters: list[str] = []
        self.refs: list[str] = []

    def declare(
        self, name: str, kind: str, value: str, hidden: bool, extra: str, body: str
    ) -> str:
        self.count += 1
        pid = f"{self.prefix}_P-{self.count}"
        access = ' Access="None"' if hidden else ""
        self.parameters.append(
            f'<Parameter Id="{pid}" Name="{name}" ParameterType="{self.app}_PT-{kind}" '
            f'Text="{name}" Value="{value}"{access}{extra}>{body}</Parameter>'
        )
        return pid

    def memory(self, at: int, base: str = "") -> str:
        offset = f' BaseOffset="{self.prefix}_{base}"' if base else ""
        return (
            f'<Memory CodeSegment="{self.app}_RS-04-00000" Offset="{at}" '
            f'BitOffset="0"{offset} />'
        )

    def ref(self, pid: str, name: str = "") -> str:
        rid = f"{pid}_R-{len(self.refs) + 1}"
        attr = f' Name="{name}"' if name else ""
        self.refs.append(f'<ParameterRef Id="{rid}" RefId="{pid}"{attr} />')
        return rid

    def add(
        self,
        name: str,
        kind: str,
        value: str = "0",
        at: int | None = None,
        base: str = "",
        hidden: bool = True,
    ) -> str:
        memory = "" if at is None else self.memory(at, base)
        return self.ref(self.declare(name, kind, value, hidden, "", memory))

    def union(
        self, name: str, kind: str, values: tuple[str, ...], bits: int
    ) -> list[str]:
        """A union of a hidden parameter per value at the start of a module's block."""
        self.parameters.append(f'<Union SizeInBit="{bits}">{self.memory(0, "A-2")}')
        found = [
            self.ref(self.declare(name, kind, v, True, ' Offset="0" BitOffset="0"', ""))
            for v in values
        ]
        self.parameters.append("</Union>")
        return found

    def static(self) -> str:
        return (
            f"<Parameters>{''.join(self.parameters)}</Parameters>"
            f"<ParameterRefs>{''.join(self.refs)}</ParameterRefs>"
        )


def _show(*refs: str) -> str:
    return "".join(f'<ParameterRefRef RefId="{r}" />' for r in refs)


def _choose(ref: str, *branches: tuple[str, str]) -> str:
    whens = "".join(f'<when test="{test}">{body}</when>' for test, body in branches)
    return f'<choose ParamRefId="{ref}">{whens}</choose>'


def _definition(section: _Section, body: str) -> str:
    md = section.prefix
    return (
        f'<ModuleDef Id="{md}" Name="{md[-4:]}"><Arguments>'
        f'<Argument Id="{md}_A-1" Name="Flag" /><Argument Id="{md}_A-2" Name="Block" />'
        f"</Arguments><Static>{section.static()}</Static><Dynamic>"
        f'<ParameterBlock Id="{md}_PB-1" Text="Block">{body}</ParameterBlock>'
        "</Dynamic></ModuleDef>"
    )


def _items(
    s: _Section, name: str, prefix: str = "P-0001", base: str = "A-2"
) -> list[str]:
    """The parameters every item keeps in its block."""
    return [
        s.add(f"{prefix}-ControlId", "N", "0", 2, base),
        s.add(f"{prefix}-ParentId", "N", "1000", 4, base),
        s.add(f"{prefix}-Position", "N", "0", 6, base),
        s.add(f"{prefix}-ControlName", "NAME", name, 12, base, hidden=False),
    ]


def _control(family: Family, md: str) -> str:
    s = _Section(family, md)
    code = s.add("P-0001-FunctionCode", "CTRL", "0", 0, "A-1")
    shared = _items(s, "Control")
    types = s.union("P-0001-ControlType", "N", ("1", "4", "9"), 16)
    own: list[list[str]] = [[t] for t in types]
    if family.sizes:
        own[0].append(s.add("P-0001-ControlSize", "SIZE", "0", 8, "A-2", hidden=False))
        own[0].append(
            s.add("P-0001-ControlSizeRow", "BIT", "0", 9, "A-2", hidden=False)
        )
    own[0].append(s.add("P-0001-LinkedPage", "N", "1000", 10, "A-2", hidden=False))
    branches = [(fc, _show(*refs)) for fc, refs in zip("149", own, strict=True)]
    return _definition(
        s, _show(code) + _choose(code, ("!=0", _show(*shared)), *branches)
    )


def _place(family: Family, md: str) -> str:
    """The definition of the rooms and floors."""
    s = _Section(family, md)
    code = s.add("P-0001-FunctionCode", "FRP", "0", 0, "A-1")
    return _definition(
        s, _show(code) + _choose(code, ("1", _show(*_items(s, "Place"))))
    )


def _function(family: Family, md: str, name: str | None) -> str:
    """The definition of functions of two kinds told apart by a 32 bit setting; the device
    keeps no copy of their numbers."""
    s = _Section(family, md)
    code = s.add("P-0001-FunctionCode", "KIND", "0", 0, "A-1", hidden=False)
    shown = [code, s.add("P-0001-ControlId", "N"), s.add("P-0001-ParentId", "N")]
    if name is not None:
        shown.append(s.add(f"P-0001-{name}", "SHORT", "", 12, "A-2", hidden=False))
    first, second = s.union("P-0001-ApplicationId", "LONG", ("258", "772"), 32)
    return _definition(
        s, _show(*shown) + _choose(code, ("1", _show(first)), ("2", _show(second)))
    )


def panel_xml(family: Family) -> bytes:
    app = family.app
    s = _Section(family, app)
    exists = s.declare("P-1450-ModuleExists", "BIT", "0", True, "", "")
    definitions = [
        _control(family, f"{app}_MD-1"),
        _place(family, f"{app}_MD-2"),
        *(
            _function(family, f"{app}_MD-{n}", name)
            for n, (_, name, _) in enumerate(family.functions, 3)
        ),
    ]
    channels = {
        **({3000: ("MD-2", 2), 10000: ("MD-2", 3)} if family.rooms else {}),
        **{
            number: (f"MD-{n}", count)
            for n, (number, _, count) in enumerate(family.functions, 3)
        },
    }
    pages = (*family.pages, *family.upright)
    count = len(pages) * (1 + CONTROLS) + sum(n for _, n in channels.values())
    table = BLOCK * (1 + count)
    entry = module = 0

    def place() -> tuple[int, int]:
        """The addresses of the flag and the block of the next entry."""
        nonlocal entry
        entry += 1
        return table + 2 + 6 * entry - 2, BLOCK * entry

    def modules(number: int, definition: str, count: int) -> tuple[list[str], str]:
        nonlocal module
        gates = [
            s.ref(exists, f"P-{number:04X}-ModuleExists{n}")
            for n in range(1, count + 1)
        ]
        found = ""
        for gate in gates:
            module += 1
            md = f"{app}_{definition}"
            flag, block = place()
            found += _choose(
                gate,
                (
                    "1",
                    f'<Module Id="{md}_M-{module}" RefId="{md}">'
                    f'<NumericArg RefId="{md}_A-1" Value="{flag}" />'
                    f'<NumericArg RefId="{md}_A-2" Value="{block}" /></Module>',
                ),
            )
        return gates, found

    def channel(number: int, body: str) -> str:
        return (
            f'<Channel Id="{app}_CH-{number}" Name="Ch-{number}" Text="Ch {number}" '
            f'Number="{number}">{body}</Channel>'
        )

    def block(number: int, *refs: str, body: str = "") -> str:
        return (
            f'<ParameterBlock Id="{app}_PB-{number}" Text="Block">'
            f"{_show(*refs)}{body}</ParameterBlock>"
        )

    def page(number: int) -> str:
        flag, at = place()
        head = f"P-{number:04X}"
        code = s.add(f"{head}-FunctionCode", "FRP", "0", flag)
        own = [
            s.add(f"{head}-ControlId", "N", "0", at + 2),
            s.add(f"{head}-ParentId", "N", "1000", at + 4),
            s.add(f"{head}-Position", "N", "0", at + 6),
            s.add(f"{head}-ControlName", "NAME", "Page", at + 12, hidden=False),
        ]
        if family.page_layout:
            own += [
                s.add(
                    f"{head}-PanelControlNumber", "LAYOUT", "0", at + 8, hidden=False
                ),
                s.add(f"{head}-IsFirstOpen", "BIT", "0", at + 9),
                s.add(f"{head}-ControlType", "N", "50", at + 10),
            ]
        gates, found = modules(number, "MD-1", CONTROLS)
        return block(
            number, code, body=_choose(code, ("1", _show(*own, *gates)))
        ) + _choose(code, ("1", found))

    s.add("Ext-P-FuncTable", "N", str(table))
    settings = [
        s.add("P-1130-PanelPresentation", "BIT", "0", 0, hidden=False)
        if family.upright
        else s.add("P-1130-AsLinkPage", "SHORT", "Dashboard", 16)
    ]
    landscape = [channel(n, page(n)) for n in family.pages]
    dynamic = [channel(4400, block(4400, *settings))]
    if family.upright:
        upright = [channel(n, page(n)) for n in family.upright]
        dynamic.append(
            _choose(settings[0], ("0", "".join(landscape)), ("1", "".join(upright)))
        )
    else:
        dynamic += landscape
    for number, (definition, instances) in channels.items():
        gates, found = modules(number, definition, instances)
        body = block(number, *gates) + found
        if number == 5200:
            use = s.add("P-1450-UseAlarmmessages", "BIT", "0", 1, hidden=False)
            body = block(5201, use) + _choose(use, ("1", body))
        dynamic.append(channel(number, body))
    data = bytes(table) + count.to_bytes(2, "big")
    for n in range(1, count + 1):
        data += (BLOCK * n).to_bytes(4, "big") + OFF
    order = "LittleEndian" if family.little_endian else "BigEndian"
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="{app[:6]}"><ApplicationPrograms>
    <ApplicationProgram Id="{app}" ApplicationNumber="1" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Panel test"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static><Code><RelativeSegment Id="{app}_RS-04-00000" Name="Parameters"
        Offset="0" Size="{len(data)}" LoadStateMachine="4">
        <Data>{base64.b64encode(data).decode()}</Data></RelativeSegment></Code>
        <ParameterTypes>{_types(family)}</ParameterTypes>{s.static()}
        <Options ParameterByteOrder="{order}" /></Static>
      <ModuleDefs>{"".join(definitions)}</ModuleDefs>
      <Dynamic>{"".join(dynamic)}</Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>""".encode()


@cache
def panel(family: Family) -> Application:
    return parse_application_xml(panel_xml(family), family.app[:6])[0]
