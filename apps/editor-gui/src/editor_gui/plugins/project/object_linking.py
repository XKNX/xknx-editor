"""Linking group objects: the order of an object's links, and the operations shared by the Mass
Linker and its MCP entry point."""

from collections.abc import Iterable
from typing import TYPE_CHECKING

from editor_gui.plugins.project.strings import S
from xknxeditor.proj import GroupAddressInUseError

if TYPE_CHECKING:
    from editor_gui.device import ComObject
    from editor_gui.plugins.project.service import ProjectService


def sending_first(links: Iterable[tuple[int, bool]]) -> list[tuple[int, bool]]:
    """The links ``(group address id, sending)`` of a group object in the order to make them:
    its first link always sends, so another one before the sending one would take a place in the
    security tables of the devices on its group address until the sending one is made."""
    return sorted(links, key=lambda link: not link[1])


class _PairRejected(Exception):
    """The project rejected a step in creating a group address for a pair."""


def link_object_pairs(
    project: "ProjectService",
    specs: list[tuple["ComObject", "ComObject", str, str]],
) -> tuple[int, list[str]]:
    """Create and link one group address per pair, rolling back rejected pairs."""
    errors: list[str] = []
    count = 0
    for src, tgt, address, name in specs:
        if src.db_id is None or tgt.db_id is None:
            errors.append(f"{src.name} <-> {tgt.name}: no persistent id")
            continue
        if src.db_id == tgt.db_id:
            errors.append(f"{src.name}: cannot link an object to itself")
            continue
        addr = address.strip() or None
        name = name.strip() or (src.name or "GA")
        try:
            with project.rollback_on_error(group=True):
                ga_id = project.create_group_address(addr, name)
                if ga_id is None:
                    raise _PairRejected(f"{name}: {S.GA_RENUMBER_FAILED}")
                token = src.dpt.token
                if token is not None:
                    project.set_group_address_dpt(ga_id, token)
                src_existing = project.get_links_for_com_object(src.db_id)
                reasons: list[str] = []
                src_link = project.link_com_object_to_ga(
                    src.db_id,
                    ga_id,
                    is_sending=not any(link.is_sending for link in src_existing),
                    on_refused=reasons.append,
                )
                if (
                    src_link is None
                    or project.link_com_object_to_ga(
                        tgt.db_id, ga_id, is_sending=False, on_refused=reasons.append
                    )
                    is None
                ):
                    reason = " ".join(reasons) or "link failed, rolled back"
                    raise _PairRejected(f"{name}: {reason}")
        except _PairRejected as exc:
            errors.append(str(exc))
            continue
        except GroupAddressInUseError as exc:
            errors.append(f"{name}: {exc}")
            continue
        count += 1
    return count, errors
