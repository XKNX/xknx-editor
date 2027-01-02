from __future__ import annotations

from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService


def make_duplicate(proj: ProjectService, ga_id: int, of: int) -> None:
    """Give the group address ``ga_id`` the address of ``of``: what an earlier version of the
    editor, or another program, may have written."""
    original = proj.get_group_address(of)
    assert original is not None
    core: Any = proj._svc  # pyright: ignore[reportPrivateUsage]
    core.set_fields(
        proj._pid,  # pyright: ignore[reportPrivateUsage]
        [["group_address", ga_id, {"address": original.raw}]],
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]


def make_group_address(proj: ProjectService, raw: int, name: str) -> int:
    """A group address with the number ``raw``, also one no group address can have: what an
    earlier version of the editor, or another program, may have written."""
    ga_id = proj.create_group_address(None, name)
    assert ga_id is not None
    core: Any = proj._svc  # pyright: ignore[reportPrivateUsage]
    core.set_fields(
        proj._pid,  # pyright: ignore[reportPrivateUsage]
        [["group_address", ga_id, {"address": raw}]],
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]
    return ga_id


def put_directly_into(proj: ProjectService, ga_id: int, range_id: int) -> None:
    """Put the group address ``ga_id`` into the group ``range_id`` whatever its level, with its
    address kept: what an earlier version of the editor, or another program, may have written."""
    core: Any = proj._svc  # pyright: ignore[reportPrivateUsage]
    core.set_fields(
        proj._pid,  # pyright: ignore[reportPrivateUsage]
        [["group_address", ga_id, {"group_range_id": range_id}]],
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]
