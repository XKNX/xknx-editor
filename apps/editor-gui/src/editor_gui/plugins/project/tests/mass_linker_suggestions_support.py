from editor_gui.plugins.project.ui import mass_linker
from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import DPT_UNKNOWN
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import GroupRangeInfo

# pyright: reportPrivateUsage=false


def _object(name: str) -> ComObject:
    return ComObject(name, name, DPT_UNKNOWN, ComObjectFlags())


def _panel(tree: list[GroupRangeInfo]) -> mass_linker.MassLinkerPanel:
    return mass_linker.MassLinkerPanel(
        list,
        lambda: tree,
        lambda: True,
        lambda _: (0, []),
        lambda _pairs, _refused: (0, []),
        lambda: None,
        lambda: GroupAddressStyle.THREE_LEVEL,
    )
