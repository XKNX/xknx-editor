"""Linking group objects: the order of an object's links, and the operations shared by the Mass
Linker and its MCP entry point."""

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.group_address_text import (
    group_address_in_use_text,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.proj import GroupAddressInUseError
from xknxeditor.proj.core.event_store import NotAsOneEvent

if TYPE_CHECKING:
    from xknxeditor.app.device import ComObject
    from xknxeditor.app.plugins.project.service import Assignment, ProjectService


def sending_first(links: Iterable[tuple[int, bool]]) -> list[tuple[int, bool]]:
    """The links ``(group address id, sending)`` of a group object in the order to make them:
    its first link always sends, so another one before the sending one would take a place in the
    security tables of the devices on its group address until the sending one is made."""
    return sorted(links, key=lambda link: not link[1])


def shared_group_addresses(
    links: Callable[[int], list["Assignment"]], first: "ComObject", second: "ComObject"
) -> list[int]:
    """The ids of the group addresses both objects are linked to, in the order of ``first``,
    whichever of the two sends. ``links`` gives the links of an object by its database id."""
    if first.db_id is None or second.db_id is None:
        return []
    other = {link.group_address_id for link in links(second.db_id)}
    ids = [link.group_address_id for link in links(first.db_id)]
    return [ga_id for ga_id in ids if ga_id in other]


def not_as_one(_reason: str) -> None:
    """For edits tried as one event: one of them is refused."""
    raise NotAsOneEvent


class _PairRejected(Exception):
    """The project rejected a step in creating a group address for a pair."""


def link_object_pairs(
    project: "ProjectService",
    specs: list[tuple["ComObject", "ComObject", str, str]],
    on_refused: Callable[[int, str], None] | None = None,
    *,
    as_one: bool = False,
) -> tuple[int, list[str]]:
    """Create and link one group address per pair, rolling back rejected pairs. ``on_refused``
    gets the index of each of these and why it was rejected. ``as_one``: raise
    ``NotAsOneEvent`` for the first of them, before anything tells it."""
    errors: list[str] = []

    def refuse(index: int, what: str, reason: str) -> None:
        if as_one:
            raise NotAsOneEvent
        errors.append(f"{what}: {reason}")
        if on_refused is not None:
            on_refused(index, reason)

    count = 0
    for index, (src, tgt, address, name) in enumerate(specs):
        if src.db_id is None or tgt.db_id is None:
            refuse(index, f"{src.name} <-> {tgt.name}", "no persistent id")
            continue
        if src.db_id == tgt.db_id:
            refuse(index, src.name, "cannot link an object to itself")
            continue
        addr = address.strip() or None
        name = name.strip() or (src.name or "GA")
        try:
            with project.rollback_on_error(group=True):
                ga_id = project.create_group_address(addr, name)
                if ga_id is None:
                    raise _PairRejected(S.GA_RENUMBER_FAILED)
                token = src.dpt.token
                if token is not None:
                    project.set_group_address_dpt(ga_id, token)
                src_existing = project.get_links_for_com_object(src.db_id)
                reasons: list[str] = []
                note = not_as_one if as_one else reasons.append
                src_link = project.link_com_object_to_ga(
                    src.db_id,
                    ga_id,
                    is_sending=not any(link.is_sending for link in src_existing),
                    on_refused=note,
                )
                if (
                    src_link is None
                    or project.link_com_object_to_ga(
                        tgt.db_id, ga_id, is_sending=False, on_refused=note
                    )
                    is None
                ):
                    raise _PairRejected(" ".join(reasons) or "link failed, rolled back")
        except GroupAddressInUseError as exc:
            refuse(index, name, group_address_in_use_text(exc))
            continue
        except _PairRejected as exc:
            refuse(index, name, str(exc))
            continue
        count += 1
    return count, errors
