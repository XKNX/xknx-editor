import datetime
import functools
from collections.abc import (
    Mapping,
)
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.concurrency import (
    revision_cached,
    revision_cached_by_args,
)
from xknxeditor.app.device import (
    Device,
    device_label,
)
from xknxeditor.app.messages import S as APP_S
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.settings import config_dir

if TYPE_CHECKING:
    from xknxeditor.app.programming_mdt import FirmwareReadTarget, SymbolReadTarget
    from xknxeditor.vendor.mdt import DcaProfile
    from xknxeditor.vendor.mdt.firmware import FirmwareCatalog, FirmwareInfo
    from xknxeditor.vendor.mdt.layout import Layout


class MdtMixin(Declared):
    @staticmethod
    def has_mdt_firmware(device: Device) -> bool:
        return device.app is not None and device.app.manufacturer_id == "M-0083"

    def prepare_mdt_firmware_read(self, node_id: int) -> "FirmwareReadTarget":
        from xknxeditor.app.programming_mdt import FirmwareReadTarget

        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None or not self.has_mdt_firmware(device):
            raise ValueError(S.MDT_FIRMWARE_NOT_MDT)
        assert device.app is not None
        target = FirmwareReadTarget(
            self.generation,
            node_id,
            device.individual_address or "",
            device.app.id,
            device.order_number,
        )
        stored = self._mdt_firmware_reads.get(node_id)
        if stored is not None and stored[0] != target:
            del self._mdt_firmware_reads[node_id]
        return target

    def apply_mdt_firmware_read(
        self, target: "FirmwareReadTarget", info: "FirmwareInfo"
    ) -> dict[str, Any]:
        """Keep a session readout without changing configuration or history."""
        if self.prepare_mdt_firmware_read(target.node_id) != target:
            raise ValueError(S.MDT_FIRMWARE_DEVICE_CHANGED)
        self._mdt_firmware_reads[target.node_id] = (
            target,
            info,
            datetime.datetime.now(datetime.UTC).isoformat(),
        )
        return self.mdt_firmware(target.node_id)

    def mdt_firmware_catalog(self) -> "FirmwareCatalog":
        return self._mdt_firmware_catalog()[0]

    @revision_cached
    def _mdt_firmware_catalog(self) -> "tuple[FirmwareCatalog, bool]":
        """The project's catalog, else the editor's own; and whether the project's is damaged."""
        from xknxeditor.vendor.mdt.firmware import bundled_catalog, load_catalog

        data = (
            self._svc.project_user_file(self._pid, "MDT-Firmware-Catalog.json")
            if self._pid
            else None
        )
        if data is None:
            return bundled_catalog(), False
        try:
            return load_catalog(data), False
        except ValueError:
            return bundled_catalog(), True

    def import_mdt_firmware_catalog(self, data: bytes, source: str) -> None:
        """Store release metadata once for the project; never store firmware payloads."""
        from xknxeditor.vendor.mdt.firmware import MAX_ARCHIVE_SIZE, import_catalog

        if self._pid is None:
            raise ValueError(APP_S.STATUS_NO_PROJECT)
        if len(data) > MAX_ARCHIVE_SIZE:
            raise ValueError(S.PLUGIN_ACTION_FILE_TOO_LARGE)
        try:
            catalog = import_catalog(data, source)
        except ValueError as exc:
            self._log.info("firmware catalog not imported", error=str(exc))
            raise ValueError(S.MDT_FIRMWARE_CATALOG_INVALID) from exc
        with self._io_lock:
            self._svc.set_project_user_file(
                self._pid,
                "MDT-Firmware-Catalog.json",
                catalog.dump(),
                label=S.MDT_FIRMWARE_IMPORT,
            )
        self._bump(structural=False)

    @revision_cached_by_args
    def _mdt_firmware_releases(
        self, product: str, info: "FirmwareInfo | None"
    ) -> dict[str, Any]:
        from dataclasses import asdict

        from xknxeditor.vendor.mdt.firmware import version_key

        catalog, _ = self._mdt_firmware_catalog()
        releases = catalog.compatible_releases(product, info) if info else ()
        latest = releases[-1].version if releases else None
        if info is None or info.hardware_key is None:
            status = "hardware_identity_not_read"
        elif latest is None:
            status = "no_compatible_release"
        elif info.version is None or info.version == "0.0":
            status = "installed_version_unknown"
        elif version_key(info.version) < version_key(latest):
            status = "update_available"
        elif version_key(info.version) > version_key(latest):
            # The catalog may be older than the device's firmware.
            status = "newer_than_catalog"
        else:
            status = "up_to_date"
        return {
            "catalog_source": catalog.source,
            "catalog_latest_modified": catalog.latest_modified,
            "catalog_variants": [
                {"hardware_key": key, "releases": [asdict(r) for r in releases]}
                for key, releases in catalog.variants_for_product(product)
            ],
            "compatible_releases": [asdict(r) for r in releases],
            "latest_compatible_version": latest,
            "compatibility_status": status,
            "hardware_compatibility_verified": bool(releases),
        }

    @revision_cached_by_args
    def _mdt_names_other_product(
        self, node_id: int, product: str, info: "FirmwareInfo", _catalog: int
    ) -> bool:
        """``_catalog`` is the generation of the product catalog, for the cache."""
        catalog = self.mdt_firmware_catalog()
        if self._pid is None or not catalog.names_other_product(info, product):
            return False
        # Order numbers of the same hardware are the same product.
        ref = next(
            (r.product_ref_id for r in self._svc.devices(self._pid) if r.id == node_id),
            None,
        )
        hardware, found, _ = (ref or "").partition("_P-")
        same_hardware = [
            p.order_number
            for p in (self._catalog.get_products() if found else ())
            if p.order_number and p.product_ref_id.partition("_P-")[0] == hardware
        ]
        return catalog.names_other_product(info, product, same_hardware)

    def mdt_firmware(self, node_id: int) -> dict[str, Any]:
        """Compare read device identity and version with the project's firmware catalog."""
        from dataclasses import asdict

        from xknxeditor.vendor.mdt.firmware import reported_product

        target = self.prepare_mdt_firmware_read(node_id)
        stored = self._mdt_firmware_reads.get(node_id)
        info = stored[1] if stored is not None and stored[0] == target else None
        bootloader = info.bootloader if info else None
        return {
            "node_id": node_id,
            "address": target.address,
            "product": target.product,
            "reported_product": reported_product(info.order_info) if info else None,
            "other_product": info is not None
            and self._mdt_names_other_product(
                node_id, target.product, info, self._catalog.generation
            ),
            "installed_version": info.version if info else None,
            "read_at": stored[2] if info is not None and stored else None,
            "order_info_hex": info.order_info.hex()
            if info and info.order_info
            else None,
            "hardware_type_hex": info.hardware_type.hex()
            if info and info.hardware_type
            else None,
            "version_property_hex": info.version_property.hex()
            if info and info.version_property
            else None,
            "hardware_key": info.hardware_key.hex()
            if info and info.hardware_key
            else None,
            "bsl_info_hex": info.bsl_info.hex() if info and info.bsl_info else None,
            "bootloader": asdict(bootloader) if bootloader is not None else None,
            # Put into words here: what is cached outlives a change of the language.
            "identity_error": S.MDT_FIRMWARE_IDENTITY_PROBLEMS[info.identity_problem]
            if info and info.identity_problem
            else None,
            "catalog_error": S.MDT_FIRMWARE_CATALOG_DAMAGED
            if self._mdt_firmware_catalog()[1]
            else None,
            **self._mdt_firmware_releases(target.product, info),
        }

    @staticmethod
    def mdt_dca_profile(device: Device) -> "DcaProfile | None":
        from xknxeditor.vendor.mdt import profile_for_application

        return (
            profile_for_application(device.app.id) if device.app is not None else None
        )

    def mdt_symbols(self, node_id: int) -> dict[str, Any]:
        """Named symbol slots and the selected library, without changing the project."""
        return self._mdt_symbols(
            node_id,
            tuple(S.MDT_SYMBOL_ROLES.items()),
            tuple(S.MDT_SYMBOL_GROUPS.items()),
            S.MDT_SYMBOL,
        )

    def recover_mdt_dca(
        self, node_id: int, addin_data: Mapping[str, Mapping[str, bytes]]
    ) -> dict[int, str] | None:
        """Apply validated DCA data before the read-back object flags and links.

        The Recover service calls this inside the undo step that adds the device.
        Layouts and VisuControl blobs are already held by recovered parameters.
        """
        from xknxeditor.vendor.mdt.symbols import read_symbols, recovered_symbol_entries

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if device is None or self._pid is None:
            raise ValueError("Recovered device no longer exists")
        if addin_data and (
            profile is None
            or profile.kind != "symbols"
            or set(addin_data) != {profile.app_id}
        ):
            raise ValueError("Recovered DCA data does not match this application")
        if profile is None or profile.kind == "layout":
            return None
        if profile.kind == "symbols":
            entries = addin_data.get(profile.app_id, {})
            symbols = read_symbols(entries, profile)
            expected = recovered_symbol_entries(
                {symbol.slot: symbol.data for symbol in symbols}, profile
            )
            if dict(entries) != expected:
                raise ValueError("Invalid recovered MDT symbol data")
            self._svc.set_device_addin_data(
                self._pid, node_id, profile.app_id, expected
            )
        else:
            self.import_mdt_visucontrol(node_id, self.export_mdt_visucontrol(node_id))
            current = self.find_device_by_node_id(node_id)
            assert current is not None
            return {co.number: co.id for co in current.get_visible_com_objects()}
        self._bump(structural=False)
        return None

    def prepare_mdt_symbol_read(self, node_id: int) -> "SymbolReadTarget":
        from xknxeditor.app.programming_mdt import SymbolReadTarget

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if (
            self._pid is None
            or device is None
            or device.app is None
            or not device.individual_address
            or profile is None
            or profile.kind != "symbols"
        ):
            raise ValueError("Device has no MDT symbol configuration or address")
        return SymbolReadTarget(
            self.generation,
            node_id,
            device.individual_address,
            device.app.id,
            tuple(
                sorted(
                    self._svc.device_addin_data(
                        self._pid, node_id, profile.app_id
                    ).items()
                )
            ),
        )

    def apply_mdt_symbol_read(
        self, target: "SymbolReadTarget", symbols: Mapping[int, bytes]
    ) -> int:
        """Replace device symbols after a complete read, retaining all other configuration."""
        if reason := self.programming_conflict(target.node_id):
            raise ValueError(reason)
        from xknxeditor.vendor.mdt import profile_for_application
        from xknxeditor.vendor.mdt.symbols import recovered_symbol_entries

        with self._io_lock:
            if self.prepare_mdt_symbol_read(target.node_id) != target:
                raise ValueError(
                    "Device or symbols changed while reading; read them again"
                )
            profile = profile_for_application(target.application_id)
            assert profile is not None and self._pid is not None
            entries: dict[str, bytes | None] = dict(
                recovered_symbol_entries(symbols, profile)
            )
            entries["Lib"] = None
            self._svc.set_device_addin_data(
                self._pid,
                target.node_id,
                profile.app_id,
                entries,
                label=f"{target.address}: {S.MDT_READ_SYMBOLS}",
            )
        self._bump(structural=False)
        return len(symbols)

    @revision_cached_by_args
    def _mdt_symbols(
        self,
        node_id: int,
        role_names: tuple[tuple[str, str], ...],
        group_names: tuple[tuple[str, str], ...],
        symbol_name: str,
    ) -> dict[str, Any]:
        from xknxeditor.vendor.mdt.symbols import read_symbols

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        entries = self._svc.device_addin_data(self._pid, node_id, profile.app_id)
        symbols = read_symbols(entries, profile)
        library_unknown = (
            profile.app_id == "M0083-A0041"
            and "Lib" not in entries
            and len(symbols) == profile.slots
        )
        library = self._mdt_symbol_library(node_id)
        names = dict(role_names)
        slot_info: list[dict[str, Any]] = []
        for slot in range(profile.slots):
            role = (
                profile.symbol_roles[slot] if slot < len(profile.symbol_roles) else None
            )
            name = f"{symbol_name} {slot + 1}"
            slot_info.append(
                {
                    "slot": slot,
                    "name": f"{name}: {names[role]}" if role else name,
                    "role": role,
                    "group": "functional" if role else "normal",
                    "editable": slot >= profile.first_custom_slot,
                }
            )
        return {
            "app_id": profile.app_id,
            "slots": profile.slots,
            "first_custom_slot": profile.first_custom_slot,
            "slot_info": slot_info,
            "groups": dict(group_names),
            "new_library": None
            if library_unknown
            else entries.get(
                "Lib",
                b"\x01"
                if device is not None and ".02" in device.order_number
                else b"\x00",
            )
            == b"\x01",
            "symbols": [
                {
                    "slot": symbol.slot,
                    "grayscale_hex": symbol.grayscale.hex(),
                    "data_hex": symbol.data.hex(),
                }
                for symbol in symbols
            ],
            "defaults": library,
            "default_libraries": [
                newer
                for newer in (
                    (False, True) if profile.app_id == "M0083-A0041" else (False,)
                )
                if len(self._mdt_symbol_library(node_id, newer)) == profile.slots
            ],
        }

    @revision_cached_by_args
    def _mdt_symbol_library(
        self, node_id: int, new_library: bool | None = None
    ) -> list[dict[str, Any]]:
        from xknxeditor.vendor.mdt.symbols import read_symbol_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if (
            self._pid is None
            or profile is None
            or profile.kind != "symbols"
            or device is None
        ):
            return []
        entries = self._svc.device_addin_data(self._pid, node_id, profile.app_id)
        if (
            profile.app_id == "M0083-A0041"
            and new_library is None
            and "Lib" not in entries
            and all(f"Symbol_{slot}_data" in entries for slot in range(profile.slots))
        ):
            return []
        second = ".02" in device.order_number
        newer = (
            entries.get("Lib", bytes([second])) == b"\x01"
            if new_library is None
            else new_library
        )
        for filename in (f"{profile.app_id}.etsapp", f"{profile.app_id}-symbols.zip"):
            archive = self._svc.project_user_file(self._pid, filename)
            if archive is None:
                continue
            try:
                if filename.endswith("-symbols.zip"):
                    from xknxeditor.vendor.mdt.symbol_resources import (
                        prepare_default_library,
                    )

                    assert device.app is not None
                    archive = prepare_default_library(archive, device.app.id)
                symbols = read_symbol_library(
                    archive,
                    profile,
                    new_library=newer,
                    second_generation=second,
                )
            except ValueError:
                continue
            return [
                {
                    "slot": s.slot,
                    "grayscale_hex": s.grayscale.hex(),
                    "data_hex": s.data.hex(),
                }
                for s in symbols
            ]
        return []

    def import_mdt_default_library(self, node_id: int, archive: bytes) -> None:
        """Attach validated standard pixels once for matching devices, retaining all overrides."""
        from xknxeditor.vendor.mdt.symbol_resources import prepare_default_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or device is None or device.app is None:
            raise ValueError("Device has no MDT symbol configuration")
        resources = prepare_default_library(archive, device.app.id)
        with self._io_lock:
            self._svc.set_project_user_file(
                self._pid,
                f"{profile.app_id}-symbols.zip",
                resources,
                label=S.MDT_ADD_DEFAULT_LIBRARY,
            )
        self._bump(structural=False)

    def restore_mdt_symbol(self, node_id: int, slot: int) -> None:
        symbol = next(
            (s for s in self._mdt_symbol_library(node_id) if s["slot"] == slot), None
        )
        if symbol is None:
            raise ValueError(
                "The default symbol library is not available in this project"
            )
        self.set_mdt_symbol(node_id, slot, symbol["grayscale_hex"])

    def set_mdt_symbol(
        self, node_id: int, slot: int, grayscale_hex: str | None
    ) -> None:
        """Set a custom symbol, or remove its override; one undo step."""
        if self._edit_blocked(node_id):
            return
        from xknxeditor.vendor.mdt.symbols import Symbol

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        if (
            type(slot) is not int
            or not profile.first_custom_slot <= slot < profile.slots
        ):
            raise ValueError("Symbol slot is outside this device's library")
        assert device is not None
        entries: dict[str, bytes | None] = {
            f"Symbol_{slot}_bmp": None,
            f"Symbol_{slot}_data": None,
        }
        if grayscale_hex is not None:
            entries.update(Symbol(slot, bytes.fromhex(grayscale_hex)).entries(profile))
        self._svc.set_device_addin_data(
            self._pid,
            node_id,
            profile.app_id,
            entries,
            label=f"{device_label(device)}: {S.MDT_SYMBOL} {slot + 1}",
        )
        self._bump(structural=False)

    def set_mdt_symbol_library(self, node_id: int, new_library: bool) -> None:
        if self._edit_blocked(node_id):
            return
        if type(new_library) is not bool:
            raise ValueError("Symbol library selection must be a boolean")
        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.app_id != "M0083-A0041":
            raise ValueError("Device has no selectable MDT symbol library")
        self._svc.set_device_addin_data(
            self._pid, node_id, profile.app_id, {"Lib": bytes([new_library])}
        )
        self._bump(structural=False)

    def mdt_symbol_payload(
        self, node_id: int, *, include_defaults: bool = False
    ) -> dict[int, bytes]:
        """Resolve and validate the exact symbols for a queued bus operation."""
        view = self.mdt_symbols(node_id)
        entries = (
            [*view["defaults"], *view["symbols"]]
            if include_defaults
            else view["symbols"]
        )
        symbols = {s["slot"]: bytes.fromhex(s["data_hex"]) for s in entries}
        if include_defaults and set(symbols) != set(range(view["slots"])):
            raise ValueError(
                "The complete default symbol library is not attached to this project"
            )
        if not symbols:
            raise ValueError("No custom symbols to transfer")
        return symbols

    def load_mdt_default_symbols(
        self, node_id: int, *, new_library: bool = False
    ) -> None:
        """Select a complete default library and remove custom overrides in one undo step."""
        if self._edit_blocked(node_id):
            return
        if type(new_library) is not bool:
            raise ValueError("Symbol library selection must be a boolean")
        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        if new_library and profile.app_id != "M0083-A0041":
            raise ValueError("Device has only one default symbol library")
        if len(self._mdt_symbol_library(node_id, new_library)) != profile.slots:
            raise ValueError(
                "The complete default symbol library is not attached to this project"
            )
        entries: dict[str, bytes | None] = {
            f"Symbol_{slot}_{suffix}": None
            for slot in range(profile.slots)
            for suffix in ("bmp", "data")
        }
        if profile.app_id == "M0083-A0041":
            entries["Lib"] = bytes([new_library])
        assert device is not None
        self._svc.set_device_addin_data(
            self._pid,
            node_id,
            profile.app_id,
            entries,
            label=f"{device_label(device)}: {S.MDT_LOAD_DEFAULTS}",
        )
        self._bump(structural=False)

    def import_mdt_symbol_library(
        self, node_id: int, archive: bytes, *, invert: bool = False
    ) -> None:
        """Replace all editable symbols from a complete ZIP library in one undo step."""
        if self._edit_blocked(node_id):
            return
        from xknxeditor.vendor.mdt.symbols import import_symbol_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        symbols = import_symbol_library(archive, profile, invert=invert)
        entries = {
            key: value for s in symbols for key, value in s.entries(profile).items()
        }
        assert device is not None
        self._svc.set_device_addin_data(
            self._pid,
            node_id,
            profile.app_id,
            entries,
            label=f"{device_label(device)}: {S.MDT_IMPORT_LIBRARY}",
        )
        self._bump(structural=False)

    def export_mdt_symbol_library(self, node_id: int) -> bytes:
        """Export every editable effective symbol as a numbered BMP in a ZIP archive."""
        from xknxeditor.vendor.mdt.symbols import export_symbol_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if profile is None:
            raise ValueError("Device has no MDT symbol configuration")
        view = self.mdt_symbols(node_id)
        symbols = {
            s["slot"]: bytes.fromhex(s["data_hex"])
            for s in (*view["defaults"], *view["symbols"])
        }
        return export_symbol_library(symbols, profile)

    def _mdt_layout(self, node_id: int) -> "tuple[Device, Layout]":
        from xknxeditor.vendor.mdt.layout import Layout

        device = self.find_device_by_node_id(node_id)
        if device is None or self.mdt_dca_profile(device) is None:
            raise ValueError("Device has no MDT layout configuration")
        profile = self.mdt_dca_profile(device)
        assert profile is not None
        if profile.kind != "layout" or device.dynamic_ui is None:
            raise ValueError("Device has no MDT layout configuration")
        return device, Layout(
            {
                ref: device.get_param_value(ref)
                for ref in device.dynamic_ui.parameter_ref_ids()
            }
        )

    @staticmethod
    def _mdt_layout_functions(
        layout: "Layout",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        import re

        functions: dict[int, str] = {}
        status_functions: dict[int, str] = {}
        for ref, value in layout.values.items():
            match = re.search(r"MD-2_M-(\d+)_MI-(\d+)_P-1_R-\d+$", ref)
            if match:
                module, instance = map(int, match.groups())
                number = instance if module == 2 else (module - 5) * 8 + instance
                functions.setdefault(number, str(value or ""))
            status_match = re.search(r"MD-1_M-\d+_MI-(\d+)_P-7_R-\d+$", ref)
            if status_match:
                status_functions[int(status_match[1])] = str(value or "")
        return (
            [
                {"number": key, "name": value}
                for key, value in sorted(functions.items())
            ],
            [
                {"number": n, "name": name}
                for n, name in sorted(status_functions.items())
            ],
        )

    @revision_cached_by_args
    def mdt_layout(self, node_id: int) -> dict[str, Any]:
        """Read page layouts and function choices from the current parameter state."""
        from dataclasses import asdict

        _device, layout = self._mdt_layout(node_id)
        orientation = layout.orientation
        functions, status_functions = self._mdt_layout_functions(layout)
        return {
            "orientation": orientation,
            "width": 720,
            "height": layout.height,
            "status_functions": status_functions,
            "pages": [asdict(page) for page in layout.pages(orientation)],
            "functions": functions,
        }

    def set_mdt_layout(
        self,
        node_id: int,
        page_number: int,
        name: str,
        orientation: str,
        tiles: list[dict[str, int]],
    ) -> None:
        if self._edit_blocked(node_id):
            return
        from xknxeditor.vendor.mdt.layout import Page, Tile

        if type(page_number) is not int:
            raise ValueError("Page number must be an integer")
        if type(name) is not str:
            raise ValueError("Page name must be a string")
        if orientation not in ("V", "H"):
            raise ValueError("Orientation must be V or H")
        raw_tiles = cast(object, tiles)
        if not isinstance(raw_tiles, (list, tuple)):
            raise ValueError("Tiles must be a list of tile objects")
        parsed_tiles: list[Tile] = []
        for raw_tile in cast(list[object] | tuple[object, ...], raw_tiles):
            if not isinstance(raw_tile, dict):
                raise ValueError("Each tile must be an object")
            tile = cast(dict[str, Any], raw_tile)
            try:
                parsed_tiles.append(Tile(**tile))
            except TypeError as exc:
                raise ValueError(f"Invalid tile fields: {exc}") from exc
        device, layout = self._mdt_layout(node_id)
        page = Page(page_number, name, orientation, tuple(parsed_tiles))
        changes = layout.changes(page)
        functions, status_functions = self._mdt_layout_functions(layout)
        choices = status_functions if page_number <= 0 else functions
        available = {0, *(f["number"] for f in choices)}
        if any(tile.function not in available for tile in page.tiles):
            raise ValueError(
                "Tile function is not available in this device configuration"
            )
        self.edit_params(
            device,
            list(changes.items()),
            mode="transfer",
            label=f"{device_label(device)}: {name or page_number}",
        )

    def _mdt_visucontrol_device(self, node_id: int) -> Device:
        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device else None
        if self._pid is None or profile is None or profile.kind != "visucontrol":
            raise ValueError("Device has no MDT VisuControl configuration")
        assert device is not None
        return device

    def export_mdt_visucontrol(self, node_id: int) -> bytes:
        import base64

        from xknxeditor.vendor.mdt.visucontrol import create_configuration

        device = self._mdt_visucontrol_device(node_id)
        assert device.app is not None
        blobs = tuple(
            base64.b64decode(
                device.get_param_value(f"{device.app.id}_P-{n}_R-{n}") or "",
                validate=True,
            )
            for n in (2, 3, 4)
        )
        return create_configuration(
            (blobs[0], blobs[1], blobs[2]),
            self.device_binary_data(device, "FunctionTexts") or b"",
            {
                "name": device.name,
                "address": device.individual_address,
                "project": "",
                "location": "",
                "rooms": [],
            },
        ).write()

    def import_mdt_visucontrol(self, node_id: int, data: bytes) -> list[dict[str, Any]]:
        if self._edit_blocked(node_id):
            return []
        import base64
        import re

        from xknx.dpt.dpt import DPTBase
        from xknx.dpt.payload import DPTBinary
        from xknx.telegram import GroupAddress

        from xknxeditor.app.languages import product_language
        from xknxeditor.download import build_image
        from xknxeditor.download.errors import ImageError
        from xknxeditor.vendor.mdt.visucontrol import Configuration

        config = Configuration.read(data)
        device = self._mdt_visucontrol_device(node_id)
        assert device.app is not None and self._pid is not None
        app_id = device.app.id
        objects = config.objects((product_language() or "en").split("-")[0])
        sizes = self._mdt_datapoint_sizes()
        rows = {co.id: co for co in self._svc.devices(self._pid) if co.id == node_id}
        row = rows[node_id]
        parameters = {p.ref_id: p.value for p in row.parameters}
        assert device.dynamic_ui is not None
        for ref in device.dynamic_ui.parameter_ref_ids():
            match = re.search(r"_P-(\d+)_R-\d+$", ref)
            if match and int(match[1]) >= 16:
                parameters[ref] = "0"
        parameters[f"{app_id}_P-1_R-1"] = str(config.version)
        for number, blob in enumerate(config.parts[1:4], 2):
            if blob:
                parameters[f"{app_id}_P-{number}_R-{number}"] = base64.b64encode(
                    blob
                ).decode("ascii")
        for obj in objects:
            size = sizes.get(obj.dpt)
            if size is None:
                transcoder = DPTBase.parse_transcoder(f"DPT-{obj.dpt}")
                if transcoder is None:
                    raise ValueError(f"Unsupported data point type: {obj.dpt}")
                size = transcoder.payload_length * (
                    1 if transcoder.payload_type is DPTBinary else 8
                )
            for p, value in (
                (2 * obj.number + 14, size),
                (2 * obj.number + 15, obj.dpt),
            ):
                ref = f"{app_id}_P-{p}_R-{p}"
                if not device.dynamic_ui.has_parameter(ref):
                    raise ValueError(
                        f"Communication object {obj.number} is outside the product capacity"
                    )
                parameters[ref] = str(value)
        probe = self._initial_device(device.name, device.app, list(parameters.items()))
        probe.individual_address = device.individual_address
        assert probe.dynamic_ui is not None
        try:
            image = build_image(device.app, ui=probe.dynamic_ui)
        except ImageError as exc:
            # Its text quotes the whole part.
            raise ValueError("Configuration does not fit the product image") from exc
        static = device.app.program.static
        assert static is not None and static.code is not None
        memory = {
            segment.id: block.memory.data
            for segment in static.code.relative_segment
            for block in image.application_segments
            if block.object_index == segment.load_state_machine
            and block.memory.address == segment.offset
        }
        decoded = probe.dynamic_ui.decode_memory_parameters(memory)
        for n, blob in enumerate(config.parts[1:4], 2):
            if blob and decoded.get(f"{app_id}_P-{n}") != base64.b64encode(blob).decode(
                "ascii"
            ):
                raise ValueError(
                    f"Configuration part {n - 1} does not fit the product image"
                )
        targets: list[dict[str, Any]] = []
        old = {co.number: co for co in device.get_visible_com_objects()}
        new = {co.number: co for co in probe.get_visible_com_objects()}
        kept: set[int] = set()
        flags = {
            "C": "communication",
            "T": "transmit",
            "U": "update",
            "R": "read",
            "W": "write",
            "I": "read_on_init",
        }
        for obj in objects:
            co = new.get(obj.number)
            if co is None:
                raise ValueError(
                    f"The product cannot activate communication object {obj.number}"
                )
            previous = old.get(obj.number)
            compatible = (
                previous is not None
                and previous.object_size == co.object_size
                and previous.dpt.major in (0, obj.dpt)
                and (
                    obj.subtype is None
                    or not previous.dpt.has_subtype
                    or previous.dpt.minor == obj.subtype
                )
            )
            source_id = previous.db_id if compatible and previous is not None else None
            if source_id is not None:
                kept.add(source_id)
            token = (
                f"DPST-{obj.dpt}-{obj.subtype}"
                if obj.subtype is not None
                else f"DPT-{obj.dpt}"
            )
            fields: dict[str, Any] = {
                "ref_id": co.id,
                "instance_ref_id": "",
                "channel_id": None,
                "text_override": obj.name,
                "function_text_override": obj.function_text,
                "datapoint_type_override": token,
            }
            for flag, name in flags.items():
                fields[name + "_flag"] = fields[name + "_flag_override"] = (
                    flag in obj.flags
                )
            targets.append({"source_id": source_id, "fields": fields})
        lost = [
            {
                "com_object_ref_id": co.ref_id,
                "group_address_id": link.group_address_id,
                "address": str(GroupAddress(link.group_address.address)),
            }
            for co in row.com_objects
            if co.id not in kept
            for link in co.links
        ]
        step = functools.partial(
            self._svc.configure_native_device,
            self._pid,
            node_id,
            "FunctionTexts",
            config.function_texts,
            parameters,
            targets,
            label=f"{device_label(device)}: VisuControl",
        )
        if self._step_blocked(step):
            return []
        step()
        self._refresh_device(node_id)
        self._bump(structural=False)
        current = self.find_device_by_node_id(node_id)
        if current is not None:
            current.last_lost_links = lost
        return lost

    @revision_cached
    def _mdt_datapoint_sizes(self) -> dict[int, int]:
        from xknxeditor.prod import parse_master_xml
        from xknxeditor.proj import master_cache_path

        if self._pid is None:
            return {}
        data = self._svc.project(self._pid).knx_master_xml
        if data is None:
            path = master_cache_path(config_dir(), "23")
            if path.is_file():
                data = path.read_bytes()
        if data is None:
            return {}
        master = parse_master_xml(data).raw
        if master is None or master.datapoint_types is None:
            return {}
        return {
            dpt.number: dpt.size_in_bit for dpt in master.datapoint_types.datapoint_type
        }
