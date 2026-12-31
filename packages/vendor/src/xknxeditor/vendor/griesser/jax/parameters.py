"""What the configuration app writes into the application's parameters, read back.

``FormatType`` 1 puts the device into the app's mode; another value (the parameter dialog's
modes) leaves the configuration unused. The configuration itself is a blob in 64-byte clusters
of a 2-byte header (``length << 2 | next >> 8``, ``next & 0xFF``) and 62 bytes of data, chained
by their ``next`` numbers until 0; the chain starts with a record byte (0x10). The first
clusters are the 32-bit parameters ``Sector<i>`` (16 per cluster, little-endian), the rest
follow in the raw parameter ``RawDataSectors``. The numbering skips the cluster that would
straddle the two (the remaining ``Sector<i>`` and the raw parameter's length).

``PID_CapabilitiesRequested`` is a bit set of the firmware modules the blob needs (bit 0 the
most significant bit of the first byte). Every group object ``n`` has the parameters
``GO<nnnn>_0`` to ``_7``: size in bits, text, function text, active, number and three channel
bitmaps (channels 1-3, 4-6, 7-9; 8 in the first for an object of the device).

Values are taken as a project stores them, by parameter name (see :func:`named_values`):
numbers in decimal, raw data in base64.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.namespaces.ids import unpadded_id
from xknxeditor.namespaces.intermediate import (
    ApplicationProgramStaticParametersParameter,
    ApplicationProgramStaticParametersUnion,
    ParameterTypeTypeRawData,
)
from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
from xknxeditor.namespaces.intermediate.parameter_base_t import ParameterBase

from .model import StorageVersion

if TYPE_CHECKING:
    from xknxeditor.prod import Application

FORMAT_TYPE = "FormatType"
DCA_FORMAT = "1"
RAW_DATA = "RawDataSectors"
CAPABILITIES_REQUESTED = "PID_CapabilitiesRequested"
RECORD = 0x10

_CLUSTER_SIZE = 64
_CLUSTER_DATA = 62
_CLUSTER_SECTORS = 16
_SECTOR_SIZE = 4
_RAW_HEADER = 4
_SECTOR = re.compile(r"Sector(\d+)")
_SLOT = re.compile(r"GO(\d{4})_([0-7])")

# The firmware modules by their bit in PID_CapabilitiesRequested.
CAPABILITIES = (
    "CHFA_CH_CHANNEL_0v0",
    "BBSPS_0v0",
    "MC_0v0",
    "BCR_0v0",
    "BCR_1v0",
    "BM_0v0",
    "F_SWI_0v0",
    "F_MODE_0v0",
    "F_OP_1v0",
    "F_SYSEV_0v0",
    "O_CHST_1v0",
    "O_SYSEV_1v0",
    "O_SWI_2v0",
    "O_SGO_LOCK_1v0",
    "O_SGO_CORRECTION_0v0",
    "O_SGO_LIMIT_0v0",
    "O_SGO_MVCMD_0v0",
    "O_OP_1v0",
    "O_GLT_0v0",
    "O_MODE_0v0",
    "S_OP_0v0",
    "S_SYSEV_0v0",
    "S_AINT_0v0",
    "S_SWI_0v0",
    "S_GROBJ_0v0",
    "S_GLT_0v0",
    "BM_SHUTTER_0v0",
    "BM_MOTOR_STANDARD_1v0",
    "BM_MOTOR_ECM_0v0",
    "BCR_SOURCE_1v0",
    "O_CHST_LED_1v0",
    "O_CHST_KNX_2v0",
    "O_CHST_HMI_1v0",
    "O_CHST_GLT_0v0",
    "O_GLT_BLIND_0v0",
    "O_SGO_LIMIT_BLIND_1v0",
    "O_SGO_MVCMD_BLIND_1v0",
    "O_SGO_CORRECTION_BLIND_0v0",
    "O_SGO_LOCK_BLIND_1v0",
    "O_MODE_BLIND_0v0",
    "O_OP_BLIND_1v0",
    "O_OP_KNX_0v0",
    "O_SWI_BLIND_1v0",
    "O_SWI_KNX_0v0",
    "O_SGO_LIMIT_BLIND_0v0",
    "S_AINT_KNX_0v0",
    "S_GLT_KNX_0v0",
    "S_GROBJ_KNX_0v0",
    "S_OP_KNX_0v0",
    "S_OP_HMI_0v0",
    "S_OP_GROBJ_1v0",
    "S_OP_BB_0v0",
    "S_SWIN_KNX_0v0",
    "S_SWIN_BB_0v0",
    "S_SYSEV_PHY_0v0",
    "S_SWIN_KNX_1v0",
    "S_SCENE_0v0",
    "S_SCENE_KNX_0v0",
    "O_SCN_0v0",
    "O_SCENE_BLIND_0v0",
    "SCST_0v0",
    "S_UNI_0v0",
    "S_UNI_BB_0v0",
    "O_CHST_2v0",
    "O_CHST_RGBKNX_0v0",
    "F_MODE_0v1",
    "S_AINT_KNX_0v1",
    "TG_0v0",
    "O_UNI_0v0",
    "O_UNI_KNX_0v0",
    "S_RM_0v0",
    "S_RM_SLOT_0v0",
    "S_SWIN_KNX_1v1",
    "BCR_1v1",
    "O_SYSEV_BLIND_0v0",
    "F_SWI_0v1",
    "S_OP_RADIO_0v0",
    "S_OP_SOP_0v0",
    "BM_SHUTTER_1v0",
    "O_BMUX_0v0",
    "O_BMUX_LED_0v0",
    "S_SWIN_LG_0v0",
    "S_GROBJ_0v1",
    "BM_SHUTTER_STANDARD_1v0",
    "BM_SHUTTER_MURKS_1v0",
    "BM_SHUTTER_ROLLLAMELLE_1v0",
    "S_OP_BB_0v1",
    "S_OP_RADIO_0v1",
    "O_STATS_0v0",
    "O_STATS_KNX_0v0",
    "S_STATS_0v0",
    "S_STATS_KNX_0v0",
    "O_CHST_3v0",
    "O_SWI_BLIND_1v1",
    "LOG_0v0",
    "O_SCN_0v1",
    "O_CHST_KNX_2v1",
    "O_CHST_RGBKNX_0v1",
)


@dataclass(frozen=True, slots=True)
class SectorLayout:
    """Where an application keeps the clusters: the number of ``Sector<i>`` parameters, the
    size of their code segment and the offset of ``RawDataSectors`` in it."""

    sector_count: int
    code_segment_size: int
    raw_data_offset: int

    @property
    def sector_clusters(self) -> int:
        return self.sector_count // _CLUSTER_SECTORS

    @property
    def raw_clusters(self) -> int:
        return self._raw_usable // _CLUSTER_SIZE

    @property
    def raw_start(self) -> int:
        """The offset of the first raw cluster in the raw parameter's value."""
        if self.raw_clusters == 0:
            return 0
        return self._raw_size - _RAW_HEADER - self._raw_usable

    @property
    def max_config_size(self) -> int:
        """The longest blob the clusters hold (the record byte takes one)."""
        return (self.sector_clusters + self.raw_clusters) * _CLUSTER_DATA - 1

    @property
    def _raw_size(self) -> int:
        return self.code_segment_size - self.raw_data_offset

    @property
    def _raw_usable(self) -> int:
        partial = self.sector_count % _CLUSTER_SECTORS * _SECTOR_SIZE
        return max(0, self._raw_size - (_CLUSTER_SIZE - partial))


@dataclass(frozen=True, slots=True)
class GroupObjectSlot:
    """An active group object: its size in bits, text, function text and the numbers of its
    channels (none for an object of the device)."""

    number: int
    bit_size: int
    name: str
    function: str
    channels: tuple[int, ...]


def sector_layout(application: Application) -> SectorLayout:
    """The layout of the clusters in ``application``; raises ``ValueError`` without
    ``Sector<i>`` or ``RawDataSectors`` parameters."""
    static = application.program.static
    highest = -1
    raw: MemoryParameter | None = None
    for parameter in _parameters(application):
        found = _SECTOR.fullmatch(parameter.name)
        if found is not None:
            highest = max(highest, int(found.group(1)))
        elif (
            parameter.name == RAW_DATA
            and isinstance(parameter, ApplicationProgramStaticParametersParameter)
            and isinstance(parameter.choice, MemoryParameter)
        ):
            raw = parameter.choice
    if highest < 0:
        raise ValueError(f"{application.id} has no Sector parameters")
    if raw is None:
        raise ValueError(f"{application.id} has no {RAW_DATA} parameter")
    code = static.code
    segments = (*code.absolute_segment, *code.relative_segment) if code else ()
    segment = next((s for s in segments if s.id == raw.code_segment), None)
    if segment is None:
        raise ValueError(f"{application.id} has no code segment {raw.code_segment}")
    return SectorLayout(highest + 1, segment.size, raw.offset)


def named_values(application: Application, values: Mapping[str, str]) -> dict[str, str]:
    """The values of a device's parameters (by parameter ref id, as a project stores them) by
    the names of their parameters; values of refs the application does not have are left out."""
    names = {unpadded_id(p.id): p.name for p in _parameters(application)}
    static = application.program.static
    refs = static.parameter_refs.parameter_ref if static.parameter_refs else []
    by_ref: dict[str, str] = {}
    for ref in refs:
        name = ref.name or names.get(unpadded_id(ref.ref_id))
        if name:
            by_ref[unpadded_id(ref.id)] = name
    found: dict[str, str] = {}
    for ref_id, value in values.items():
        name = by_ref.get(unpadded_id(ref_id))
        if name is not None:
            found.setdefault(name, value)
    return found


def dca_mode(values: Mapping[str, str]) -> bool:
    """Whether the device is in the app's mode (``FormatType`` 1: a bit in some versions of
    the application, a byte in others, stored as 1 in both); otherwise its configuration is
    the one of the parameter dialog and the app's is not in use."""
    return values.get(FORMAT_TYPE, "").strip() == DCA_FORMAT


def config_stream(values: Mapping[str, str], layout: SectorLayout) -> bytes:
    """The data of the cluster chain from its first cluster, record byte included."""
    raw = _base64(values.get(RAW_DATA, ""), RAW_DATA)
    sector_clusters = layout.sector_clusters
    total = sector_clusters + layout.raw_clusters
    stream = bytearray()
    index = 0
    seen: set[int] = set()
    while True:
        if index >= total:
            raise ValueError(f"Cluster {index} is beyond the {total} clusters")
        if index in seen:
            raise ValueError(f"The cluster chain returns to cluster {index}")
        seen.add(index)
        if index < sector_clusters:
            cluster = b"".join(
                _sector(values, index * _CLUSTER_SECTORS + n)
                for n in range(_CLUSTER_SECTORS)
            )
        else:
            start = layout.raw_start + (index - sector_clusters) * _CLUSTER_SIZE
            cluster = raw[start : start + _CLUSTER_SIZE].ljust(_CLUSTER_SIZE, b"\0")
        length = cluster[0] >> 2
        following = (cluster[0] & 3) << 8 | cluster[1]
        if length > _CLUSTER_DATA:
            raise ValueError(f"Cluster {index} claims {length} bytes")
        stream += cluster[2 : 2 + length]
        if following == 0:
            return bytes(stream)
        if sector_clusters and following == sector_clusters:
            raise ValueError(
                f"Cluster {index} points at the cluster that is never used"
            )
        index = (
            following - 1
            if sector_clusters and following > sector_clusters
            else following
        )


def config_blob(values: Mapping[str, str], layout: SectorLayout) -> bytes | None:
    """The configuration blob the parameters hold, ``None`` when they hold none."""
    stream = config_stream(values, layout)
    if not stream:
        return None
    if stream[0] != RECORD:
        raise ValueError(
            f"The cluster chain starts with {stream[0]:#04x}, not a record"
        )
    return stream[1:]


def sector_values(blob: bytes, layout: SectorLayout) -> dict[str, str]:
    """The parameter values the app writes for ``blob``, the inverse of :func:`config_blob`:
    its stream (record byte first) cut into clusters taken in order, the ``Sector<i>``
    parameters first, then the raw parameter, the cluster between the two skipped in the
    numbering. Only the sectors the clusters cover are written, and the raw parameter only
    when they reach it; every other parameter keeps its value."""
    if len(blob) > layout.max_config_size:
        raise ValueError(
            f"The configuration has {len(blob)} bytes, the device takes at most "
            f"{layout.max_config_size}"
        )
    stream = bytes([RECORD]) + blob
    chunks = [
        stream[i : i + _CLUSTER_DATA] for i in range(0, len(stream), _CLUSTER_DATA)
    ]
    sector_clusters = layout.sector_clusters

    def number(index: int) -> int:
        return index + 1 if sector_clusters and index >= sector_clusters else index

    clusters: list[bytes] = []
    for index, chunk in enumerate(chunks):
        following = number(index + 1) if index + 1 < len(chunks) else 0
        header = bytes([len(chunk) << 2 | following >> 8, following & 0xFF])
        clusters.append((header + chunk).ljust(_CLUSTER_SIZE, b"\0"))
    values: dict[str, str] = {}
    for index, cluster in enumerate(clusters[:sector_clusters]):
        for n in range(_CLUSTER_SECTORS):
            word = cluster[_SECTOR_SIZE * n : _SECTOR_SIZE * (n + 1)]
            values[f"Sector{_CLUSTER_SECTORS * index + n}"] = str(
                int.from_bytes(word, "little")
            )
    if len(clusters) > sector_clusters:
        raw = bytes(layout.raw_start) + b"".join(clusters[sector_clusters:])
        values[RAW_DATA] = base64.b64encode(raw).decode()
    return values


def config_hash(blob: bytes) -> bytes:
    return hashlib.md5(blob, usedforsecurity=False).digest()


def in_sync(version: StorageVersion, blob: bytes | None) -> bool:
    """Whether the parameters hold the blob made from the stored configuration (its hash)."""
    return blob is not None and config_hash(blob) == version.dca_config_hash


def capabilities(values: Mapping[str, str]) -> tuple[int, ...]:
    """The bits set in ``PID_CapabilitiesRequested`` (indices into :data:`CAPABILITIES`)."""
    data = _base64(values.get(CAPABILITIES_REQUESTED, ""), CAPABILITIES_REQUESTED)
    return tuple(i for i in range(len(data) * 8) if data[i >> 3] >> (7 - (i & 7)) & 1)


def capabilities_value(indices: Iterable[int], size: int | None = None) -> str:
    """``PID_CapabilitiesRequested`` for the firmware modules ``indices`` (indices into
    :data:`CAPABILITIES`): as many bytes as the highest bit needs. The inverse of
    :func:`capabilities`. ``size`` is the number of bytes the parameter holds
    (:func:`capabilities_size`); without it only the bits of :data:`CAPABILITIES` are
    allowed. Raises ``ValueError`` for a bit outside them."""
    bits = sorted(set(indices))
    if not bits:
        return ""
    limit = len(CAPABILITIES) if size is None else size * 8
    for bit in (bits[0], bits[-1]):
        if not 0 <= bit < limit:
            raise ValueError(f"No capability {bit}")
    data = bytearray(bits[-1] // 8 + 1)
    for bit in bits:
        data[bit >> 3] |= 0x80 >> (bit & 7)
    return base64.b64encode(bytes(data)).decode()


def capabilities_size(application: Application) -> int | None:
    """The number of bytes ``PID_CapabilitiesRequested`` holds in ``application``, None
    without it."""
    types = application.program.static.parameter_types
    sizes = {
        t.id: t.choice.max_size
        for t in (types.parameter_type if types is not None else ())
        if isinstance(t.choice, ParameterTypeTypeRawData)
    }
    for parameter in _parameters(application):
        if parameter.name == CAPABILITIES_REQUESTED:
            return sizes.get(parameter.parameter_type)
    return None


def capability_name(index: int) -> str:
    return CAPABILITIES[index] if 0 <= index < len(CAPABILITIES) else f"#{index}"


def group_object_slots(values: Mapping[str, str]) -> tuple[GroupObjectSlot, ...]:
    """The active group objects (``GO<nnnn>_3`` 1), by number."""
    slots: dict[int, dict[int, str]] = {}
    for name, value in values.items():
        found = _SLOT.fullmatch(name)
        if found is not None:
            slots.setdefault(int(found.group(1)), {})[int(found.group(2))] = value
    active: list[GroupObjectSlot] = []
    for slot in sorted(slots):
        fields = slots[slot]
        if fields.get(3, "0").strip() != "1":
            continue
        name = f"GO{slot:04d}"
        bitmaps = (
            _number(fields.get(5, "8"), f"{name}_5"),
            _number(fields.get(6, "0"), f"{name}_6"),
            _number(fields.get(7, "0"), f"{name}_7"),
        )
        active.append(
            GroupObjectSlot(
                number=_number(fields.get(4, str(slot)), f"{name}_4"),
                bit_size=_number(fields.get(0, "0"), f"{name}_0"),
                name=fields.get(1, ""),
                function=fields.get(2, ""),
                channels=tuple(
                    3 * group + bit + 1
                    for group, bitmap in enumerate(bitmaps)
                    for bit in range(3)
                    if bitmap >> bit & 1
                ),
            )
        )
    return tuple(active)


def _parameters(application: Application) -> list[ParameterBase]:
    static = application.program.static
    found: list[ParameterBase] = []
    if static.parameters is not None:
        for parameter in static.parameters.choice:
            if isinstance(parameter, ApplicationProgramStaticParametersUnion):
                found.extend(parameter.parameter)
            else:
                found.append(parameter)
    return found


def _sector(values: Mapping[str, str], index: int) -> bytes:
    name = f"Sector{index}"
    value = _number(values.get(name, "0"), name)
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"{name} is out of range: {value}")
    return value.to_bytes(_SECTOR_SIZE, "little")


def _number(text: str, name: str) -> int:
    try:
        return int(text.strip() or "0")
    except ValueError as error:
        raise ValueError(f"{name} is not a number: {text!r}") from error


def _base64(text: str, name: str) -> bytes:
    try:
        return base64.b64decode("".join(text.split()), validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f"{name} is not base64: {error}") from error
