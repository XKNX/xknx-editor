"""What the window for linking tells about the users of a group address."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests._tree_user import (
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.ui.address_users import LinkedAddressUsers
from editor_gui.plugins.project.ui.linked_object_rows import MOST_ROWS
from xknxeditor.app.plugins.project.service import LinkedGroupObject


def _linked(
    device: int, number: int = 1, *, sends: bool = False, receives: bool = True
) -> LinkedGroupObject:
    return LinkedGroupObject(
        node_id=device,
        individual_address=f"1.1.{device}",
        device_name="Button",
        device_text=f"1.1.{device}  Button",
        loaded=True,
        com_object_id=100 * device + number,
        number=number,
        name="Rocker",
        sends=sends,
        receives=receives,
        is_sending=True,
    )


def test_the_row_names_who_sends() -> None:
    users = LinkedAddressUsers([_linked(1), _linked(2, sends=True)])
    assert users.short == "Sender: 1.1.2  Button"
    # Each device once.
    twice = [_linked(2, n, sends=True) for n in (1, 2)]
    users = LinkedAddressUsers([*twice, _linked(3, sends=True)])
    assert users.short == "Sender: 1.1.2  Button, 1.1.3  Button"


def test_the_row_counts_the_objects_when_none_sends() -> None:
    assert LinkedAddressUsers([_linked(1)]).short == "1 linked group object"
    users = LinkedAddressUsers([_linked(1), _linked(1, 2)])
    assert users.short == "2 linked group objects"
    assert LinkedAddressUsers(()).short == "Not linked yet"
    assert LinkedAddressUsers(()).whole == "Not linked with a group object"


def test_the_list_has_device_object_and_direction() -> None:
    receiver = _linked(1, 5)
    both = _linked(2, 7, sends=True)
    # Its product data is missing: only what the project stores is known.
    unknown = replace(_linked(3, receives=False), loaded=False, number=None, name="")
    known = replace(unknown, receives=True)
    neither = replace(_linked(4, receives=False), device_text="1.1.4  Two\nlines")
    users = LinkedAddressUsers([receiver, both, unknown, known, neither])
    assert users.whole.split("\n") == [
        "1.1.2  Button: 7  Rocker (Sends and receives)",
        "1.1.1  Button: 5  Rocker (Receives)",
        "1.1.3  Button: The product data of the device is missing",
        "1.1.3  Button: The product data of the device is missing (Receives)",
        "1.1.4  Two lines: 1  Rocker (Neither sends nor receives)",
    ]


def test_after_the_first_the_rest_is_counted() -> None:
    objects = [_linked(n) for n in range(1, MOST_ROWS + 4)]
    # A sender is listed, however far down it is.
    objects.append(_linked(200, sends=True))
    lines = LinkedAddressUsers(objects).whole.split("\n")
    assert len(lines) == MOST_ROWS + 1
    assert lines[0].startswith("1.1.200 ")
    assert lines[-1] == "+ 4 more"
    exact = LinkedAddressUsers(objects[:MOST_ROWS]).whole.split("\n")
    assert len(exact) == MOST_ROWS


@pytest.fixture
def user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TreeUser]:
    files = tmp_path / "files"
    files.mkdir()
    build_project(files)
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        yield made


def test_the_window_for_linking_follows_the_project(user: TreeUser) -> None:
    project = user.project
    one = next(ga.id for ga in project.group_addresses if ga.name == "One")
    table = user.plugin._configure_panel._group_objects_table

    def short() -> str:
        return table._get_address_users(one).short

    assert short() == "Not linked yet"
    alpha = project.find_device_by_node_id(user.id("Alpha"))
    assert alpha is not None
    objects = {co.number: co.db_id for co in alpha.com_objects}
    receiver, sender = objects[254], objects[253]
    assert receiver is not None and sender is not None
    project.link_com_object_to_ga(receiver, one)
    assert short() == "1 linked group object"
    project.link_com_object_to_ga(sender, one)
    assert short().startswith("Sender: ") and short().endswith("Alpha")
    project.undo()
    assert short() == "1 linked group object"


def test_nothing_is_told_while_the_project_is_held(user: TreeUser) -> None:
    table = user.plugin._configure_panel._group_objects_table
    one = next(ga.id for ga in user.project.group_addresses if ga.name == "One")
    known: list[object] = []
    with user.project.io_lock:
        thread = threading.Thread(
            target=lambda: known.append(table._get_address_users(one))
        )
        thread.start()
        thread.join()
    assert known == [None]
