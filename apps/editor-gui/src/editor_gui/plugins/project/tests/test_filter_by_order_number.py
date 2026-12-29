"""The filters above the Topology and the Buildings tree find a device by what is printed on it: its
order number, its product and its manufacturer."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import event

from ._tree_user import CTRL, KEY, SHIFT, TreeUser, build_project, tree_user

# The product of each device: name, order number, manufacturer.
_PRODUCTS = {
    "Alpha": ("Switch Actuator", "AKS-0816.03", "MDT technologies"),
    "Beta": ("Dimming Actuator", "AKD-0201.02", "MDT technologies"),
    "Gamma": ("Dimming Actuator", "AKD-0401.02", "MDT technologies"),
    "Delta": ("Push Button", "5192 01 K04", "JUNG"),
    # Its product data is missing below.
    "Echo": ("Dimming Actuator", "AKD-0201.02", "MDT technologies"),
    "Foxtrot": ("", "", ""),
    "Golf": ("Presence Detector", "AKD-0201.02", "Other"),
}


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    db = sqlite3.connect(folder / "p.xknx")
    with db:
        db.executemany(
            "UPDATE devices SET product_name = ?, order_number = ?,"
            " manufacturer_name = ? WHERE name = ?",
            [(*product, name) for name, product in _PRODUCTS.items()],
        )
        db.execute(
            "UPDATE devices SET hardware2program_ref_id = 'M-9999_H-1_HP-1',"
            " application_program_ref_id = 'M-9999_A-1' WHERE name = 'Echo'"
        )
    db.close()
    return folder


@pytest.fixture(params=["topology", "buildings"])
def user(
    request: pytest.FixtureRequest,
    files: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, request.param) as made:
        assert [d.name for d in made.project.unloaded_devices] == ["Echo"]
        yield made


def _found(user: TreeUser, text: str) -> set[str]:
    user.filter(user._trees[0], text)  # pyright: ignore[reportPrivateUsage]
    return {name for name in _PRODUCTS if user.shows(name)}


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("AKD-0201.02", {"Beta", "Echo", "Golf"}),
        ("akd-02", {"Beta", "Echo", "Golf"}),
        ("0816", {"Alpha"}),
        ("5192 01 K04", {"Delta"}),
        # The manufacturer, and several words in any order.
        ("jung", {"Delta"}),
        ("mdt akd-0201", {"Beta", "Echo"}),
        ("AKD-0201 MDT dimming", {"Beta", "Echo"}),
        ("beta akd", {"Beta"}),
        ("jung akd", set[str]()),
        ("foxtrot", {"Foxtrot"}),
    ],
)
def test_devices_are_found_by_their_label(
    user: TreeUser, text: str, names: set[str]
) -> None:
    assert _found(user, text) == names


def test_another_product_is_found_at_once(user: TreeUser) -> None:
    assert _found(user, "0816") == {"Alpha"}
    project = user.project
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    gamma = next(d.node_id for d in project.devices if d.name == "Gamma")
    row = svc.device_row(pid, gamma)
    assert row is not None
    row.order_number = "AKS-0816.03"
    svc._state(pid).session.commit()  # pyright: ignore[reportPrivateUsage]
    project._bump()  # pyright: ignore[reportPrivateUsage]
    assert _found(user, "0816") == {"Alpha", "Gamma"}


def test_filtering_reads_nothing_for_each_device(user: TreeUser) -> None:
    """The products are read in one query for all devices, and once for all texts typed."""
    project = user.project
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    statements: list[str] = []

    def executed(*args: object) -> None:
        statements.append(str(args[2]))

    engine = svc._state(pid).session.get_bind()  # pyright: ignore[reportPrivateUsage]
    _found(user, "")
    event.listen(engine, "before_cursor_execute", executed)
    try:
        _found(user, "akd")
        # Topology asks for them now; the Buildings view has them already.
        assert len(statements) <= 1
        statements.clear()
        for text in ("akd-0", "mdt", "jung 5192"):
            assert _found(user, text)
        assert statements == []
    finally:
        event.remove(engine, "before_cursor_execute", executed)


@pytest.mark.parametrize("held", [CTRL, SHIFT])
def test_the_devices_found_are_selected_and_changed_together(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: KEY
) -> None:
    with tree_user(monkeypatch, files, tmp_path, "topology") as user:
        assert _found(user, "mdt actuator") == {"Alpha", "Beta", "Gamma", "Echo"}
        assert _found(user, "actuator 1.1.") == {"Alpha", "Beta", "Gamma"}
        assert _found(user, "akd 1.1.") == {"Beta", "Gamma"}
        user.press("Beta")
        user.press("Gamma", held)
        ids = {d.name: d.node_id for d in user.project.devices}
        chosen = {ids["Beta"], ids["Gamma"]}
        assert set(user.project.selected_node_ids) == chosen
        # Dragged together to another line.
        _found(user, "")
        user.drag("Gamma", "Garage")
        lines = user.project.device_lines()
        assert {n for n in ids if lines.get(ids[n]) == "1.2"} >= {"Beta", "Gamma"}
        assert lines[ids["Alpha"]] == "1.1"
