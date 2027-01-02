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


class NotLinked(Exception):
    """A group address was not created and linked, with the reason to tell the user (empty when
    the project gave none)."""


def create_linked_group_address(
    project: "ProjectService",
    address: str | None,
    name: str,
    datapoint_type: str | None,
    object_ids: Iterable[int],
    *,
    as_one: bool = False,
) -> int:
    """Create the group address ``address`` (None: the next free one) with ``datapoint_type``
    (None: linking gives it that of the objects), link the group objects to it in this order and
    return its id. An object that sends nowhere yet sends on it.

    When it is refused, nothing is created. ``NotLinked`` has the reason for an invalid address
    and a refused link, and the errors of ``create_group_address`` and ``link_com_object_to_ga``
    are passed on. ``as_one``, inside ``as_one_event``: a refused link raises ``NotAsOneEvent``
    instead, before anything tells it."""
    with project.rollback_on_error(group=True):
        ga_id = project.create_group_address(address, name)
        if ga_id is None:
            raise NotLinked(S.GA_RENUMBER_FAILED)
        if datapoint_type is not None:
            project.set_group_address_dpt(ga_id, datapoint_type)
        reasons: list[str] = []
        on_refused = not_as_one if as_one else reasons.append
        for object_id in object_ids:
            link_id = project.link_com_object_to_ga(
                object_id, ga_id, on_refused=on_refused
            )
            if link_id is None:
                raise NotLinked(" ".join(reasons))
    return ga_id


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
        name = name.strip() or (src.name or "GA")
        try:
            create_linked_group_address(
                project,
                address.strip() or None,
                name,
                src.dpt.token,
                [src.db_id, tgt.db_id],
                as_one=as_one,
            )
        except GroupAddressInUseError as exc:
            refuse(index, name, group_address_in_use_text(exc))
            continue
        except NotLinked as exc:
            refuse(index, name, str(exc) or "link failed, rolled back")
            continue
        count += 1
    return count, errors
