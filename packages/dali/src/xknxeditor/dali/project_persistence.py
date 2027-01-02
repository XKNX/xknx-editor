"""High-level DALI project-persistence API.

Thin wrapper over :mod:`xknxeditor.dali.backup_store` that builds a MDT ``DaliGC16-Backup-Store``
blob from the live commissioning dataclasses (:class:`~xknxeditor.dali.model.DaliBusState`,
:class:`~xknxeditor.dali.model.Scene`, :class:`~xknxeditor.dali.model.Template`). The low-level
round-trip (deserialize + byte-exact serialize) lives in :mod:`.backup_store`; this module keeps
the GUI-facing surface small and stable.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Protocol
from xml.etree import ElementTree as ET

from xknxeditor.dali.backup_store import (
    BACKUP_STORE_BASE_NAME,
    DEFAULT_DCA_VERSION,
    BackupDevEcg,
    BackupEcg,
    BackupGroup,
    BackupScene,
    BackupSceneItem,
    BackupStore,
    BackupTpl,
    BackupTplCommand,
    BackupTplMember,
    backup_store_element,
    backup_store_name,
    dump_backup_store,
    load_backup_store,
)
from xknxeditor.dali.configuration import MODES
from xknxeditor.dali.configuration_readback import template_command_attributes
from xknxeditor.dali.model import (
    GROUP_SINGLE,
    GROUP_UNASSIGNED,
    MAX_ECG,
    MAX_GROUP,
    MAX_SCENES,
    MAX_TEMPLATES,
    SHORT_ADDR_UNASSIGNED,
    DaliBusState,
    EcgAssignment,
    EcgState,
    Scene,
    SceneValue,
    Template,
    TemplateCommand,
    slot_empty,
)
from xknxeditor.namespaces.xml_text import readable_utf16


def _color_csv(color: bytes) -> str:
    return ";".join(str(b) for b in color)


def build_backup_store_xml(
    *,
    state: DaliBusState,
    scenes: list[Scene] | None = None,
    templates: list[Template] | None = None,
    individual_address: str,
    project_name: str = "",
    can_restore: bool = False,
    dca_version: str = DEFAULT_DCA_VERSION,
) -> bytes:
    """Build the UTF-16LE XML payload of a MDT ``DaliGC16-Backup-Store`` entry.

    Convenience over :func:`xknxeditor.dali.backup_store.dump_backup_store`: produces the full
    16/64/64/16/16-slot layout MDT writes, filling untouched slots with defaults. Returns the
    raw bytes caller can hand to ``DeviceBinaryData.data``.
    """
    return dump_backup_store(
        build_backup_store(
            state=state,
            scenes=scenes,
            templates=templates,
            individual_address=individual_address,
            project_name=project_name,
            can_restore=can_restore,
            dca_version=dca_version,
        )
    )


def build_backup_store(
    *,
    state: DaliBusState,
    assignments: Sequence[EcgAssignment] = (),
    scenes: list[Scene] | None = None,
    templates: list[Template] | None = None,
    individual_address: str,
    project_name: str = "",
    can_restore: bool = False,
    dca_version: str = DEFAULT_DCA_VERSION,
    color_types: Mapping[int, int] | None = None,
) -> BackupStore:
    """Build a complete backup store from the scanned gateway state. ``color_types``: the colour
    type (``COLOR_TYPES``) the project gives each scene target, by its ``target_index``."""
    store = BackupStore.defaults(
        individual_address=individual_address,
        project=project_name,
        can_restore=can_restore,
        version=dca_version,
    )

    _seed_slots_from_scan(store, state, only_missing=False)
    # Made since the scan. They decide which ECGs are in a group.
    _apply_group_assignments(store, assignments)

    # Without a scene map in the gateway, a scene is read with number 0: it keeps the default.
    by_scene = {
        s.index: s if s.knx_mapping_available else replace(s, knx_scene=s.index + 1)
        for s in scenes or ()
        if 0 <= s.index < len(store.scenes)
    }
    for i, sc_row in enumerate(store.scenes):
        src = by_scene.get(i)
        if src is None:
            # MDT seeds knxScene = index + 1 on a fresh project; keep the default stable so a
            # caller that only edits the levels does not accidentally reset the KNX mapping.
            sc_row.knx_scene = i + 1
            continue
        sc_row.fade_time = src.fade_time
        sc_row.knx_scene = src.knx_scene
        sc_row.items = [_scene_item_from_live(v, color_types or {}) for v in src.values]

    by_tpl = {
        t.index: t for t in templates or () if 0 <= t.index < len(store.templates)
    }
    for i, tpl_row in enumerate(store.templates):
        src = by_tpl.get(i)
        if src is None:
            continue
        tpl_row.mode = next(k for k, v in MODES.items() if v == src.mode)
        tpl_row.is_overwritable = src.overwritable
        tpl_row.members = [
            BackupTplMember(itemtype="Dali.DcaApp.Group", itemindex=g)
            for g in src.groups
        ] + [BackupTplMember(itemtype="Dali.DcaApp.ECG", itemindex=e) for e in src.ecgs]
        tpl_row.commands = [_cmd_from_live(c) for c in src.commands]

    _drop_grouped_scene_values(store)
    return store


def _scene_item_from_live(
    value: SceneValue, color_types: Mapping[int, int]
) -> BackupSceneItem:
    from xknxeditor.dali.configuration import COLOR_TYPES, color_bytes
    from xknxeditor.dali.configuration_readback import color_text

    if value.target_index < MAX_GROUP:
        itemtype = "Dali.DcaApp.Group"
        itemindex = value.target_index
    else:
        itemtype = "Dali.DcaApp.ECG"
        itemindex = value.target_index - MAX_GROUP
    item = BackupSceneItem(
        itemtype=itemtype,
        itemindex=itemindex,
        value=round(value.level * 100 / 255),
        setting=value.flags,
    )
    # The gateway does not tell the kind of a colour. The project's type of the target does.
    kinds = COLOR_TYPES.get(color_types.get(value.target_index, 0))
    if kinds:
        kind = kinds[-1] if value.flags & 4 else kinds[0]
        text = color_text(kind, value.color)
        if color_bytes(kind, text) == value.color:
            item.color_type, item.color = kind, text
            return item
    if any(value.color):
        # Unknown, or the bytes do not fit the type: RGBW (8) holds any four bytes as they are,
        # so programming the scene later does not change them.
        item.color_type = 8
        item.color = _color_csv(value.color)
    return item


def _cmd_from_live(cmd: TemplateCommand) -> BackupTplCommand:
    saved = template_command_attributes(cmd)
    return BackupTplCommand(
        func=saved["func"],
        value=saved["value"],
        fade_in=saved["fadeIn"],
        time=saved["time"],
        weekdays=saved["weekdays"],
    )


def drop_grouped_members(store: BackupStore) -> None:
    """Leave out the ECGs of a group as members of their own in the templates: the gateway may
    still hold them, but they must not be programmed (see :func:`.configuration.templates_from_xml`)."""
    _drop_members(store, _grouped(store))


def _grouped(store: BackupStore) -> set[int]:
    return {e.index for e in store.ecgs if e.groupindex & 0x3F < MAX_GROUP}


def _drop_members(store: BackupStore, ecgs: set[int]) -> None:
    for row in store.templates:
        row.members = [
            m
            for m in row.members
            if not (m.itemtype.endswith(".ECG") and m.itemindex in ecgs)
        ]


def _take_out_grouped(store: BackupStore, ecgs: set[int]) -> None:
    """Take ``ecgs``, just put in a group, out of the saved scenes and templates: programming
    refuses an ECG of a group there (see :func:`drop_grouped_members`)."""
    _drop_members(store, ecgs)
    _drop_scene_values(store, ecgs)


def patch_assignments_in_blob(
    existing: bytes,
    assignments: list[EcgAssignment],
    *,
    scene_levels: Sequence[Scene] = (),
) -> bytes:
    """Apply group assignments to a backup blob of any schema, preserving everything else.

    Unlike :func:`merge_commissioning_blob` (which models the gc16 document fully), this parses
    the blob generically and only rewrites the ``groupindex``/``short-address``/``flags`` of the
    ECG and DevECG rows named by ``assignments``, and takes an ECG put in a group out of the
    scenes, effects and templates, where programming refuses it. Every other element - including
    the wider e64pro containers (sensor/button/general inputs) that the editor does not model -
    is re-serialised verbatim, so a Theben/IPAS blob stays byte-identical outside the edited rows.

    Index spaces match the gc16 convention: ``<DevECG index>`` is the physical slot (its
    ``short-address`` is the logical ECG number); ``<ECG index>`` is the logical ETS ECG number
    (its ``short-address`` is the physical slot). Optional ``scene_levels`` use the same
    document and preserve scene settings apart from the addressed levels.
    """
    root = ET.fromstring(readable_utf16(existing).decode("utf-16-le"))
    patch_assignments(root, assignments)
    if scene_levels:
        _patch_scene_levels(root, scene_levels)
    return ET.tostring(root, encoding="unicode", short_empty_elements=True).encode(
        "utf-16-le"
    )


def patch_assignments(root: ET.Element, assignments: Sequence[EcgAssignment]) -> None:
    """Apply group assignments directly to an already parsed backup."""
    by_slot = {a.slot: a for a in assignments}
    by_ets = {
        a.ets_index: a for a in assignments if a.ets_index != SHORT_ADDR_UNASSIGNED
    }
    for dev in root.findall("devecgs/DevECG"):
        a = by_slot.get(_int_attr(dev, "index"))
        if a is None:
            if _int_attr(dev, "short-address") in by_ets:
                dev.set("short-address", str(SHORT_ADDR_UNASSIGNED))
                dev.set("groupindex", str(GROUP_UNASSIGNED))
            continue
        dev.set("groupindex", str(a.group_index))
        dev.set("short-address", str(a.ets_index))
    for ecg in root.findall("ecgs/ECG"):
        a = by_ets.get(_int_attr(ecg, "index"))
        if a is None:
            if _int_attr(ecg, "short-address") in by_slot:
                ecg.set("short-address", str(SHORT_ADDR_UNASSIGNED))
                ecg.set("groupindex", str(GROUP_UNASSIGNED))
                ecg.set("flags", "1")
            continue
        ecg.set("groupindex", str(a.group_index))
        ecg.set("short-address", str(a.slot))
        ecg.set("flags", str(_commissioning_flag(a.group_index)))
    _take_out_grouped_items(
        root, {n for n, a in by_ets.items() if a.group_index & 0x3F < MAX_GROUP}
    )


def _take_out_grouped_items(root: ET.Element, ecgs: set[int]) -> None:
    """As :func:`_take_out_grouped`, in a parsed backup of any schema, and in its effects."""
    if not ecgs:
        return
    for path, tag in (
        ("scenes/Scene", "SceneItem"),
        ("effects/Effect", "EffectStep"),
        ("templates/Tpl/Members", "TplItem"),
    ):
        for parent in root.findall(path):
            for item in parent.findall(tag):
                if (
                    item.get("itemtype", "").endswith(".ECG")
                    and _int_attr(item, "itemindex") in ecgs
                ):
                    parent.remove(item)


def _int_attr(el: ET.Element, name: str) -> int:
    try:
        return int(el.get(name, "-1"))
    except ValueError:
        return -1


def _commissioning_flag(group: int) -> int:
    return 4 if 0 <= group & 0x3F <= GROUP_SINGLE else 1


def _drop_grouped_scene_values(store: BackupStore) -> None:
    """Leave out the scene values of an ECG that is in a group: the gateway may still hold them,
    but they must not be programmed (see :func:`.configuration.scenes_from_xml`)."""
    _drop_scene_values(store, _grouped(store))


def _drop_scene_values(store: BackupStore, ecgs: set[int]) -> None:
    for scene in store.scenes:
        scene.items = [
            item
            for item in scene.items
            if not (item.itemtype.endswith(".ECG") and item.itemindex in ecgs)
        ]


def patch_scene_levels_in_blob(existing: bytes, scenes: list[Scene]) -> bytes:
    """Update selected scene levels without replacing targets or colour settings.

    Bus levels use 0-255; backup values use integer percentages. A newly added target
    keeps its current colour when the scene runs.
    """
    if not scenes:
        return existing
    root = ET.fromstring(readable_utf16(existing).decode("utf-16-le"))
    _patch_scene_levels(root, scenes)
    return ET.tostring(root, encoding="unicode", short_empty_elements=True).encode(
        "utf-16-le"
    )


def _patch_scene_levels(root: ET.Element, scenes: Sequence[Scene]) -> None:
    namespace = "Dalie64.DcaApp" if root.get("type") == "e64pro" else "Dali.DcaApp"
    container = root.find("scenes")
    if container is None:
        raise ValueError("DALI backup has no scenes")
    for scene in scenes:
        row = container.find(f"Scene[@index='{scene.index}']")
        if row is None:
            raise ValueError(f"DALI backup has no scene {scene.index}")
        for value in scene.values:
            group = value.target_index < MAX_GROUP
            itemtype = f"{namespace}.{'Group' if group else 'ECG'}"
            index = value.target_index if group else value.target_index - MAX_GROUP
            item = row.find(f"SceneItem[@itemtype='{itemtype}'][@itemindex='{index}']")
            if item is None:
                item = ET.SubElement(
                    row,
                    "SceneItem",
                    itemtype=itemtype,
                    itemindex=str(index),
                    setting="1",
                )
            item.set("value", str(round(value.level * 100 / 255)))
            item.set("setting", str(int(item.get("setting", "0")) & ~2))
        row.set("isDirty", "True")


def merge_commissioning_blob(
    *,
    existing: bytes | None,
    state: DaliBusState,
    assignments: list[EcgAssignment],
    scenes: list[Scene],
    color_types: Mapping[int, int] | None = None,
    individual_address: str,
    project_name: str = "",
    dca_version: str = DEFAULT_DCA_VERSION,
    gateway_scenes: list[Scene] | None = None,
    gateway_templates: list[Template] | None = None,
    scene_levels: Sequence[Scene] = (),
) -> bytes:
    """Produce the ``DaliGC16-Backup-Store`` blob after a commissioning run, least-destructively.

    ``color_types`` tells the kind of the scenes' colours, see :func:`build_backup_store`. A colour
    of an unknown kind is saved as its four bytes.

    When ``existing`` is a blob previously written by the DCA (or by us), it is taken as the base
    so that fields we do not model - templates, group/ECG/scene descriptions, colour-control
    detail - survive untouched. When it is ``None`` (no prior blob), the base is seeded from the
    freshly scanned ``state`` and from ``gateway_scenes`` and ``gateway_templates``, the scenes and
    the time control read from the gateway (``dca_version`` names the new blob's version). What is
    left out is empty in the new blob, and programming that blob clears it in the gateway. Only the
    slots named by ``assignments`` and the scenes named by ``scenes`` are overwritten. Optional
    ``scene_levels`` update only the addressed levels after merging scene settings.
    """
    if existing is not None:
        store = load_backup_store(existing)
        _ensure_full_shape(store)
        _seed_slots_from_scan(store, state, only_missing=True)
    else:
        store = build_backup_store(
            state=state,
            assignments=assignments,
            scenes=list(gateway_scenes or []),
            templates=list(gateway_templates or []),
            individual_address=individual_address,
            project_name=project_name,
            can_restore=False,
            dca_version=dca_version,
            color_types=color_types,
        )
    # Keep the header in step with the live project even on an existing blob.
    store.individual_address = individual_address
    if project_name:
        store.project = project_name

    _apply_group_assignments(store, assignments)
    if existing is None:
        drop_grouped_members(store)
    else:
        _take_out_grouped(
            store,
            {a.ets_index for a in assignments if a.group_index & 0x3F < MAX_GROUP},
        )
    _apply_scene_edits(store, scenes, color_types or {})
    if not scene_levels:
        return dump_backup_store(store)
    root = backup_store_element(store)
    _patch_scene_levels(root, scene_levels)
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


def _ensure_full_shape(store: BackupStore) -> None:
    """Pad a loaded store to the fixed 16/64/64/16/16 slot counts MDT always materialises."""
    _pad(store.groups, MAX_GROUP, lambda i: BackupGroup(index=i))
    _pad(store.devecgs, MAX_ECG, lambda i: BackupDevEcg(index=i))
    _pad(store.ecgs, MAX_ECG, lambda i: BackupEcg(index=i, type=0))
    _pad(store.scenes, MAX_SCENES, lambda i: BackupScene(index=i, knx_scene=i + 1))
    _pad(store.templates, MAX_TEMPLATES, lambda i: BackupTpl(index=i))


class _Indexed(Protocol):
    index: int


def _pad[T: _Indexed](rows: list[T], count: int, factory: Callable[[int], T]) -> None:
    present = {r.index for r in rows}
    for i in range(count):
        if i not in present:
            rows.append(factory(i))
    rows.sort(key=lambda r: r.index)


def _seed_slots_from_scan(
    store: BackupStore, state: DaliBusState, *, only_missing: bool
) -> None:
    """Populate the physical-slot rows (DevECG) and logical rows (ECG) from a scan.

    Two index spaces: ``<DevECG index=N>`` is keyed by the physical DALI slot and carries the
    logical ECG number in its ``short-address``; ``<ECG index=M>`` is keyed by the logical ETS
    ECG number and carries the physical slot in its ``short-address``. The scan yields one
    :class:`EcgState` per physical slot (with ``ets_ecg_index`` naming its logical ECG), so the
    two tables are filled through two different keys.

    With ``only_missing`` the scan only fills a slot that still has no detected ballast in the
    base blob, so manual edits in a prior configuration-app session are not clobbered by a re-scan.
    """
    by_slot: dict[int, EcgState] = {
        e.slot: e for e in state.ecgs if 0 <= e.slot < MAX_ECG
    }
    for dev in store.devecgs:  # dev.index is the physical slot
        ecg = by_slot.get(dev.index)
        if ecg is None:
            continue
        empty = not only_missing or slot_empty(dev.type, dev.groupindex)
        # Earlier versions did not take the lamp found in an empty slot of type 255, only the
        # number and the group it got then.
        incomplete = dev.type == 255 and dev.long_address in (0, 0xFFFFFF)
        if not empty and not (incomplete and ecg.present):
            continue
        dev.type = -1 if not ecg.present and ecg.ecg_type == 255 else ecg.ecg_type
        dev.subtype = ecg.sub_type
        if empty:
            dev.groupindex = ecg.group_index
            # DevECG.short-address is the logical ECG number bound to this slot, not the slot.
            dev.short_address = (
                ecg.ets_ecg_index
                if ecg.present and ecg.ets_ecg_index != SHORT_ADDR_UNASSIGNED
                else SHORT_ADDR_UNASSIGNED
            )
        dev.long_address = ecg.long_address
        dev.min_value = ecg.min_value
        if ecg.ecg_type == 8 and (ecg.sub_type & 2):
            dev.min_ctemp = ecg.min_color_temp
            dev.max_ctemp = ecg.max_color_temp
    by_ets: dict[int, EcgState] = {
        e.ets_ecg_index: e
        for e in state.ecgs
        if e.present and 0 <= e.ets_ecg_index < MAX_ECG
    }
    for row in store.ecgs:  # row.index is the logical ETS ECG number
        ecg = by_ets.get(row.index)
        if ecg is None or (
            only_missing
            # Its type and group alone are only planned, e.g. in a copy of another gateway: what
            # is assigned on the line is kept, else a download would take the assignment back.
            and (row.short_address != SHORT_ADDR_UNASSIGNED or row.flags != 0)
        ):
            continue
        row.type = ecg.ecg_type & 0xFF
        row.groupindex = ecg.group_index
        # ECG.short-address is the physical slot this logical ECG is bound to.
        row.short_address = ecg.slot
        row.flags = _commissioning_flag(ecg.group_index)


def _apply_group_assignments(
    store: BackupStore, assignments: Sequence[EcgAssignment]
) -> None:
    """Apply group assignments to both index spaces.

    Each :class:`EcgAssignment` binds a physical ``slot`` to a logical ``ets_index`` with a
    ``group_index``. The physical row (``<DevECG>``) is keyed by slot and stores the logical
    number in ``short-address``; the logical row (``<ECG>``) is keyed by the ETS number and
    stores the physical slot in ``short-address``.
    """
    by_slot = {a.slot: a for a in assignments}
    by_ets = {
        a.ets_index: a for a in assignments if a.ets_index != SHORT_ADDR_UNASSIGNED
    }
    for dev in store.devecgs:  # keyed by physical slot
        a = by_slot.get(dev.index)
        if a is None:
            if dev.short_address in by_ets:
                dev.short_address = SHORT_ADDR_UNASSIGNED
                dev.groupindex = GROUP_UNASSIGNED
            continue
        dev.groupindex = a.group_index
        dev.short_address = a.ets_index
    for row in store.ecgs:  # keyed by logical ETS ECG number
        a = by_ets.get(row.index)
        if a is None:
            if row.short_address in by_slot:
                row.short_address = SHORT_ADDR_UNASSIGNED
                row.groupindex = GROUP_UNASSIGNED
                row.flags = 1
            continue
        row.groupindex = a.group_index
        row.short_address = a.slot
        row.flags = _commissioning_flag(a.group_index)


def _apply_scene_edits(
    store: BackupStore, scenes: list[Scene], color_types: Mapping[int, int]
) -> None:
    by_index = {s.index: s for s in scenes if 0 <= s.index < len(store.scenes)}
    for row in store.scenes:
        src = by_index.get(row.index)
        if src is None:
            continue
        row.fade_time = src.fade_time
        if src.knx_scene:
            row.knx_scene = src.knx_scene
        row.is_dirty = True
        row.items = [_scene_item_from_live(v, color_types) for v in src.values]


__all__ = [
    "BACKUP_STORE_BASE_NAME",
    "DEFAULT_DCA_VERSION",
    "BackupDevEcg",
    "BackupEcg",
    "BackupScene",
    "BackupSceneItem",
    "BackupStore",
    "BackupTpl",
    "BackupTplCommand",
    "BackupTplMember",
    "backup_store_name",
    "build_backup_store",
    "build_backup_store_xml",
    "drop_grouped_members",
    "dump_backup_store",
    "load_backup_store",
    "merge_commissioning_blob",
    "patch_assignments_in_blob",
]
