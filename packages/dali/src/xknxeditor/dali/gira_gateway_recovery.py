"""Recover parameter-backed Gira gateways and their live inventory."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.dali.gira_gateway import OBJECT_TYPE, GiraGateway
from xknxeditor.dali.gira_gateway_model import (
    ECG_ADDRESS_BASE,
    ECG_FOUND_TYPE_BASE,
    ECG_GROUPS_BASE,
    PROJECT_ID_DAY_MONTH,
    PROJECT_ID_RANDOM,
    PROJECT_ID_YEAR,
    reconstructed_parameters,
)
from xknxeditor.dali.gira_model import (
    PID_DEVICETYPES,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
)
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile, gira_gateway_profile
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

if TYPE_CHECKING:
    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.prod import Application
    from xknxeditor.prod.parser_v2.encode import TypedPropertyKey


@dataclass(frozen=True)
class DecodedParameters:
    values: dict[str, str]
    unknown: list[str]
    differing_bytes: int
    limited: bool


async def read(
    programmer: DeviceProgrammer, *, profile: GiraGatewayProfile = GIRA_TW
) -> dict[TypedPropertyKey, bytes]:
    """Read the gateway's address, group, project and type tables without commands."""
    if profile.classic:
        return {}
    gateway = GiraGateway(programmer, profile=profile)
    state = await gateway.scan()
    return {
        (state.object_index, OBJECT_TYPE, PID_EVG_ADDRESSES, 0): b"".join(
            e.long_address.to_bytes(3, "big") for e in state.ecgs
        ),
        (state.object_index, OBJECT_TYPE, PID_EVG_GROUP_ASSIGNMENTS, 0): b"".join(
            sum(1 << (g - 1) for g in e.groups).to_bytes(4, "little")
            for e in state.ecgs
        ),
        (state.object_index, OBJECT_TYPE, PID_DEVICETYPES, 0): bytes(
            e.found_type for e in state.ecgs
        ),
        (
            state.object_index,
            OBJECT_TYPE,
            PID_PROJECT_DEVICE_ID,
            0,
        ): state.project_id,
    }


def parameters(
    application: Application,
    segments: Mapping[str, bytes],
    properties: Mapping[TypedPropertyKey, bytes],
    encoding: str | None,
    cancel: Callable[[], bool] | None = None,
) -> DecodedParameters:
    """Decode stored fields, including hidden ones, and report every absent value."""
    ui = DynamicUI(application.program)
    profile = gira_gateway_profile(application.id)
    if profile is None:
        raise ValueError("Unsupported gateway application")
    reconstruct = reconstructed_parameters
    if profile.classic:
        from .gira_classic_model import reconstructed_parameters as reconstruct_classic

        reconstruct = reconstruct_classic
    ui.project_code_page = encoding
    idx = ui.indexer
    numbers = {int(p.rsplit("_P-", 1)[1]): p for p in idx.parameters}
    tables: dict[int, str] = {}
    for (_, object_type, pid, _), data in properties.items():
        if object_type != OBJECT_TYPE:
            continue
        if pid == PID_PROJECT_DEVICE_ID:
            if len(data) != 6:
                raise ValueError("Invalid gateway project identifier")
            tables.update(
                (n, str(int.from_bytes(data[i * 2 : i * 2 + 2], "big")))
                for i, n in enumerate(
                    (PROJECT_ID_RANDOM, PROJECT_ID_DAY_MONTH, PROJECT_ID_YEAR)
                )
            )
            continue
        table = {
            PID_EVG_ADDRESSES: (ECG_ADDRESS_BASE, 3),
            PID_EVG_GROUP_ASSIGNMENTS: (ECG_GROUPS_BASE, 4),
            PID_DEVICETYPES: (ECG_FOUND_TYPE_BASE, 1),
        }.get(pid)
        if table is None:
            continue
        base, size = table
        if len(data) != size * 64:
            raise ValueError(f"Invalid gateway table {pid}")
        tables.update(
            (base + i + 1, str(int.from_bytes(data[i * size : (i + 1) * size], "big")))
            for i in range(64)
        )
    values: dict[str, str] = {}
    recovered: dict[int, str] = {}
    limited = True
    for _ in range(16):
        if cancel is not None and cancel():
            break
        decoded = ui.decode_memory_parameters(segments)
        decoded.update(ui.decode_property_parameters(properties))
        stored = {
            n: value
            for n, p in numbers.items()
            if (value := decoded.get(p)) is not None
        } | tables
        recovered = stored | reconstruct(stored)
        by_id = {numbers[n]: value for n, value in recovered.items() if n in numbers}
        next_values = {
            ref_id: by_id[ref.ref_id]
            for ref_id, ref in idx.parameter_refs.items()
            if ref.ref_id in by_id
        }
        if next_values == values:
            limited = False
            break
        values = next_values
        ui = DynamicUI(application.program)
        ui.project_code_page = encoding
        ui.apply_parameter_values(values)
    unknown = [p for n, p in numbers.items() if n not in recovered]
    differing = 0
    for segment_id, (image, mask) in ui.encode_to_memory_masked().items():
        observed = segments.get(segment_id, b"")
        differing += sum(
            bool(bits and (i >= len(observed) or (value ^ observed[i]) & bits))
            for i, (value, bits) in enumerate(zip(image, mask, strict=True))
        )
    return DecodedParameters(
        values, unknown, differing_bytes=differing, limited=limited
    )
