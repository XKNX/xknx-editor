from __future__ import annotations

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M

from ._siemens_dali_window import Window


def press(shown: Window, action: str, answer: str | None = S.DALI_CONTINUE) -> None:
    """Press the button of an action, and ``answer`` its question if it asks one; the fields
    keep what they hold."""
    _press(shown, action)
    if answer is not None and shown.rects(answer):
        shown.click(answer)


def _press(shown: Window, action: str) -> None:
    if action == "read":
        shown.click(M.E64_BUS_ACTIONS["read"], index=0)
    elif action == "level":
        shown.click(S.E64_TEST, index=0)
    elif action == "address":
        shown.click(f"{S.E64_APPLY}…")
    elif action.startswith("read "):
        shown.click(M.E64_BUS_ACTIONS["read"], action.removeprefix("read "))
    elif action in ("temperature", "rgbw"):
        shown.click(S.E64_TEST, action)
    else:
        shown.click(
            {
                "discover": f"{M.DALI_SCAN}…",
                "blink": M.DALI_BLINK,
                "stop": M.DALI_STOP,
                "on": M.DALI_SWITCH_ON,
                "off": M.DALI_SWITCH_OFF,
                "status": M.E64_STATUS,
            }[action]
        )


def prepared(
    shown: Window, *, line: int = 0, sensors: bool = False, address: int = 9
) -> Window:
    """The inventory is read, and a device of it and a new address are chosen."""
    shown.select(line=line, sensors=sensors)
    shown.scan()
    shown.click(str(address))
    shown.type("12", M.E64_SHORT_ADDRESS)
    shown.gateway.sent.clear()
    return shown


def question(action: str) -> str:
    if action == "discover":
        return S.SIEMENS_DALI2_CONFIRM_SCAN
    return S.SIEMENS_DALI2_CONFIRM_ADDRESS.format(old=9, new=12)
