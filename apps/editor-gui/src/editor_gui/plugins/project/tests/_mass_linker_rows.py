"""Build a Mass Linker panel that records the pairs submitted by Link All."""

from editor_gui.plugins.project.ui import mass_linker
from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo


def recording_panel(
    *addresses: tuple[str, str],
) -> tuple[mass_linker.MassLinkerPanel, list[tuple[ComObject, int]]]:
    entries = [
        GroupAddressInfo(i, i, f"0/0/{i}", name, token, [], "", "", False)
        for i, (name, token) in enumerate(addresses, 1)
    ]
    tree = [GroupRangeInfo(1, "Main", 0, 2047, [], entries)]
    linked: list[tuple[ComObject, int]] = []

    def link(pairs: list[tuple[ComObject, int]]) -> tuple[int, list[str]]:
        linked.extend(pairs)
        return len(pairs), []

    return mass_linker.MassLinkerPanel(
        list,
        lambda: tree,
        lambda: True,
        link,
        lambda _pairs, _refused: (0, []),
        lambda: None,
        lambda: GroupAddressStyle.THREE_LEVEL,
    ), linked


def make_object(name: str, token: str, function: str = "") -> ComObject:
    return ComObject(name, name, dpt_from_token(token), ComObjectFlags(), function)
