"""Compile panel projects into deterministic managed resource images."""

from __future__ import annotations

import struct
from dataclasses import dataclass, replace

from .assets import Assets, Language
from .blob import RcpError
from .compile_model import InputBuilder, Parameter
from .image import Image, Property, Resource
from .pdb.model import Database
from .profiles import project_profile
from .project import Project
from .recipes import Context, compile_device, integer
from .tables import format_functions, format_tables


@dataclass(frozen=True)
class Compilation:
    image: Image
    parameter_map: tuple[tuple[int, Parameter], ...]
    functions: tuple[tuple[int, int], ...]
    device_functions: tuple[tuple[str, int, int], ...]


def merge(parts: tuple[Context, ...]) -> Context:
    """Rebase parameter pointers, object-index words and association references."""
    result = Context()
    for part in parts:
        param_start, object_start, address_start = (
            len(result.parameters),
            len(result.objects),
            len(result.addresses),
        )
        result.parameters.extend(part.parameters)
        result.objects.extend(part.objects)
        result.addresses.extend(part.addresses)
        result.associations.extend(
            replace(
                a,
                connection=a.connection + address_start,
                object_index=a.object_index + object_start,
            )
            for a in part.associations
        )
        result.parameter_map.extend(
            (offset + param_start, p) for offset, p in part.parameter_map
        )
        for function in part.functions:
            if not isinstance(function, dict):
                raise RcpError("Invalid compiled function")
            entry = function.copy()
            offset = integer(entry["ParamOffset"])
            if offset != 0xFFFFFFFF:
                if not 0 <= offset <= len(part.parameters):
                    raise RcpError("Function parameter pointer is outside its device")
                entry["ParamOffset"] = offset + param_start
                object_offset = integer(entry["ObjectIndexParameterOffset"])
                if object_offset >= 0:
                    start = offset + object_offset
                    if start + 2 > len(part.parameters):
                        raise RcpError(
                            "Function object-index word is outside its device"
                        )
                    index = (
                        int.from_bytes(part.parameters[start : start + 2], "big")
                        + object_start
                    )
                    if index > 65535:
                        raise RcpError("Function object-index word exceeds capacity")
                    struct.pack_into(
                        ">H", result.parameters, param_start + start, index
                    )
            result.functions.append(entry)
    return result


def compile_project(
    project: Project,
    database: Database,
    *,
    individual_address: int,
    domain_address: int = 0,
    first_download: bool = False,
    language: Language | None = None,
    culture: str = "",
) -> Compilation:
    """Compile without changing the graph or accessing a bus.

    Addresses are image metadata. The output does not qualify their bus transport.
    Language resources must be present in the project or supplied by its owner.
    """
    profile = project_profile(project)
    if database.assembly_name != profile.assembly:
        raise RcpError("The image database does not match the project profile")
    devices = InputBuilder(project, database, culture).build()
    parts = tuple(
        compile_device(device, encoding=profile.encoding) for device in devices
    )
    context = merge(parts)
    tables = format_tables(
        tuple(context.addresses), tuple(context.associations), tuple(context.objects)
    )
    functions: list[tuple[int, int]] = []
    for function in context.functions:
        if not isinstance(function, dict):
            raise RcpError("Invalid compiled function")
        offset = integer(function["ParamOffset"])
        if offset == 0xFFFFFFFF:
            raise RcpError(
                "Inline function parameters are not qualified for this image"
            )
        functions.append(
            (
                28 + offset if context.parameters else 0,
                integer(function["FunctionCode"]),
            )
        )
    app = bytearray(
        struct.pack(">7I", 28, 0, 0, 0, 28 if context.parameters else 0, 0, 0)
    )
    app.extend(context.parameters)
    mask = bytearray(b"\xff" * len(app))
    padding = -len(app) % 2
    app.extend(bytes(padding))
    mask.extend(bytes(padding))
    struct.pack_into(">I", app, 24, len(app))
    table = format_functions(tuple(functions))
    app.extend(table)
    mask.extend(b"\xff" * len(table))
    if first_download or profile.code <= 6:
        pei = struct.pack(">7I", 28, 0, 0, 0, 0, 0, 0)
        base = 0
    else:
        bases = {
            integer(part.additional["App2StartAddress"])
            for part in parts
            if part.additional is not None and "App2StartAddress" in part.additional
        }
        if len(bases) != 1:
            raise RcpError("The panel recipes have no unique asset base address")
        base = bases.pop()
        pei = Assets.from_project(project, language=language).image(base)
    resources = (
        Resource(4, 0, bytes(app), bytes(mask)),
        Resource(5, base, pei, b"\xff" * len(pei)),
        Resource(6, 0, tables.addresses, b"\xff" * len(tables.addresses)),
        Resource(7, 0, tables.associations, b"\xff" * len(tables.associations)),
        Resource(8, 0, tables.objects, b"\xff" * len(tables.objects)),
    )
    properties = (
        Property(0, 52, b"\x33"),
        Property(0, 73, b"\xff"),
        *((Property(1, 53, tables.speakers),) if tables.speakers else ()),
        Property(4, 13, b"\0\7\0\0\xff"),
        Property(5, 13, b"\0\7\0\0\xff"),
    )
    image = Image(
        3 if profile.code > 12 else 2,
        individual_address,
        domain_address,
        0x17B0,
        0,
        resources,
        properties,
    )
    image.validate()
    ranges: list[tuple[str, int, int]] = []
    index = 0
    for device, part in zip(devices, parts, strict=True):
        ranges.append((device.definition.type_name, index, len(part.functions)))
        index += len(part.functions)
    return Compilation(
        image, tuple(context.parameter_map), tuple(functions), tuple(ranges)
    )
