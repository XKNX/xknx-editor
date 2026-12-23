"""Resolve acknowledged addresses against their persistent source identities."""

from collections.abc import Mapping

from xknxeditor.proj.models import ComObject, GroupAddress


def names_address(acknowledged: str | None, source_id: str) -> bool:
    """Whether a group object's stored ``acknowledged`` addresses name the one with the
    ``source_id``."""
    tokens = {value.rsplit("_", 1)[-1] for value in (acknowledged or "").split()}
    return bool(source_id and source_id.rsplit("_", 1)[-1] in tokens)


def acknowledges(com_object: ComObject, address: GroupAddress) -> bool:
    return names_address(com_object.acknowledges, address.source_id)


def exported_acknowledgements(
    com_object: ComObject, ids: Mapping[int, str]
) -> str | None:
    return (
        " ".join(
            ids[link.group_address_id]
            for link in com_object.links
            if link.group_address_id in ids
            and acknowledges(com_object, link.group_address)
        )
        or None
    )
