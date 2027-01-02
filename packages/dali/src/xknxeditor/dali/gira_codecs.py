"""``IBN.*`` project codecs, line builders, offline mutations, and diffing for Gira/Insta DALI."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime

from xknxeditor.dali.gira_model import (
    DEVICE_TYPES_ENTRY_BYTES,
    GROUP_BITMAP_BYTES,
    LONG_ADDRESS_BYTES,
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    MAX_GROUPS_PER_LINE,
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    PROJECT_ID_LENGTH,
    UNASSIGNED_LONG_ADDRESS,
    UNUSED_TYPE_BYTE,
    GiraDaliControlDevice,
    GiraDaliControlDeviceInstance,
    GiraDaliEcg,
    GiraDaliEcgDiff,
    GiraDaliGroupDiff,
    GiraDaliLineData,
    GiraDaliLineDiff,
    GiraDaliProjectLine,
    GiraProjectId,
    validate_short_address,
)


def decode_ibn_b64(value: str) -> bytes:
    """Decode a Base64-encoded parameter value stored in a ``.xknx`` project."""
    try:
        return base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(
            f"Invalid Base64 value for Gira DALI parameter: {exc}"
        ) from exc


def encode_ibn_b64(data: bytes) -> str:
    """Encode raw binary parameter bytes as Base64 ASCII for ``.xknx`` project storage."""
    return base64.b64encode(data).decode("ascii")


def decode_project_id(data: bytes) -> GiraProjectId:
    """Decode the 6-byte ``PID 212`` / ``IBN.20ProjektID`` timestamp."""
    if len(data) != PROJECT_ID_LENGTH:
        raise ValueError(
            f"Expected {PROJECT_ID_LENGTH} bytes for ProjektID, got {len(data)}"
        )
    return GiraProjectId(raw=bytes(data))


def encode_project_id(value: GiraProjectId | bytes | Sequence[int]) -> bytes:
    """Encode a ``GiraProjectId``, 6-byte ``bytes``, or 6-int sequence back to 6 raw bytes."""
    if isinstance(value, GiraProjectId):
        return value.raw
    if isinstance(value, (bytes, bytearray)):
        if len(value) != PROJECT_ID_LENGTH:
            raise ValueError(
                f"Expected {PROJECT_ID_LENGTH} bytes for ProjektID, got {len(value)}"
            )
        return bytes(value)
    if len(value) != PROJECT_ID_LENGTH:
        raise ValueError(
            f"Expected {PROJECT_ID_LENGTH} integers for ProjektID, got {len(value)}"
        )
    out = bytearray()
    for part in value:
        if not 0 <= part <= 255:
            raise ValueError(f"ProjektID byte out of range 0..255: {part}")
        out.append(part)
    return bytes(out)


def generate_project_id(dt: datetime | None = None) -> GiraProjectId:
    """Build a 6-byte ``GiraProjectId`` timestamp ``[YY, MM, DD, hh, mm, ss]``."""
    current = datetime.now() if dt is None else dt
    return GiraProjectId(
        raw=bytes(
            (
                current.year % 100,
                current.month,
                current.day,
                current.hour,
                current.minute,
                current.second,
            )
        )
    )


def decode_long_addresses(data: bytes) -> tuple[int, ...]:
    """Decode 64 x 3-byte big-endian DALI long addresses (``192`` bytes total)."""
    expected = MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    if len(data) != expected:
        raise ValueError(
            f"Expected {expected} bytes for IBN Langadressen, got {len(data)}"
        )
    return tuple(
        int.from_bytes(data[offset : offset + LONG_ADDRESS_BYTES], "big")
        for offset in range(0, expected, LONG_ADDRESS_BYTES)
    )


def encode_long_addresses(addresses: Sequence[int]) -> bytes:
    """Encode 64 24-bit DALI long addresses into ``192`` bytes (big-endian)."""
    if len(addresses) != MAX_ECG_PER_LINE:
        raise ValueError(
            f"Expected {MAX_ECG_PER_LINE} long addresses, got {len(addresses)}"
        )
    out = bytearray(MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES)
    for slot, addr in enumerate(addresses):
        if not 0 <= addr <= UNASSIGNED_LONG_ADDRESS:
            raise ValueError(f"Long address out of range 0..0xFFFFFF: {addr}")
        offset = slot * LONG_ADDRESS_BYTES
        out[offset : offset + LONG_ADDRESS_BYTES] = addr.to_bytes(
            LONG_ADDRESS_BYTES, "big"
        )
    return bytes(out)


def encode_short_address_bitmap(short_addresses: Iterable[int]) -> bytes:
    """Encode an iterable of short addresses (``0..63``) into an 8-byte big-endian bitmask."""
    mask = 0
    for sa in short_addresses:
        if not 0 <= sa < MAX_ECG_PER_LINE:
            raise ValueError(
                f"Short address must be in 0..{MAX_ECG_PER_LINE - 1}, got {sa}"
            )
        mask |= 1 << sa
    return mask.to_bytes(GROUP_BITMAP_BYTES, "big")


def decode_short_address_bitmap(data: bytes) -> tuple[int, ...]:
    """Decode an 8-byte big-endian short-address bitmask into sorted short addresses (``0..63``)."""
    if len(data) != GROUP_BITMAP_BYTES:
        raise ValueError(
            f"Expected {GROUP_BITMAP_BYTES} bytes for short address bitmap, got {len(data)}"
        )
    mask = int.from_bytes(data, "big")
    return tuple(sa for sa in range(MAX_ECG_PER_LINE) if mask & (1 << sa))


def decode_group_assignments(data: bytes) -> dict[int, tuple[int, ...]]:
    """Decode 32 x 8-byte BE group bitmaps (``256`` bytes) into ``{group: (short_addrs...)}``.

    Groups are 1-based (``1..32``). Bit ``N`` (``0..63``) in the 64-bit big-endian mask means
    short address ``N`` is a member of that group. Empty groups are omitted from the dict.
    """
    expected = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(data) != expected:
        raise ValueError(
            f"Expected {expected} bytes for IBN Gruppenzuordnungen, got {len(data)}"
        )
    groups: dict[int, tuple[int, ...]] = {}
    for group_idx in range(MAX_GROUPS_PER_LINE):
        offset = group_idx * GROUP_BITMAP_BYTES
        members = decode_short_address_bitmap(
            data[offset : offset + GROUP_BITMAP_BYTES]
        )
        if members:
            groups[group_idx + 1] = members
    return groups


def encode_group_assignments(groups: Mapping[int, Iterable[int]]) -> bytes:
    """Encode ``{group_1_to_32: iterable_of_short_addrs}`` into ``256`` bytes."""
    out = bytearray(MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES)
    for group_num, members in groups.items():
        if not 1 <= group_num <= MAX_GROUPS_PER_LINE:
            raise ValueError(
                f"Group number must be in 1..{MAX_GROUPS_PER_LINE}, got {group_num}"
            )
        offset = (group_num - 1) * GROUP_BITMAP_BYTES
        out[offset : offset + GROUP_BITMAP_BYTES] = encode_short_address_bitmap(members)
    return bytes(out)


def decode_device_type_entry(data: bytes) -> tuple[int, ...]:
    """Decode a 10-byte per-ECG device type or sub-info entry (trailing ``0xFF`` = unused).

    Internal ``0xFF`` bytes are preserved so sub-info entries stay index-aligned with device types.
    """
    if len(data) != DEVICE_TYPES_ENTRY_BYTES:
        raise ValueError(
            f"Expected {DEVICE_TYPES_ENTRY_BYTES} bytes for IBN DevieTypes entry, got {len(data)}"
        )
    end = len(data)
    while end > 0 and data[end - 1] == UNUSED_TYPE_BYTE:
        end -= 1
    return tuple(data[:end])


def encode_device_type_entry(values: Sequence[int]) -> bytes:
    """Encode up to 10 device-type or sub-info bytes into a 10-byte ``0xFF``-padded record."""
    if len(values) > DEVICE_TYPES_ENTRY_BYTES:
        raise ValueError(
            f"At most {DEVICE_TYPES_ENTRY_BYTES} bytes allowed per entry, got {len(values)}"
        )
    out = bytearray([UNUSED_TYPE_BYTE] * DEVICE_TYPES_ENTRY_BYTES)
    for idx, val in enumerate(values):
        if not 0 <= val <= 0xFF:
            raise ValueError(f"Entry byte out of range 0..255: {val}")
        out[idx] = val
    return bytes(out)


def decode_device_types_table(data: bytes) -> tuple[tuple[int, ...], ...]:
    """Decode a 640-byte ``PID 214``/``215`` / ``IBN DeviceTypes Kurzadressen`` table."""
    expected = MAX_ECG_PER_LINE * DEVICE_TYPES_ENTRY_BYTES
    if len(data) != expected:
        raise ValueError(
            f"Expected {expected} bytes for IBN DeviceTypes Kurzadressen, got {len(data)}"
        )
    return tuple(
        decode_device_type_entry(data[offset : offset + DEVICE_TYPES_ENTRY_BYTES])
        for offset in range(0, expected, DEVICE_TYPES_ENTRY_BYTES)
    )


def encode_device_types_table(entries: Sequence[Sequence[int]]) -> bytes:
    """Encode 64 per-ECG 10-byte records into ``640`` raw bytes."""
    if len(entries) != MAX_ECG_PER_LINE:
        raise ValueError(
            f"Expected {MAX_ECG_PER_LINE} device type entries, got {len(entries)}"
        )
    return b"".join(encode_device_type_entry(entry) for entry in entries)


def _groups_by_short_address(
    groups: Mapping[int, tuple[int, ...]],
) -> dict[int, list[int]]:
    by_sa: dict[int, list[int]] = {}
    for group_num in sorted(groups):
        for sa in groups[group_num]:
            by_sa.setdefault(sa, []).append(group_num)
    return by_sa


def decode_ecgs(
    long_addresses_raw: bytes,
    groups_raw: bytes,
    device_types_raw: bytes,
    device_subinfo_raw: bytes,
) -> tuple[tuple[GiraDaliEcg, ...], dict[int, tuple[int, ...]]]:
    long_addrs = decode_long_addresses(long_addresses_raw)
    groups = decode_group_assignments(groups_raw)
    dt_table = decode_device_types_table(device_types_raw)
    sub_table = decode_device_types_table(device_subinfo_raw)
    sa_groups = _groups_by_short_address(groups)

    ecgs: list[GiraDaliEcg] = []
    for sa in range(MAX_ECG_PER_LINE):
        long_addr = long_addrs[sa]
        offset = sa * DEVICE_TYPES_ENTRY_BYTES
        raw_dt = device_types_raw[offset : offset + DEVICE_TYPES_ENTRY_BYTES]
        raw_sub = device_subinfo_raw[offset : offset + DEVICE_TYPES_ENTRY_BYTES]
        member_groups = tuple(sa_groups.get(sa, ()))
        if (
            long_addr == UNASSIGNED_LONG_ADDRESS
            and not dt_table[sa]
            and not member_groups
        ):
            continue
        ecgs.append(
            GiraDaliEcg(
                short_address=sa,
                long_address=long_addr,
                device_types=dt_table[sa],
                device_subinfo=sub_table[sa],
                groups=member_groups,
                device_types_raw=raw_dt,
                device_subinfo_raw=raw_sub,
            )
        )
    return tuple(ecgs), groups


def decode_control_devices(
    control_addresses_raw: bytes,
    instance_types_raw: bytes,
    instance_subinfo_raw: bytes,
) -> tuple[GiraDaliControlDevice, ...]:
    if not control_addresses_raw:
        return ()
    addrs = decode_long_addresses(control_addresses_raw)
    expected_types = MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE
    expected_subinfo = expected_types * 2
    if instance_types_raw and len(instance_types_raw) != expected_types:
        raise ValueError(
            f"Expected {expected_types} bytes for sensor instance types, got {len(instance_types_raw)}"
        )
    if instance_subinfo_raw and len(instance_subinfo_raw) != expected_subinfo:
        raise ValueError(
            f"Expected {expected_subinfo} bytes for sensor instance subinfo, got {len(instance_subinfo_raw)}"
        )

    devices: list[GiraDaliControlDevice] = []
    for slot in range(MAX_CONTROL_DEVICES_PER_LINE):
        long_addr = addrs[slot]
        if long_addr == UNASSIGNED_LONG_ADDRESS:
            continue
        instances: list[GiraDaliControlDeviceInstance] = []
        if instance_types_raw:
            t_base = slot * MAX_INSTANCES_PER_CONTROL_DEVICE
            s_base = t_base * 2
            for inst in range(MAX_INSTANCES_PER_CONTROL_DEVICE):
                itype = instance_types_raw[t_base + inst]
                if itype == UNUSED_TYPE_BYTE:
                    continue
                sub = (
                    int.from_bytes(
                        instance_subinfo_raw[s_base + inst * 2 : s_base + inst * 2 + 2],
                        "big",
                    )
                    if instance_subinfo_raw
                    else 0
                )
                instances.append(
                    GiraDaliControlDeviceInstance(
                        instance=inst,
                        instance_type=itype,
                        subinfo=sub,
                    )
                )
        devices.append(
            GiraDaliControlDevice(
                short_address=slot,
                long_address=long_addr,
                instances=tuple(instances),
            )
        )
    return tuple(devices)


def build_project_line(
    line: int,
    *,
    project_id_raw: bytes,
    long_addresses_raw: bytes,
    groups_raw: bytes,
    device_types_raw: bytes,
    device_subinfo_raw: bytes,
    control_addresses_raw: bytes = b"",
    control_instance_types_raw: bytes = b"",
    control_instance_subinfo_raw: bytes = b"",
) -> GiraDaliProjectLine:
    """Decode raw ``_IBN_S{1,2}_*`` byte blobs into a structured ``GiraDaliProjectLine``."""
    project_id = decode_project_id(project_id_raw)
    ecgs, groups = decode_ecgs(
        long_addresses_raw,
        groups_raw,
        device_types_raw,
        device_subinfo_raw,
    )
    control_devices = decode_control_devices(
        control_addresses_raw,
        control_instance_types_raw,
        control_instance_subinfo_raw,
    )
    return GiraDaliProjectLine(
        line=line,
        project_id=project_id,
        long_addresses_raw=bytes(long_addresses_raw),
        groups_raw=bytes(groups_raw),
        device_types_raw=bytes(device_types_raw),
        device_subinfo_raw=bytes(device_subinfo_raw),
        control_addresses_raw=bytes(control_addresses_raw),
        control_instance_types_raw=bytes(control_instance_types_raw),
        control_instance_subinfo_raw=bytes(control_instance_subinfo_raw),
        ecgs=ecgs,
        groups=groups,
        control_devices=control_devices,
    )


def _rebuild_project_line(
    project_line: GiraDaliProjectLine,
    *,
    project_id: GiraProjectId | None = None,
    long_addresses_raw: bytes | None = None,
    groups_raw: bytes | None = None,
    device_types_raw: bytes | None = None,
    device_subinfo_raw: bytes | None = None,
) -> GiraDaliProjectLine:
    return build_project_line(
        project_line.line,
        project_id_raw=(
            project_line.project_id if project_id is None else project_id
        ).raw,
        long_addresses_raw=(
            project_line.long_addresses_raw
            if long_addresses_raw is None
            else long_addresses_raw
        ),
        groups_raw=(project_line.groups_raw if groups_raw is None else groups_raw),
        device_types_raw=(
            project_line.device_types_raw
            if device_types_raw is None
            else device_types_raw
        ),
        device_subinfo_raw=(
            project_line.device_subinfo_raw
            if device_subinfo_raw is None
            else device_subinfo_raw
        ),
        control_addresses_raw=project_line.control_addresses_raw,
        control_instance_types_raw=project_line.control_instance_types_raw,
        control_instance_subinfo_raw=project_line.control_instance_subinfo_raw,
    )


def groups_with_ecg_of(
    groups_raw: bytes, source_raw: bytes, short_address: int
) -> bytes:
    """``groups_raw``, in which ``short_address`` has the groups it has in ``source_raw``."""
    validate_short_address(short_address)
    bit = 1 << short_address
    size = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(groups_raw) != size or len(source_raw) != size:
        raise ValueError(
            f"Expected {size} bytes for group assignments, "
            f"got {len(groups_raw)} and {len(source_raw)}"
        )
    result = bytearray()
    for offset in range(0, size, GROUP_BITMAP_BYTES):
        entry = slice(offset, offset + GROUP_BITMAP_BYTES)
        mask = int.from_bytes(groups_raw[entry], "big") & ~bit
        mask |= int.from_bytes(source_raw[entry], "big") & bit
        result += mask.to_bytes(GROUP_BITMAP_BYTES, "big")
    return bytes(result)


def with_new_ecgs(
    project_line: GiraDaliProjectLine,
    scan: GiraDaliLineData,
    sent: GiraDaliLineData,
    *,
    short_address: int | None = None,
) -> GiraDaliProjectLine:
    """``project_line`` with the ECGs of ``scan`` that it does not know, at the short addresses
    without one, or only with that at ``short_address``. Groups given to these stay. One it had
    before (``sent``) was removed from the project, so it is not new."""
    gateway = decode_long_addresses(scan.long_addresses_raw)
    removed = set(decode_long_addresses(sent.long_addresses_raw))
    project = decode_long_addresses(project_line.long_addresses_raw)
    tables = (
        (scan.long_addresses_raw, bytearray(project_line.long_addresses_raw)),
        (scan.device_types_raw, bytearray(project_line.device_types_raw)),
        (scan.device_subinfo_raw, bytearray(project_line.device_subinfo_raw)),
    )
    for sa, long_address in enumerate(gateway):
        if (
            short_address not in (None, sa)
            or project[sa] != UNASSIGNED_LONG_ADDRESS
            or long_address in project
            or long_address in removed
        ):
            continue
        for source, table in tables:
            size = len(source) // MAX_ECG_PER_LINE
            row = slice(sa * size, (sa + 1) * size)
            table[row] = source[row]
    addresses, types, subinfo = (bytes(table) for _, table in tables)
    return _rebuild_project_line(
        project_line,
        long_addresses_raw=addresses,
        device_types_raw=types,
        device_subinfo_raw=subinfo,
    )


def with_groups_after_programming(
    scan: GiraDaliProjectLine,
    sent: GiraDaliLineData,
    now: GiraDaliLineData,
    *,
    written: bool,
) -> GiraDaliProjectLine:
    """``scan`` with the groups for the project after short addresses were programmed from its
    line ``sent``; ``written``: the groups were written too.

    An ECG whose groups were not written, or changed in the project since (``now``), keeps those
    of the project, also at a new short address. All others have those the gateway tells."""
    gateway = decode_long_addresses(scan.long_addresses_raw)
    told = _groups_by_short_address(decode_group_assignments(scan.groups_raw))

    def groups_in(line: GiraDaliLineData) -> Callable[[int], list[int] | None]:
        addresses = decode_long_addresses(line.long_addresses_raw)
        groups = _groups_by_short_address(decode_group_assignments(line.groups_raw))

        def of(sa: int) -> list[int] | None:
            """Those of what the gateway has at ``sa``; None when the line does not know it."""
            if gateway[sa] != UNASSIGNED_LONG_ADDRESS and gateway[sa] in addresses:
                return groups.get(addresses.index(gateway[sa]), [])
            # Groups can be given to a short address before its ECG is known.
            return (
                groups.get(sa, []) if addresses[sa] == UNASSIGNED_LONG_ADDRESS else None
            )

        return of

    before, after = groups_in(sent), groups_in(now)
    members: dict[int, list[int]] = {}
    for sa in range(MAX_ECG_PER_LINE):
        groups = after(sa)
        if not written:
            # The gateway may still have the groups of the ECGs at their old short addresses.
            if groups is None and gateway[sa] != UNASSIGNED_LONG_ADDRESS:
                groups = before(sa)
        elif groups is None or groups == before(sa):
            groups = told.get(sa)
        for group in groups or ():
            members.setdefault(group, []).append(sa)
    return _rebuild_project_line(scan, groups_raw=encode_group_assignments(members))


def misplaced_ecgs(
    gateway_addresses_raw: bytes,
    project_addresses_raw: bytes,
    groups_raw: bytes,
    *,
    short_address: int | None = None,
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """The project's ECGs, by their short addresses there, that keep its ``groups_raw`` from
    being written, as the gateway would give the groups to others: those the gateway has at
    another short address, and those it does not know although they have groups or another ECG
    is at their place.

    An ECG the project does not know yet is none of them, nor are groups planned for a short
    address without an ECG. ``short_address``: only what matters for the groups of this one."""
    gateway = decode_long_addresses(gateway_addresses_raw)
    project = decode_long_addresses(project_addresses_raw)
    grouped = _groups_by_short_address(decode_group_assignments(groups_raw))
    moved: list[int] = []
    unknown: list[int] = []
    for sa, long_address in enumerate(project):
        if long_address in (UNASSIGNED_LONG_ADDRESS, gateway[sa]):
            continue
        if short_address not in (None, sa) and gateway[short_address] != long_address:
            continue
        if long_address in gateway:
            moved.append(sa)
        elif gateway[sa] != UNASSIGNED_LONG_ADDRESS or sa in grouped:
            unknown.append(sa)
    return tuple(moved), tuple(unknown)


def with_ecg_groups(
    project_line: GiraDaliProjectLine,
    short_address: int,
    groups: Iterable[int],
) -> GiraDaliProjectLine:
    """Return a new ``GiraDaliProjectLine`` updating group memberships for ``short_address``."""
    validate_short_address(short_address)
    target_groups: set[int] = set()
    for group_num in groups:
        if not 1 <= group_num <= MAX_GROUPS_PER_LINE:
            raise ValueError(
                f"Group number must be in 1..{MAX_GROUPS_PER_LINE}, got {group_num}"
            )
        target_groups.add(group_num)

    expected = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(project_line.groups_raw) != expected:
        raise ValueError(
            f"Expected {expected} bytes for IBN Gruppenzuordnungen, got {len(project_line.groups_raw)}"
        )

    groups_buf = bytearray(project_line.groups_raw)
    bit = 1 << short_address
    for group_idx in range(MAX_GROUPS_PER_LINE):
        offset = group_idx * GROUP_BITMAP_BYTES
        mask = int.from_bytes(groups_buf[offset : offset + GROUP_BITMAP_BYTES], "big")
        if (group_idx + 1) in target_groups:
            mask |= bit
        else:
            mask &= ~bit
        groups_buf[offset : offset + GROUP_BITMAP_BYTES] = mask.to_bytes(
            GROUP_BITMAP_BYTES, "big"
        )

    return _rebuild_project_line(project_line, groups_raw=bytes(groups_buf))


def with_group_members(
    project_line: GiraDaliProjectLine,
    group: int,
    members: Iterable[int],
) -> GiraDaliProjectLine:
    """Return a new ``GiraDaliProjectLine`` replacing the member bitmap of ``group`` (``1..32``)."""
    if not 1 <= group <= MAX_GROUPS_PER_LINE:
        raise ValueError(
            f"Group number must be in 1..{MAX_GROUPS_PER_LINE}, got {group}"
        )
    expected = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(project_line.groups_raw) != expected:
        raise ValueError(
            f"Expected {expected} bytes for IBN Gruppenzuordnungen, got {len(project_line.groups_raw)}"
        )

    groups_buf = bytearray(project_line.groups_raw)
    offset = (group - 1) * GROUP_BITMAP_BYTES
    groups_buf[offset : offset + GROUP_BITMAP_BYTES] = encode_short_address_bitmap(
        members
    )
    return _rebuild_project_line(project_line, groups_raw=bytes(groups_buf))


def move_or_swap_ecg(
    project_line: GiraDaliProjectLine,
    source_sa: int,
    target_sa: int,
) -> GiraDaliProjectLine:
    """Move an ECG to an empty slot or swap two occupied ECG slots in ``project_line``."""
    validate_short_address(source_sa)
    validate_short_address(target_sa)
    if source_sa == target_sa:
        return project_line

    expected_la = MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    expected_dt = MAX_ECG_PER_LINE * DEVICE_TYPES_ENTRY_BYTES
    expected_grp = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(project_line.long_addresses_raw) != expected_la:
        raise ValueError(
            f"Expected {expected_la} bytes for IBN Langadressen, got {len(project_line.long_addresses_raw)}"
        )
    if len(project_line.device_types_raw) != expected_dt:
        raise ValueError(
            f"Expected {expected_dt} bytes for IBN DeviceTypes Kurzadressen, got {len(project_line.device_types_raw)}"
        )
    if len(project_line.device_subinfo_raw) != expected_dt:
        raise ValueError(
            f"Expected {expected_dt} bytes for IBN DeviceTypes Kurzadressen, got {len(project_line.device_subinfo_raw)}"
        )
    if len(project_line.groups_raw) != expected_grp:
        raise ValueError(
            f"Expected {expected_grp} bytes for IBN Gruppenzuordnungen, got {len(project_line.groups_raw)}"
        )

    la_buf = bytearray(project_line.long_addresses_raw)
    dt_buf = bytearray(project_line.device_types_raw)
    sub_buf = bytearray(project_line.device_subinfo_raw)
    grp_buf = bytearray(project_line.groups_raw)

    for buf, width in (
        (la_buf, LONG_ADDRESS_BYTES),
        (dt_buf, DEVICE_TYPES_ENTRY_BYTES),
        (sub_buf, DEVICE_TYPES_ENTRY_BYTES),
    ):
        off_a = source_sa * width
        off_b = target_sa * width
        buf[off_a : off_a + width], buf[off_b : off_b + width] = (
            buf[off_b : off_b + width],
            buf[off_a : off_a + width],
        )

    for group_idx in range(MAX_GROUPS_PER_LINE):
        offset = group_idx * GROUP_BITMAP_BYTES
        mask = int.from_bytes(grp_buf[offset : offset + GROUP_BITMAP_BYTES], "big")
        bit_src = (mask >> source_sa) & 1
        bit_dst = (mask >> target_sa) & 1
        if bit_src != bit_dst:
            mask ^= (1 << source_sa) | (1 << target_sa)
            grp_buf[offset : offset + GROUP_BITMAP_BYTES] = mask.to_bytes(
                GROUP_BITMAP_BYTES, "big"
            )

    return _rebuild_project_line(
        project_line,
        long_addresses_raw=bytes(la_buf),
        groups_raw=bytes(grp_buf),
        device_types_raw=bytes(dt_buf),
        device_subinfo_raw=bytes(sub_buf),
    )


def with_project_types(
    scan: GiraDaliLineData,
    project_line: GiraDaliLineData,
    *,
    only: Collection[int] | None = None,
) -> tuple[GiraDaliProjectLine, tuple[int, ...]]:
    """``scan``, read after the project's short addresses or groups were programmed, for the
    project: each ECG keeps the types the project has for its long address (with ``only``, just
    those ECGs do), and a free short address has none. Also returns the short addresses of the
    ECGs for which the gateway tells other types.

    When ECGs change their short addresses, the gateway leaves its types where they were (seen on
    a Gira DALI Gateway Colour), so afterwards it names those of the ECG that was there before.
    The next download writes the project's."""
    types = bytearray(scan.device_types_raw)
    subinfo = bytearray(scan.device_subinfo_raw)
    addresses = decode_long_addresses(scan.long_addresses_raw)
    own_address = {
        ecg.long_address: ecg.short_address
        for ecg in project_line.ecgs
        if ecg.device_types and (only is None or ecg.long_address in only)
    }
    kept: list[int] = []

    def types_row(sa: int) -> slice:
        return slice(sa * DEVICE_TYPES_ENTRY_BYTES, (sa + 1) * DEVICE_TYPES_ENTRY_BYTES)

    for sa, long_address in enumerate(addresses):
        row = types_row(sa)
        if long_address == UNASSIGNED_LONG_ADDRESS:
            if project_line.ecg_by_short_address(sa) is None:
                types[row] = project_line.device_types_raw[row]
                subinfo[row] = project_line.device_subinfo_raw[row]
            else:
                types[row] = subinfo[row] = b"\xff" * DEVICE_TYPES_ENTRY_BYTES
            continue
        own_sa = own_address.get(long_address)
        if own_sa is None:
            continue  # only the gateway knows its types
        own_row = types_row(own_sa)
        own = (
            project_line.device_types_raw[own_row],
            project_line.device_subinfo_raw[own_row],
        )
        if own != (bytes(types[row]), bytes(subinfo[row])):
            kept.append(sa)
        types[row], subinfo[row] = own
    return (
        build_project_line(
            scan.line,
            project_id_raw=scan.project_id.raw,
            long_addresses_raw=scan.long_addresses_raw,
            groups_raw=scan.groups_raw,
            device_types_raw=bytes(types),
            device_subinfo_raw=bytes(subinfo),
            control_addresses_raw=scan.control_addresses_raw,
            control_instance_types_raw=scan.control_instance_types_raw,
            control_instance_subinfo_raw=scan.control_instance_subinfo_raw,
        ),
        tuple(kept),
    )


def remove_ecg(
    project_line: GiraDaliProjectLine,
    short_address: int,
) -> GiraDaliProjectLine:
    """Clear ``short_address`` from long addresses, device-type tables, and all 32 groups."""
    validate_short_address(short_address)

    expected_la = MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    expected_dt = MAX_ECG_PER_LINE * DEVICE_TYPES_ENTRY_BYTES
    expected_grp = MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    if len(project_line.long_addresses_raw) != expected_la:
        raise ValueError(
            f"Expected {expected_la} bytes for IBN Langadressen, got {len(project_line.long_addresses_raw)}"
        )
    if len(project_line.device_types_raw) != expected_dt:
        raise ValueError(
            f"Expected {expected_dt} bytes for IBN DeviceTypes Kurzadressen, got {len(project_line.device_types_raw)}"
        )
    if len(project_line.device_subinfo_raw) != expected_dt:
        raise ValueError(
            f"Expected {expected_dt} bytes for IBN DeviceTypes Kurzadressen, got {len(project_line.device_subinfo_raw)}"
        )
    if len(project_line.groups_raw) != expected_grp:
        raise ValueError(
            f"Expected {expected_grp} bytes for IBN Gruppenzuordnungen, got {len(project_line.groups_raw)}"
        )

    la_buf = bytearray(project_line.long_addresses_raw)
    dt_buf = bytearray(project_line.device_types_raw)
    sub_buf = bytearray(project_line.device_subinfo_raw)
    grp_buf = bytearray(project_line.groups_raw)

    la_off = short_address * LONG_ADDRESS_BYTES
    la_buf[la_off : la_off + LONG_ADDRESS_BYTES] = UNASSIGNED_LONG_ADDRESS.to_bytes(
        LONG_ADDRESS_BYTES, "big"
    )
    dt_off = short_address * DEVICE_TYPES_ENTRY_BYTES
    empty_dt = bytes([UNUSED_TYPE_BYTE] * DEVICE_TYPES_ENTRY_BYTES)
    dt_buf[dt_off : dt_off + DEVICE_TYPES_ENTRY_BYTES] = empty_dt
    sub_buf[dt_off : dt_off + DEVICE_TYPES_ENTRY_BYTES] = empty_dt

    clear_mask = ~(1 << short_address)
    for group_idx in range(MAX_GROUPS_PER_LINE):
        offset = group_idx * GROUP_BITMAP_BYTES
        mask = int.from_bytes(grp_buf[offset : offset + GROUP_BITMAP_BYTES], "big")
        if mask & (1 << short_address):
            mask &= clear_mask
            grp_buf[offset : offset + GROUP_BITMAP_BYTES] = mask.to_bytes(
                GROUP_BITMAP_BYTES, "big"
            )

    return _rebuild_project_line(
        project_line,
        long_addresses_raw=bytes(la_buf),
        groups_raw=bytes(grp_buf),
        device_types_raw=bytes(dt_buf),
        device_subinfo_raw=bytes(sub_buf),
    )


def with_project_id(
    project_line: GiraDaliProjectLine,
    project_id: GiraProjectId,
) -> GiraDaliProjectLine:
    """Return a copy of ``project_line`` with an updated ``project_id``."""
    return replace(project_line, project_id=project_id)


def compare_bus_with_project(
    bus: GiraDaliLineData,
    project: GiraDaliLineData,
) -> GiraDaliLineDiff:
    """Compare a scanned DALI line against the saved ``IBN.*`` project state."""
    if bus.line != project.line:
        raise ValueError(
            f"Cannot compare Gira DALI line {bus.line} with project line {project.line}"
        )

    bus_by_sa = {ecg.short_address: ecg for ecg in bus.ecgs}
    proj_by_sa = {ecg.short_address: ecg for ecg in project.ecgs}
    all_sas = sorted(set(bus_by_sa) | set(proj_by_sa))

    ecg_diffs: list[GiraDaliEcgDiff] = []
    for sa in all_sas:
        b = bus_by_sa.get(sa)
        p = proj_by_sa.get(sa)
        if b is not None and p is None:
            ecg_diffs.append(
                GiraDaliEcgDiff(
                    short_address=sa,
                    status="only_on_bus",
                    bus_long_address=b.long_address,
                    project_long_address=None,
                    bus_device_types=b.device_types,
                    bus_subinfo=b.device_subinfo,
                    bus_groups=b.groups,
                    changed_fields=("presence",),
                )
            )
        elif b is None and p is not None:
            ecg_diffs.append(
                GiraDaliEcgDiff(
                    short_address=sa,
                    status="only_in_project",
                    bus_long_address=None,
                    project_long_address=p.long_address,
                    project_device_types=p.device_types,
                    project_subinfo=p.device_subinfo,
                    project_groups=p.groups,
                    changed_fields=("presence",),
                )
            )
        elif b is not None and p is not None:
            changed: list[str] = []
            if b.long_address != p.long_address:
                changed.append("long_address")
            if b.device_types_raw != p.device_types_raw:
                changed.append("device_types")
            if b.device_subinfo_raw != p.device_subinfo_raw:
                changed.append("device_subinfo")
            if b.groups != p.groups:
                changed.append("groups")
            if changed:
                ecg_diffs.append(
                    GiraDaliEcgDiff(
                        short_address=sa,
                        status="changed",
                        bus_long_address=b.long_address,
                        project_long_address=p.long_address,
                        bus_device_types=b.device_types,
                        project_device_types=p.device_types,
                        bus_subinfo=b.device_subinfo,
                        project_subinfo=p.device_subinfo,
                        bus_groups=b.groups,
                        project_groups=p.groups,
                        changed_fields=tuple(changed),
                    )
                )

    group_diffs: list[GiraDaliGroupDiff] = []
    for group_num in range(1, MAX_GROUPS_PER_LINE + 1):
        bus_members = set(bus.groups.get(group_num, ()))
        proj_members = set(project.groups.get(group_num, ()))
        if bus_members != proj_members:
            group_diffs.append(
                GiraDaliGroupDiff(
                    group=group_num,
                    only_on_bus=tuple(sorted(bus_members - proj_members)),
                    only_in_project=tuple(sorted(proj_members - bus_members)),
                )
            )

    sensors_differ = False
    if bus.has_control_device_tables and project.has_control_device_tables:
        sensors_differ = (
            bus.control_addresses_raw != project.control_addresses_raw
            or bus.control_instance_types_raw != project.control_instance_types_raw
            or bus.control_instance_subinfo_raw != project.control_instance_subinfo_raw
        )
    elif bool(bus.control_devices) != bool(project.control_devices):
        sensors_differ = True

    return GiraDaliLineDiff(
        line=bus.line,
        project_id_matches=bus.project_id == project.project_id,
        bus_project_id=bus.project_id,
        project_project_id=project.project_id,
        ecg_diffs=tuple(ecg_diffs),
        group_diffs=tuple(group_diffs),
        sensors_differ=sensors_differ,
    )
