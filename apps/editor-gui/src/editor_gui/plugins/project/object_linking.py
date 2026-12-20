"""Project operations shared by the Mass Linker and its MCP entry point."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.device import ComObject
    from editor_gui.plugins.project.service import ProjectService


class _PairRejected(Exception):
    """The project rejected a step in creating a group address for a pair."""


def link_object_pairs(
    project: "ProjectService",
    specs: list[tuple["ComObject", "ComObject", str, str]],
) -> tuple[int, list[str]]:
    """Create and link one group address per pair, rolling back rejected pairs."""
    errors: list[str] = []
    count = 0
    used_addresses: set[str] = set()
    for src, tgt, address, name in specs:
        if src.db_id is None or tgt.db_id is None:
            errors.append(f"{src.name} <-> {tgt.name}: no persistent id")
            continue
        if src.db_id == tgt.db_id:
            errors.append(f"{src.name}: cannot link an object to itself")
            continue
        addr = address.strip() or None
        name = name.strip() or (src.name or "GA")
        if addr is not None and addr in used_addresses:
            # Two rows target the same explicit address; skip the later ones instead of
            # creating a partially-applied batch (some GAs made, later ones failing).
            errors.append(f"{name}: address {addr} used twice in this batch, skipped")
            continue
        try:
            with project.rollback_on_error(group=True):
                ga_id = project.create_group_address(addr, name)
                if ga_id is None:
                    raise _PairRejected(f"{name}: create failed")
                token = src.dpt.token
                if token is not None:
                    project.set_group_address_dpt(ga_id, token)
                src_existing = project.get_links_for_com_object(src.db_id)
                src_link = project.link_com_object_to_ga(
                    src.db_id,
                    ga_id,
                    is_sending=not any(link.is_sending for link in src_existing),
                )
                if src_link is None:
                    raise _PairRejected(f"{name}: link failed, rolled back")
                if (
                    project.link_com_object_to_ga(tgt.db_id, ga_id, is_sending=False)
                    is None
                ):
                    raise _PairRejected(f"{name}: link failed, rolled back")
        except _PairRejected as exc:
            errors.append(str(exc))
            continue
        if addr is not None:
            used_addresses.add(addr)
        count += 1
    return count, errors
