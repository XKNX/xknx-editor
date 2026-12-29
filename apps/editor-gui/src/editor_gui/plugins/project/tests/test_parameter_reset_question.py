""" "Reset All Parameters…" in the device menus of Topology and Buildings, and its question."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService

from ._tree_user import TreeUser, build_project, tree_user

# The function of the first button; "5" shows a group object the defaults do not have.
_FUNCTION = "_MD-1_M-100_MI-1_P-149_R-142"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("reset")
    build_project(folder)
    return folder


@pytest.fixture(params=["topology", "buildings"])
def user(
    request: pytest.FixtureRequest,
    files: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, request.param) as made:
        yield made


def _change(user: TreeUser, name: str = "Alpha") -> None:
    device = user.project.find_device_by_node_id(user.id(name))
    assert device is not None and device.app is not None
    before = {co.id for co in device.get_visible_com_objects()}
    user.project.set_param(device, f"{device.app.id}{_FUNCTION}", "5")
    device = user.project.find_device_by_node_id(user.id(name))
    assert device is not None
    new = next(co for co in device.get_visible_com_objects() if co.id not in before)
    one = user.project.get_group_range_tree()[0].children[0].group_addresses[0]
    assert new.db_id is not None
    user.project.link_com_object_to_ga(new.db_id, one.id)


def _parameters(user: TreeUser, name: str = "Alpha") -> dict[str, Any]:
    pid = user.project.pid
    assert pid is not None
    row = user.project._svc.device_row(pid, user.id(name))
    assert row is not None
    return {p.ref_id: p.value for p in row.parameters}


def test_the_question_tells_what_goes_and_the_reset_does_it(user: TreeUser) -> None:
    _change(user)
    changed, steps = _parameters(user), user.project.cursor
    reset = user.project.parameter_reset(user.id("Alpha"))
    assert len(reset.links) == 1

    user.menu("Alpha", S.CONTEXT_RESET_PARAMETERS)
    address = user.devices()["Alpha"]
    count = S.RESET_PARAMETERS_CONFIRM(reset.parameters, f"{address}  Alpha")
    assert count in user.texts
    (link,) = reset.links
    assert f"{link.group_object}: {link.group_address}" in user.texts
    assert S.RESET_PARAMETERS_TEXTS(1) not in user.texts
    user.press(S.BTN_CANCEL)
    assert (_parameters(user), user.project.cursor) == (changed, steps)

    user.menu("Alpha", S.CONTEXT_RESET_PARAMETERS)
    user.press(S.RESET_PARAMETERS_BUTTON)
    assert _parameters(user) != changed
    assert user.project.cursor == steps + 1
    assert user.told == []
    assert user.project.undo()
    assert _parameters(user) == changed


def test_gray_without_a_changed_parameter(user: TreeUser) -> None:
    user.menu("Beta")
    assert user.enabled[S.CONTEXT_RESET_PARAMETERS] is False
    hints: list[str] = []
    from imgui_bundle import imgui

    real = imgui.text_unformatted
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            imgui, "text_unformatted", lambda text: (hints.append(text), real(text))
        )
        user._to(S.CONTEXT_RESET_PARAMETERS)
        user.frames(3)
    assert M.RESET_PARAMETERS_UNCHANGED in hints


def test_the_question_follows_the_project(user: TreeUser) -> None:
    _change(user)
    user.menu("Alpha", S.CONTEXT_RESET_PARAMETERS)
    # Another thread holds the project for a moment: the question stays.
    user.frames_while_busy()
    assert S.RESET_PARAMETERS_BUTTON in user.drawn
    # Undone meanwhile over MCP: nothing is left to reset.
    assert user.project.undo() and user.project.undo()
    user.frames(5)
    assert S.RESET_PARAMETERS_BUTTON not in user.drawn


def test_a_refused_reset_is_told(user: TreeUser) -> None:
    _change(user)
    user.menu("Alpha", S.CONTEXT_RESET_PARAMETERS)
    told: list[str] = []
    user.project.set_programming_guard(lambda _node: "being programmed", told.append)
    changed = _parameters(user)
    user.press(S.RESET_PARAMETERS_BUTTON)
    assert told == ["being programmed"]
    assert _parameters(user) == changed


def test_not_for_several_marked_devices(user: TreeUser) -> None:
    if user._trees != ("topology",):
        pytest.skip("Buildings marks one device")
    _change(user)
    user.mark("Alpha", "Beta")
    user.menu("Alpha")
    assert S.CONTEXT_RESET_PARAMETERS not in user.drawn


def test_gray_without_the_product_data(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.catalog.service import CatalogService

    monkeypatch.setattr(CatalogService, "get_application", lambda *_args: None)
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_args: None)
    monkeypatch.setattr(ProjectService, "_restore_device", lambda *_args: None)
    for tree in ("topology", "buildings"):
        (tmp_path / tree).mkdir()
        with tree_user(monkeypatch, files, tmp_path / tree, tree) as user:
            unloaded = {d.name for d in user.project.unloaded_devices}
            assert "Alpha" in unloaded
            user.menu("Alpha")
            assert user.enabled[S.CONTEXT_RESET_PARAMETERS] is False
