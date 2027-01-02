"""The Gira DALI window used with the real mouse: what lies over what, and what takes the click."""

from __future__ import annotations

from collections.abc import Callable

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M

from .gira_dali_lines_support import set_line
from .gira_dali_mouse import MouseWindow
from .gira_dali_mouse import gira_mouse as gira_mouse
from .gira_dali_window import LINE

_ADDRESS = f"{M.E64_SHORT_ADDRESS} (0..63)"
_GROUPS_FIELD = f"{S.E64_GROUPS} (1..32)"


def test_a_question_is_answered(mouse: Callable[..., MouseWindow]) -> None:
    window = mouse()
    for answer, started in ((S.DALI_CANCEL, 0), (S.DALI_CONTINUE, 1)):
        window.click(M.GIRA_DALI_RESET_EVGS)
        window.frames(8)  # until the dialog has its size and place
        assert M.GIRA_DALI_CONFIRM_RESET_EVGS in window.messages
        # The window behind it takes no click.
        window.click(M.SIEMENS_DALI_SCAN_BUS)
        assert not window.pending
        window.click(answer)
        assert M.GIRA_DALI_CONFIRM_RESET_EVGS not in window.messages
        assert len(window.pending) == started


def test_a_click_on_a_lamp_selects_it(mouse: Callable[..., MouseWindow]) -> None:
    window = mouse()
    set_line(window.values, {0: 0x111111, 5: 0x555555}, {1: (0,), 17: (5,)})
    window.project.revision += 1
    window.frames(2)
    assert (window.value(_ADDRESS), window.value(_GROUPS_FIELD)) == ("0", "1")
    window.click("5##ecg_row_5")
    assert (window.value(_ADDRESS), window.value(_GROUPS_FIELD)) == ("5", "17")
    window.click(M.DALI_SWITCH_ON)
    assert window.sent() == [(11, bytes([10, 6, 1]))]


def test_the_line_is_chosen_in_the_drop_down(mouse: Callable[..., MouseWindow]) -> None:
    window = mouse()
    window.choose_line(1)
    assert window.value(LINE) == M.DALI_CHANNEL_N.format(n=2)
    window.click(M.DALI_SWITCH_ON)
    assert window.sent() == [(12, bytes([10, 1, 1]))]
    window.choose_line(0)
    window.click(M.DALI_SWITCH_ON)
    assert window.sent() == [(11, bytes([10, 1, 1]))]
