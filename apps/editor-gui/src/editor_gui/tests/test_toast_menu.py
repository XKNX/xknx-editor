"""A message at the bottom right leads to its entry in the Logs panel, with the mouse and with a
finger, also where the panel is closed or its filter hides the entry."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest

from editor_gui.tests._touch_app import Phone, Steps
from editor_gui.tests.layout_app_support import _run
from editor_gui.widgets.strings import S

# pyright: reportPrivateUsage=false

_REFUSED = "2 links were left out"


def _show_in_log(phone: Phone, size: tuple[int, int], *, finger: bool) -> Steps:
    from imgui_bundle import hello_imgui

    yield from phone.show_on(*size)
    app = phone.app
    windows = hello_imgui.get_runner_params().docking_params.dockable_windows
    (logs,) = (w for w in windows if w.label.endswith("###logger"))
    logs.is_visible = False
    panel = app._logger_plugin._panel
    panel._filter_text = "something else"
    yield 4
    for number in range(100):
        app._log.info(f"before {number}")
    app._warn_toast(_REFUSED)
    for number in range(100):
        app._log.info(f"after {number}")
    (toast,) = (t for t in app._toasts.items if t.text == _REFUSED)
    label = f"##toast{toast.key}"
    if finger:
        yield from phone.hold(label)
        yield from phone.tap(S.TOAST_SHOW_IN_LOG)
    else:
        yield from phone.wait(label)
        x, y = phone.middle(label)
        phone.send(t="move", x=x, y=y)
        yield 2
        for down in (True, False):
            phone.send(t="button", b=1, d=down)
            yield 4
        yield from phone.click(S.TOAST_SHOW_IN_LOG)
    drawn: list[str] = []
    render_row = panel._render_row

    def render(record: object) -> None:
        drawn.append(getattr(record, "event", ""))
        render_row(record)  # pyright: ignore[reportArgumentType]

    panel._render_row = render
    yield 10
    assert logs.is_visible
    assert panel._filter_text == ""
    assert _REFUSED in drawn
    # Not the newest entries, which the table follows else.
    assert "after 99" not in drawn


@pytest.mark.parametrize(
    ("size", "finger"),
    [((1280, 800), False), ((390, 844), True)],
    ids=["mouse", "phone"],
)
def test_show_in_log_opens_the_panel_at_the_entry(
    tmp_path: Path, size: tuple[int, int], finger: bool
) -> None:
    _run(tmp_path, partial(_show_in_log, size=size, finger=finger))
