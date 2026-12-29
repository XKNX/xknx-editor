"""Siemens Generic Plug-in settings and comparison candidates for the open project."""

from __future__ import annotations

import zipfile
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.device import Device, address_order, device_label
from xknxeditor.app.languages import product_language
from xknxeditor.app.memory_read import MemoryReadResult
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.prod.baggage import Baggages
from xknxeditor.prod.errors import ArchiveError
from xknxeditor.vendor.siemens_generic import (
    GenericView,
    Sources,
    is_xml_baggage,
)
from xknxeditor.vendor.siemens_generic import (
    find_sources as find_generic_sources,
)
from xknxeditor.vendor.siemens_generic import (
    read_view as read_generic_view,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import PluginAPI


class GenericPluginViews:
    def __init__(self, api: PluginAPI) -> None:
        self._api = api
        self._baggages: dict[tuple[str, str], Baggages] = {}
        self._generic_sources: dict[tuple[int, str, tuple[str, ...]], Sources] = {}
        self._generic_views: dict[
            tuple[int, bool], tuple[Device, MemoryReadResult | None, GenericView | None]
        ] = {}
        self._generic_candidates: dict[int, list[Device]] = {}
        self._generic_cache_stamp: tuple[int, int, int, str, int] | None = None
        api.project.subscribe("closing", self._release_project)

    def memory_result(self, device: Device) -> MemoryReadResult | None:
        operations = self._api.operations
        return operations.generic_plugin_memory_result(device) if operations else None

    def view(self, device: Device, show_unfitted: bool = False) -> GenericView | None:
        """Cached settings and memory comparison, including unrecognised configurations."""
        language = self._sync_generic_cache()
        memory = self.memory_result(device)
        key = (device.node_id, show_unfitted)
        cached = self._generic_views.get(key)
        if cached is not None and cached[0] is device and cached[1] is memory:
            return cached[2]
        view = self._build_view(device, show_unfitted, language, memory)
        self._generic_views[key] = (device, memory, view)
        return view

    def _release_project(self) -> None:
        """Free what was kept of the project that closes: its devices, with their applications,
        and the help and pictures of its products."""
        self._generic_sources.clear()
        self._generic_views.clear()
        self._generic_candidates.clear()
        self._baggages.clear()

    def _sync_generic_cache(self) -> str:
        language = product_language()
        stamp = (
            self._api.project.generation,
            self._api.project.revision,
            self._api.catalog.generation,
            language,
            self._api.operations.generic_memory_revision if self._api.operations else 0,
        )
        if stamp != self._generic_cache_stamp:
            previous = self._generic_cache_stamp
            if previous is None or (stamp[0], stamp[2]) != (previous[0], previous[2]):
                self._generic_sources.clear()
            self._generic_cache_stamp = stamp
            self._generic_views.clear()
            self._generic_candidates.clear()
        return language

    def _build_view(
        self,
        device: Device,
        show_unfitted: bool,
        language: str,
        memory: MemoryReadResult | None,
    ) -> GenericView | None:
        if device.app is None:
            return None
        static = getattr(device.app.program, "static", None)
        extension = getattr(static, "extension", None)
        # Every baggage: the XML ones hold the description, the plug-in's setup names its
        # version.
        baggage_ids: list[str] = []
        for b in cast("list[Any]", getattr(extension, "baggage", None) or []):
            ref_id = str(getattr(b, "ref_id", None) or "")
            if ref_id:
                baggage_ids.append(ref_id)
        blobs: list[bytes] = []
        for entry in cast("list[Any]", getattr(device, "binary_data", None) or []):
            data = getattr(entry, "data", None)
            if data:
                blobs.append(bytes(cast("bytes", data)))
        if not any(is_xml_baggage(i) for i in baggage_ids) or not blobs:
            return None
        if memory is not None:
            blobs = [
                bytes(entry.data)
                for entry in device.binary_data
                if entry.name == "BLOB_STRING"
            ]
            if len(blobs) != 1:
                return None
        sources = self._sources_for(device, baggage_ids)
        view: GenericView | None = None
        if sources is not None:
            info = self._api.project.get_device_info(device.node_id)
            order = str(getattr(info, "order_number", "") or "") if info else ""
            globals_ = {"DeviceOrderNumber": order} if order else {}
            for blob in blobs:
                try:
                    view = read_generic_view(
                        sources, blob, language, globals_, show_unfitted
                    )
                    if view is not None and memory is not None:
                        from xknxeditor.vendor.siemens_generic import (
                            build_view,
                            parse_settings,
                            pick_language,
                        )
                        from xknxeditor.vendor.siemens_generic.recover import (
                            memory_location,
                            stored_image,
                        )

                        settings = parse_settings(blob)
                        assert settings is not None
                        location = memory_location(sources.description)
                        if (
                            memory.request.address,
                            memory.request.object_index is not None,
                        ) != (location.address, location.relative):
                            raise ValueError(
                                "Device memory no longer matches this layout"
                            )
                        view = build_view(
                            sources.description,
                            replace(
                                settings,
                                memory_image=stored_image(
                                    sources.description, memory.data
                                ),
                                memory_mask=None,
                                last_download="",
                            ),
                            pick_language(sources.translations, language),
                            globals_,
                            show_unfitted,
                        )
                except Exception as exc:  # a damaged blob must not break the tab bar
                    self._tell(
                        "generic plug-in settings unreadable",
                        S.PLUGIN_SETTINGS_UNREADABLE.format(
                            device=device_label(device)
                        ),
                        error=str(exc),
                    )
                    view = None
                if view is not None:
                    break
        return view

    def candidates(self, device: Device) -> list[Device]:
        """The other devices of the project with the same application as ``device`` whose
        Generic Plug-in settings can be shown, in address order: the devices its settings can be
        compared with."""
        self._sync_generic_cache()
        cached = self._generic_candidates.get(device.node_id)
        if cached is not None:
            return cached
        if device.app is None:
            self._generic_candidates[device.node_id] = []
            return []
        app_id = device.app.id
        out = [
            other
            for other in self._api.project.devices
            if other.node_id != device.node_id
            and other.app is not None
            and other.app.id == app_id
            and self.view(other) is not None
        ]
        candidates = sorted(out, key=lambda d: address_order(d.individual_address))
        self._generic_candidates[device.node_id] = candidates
        return candidates

    def _sources_for(self, device: Device, baggage_ids: list[str]) -> Sources | None:
        if device.plugin_baggage is not None:
            key = (
                id(device.plugin_baggage),
                device.app.id if device.app else "",
                tuple(baggage_ids),
            )
            if key not in self._generic_sources:
                found = find_generic_sources(baggage_ids, device.plugin_baggage)
                if found is not None:
                    self._generic_sources[key] = found
            return self._generic_sources.get(key)
        baggages = self.device_baggages(device)
        app_id = device.app.id if device.app is not None else ""
        key = (id(baggages), app_id, tuple(baggage_ids))
        if key in self._generic_sources and baggages is not None:
            return self._generic_sources[key]
        sources = find_generic_sources(baggage_ids, baggages.file) if baggages else None
        if sources is not None:
            self._generic_sources[key] = sources
        return sources

    def device_baggages(self, device: Device) -> Baggages | None:
        info = self._api.project.get_device_info(device.node_id)
        if info is None or info.hardware2program_ref_id is None:
            return None
        source = self._api.catalog.get_program_source(info.hardware2program_ref_id)
        if source is None:
            return None
        baggages = self._baggages.get(source)
        if baggages is None:
            try:
                baggages = Baggages.from_archive(*source)
            except (OSError, ArchiveError, zipfile.BadZipFile) as exc:
                self._tell(
                    "help unavailable",
                    S.PRODUCT_HELP_UNAVAILABLE.format(device=device_label(device)),
                    source=source[0],
                    error=str(exc),
                )
                baggages = Baggages({})
            self._baggages[source] = baggages
        return baggages

    def _tell(self, event: str, reason: str, **fields: Any) -> None:
        """Log ``event`` and tell the user ``reason`` instead of the technical entry."""
        self._api.log.warning(event, plugin="project", **fields, told=reason)
        self._api.tell_refused(reason)
