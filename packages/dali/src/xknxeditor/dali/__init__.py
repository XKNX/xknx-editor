"""MDT DALI gateway (GC16/Hawk) bus commissioning over KNX.

Layers on ``xknxeditor.download``'s property access to scan the DALI bus, identify ballasts,
download group/ECG assignment and write scenes - the commissioning parts normally handled by a
separate configuration app. Manufacturer-specific (MDT); verify against real hardware.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.dali.commissioning import (
        MdtDaliCommissioner,
    )
    from xknxeditor.dali.connection import (
        DaliCommissioningError,
        MdtDaliConnection,
        Programmer,
    )
    from xknxeditor.dali.model import (
        DaliBusState,
        EcgAssignment,
        EcgState,
        GroupState,
        Scene,
        SceneValue,
    )
    from xknxeditor.dali.profiles import (
        PROFILES,
        DaliProfile,
        profile_for,
    )
    from xknxeditor.dali.project_persistence import (
        BACKUP_STORE_BASE_NAME,
        BackupStore,
        backup_store_name,
        build_backup_store_xml,
        load_backup_store,
        merge_commissioning_blob,
        patch_assignments_in_blob,
    )
    from xknxeditor.dali.properties import (
        DeviceCommand,
        DeviceExtCommand,
        PropertyType,
        object_index,
    )
    from xknxeditor.dali.siemens import (
        DaliDeviceType,
        SiemensN141BusState,
        SiemensN141EcgRecord,
        is_siemens_n141_03,
        scan_n141_03,
    )

    # Neutral aliases: the implementation classes are named Mdt* for history, but serve every
    # Type-A gateway family (MDT, Theben). Prefer these names in new code.
    DaliCommissioner = MdtDaliCommissioner
    DaliConnection = MdtDaliConnection

# Importing the package stays cheap: each name loads its module on first access, so recognising
# a DALI gateway through `xknxeditor.dali.profiles` does not load the commissioning code.
_SOURCES: dict[str, str] = {
    "MdtDaliCommissioner": "xknxeditor.dali.commissioning",
    "DaliCommissioningError": "xknxeditor.dali.connection",
    "MdtDaliConnection": "xknxeditor.dali.connection",
    "Programmer": "xknxeditor.dali.connection",
    "DaliBusState": "xknxeditor.dali.model",
    "EcgAssignment": "xknxeditor.dali.model",
    "EcgState": "xknxeditor.dali.model",
    "GroupState": "xknxeditor.dali.model",
    "Scene": "xknxeditor.dali.model",
    "SceneValue": "xknxeditor.dali.model",
    "PROFILES": "xknxeditor.dali.profiles",
    "DaliProfile": "xknxeditor.dali.profiles",
    "profile_for": "xknxeditor.dali.profiles",
    "BACKUP_STORE_BASE_NAME": "xknxeditor.dali.project_persistence",
    "BackupStore": "xknxeditor.dali.project_persistence",
    "backup_store_name": "xknxeditor.dali.project_persistence",
    "build_backup_store_xml": "xknxeditor.dali.project_persistence",
    "load_backup_store": "xknxeditor.dali.project_persistence",
    "merge_commissioning_blob": "xknxeditor.dali.project_persistence",
    "patch_assignments_in_blob": "xknxeditor.dali.project_persistence",
    "DeviceCommand": "xknxeditor.dali.properties",
    "DeviceExtCommand": "xknxeditor.dali.properties",
    "PropertyType": "xknxeditor.dali.properties",
    "object_index": "xknxeditor.dali.properties",
    "DaliDeviceType": "xknxeditor.dali.siemens",
    "SiemensN141BusState": "xknxeditor.dali.siemens",
    "SiemensN141EcgRecord": "xknxeditor.dali.siemens",
    "is_siemens_n141_03": "xknxeditor.dali.siemens",
    "scan_n141_03": "xknxeditor.dali.siemens",
    "DaliCommissioner": "xknxeditor.dali.commissioning",
    "DaliConnection": "xknxeditor.dali.connection",
}

_ALIASES = {
    "DaliCommissioner": "MdtDaliCommissioner",
    "DaliConnection": "MdtDaliConnection",
}


def __getattr__(name: str) -> object:
    source = _SOURCES.get(name)
    if source is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(source), _ALIASES.get(name, name))
    globals()[name] = value
    return value


__all__ = [
    "BACKUP_STORE_BASE_NAME",
    "PROFILES",
    "BackupStore",
    "DaliBusState",
    "DaliCommissioner",
    "DaliCommissioningError",
    "DaliConnection",
    "DaliDeviceType",
    "DaliProfile",
    "DeviceCommand",
    "DeviceExtCommand",
    "EcgAssignment",
    "EcgState",
    "GroupState",
    "MdtDaliCommissioner",
    "MdtDaliConnection",
    "Programmer",
    "PropertyType",
    "Scene",
    "SceneValue",
    "SiemensN141BusState",
    "SiemensN141EcgRecord",
    "backup_store_name",
    "build_backup_store_xml",
    "is_siemens_n141_03",
    "load_backup_store",
    "merge_commissioning_blob",
    "object_index",
    "patch_assignments_in_blob",
    "profile_for",
    "scan_n141_03",
]
