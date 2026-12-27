"""The Tools lists show an unnamed device with its own product, also when it has the id of a
device that is gone."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from xknxeditor.app.plugins.project.service_mixins.views import DeviceProduct

from ._parameter_window import application
from ._tree_user import TreeUser, build_project, tree_user


@pytest.fixture
def user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TreeUser]:
    files = tmp_path / "files"
    files.mkdir()
    build_project(files)
    with tree_user(monkeypatch, files, tmp_path, "tools") as user:
        yield user


def _add(user: TreeUser, product: str) -> int:
    node_id = user.project.add_device(
        "P-1", "HP-1", "", application(), product=DeviceProduct(product_name=product)
    )
    assert node_id is not None
    return node_id


@pytest.mark.parametrize("undone", [True, False], ids=["undone", "deleted"])
def test_a_new_device_does_not_show_the_product_of_the_one_before(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch, undone: bool
) -> None:
    shown: list[str] = []
    dimmed = imgui.text_disabled

    def text_disabled(text: str) -> None:
        shown.append(text)
        dimmed(text)

    monkeypatch.setattr(imgui, "text_disabled", text_disabled)
    user.panel("tools").open_tab("labels")
    first = _add(user, "Binary Input")
    user.frames(3)
    if undone:
        user.project.undo()
    else:
        user.project.remove_device(first)
    user.frames(3)
    # The project gives the free id to the next device.
    assert _add(user, "Dimmer") == first
    shown.clear()
    user.frames(3)
    assert not [text for text in shown if "Binary Input" in text]
