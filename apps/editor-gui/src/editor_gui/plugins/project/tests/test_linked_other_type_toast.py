"""A link to a group address of another data point type shows one toast, which leads to its entry in
the log."""

from __future__ import annotations

import pytest

from editor_gui.plugins.health.tests.editor_support import Editor, editor
from editor_gui.widgets.toasts import Toasts
from xknxeditor.app import runtime
from xknxeditor.app.device import ComObject

__all__ = ["editor"]


def _switching_objects(e: Editor) -> list[ComObject]:
    return [co for co in e.button().com_objects if co.db_id and co.dpt.code == "1.001"]


@pytest.mark.parametrize("count", [1, 2])
def test_the_links_of_an_action_get_one_toast(editor: Editor, count: int) -> None:
    log = editor.ctx.api.log
    co, *_ = _switching_objects(editor)
    assert co.db_id is not None
    ids = [editor.group_address(f"1/1/{n}") for n in range(1, count + 1)]
    for ga in ids:
        editor.project.set_group_address_dpt(ga, "1.008")
    log.clear()
    toasts = Toasts(log=log)
    with editor.project.one_undo_step():
        for ga in ids:
            assert editor.project.link_com_object_to_ga(co.db_id, ga) is not None
    # As the frame does.
    for level, text in editor.project.take_notices():
        toasts.add(text, level, 15.0)
    toasts.add_records(log.take_new())
    (toast,) = toasts.items
    assert len(toast.text.splitlines()) == count
    assert "1.001 Switch" in toast.text and "1.008 Up Down" in toast.text
    entries = [r for r in log.get_records() if r.level == "warning"]
    assert len(entries) == count
    assert toast.record is entries[-1]


def test_the_types_are_named_by_the_master_data(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = editor.ctx.api
    names = {"DPST-1-1": "Schalten"}
    known = {id(api.connection.master): names}
    monkeypatch.setattr(runtime, "shown_master_names", lambda m: known[id(m)])
    assert api.project.type_names() is names
