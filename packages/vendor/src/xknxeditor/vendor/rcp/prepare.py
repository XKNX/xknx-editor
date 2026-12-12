"""Qualified product procedures and relative native resource transactions."""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import replace

from xknxeditor.download.image import (
    DownloadImage,
    MemorySegment,
    ObjectMemorySegment,
    PropertyValue,
    RelativeSegment,
)
from xknxeditor.download.partial import application_id
from xknxeditor.download.prepared import PreparedDownload
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_base_t import LdCtrlBase
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_proc_type_t import LdCtrlProcType
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.namespaces.intermediate.ld_ctrl_task_segment_t import LdCtrlTaskSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem
from xknxeditor.prod import Application

from .blob import RcpError
from .image import Image
from .profiles import Profile
from .recovery import DeviceImage, functions
from .tables import recover_tables

_OBJECTS = {5: 5, 4: 4, 8: 3, 6: 1, 7: 2}
_ORDER = (5, 4, 3, 1, 2)


def _product_controls(fonts: bool) -> list[object]:
    """The product load procedure; ``fonts`` adds the font/symbol program (LSM 4)."""
    indices = (4, 3, 2, 1) if fonts else (3, 2, 1)
    result: list[LdCtrlBase] = [LdCtrlUnload(lsm_idx=i) for i in indices]
    for index, address, size in (
        (4, 0x1000, 29),
        (1, 0x4000, 4096),
        (2, 0x5000, 16384),
        (3, 0x9000, 28160),
    ):
        if index not in indices:
            continue
        result.extend(
            (
                LdCtrlLoad(lsm_idx=index),
                LdCtrlAbsSegment(
                    lsm_idx=index,
                    seg_type=0,
                    address=address,
                    size=size,
                    access=48,
                    mem_type=3,
                    seg_flags=128,
                ),
            )
        )
        if index in (3, 4):
            result.append(LdCtrlTaskSegment(lsm_idx=index, address=address))
        result.append(LdCtrlLoadCompleted(lsm_idx=index))
    return [replace(control, applies_to=LdCtrlProcType.ALL) for control in result]


def qualify(
    profile: Profile, application: Application, secondary: Application | None
) -> str:
    """Validate the two product identities and return any remaining programming limit."""
    version = {"": 0x10, "101": 0x22, "102": 0x30}[profile.revision]
    mask = "MV-07B0" if profile.family == "6136" else "MV-17B0"
    if application.program.mask_version != mask:
        raise RcpError("Unsupported panel download mask or product revision")
    if (
        application.program.application_number != int(profile.family, 16)
        or application.program.application_version != version
        or application.manufacturer_id not in ("M-0007", "M-0002")
        or application.program.program_type.value != "ApplicationProgram"
    ):
        raise RcpError("Panel download identity does not match its profile")
    # The first generation has no font/symbol program, and object 5 is not loaded.
    fonts = profile.code > 6
    if not fonts:
        if secondary is not None:
            raise RcpError("The first panel generation has no font/symbol application")
    elif secondary is None:
        raise RcpError("The panel download requires its linked font/symbol application")
    elif (
        secondary.program.application_number != 0x6136
        or secondary.program.application_version != version + 1
        or secondary.program.mask_version != "MV-07B0"
        or secondary.manufacturer_id != application.manufacturer_id
        or secondary.program.program_type.value != "PeiProgram"
    ):
        raise RcpError("The linked font/symbol application does not match the panel")
    from xknxeditor.download.merge import resolve_download_controls

    controls = resolve_download_controls(application, None, application2=secondary)
    if controls != _product_controls(fonts):
        raise RcpError("The panel product load procedure is not qualified")
    if profile.family == "6936":
        return "Panel domain and repeater commissioning have not been qualified"
    return ""


def prepare_image(
    image: Image,
    profile: Profile,
    application: Application,
    secondary: Application | None,
) -> PreparedDownload:
    """Prepare the native resources with device-resolved allocation pointers: all five,
    or without the font/symbol resource (object 5) for the first generation.

    Link addresses inside asset bytes are preserved. They are never bus addresses.
    Unknown procedures, masks, relocations and image variants are refused offline.
    """
    reason = qualify(profile, application, secondary)
    fonts = secondary is not None
    image.validate()
    if (
        image.version != profile.image_version
        or image.min_mask != 0x17B0
        or image.min_revision != 0
    ):
        raise RcpError("Compiled panel image does not match the product generation")
    resources = {r.index: r for r in image.resources}
    if set(resources) != set(_OBJECTS):
        raise RcpError("The panel image must contain exactly five native resources")
    for resource in resources.values():
        expected_base = 0x5A1000 if resource.index == 5 and fonts else 0
        if resource.address != expected_base:
            raise RcpError("Unqualified panel resource link address")
        if not 0 < len(resource.data) <= 1 << 20:
            raise RcpError("Panel resource exceeds the qualified memory capacity")
        if resource.relocations or resource.flags:
            raise RcpError("Panel resource relocation or flags are not qualified")
        if resource.mask is not None and any(b not in (0, 255) for b in resource.mask):
            raise RcpError("Panel download requires whole-byte resource masks")
        if resource.mask is not None and any(
            mask == 0 and value != 0
            for mask, value in zip(resource.mask, resource.data, strict=True)
        ):
            raise RcpError("Unwritten panel bytes disagree with the allocation fill")
    pei = resources[5]
    if not fonts:
        if pei.data != struct.pack(">7I", 28, 0, 0, 0, 0, 0, 0):
            raise RcpError("The first panel generation has no font/symbol resource")
        del resources[5]
    elif len(pei.data) < 40 or struct.unpack_from(">I", pei.data)[0] != 40:
        raise RcpError("Incomplete panel font/symbol pointer block")
    elif any(
        pointer and not pei.address + 40 <= pointer < pei.address + len(pei.data)
        for pointer in struct.unpack_from(">3I", pei.data, 28)
    ):
        raise RcpError("Panel font/symbol pointer is outside its resource")
    decoded = DeviceImage.from_image(image)
    functions(decoded.application)
    tables = recover_tables(decoded.tables)
    if len(tables.addresses) > 2047 or len(tables.associations) > 4096:
        raise RcpError("Native group tables exceed the product's capacity")
    properties = (
        *(
            PropertyValue(1, 53, 0, p.data, element_size=1)
            for p in image.properties
            if (p.object_index, p.pid) == (1, 53)
        ),
        PropertyValue(4, 13, 0, application_id(application), element_size=5),
        *(
            (PropertyValue(5, 13, 0, application_id(secondary), element_size=5),)
            if secondary is not None
            else ()
        ),
    )
    allowed_properties = {(0, 52), (0, 73), (1, 53), (4, 13), (5, 13)}
    if any((p.object_index, p.pid) not in allowed_properties for p in image.properties):
        raise RcpError("Panel image contains an unqualified property")
    data = {_OBJECTS[index]: r.data for index, r in resources.items()}
    prepared_image = DownloadImage(
        (),
        properties,
        application_segments=tuple(
            ObjectMemorySegment(_OBJECTS[i], MemorySegment(0, r.data, r.mask))
            for i, r in resources.items()
        ),
        relative_segments=tuple(
            RelativeSegment({6: 1, 7: 2, 8: 9}[i], r.data, r.mask)
            for i, r in resources.items()
            if i in (6, 7, 8)
        ),
        object_segments=data,
        # A panel may hold group speaker flags for fewer group addresses than its table.
        capacity_properties=frozenset({(1, 53)}),
    )

    order = tuple(i for i in _ORDER if i in data)

    def procedure(controls: Sequence[object]) -> list[object]:
        if list(controls) != _product_controls(fonts):
            raise RcpError("The resolved panel load procedure is not qualified")
        result: list[object] = [LdCtrlUnload(lsm_idx=i) for i in order]
        for index in order:
            result.extend(
                (
                    LdCtrlLoad(lsm_idx=index),
                    LdCtrlRelSegment(
                        lsm_idx=index, size=len(data[index]), mode=1, fill=0
                    ),
                    LdCtrlWriteRelMem(
                        obj_idx=index, offset=0, size=len(data[index]), verify=True
                    ),
                )
            )
            for p in properties:
                if p.object_index != index:
                    continue
                count = len(p.data) // (p.element_size or 1)
                if p.property_id == 53:
                    # The bitmap's number of elements first: the device may hold fewer.
                    result.append(
                        LdCtrlWriteProp(
                            obj_idx=index,
                            prop_id=53,
                            start_element=0,
                            count=1,
                            inline_data=count.to_bytes(2, "big"),
                            verify=True,
                        )
                    )
                result.append(
                    LdCtrlWriteProp(
                        obj_idx=index,
                        prop_id=p.property_id,
                        start_element=1,
                        count=count,
                        inline_data=p.data,
                        verify=True,
                    )
                )
            result.append(LdCtrlLoadCompleted(lsm_idx=index))
        result.append(LdCtrlRestart())
        return result

    return PreparedDownload(
        prepared_image,
        {i: len(payload) for i, payload in data.items()},
        programming_allowed=not reason,
        programming_reason=reason,
        association_wide=True,
        domain_address=image.domain_address if profile.family == "6936" else None,
        procedure_builder=procedure,
    )
