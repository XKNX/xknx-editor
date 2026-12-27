"""System B group communication tables of an application whose module instances number their
group objects after its own: the tables cover the instances' objects too."""

from __future__ import annotations

from xknx.profile.const import ResourceObjectType

from packages.download.tests.module_objects_systemb_support import (
    _INSTANCE_OBJECT,
    _application,
)
from xknxeditor.download.image import DownloadImage, GroupCommunication, build_image
from xknxeditor.download.project_data import GroupObjectLink
from xknxeditor.download.secure_config import GroupSecurity

# The instance's object 1, numbered from the instance's base 300.


def _image(security: GroupSecurity | None = None) -> DownloadImage:
    return build_image(
        _application(),
        group_communication=GroupCommunication(
            device_address=0x1101,
            links=(
                GroupObjectLink(
                    com_object_ref_id=_INSTANCE_OBJECT,
                    group_address=0x0801,
                    sending=True,
                ),
            ),
            security=security,
        ),
    )


def _tables() -> dict[int, bytes]:
    return {segment.object_type: segment.data for segment in _image().relative_segments}


def test_a_module_instance_object_above_255_is_linked_in_the_wide_format() -> None:
    association = _tables()[ResourceObjectType.OBJECT_ASSOCIATION_TABLE]
    # One entry, two octets per field: group address index 1, object 301.
    assert association == bytes.fromhex("0001") + bytes.fromhex("0001012d")


def test_the_group_object_table_reaches_the_module_instance_objects() -> None:
    table = _tables()[ResourceObjectType.OBJECT_GROUP_OBJECT_TABLE]
    assert int.from_bytes(table[:2], "big") == 301
    # The instance's object has its record (flags, size code), the numbers between are empty.
    assert table[2 + 2 * 300 : 2 + 2 * 301] != b"\x00\x00"
    assert table[2 + 2 * 1 : 2 + 2 * 300] == bytes(2 * 299)


def test_security_table_uses_the_system_b_group_object_number() -> None:
    image = _image(GroupSecurity(keys={0x0801: bytes(16)}))
    assert image.security_tables is not None
    assert image.security_tables.go_flags == bytes(300) + b"\x03"
