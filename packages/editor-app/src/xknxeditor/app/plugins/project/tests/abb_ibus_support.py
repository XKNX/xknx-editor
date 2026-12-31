from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.plugins.project.abb_ibus.session import AbbIbusSessions
from xknxeditor.vendor.ibus.model import (
    Action,
    Choice,
    Column,
    Device,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Report,
    ReportPart,
    Row,
    Table,
    Values,
)

APP = "M-0002_A-A0AB-14-D37B"


def ibus_sessions(run: Callable[..., Any], **options: Any) -> AbbIbusSessions:
    """The sessions of a project without devices, with an open connection."""
    project: Any = SimpleNamespace(
        generation=1,
        dali_lamps=LampNumbers(),
        find_device_by_node_id=lambda _node_id: None,
    )
    return AbbIbusSessions(
        run, **{"project": project, "connection_open": lambda: True} | options
    )


_STATUS = Page(
    "status",
    "Status",
    (
        Values(
            "info",
            "Information",
            (Field("count", "Count"), Field("temp", "Temperature", "°C")),
        ),
    ),
    (
        Action("reset", "Reset", confirm="Reset the device?"),
        Action(
            "blink",
            "Blink",
            (Param("times", "Times", minimum=1, maximum=5, default=2),),
            changes=False,
        ),
    ),
)
_ITEMS = Page(
    "items",
    "Items",
    (
        Table(
            "rows",
            "Rows",
            (
                Column(
                    "level", "Level", "%", edit=Param("level", "Level", maximum=100)
                ),
                Column("on", "On", edit=Param("on", "On", "bool", default=False)),
                Column("kind", "Kind"),
            ),
            actions=(
                Action("switch", "Switch", changes=False),
                Action("identify", "Identify"),
                Action("swap", "Swap", renumbers=True),
                Action("forget", "Forget", confirm="Forget the lamp?"),
            ),
            apply=Action("write", "Write Levels"),
        ),
    ),
)
_DETAIL = Page(
    "detail",
    "Detail",
    (Values("item", "Item", (Field("value", "Value"),)),),
    (Action("set", "Set", (Param("level", "Level", "float", maximum=1.5),)),),
    item=Param(
        "item", "Item", "choice", choices=(Choice(0, "First"), Choice(1, "Second"))
    ),
)

_GROUPS = Page(
    "groups",
    "Groups",
    (
        Table(
            "members",
            "Members",
            (
                Column("level", "Level", edit=Param("level", "Level", maximum=100)),
                Column(
                    "factor",
                    "Factor",
                    edit=Param("factor", "Factor", "float", maximum=2),
                ),
                Column(
                    "mode",
                    "Mode",
                    edit=Param(
                        "mode",
                        "Mode",
                        "choice",
                        choices=(Choice(1, "A"), Choice(2, "B")),
                    ),
                ),
            ),
            apply=Action("store", "Store"),
        ),
    ),
    (Action("renumber", "Renumber"),),
    item=Param(
        "group", "Group", "choice", choices=(Choice(0, "First"), Choice(1, "Second"))
    ),
)

REPORT_PAGE = Page(
    "report",
    "Report",
    (
        _STATUS.blocks[0],
        Table("rows", "Rows", (Column("level", "Level", "%"), Column("kind", "Kind"))),
    ),
    (Action("save_report", "Save Report…", changes=False),),
)
REPORT = Report(
    "Report_1",
    (
        ReportPart(
            Label("Output A"),
            REPORT_PAGE,
            PageState(
                values={"info": {"count": 3, "temp": 21.5}},
                rows={
                    "rows": [
                        Row("0", 1, {"level": 40, "kind": Label("Lamp")}),
                        Row("11", 12, {"level": 100, "kind": None}),
                    ]
                },
                notes=[Label("Check the lamps")],
            ),
        ),
    ),
)


class FakeDevice(Device):
    def __init__(self) -> None:
        super().__init__(Product("XY/S 1.1", ("A", "B")), 0x14)
        self.calls: list[tuple[object, ...]] = []

    def pages(self) -> tuple[Page, ...]:
        return (_STATUS, _ITEMS, _DETAIL, _GROUPS)

    async def identify(self, bus, number, version, manufacturers=()):
        self.calls.append(("identify", number, version))

    async def read(self, bus, page, channel, *, item=None):
        self.calls.append(("read", page, channel, item))
        if page == "items":
            return PageState(
                rows={
                    "rows": [
                        Row("0", 1, {"level": 40, "on": True, "kind": Label("Lamp")}),
                        Row("1", 2, {"level": 0, "on": False, "kind": None}),
                    ]
                }
            )
        return PageState(
            values={"info": {"count": 3, "temp": 21.5}, "item": {"value": item}},
            notes=[Label("Check the lamps")],
        )

    async def run(
        self,
        bus,
        page,
        action,
        channel,
        args: Mapping[str, ParamValue],
        *,
        row=None,
        edits=None,
        item=None,
    ):
        self.calls.append(("run", page, action, channel, dict(args), row, edits, item))
        if action == "write":
            return PageState(rows={"rows": [Row("0", 1, {"level": 50})]})
        if action == "renumber":
            return PageState(rows={"members": [Row("0", 1, {"level": 0})]})
        if action == "save_report":
            return REPORT
        if action == "swap" and row == "1":
            raise IbusError("No answer after the swap")
        return None
