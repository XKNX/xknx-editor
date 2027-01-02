"""The data of manufacturers' tools an update of the application keeps, besides that of the DALI
gateways in :mod:`.dali_data` and the navigation data of a SmartTouch panel.

A tool belongs here only when its data also fits another version of the application. That of the
others is bound to the version, so an update removes it and names it as lost: the PowerTool and
the RCP panels name the product of one version, and of the Gira SmartSensor only one version is
known."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.service_mixins.carel import is_carel
from xknxeditor.app.plugins.project.service_mixins.griesser_jax import is_griesser_jax
from xknxeditor.vendor.carel.blob import BLOB_NAME as CAREL
from xknxeditor.vendor.griesser import jax
from xknxeditor.vendor.mdt import profile_for_application

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.proj.core.service import AddinDataEntry, BinaryDataEntry

# What the readers of the plug-in mappings show: the devices found on the lines of the Siemens
# DALI gateways, and the display of a triton, which is the editor's own format.
_SHOWN_BY = {
    "BLOB_PARA": "siemens_dali",
    "Dali2DcaBinaryData": "siemens_dali2",
    "TritonLcd-Config": "triton_lcd",
}
_GENERIC_PLUGIN = "BLOB_STRING"


def tool_data_kept(
    old: Device,
    updated: Device,
    entries: Iterable[BinaryDataEntry],
    baggage: Callable[[str], bytes | None] | None,
) -> dict[str, BinaryDataEntry]:
    """The data among ``entries`` (those of ``old``) that also fits ``updated``, the same device
    with another version of its application, by name. It stays as it is, but for a reference to
    data of the old application and, for the Siemens Generic Plug-in, the record of the last
    download, which holds the memory of the old version. ``baggage`` reads the files of the new
    product by their id, which tell whether the settings of that plug-in fit."""
    from xknxeditor.vendor.siemens_generic.configuration import for_another_device

    kept: dict[str, BinaryDataEntry] = {}
    for entry in entries:
        if entry.data and _fits(entry, old, updated, baggage):
            data = entry.data
            if entry.name == _GENERIC_PLUGIN:
                data = for_another_device(data)
            kept[entry.name] = replace(entry, data=data, ref_id="")
    return kept


def symbols_kept(
    old: Device, updated: Device, entries: Iterable[AddinDataEntry]
) -> list[AddinDataEntry]:
    """The symbols of an MDT display and the chosen library among ``entries`` (those of ``old``),
    when ``updated``, the same device with another version of its application, stores symbols in
    the same way. They stay as they are."""
    if old.app is None or updated.app is None:
        return []
    profile = profile_for_application(updated.app.id)
    if (
        profile is None
        or profile.kind != "symbols"
        or profile_for_application(old.app.id) != profile
    ):
        return []
    return [entry for entry in entries if entry.app_id == profile.app_id]


def _fits(
    entry: BinaryDataEntry,
    old: Device,
    updated: Device,
    baggage: Callable[[str], bytes | None] | None,
) -> bool:
    if entry.name in _SHOWN_BY:
        reader = _SHOWN_BY[entry.name]
        return _reader(old) == _reader(updated) == reader
    if entry.name == CAREL:
        # The variables of the imported file, which the datapoints are chosen from.
        return is_carel(old) and is_carel(updated)
    if entry.name in (jax.CONFIG_STORE, jax.CHANGE_STORE):
        # The tab tells when the parameters do not hold the configuration.
        return is_griesser_jax(old) and is_griesser_jax(updated)
    if entry.name == _GENERIC_PLUGIN:
        return _generic_settings_fit(entry, old, updated, baggage)
    return False


def _reader(device: Device) -> str:
    from xknxeditor.app.plugin_params import mapping_for

    mapping = mapping_for(device.app.id if device.app is not None else None)
    return mapping.blob_reader if mapping is not None else ""


def _generic_settings_fit(
    entry: BinaryDataEntry,
    old: Device,
    updated: Device,
    baggage: Callable[[str], bytes | None] | None,
) -> bool:
    """Whether the Siemens Generic Plug-in takes the settings in the new version and gives the
    device the same group objects, which hold its links."""
    from xknxeditor.app.plugin_providers import siemens_generic

    if old.app is None or updated.app is None:
        return False
    product = replace(
        updated,
        plugin_baggage=baggage,
        order_number=old.order_number,
        binary_data=[entry],
    )
    try:
        before = siemens_generic.PROVIDER.read(old)
        after = siemens_generic.PROVIDER.read(product)
    except ValueError:
        return False
    old_id, new_id = old.app.id, updated.app.id
    return [
        (o.reference.replace(old_id, new_id), o.size, o.flags) for o in before.objects
    ] == [(o.reference, o.size, o.flags) for o in after.objects]
