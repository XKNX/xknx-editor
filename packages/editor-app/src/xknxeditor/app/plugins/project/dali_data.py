"""The data the DALI plug-ins (DCAs) of the gateways with a gc16 or e64pro backup and of B.E.G.
keep in the project: how it is named for the user, and what of it an update of the application
keeps."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins.beg_dali import (
    beg_kept_by_update,
    is_beg_record,
)
from xknxeditor.dali.model import MAX_ECG, MAX_GROUP, MAX_SCENES, MAX_TEMPLATES
from xknxeditor.dali.profiles import (
    PROFILES,
    DaliProfile,
    backup_blob_name,
    profile_for,
)
from xknxeditor.namespaces.xml_text import clean_xml_text

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.proj.core.service import BinaryDataEntry

_BASES = tuple({profile.backup_blob_base for profile in PROFILES})
_CHANNELS = 2
# How many rows of each kind a complete entry has.
_ROWS = {
    "groups": MAX_GROUP,
    "ecgs": MAX_ECG,
    "scenes": MAX_SCENES,
    "templates": MAX_TEMPLATES,
}


def is_dali_backup(name: str) -> bool:
    return name.startswith(_BASES)


def is_saved_dali_data(name: str) -> bool:
    """Whether the plug-in data called ``name`` has what the user configured for DALI, which
    :func:`plugin_data_name` says in words."""
    return is_dali_backup(name) or is_beg_record(name)


def plugin_data_name(name: str) -> str:
    """The plug-in data called ``name`` for the user: in plain words when it is that of a DALI
    gateway, with its channel if any, else its technical name."""
    if is_beg_record(name):
        return S.BEG_SAVED_DATA
    for base in _BASES:
        for channel in range(_CHANNELS):
            if name == backup_blob_name(base, channel):
                return S.DALI_SAVED_DATA.format(channel=channel + 1)
    return name


def _is_complete(data: bytes, profile: DaliProfile) -> bool:
    """Whether ``data`` is a backup of the kind ``profile`` has, with all its rows."""
    from xknxeditor.app.plugin_blob_readers.dali_backup import parse_device

    root = parse_device(data)
    if root is None or root.get("type") != ("gc16" if profile.gc16 else "e64pro"):
        return False
    return all(
        sorted(row.get("index", "") for row in root.findall(f"{kind}/*[@index]"))
        == sorted(map(str, range(count)))
        for kind, count in _ROWS.items()
    )


def kept_by_update(
    old: Device,
    updated: Device,
    entries: Iterable[BinaryDataEntry],
    chosen: Mapping[str, str],
) -> dict[str, BinaryDataEntry]:
    """The DALI data among ``entries`` (those of ``old``) that also fits ``updated``, the same
    gateway with a newer version of its application, by name.

    It stays as it is, the lamps found included. Only when the editor could not change the data
    in the old version and can in the new one, the two can differ: then ``chosen``, the values the
    user gave parameters (by their refs in the new version), goes into it. ``updated`` gets the
    data, which is what the parameters are compared with. A reference to data of the old
    application is left out. That of B.E.G.: see :func:`.beg_dali.beg_kept_by_update`."""
    from xknxeditor.app.plugin_blob_readers.dali_backup import gc16
    from xknxeditor.app.plugin_params import is_blob_read_only

    entries = tuple(entries)
    if beg := beg_kept_by_update(old, updated, entries):
        return beg
    before = profile_for(old.app.id if old.app is not None else None)
    after = profile_for(updated.app.id if updated.app is not None else None)
    if (
        before is None
        or after is None
        or before.backup_blob_base != after.backup_blob_base
    ):
        return {}
    names = {backup_blob_name(after.backup_blob_base, n) for n in range(_CHANNELS)}
    kept = {
        entry.name: replace(entry, ref_id="")
        for entry in entries
        if entry.name in names and _is_complete(entry.data, after)
    }
    if is_blob_read_only(old):
        updated.binary_data = list(kept.values())
        # A name given before such characters were refused must not stop the update.
        texts = {ref: clean_xml_text(value) for ref, value in chosen.items()}
        for name, data in gc16.sync_parameters(updated, texts).items():
            kept[name] = replace(kept[name], data=data)
    return kept
