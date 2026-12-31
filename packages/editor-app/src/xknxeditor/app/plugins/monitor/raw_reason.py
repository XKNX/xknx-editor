"""Why a group value is shown only as its raw octets."""

from __future__ import annotations

from enum import StrEnum


class RawReason(StrEnum):
    """The reason, with the word MCP gives it by."""

    NOT_IN_PROJECT = "address_not_in_project"
    NO_TYPE = "no_data_type"
    # The address has no type, and the linked group objects have different ones.
    OBJECTS_DIFFER = "group_objects_differ"
    WRONG_LENGTH = "wrong_length"
    # The length is right, but the octets are no value of the type, e.g. an hour of 31.
    NOT_VALID = "invalid_value"
    NOT_SUPPORTED = "data_type_not_supported"
    # Secured with KNX Data Secure, and its key is missing or another one.
    ENCRYPTED = "encrypted"


def no_type_reason(
    *, project_open: bool, in_project: bool, objects_differ: bool
) -> RawReason | None:
    """Why there is no type for the values of a group address; None without an open project, as
    nothing is known of the address then."""
    if not project_open:
        return None
    if not in_project:
        return RawReason.NOT_IN_PROJECT
    return RawReason.OBJECTS_DIFFER if objects_differ else RawReason.NO_TYPE
