from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from editor_gui import file_dialogs
from editor_gui.plugins.catalog.ui import CatalogPanel
from editor_gui.plugins.catalog.ui.alternative import AlternativeCatalogPanel
from xknxeditor.app.kept_products import kept_products_text
from xknxeditor.app.plugins.base import Logger, PanelDefinition, PluginAPI
from xknxeditor.app.plugins.catalog.export import ExportRefused, export_products
from xknxeditor.app.plugins.catalog.messages import S
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogError,
)
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.service import AddedDevices, DeviceProduct
from xknxeditor.app.settings_model import Setting
from xknxeditor.prod.errors import ParseError
from xknxeditor.proj.core.medium import MediumError
from xknxeditor.proj.core.space_rules import holds_devices
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogItem
    from xknxeditor.catalog import DifferingProgram, ProductSummary
    from xknxeditor.prod import Application


def _still_there(chosen: int | None, choices: list[tuple[int, str]]) -> int | None:
    """``chosen``, or None when it is not one of the ``choices`` (id, text) any more."""
    return chosen if any(chosen == one for one, _text in choices) else None


def address_ranges(addresses: Iterable[str | None]) -> str:
    """Individual addresses for the user, in their order, consecutive ones of a line as a range:
    "1.1.3-1.1.5, 1.1.9"."""
    runs: list[list[tuple[str, int]]] = []
    for address in filter(None, addresses):
        line, _, number = address.rpartition(".")
        place = (line, int(number))
        if runs and runs[-1][-1] == (line, place[1] - 1):
            runs[-1].append(place)
        else:
            runs.append([place])
    ends = ([run[0], run[-1]] if len(run) > 1 else run for run in runs)
    return ", ".join("-".join(f"{line}.{n}" for line, n in run) for run in ends)


def _of_program(item_id: str, program: str) -> bool:
    """Whether the online product ``item_id`` is one of the hardware program ``program``: a
    longer program id that starts the same is another one."""
    return bool(program) and (item_id == program or item_id.startswith(f"{program}_"))


def _plain(order_number: str | None) -> str:
    """An order number without its spaces, in one case."""
    return "".join((order_number or "").split()).casefold()


class CatalogPlugin:
    name = "catalog"

    def __init__(self, api: PluginAPI) -> None:
        self._api = api
        self._log = Logger(api.log, "catalog")
        self._panel = CatalogPanel(
            get_products=api.catalog.get_products,
            on_select=self._add_to_chosen_line,
            get_spaces=self._space_options,
            get_online_manufacturers=api.catalog.online_manufacturers,
            on_online_refresh=self._refresh_online,
            fetch_online_items=self._fetch_online_items,
            download_online_item=self._download_online_item,
            get_missing_app_count=self._missing_app_count,
            fetch_missing_apps=self._fetch_missing_apps,
            build_online_index=self._build_online_index,
            get_online_index_status=api.catalog.online_index_status,
            search_online_products=api.catalog.search_online_products,
            online_filters=api.catalog.online_filters,
            find_local_product=self._local_product_of,
            can_add_to_project=lambda: api.project.is_open,
            can_add_now=lambda: (
                api.can_run_background is None or api.can_run_background()
            ),
            catalog_lock=api.catalog.io_lock,
            plan_delete_product=self._plan_delete_product,
            delete_product=self._delete_product,
            export_product=self._export_product,
            get_lines=lambda: (
                api.project.segment_choices() if api.project.is_open else []
            ),
            get_line=lambda: api.project.device_target[0],
            set_line=self._set_line,
            on_add_to_line=lambda product, segment, space: self._on_select(
                product, space, segment
            ),
            on_add_several=self._add_several,
            tell_refused=api.tell_refused,
            get_space=lambda: api.project.device_target[1],
            set_space=self._set_space,
            get_session=lambda: api.project.download_generation,
        )
        self._alternative = AlternativeCatalogPanel(
            api.catalog.alternative,
            self._import_alternative,
            request_password=api.request_vd_password,
        )
        self._panel.render_alternative = self._alternative.render
        self._panels = [
            PanelDefinition(
                name="catalog",
                label=S.PANEL_CATALOG,
                dock="LeftSpace",
                render=self._panel.render,
            ),
        ]

    @property
    def panel(self) -> CatalogPanel:
        """The Catalog panel, whose tabs the command palette opens."""
        return self._panel

    def _set_line(self, segment_id: int | None) -> None:
        self._api.project.device_target_segment = segment_id

    def _import_alternative(self, data: bytes) -> int:
        differing: list[DifferingProgram] = []
        added = self._api.catalog.import_alternative_product(
            data, differing=differing.append
        )
        self._tell_kept(differing)
        self._api.project.refresh_catalog_resolution()
        return len(added)

    def _tell_kept(self, programs: list[DifferingProgram]) -> None:
        """Tell in the catalog window which products from a project have other product data than a
        download (see :func:`kept_products_text`, on any thread)."""
        if not programs:
            return
        text = kept_products_text(self._api.catalog.get_products(), programs)
        if text is not None:
            self._panel.tell_kept_products(text)

    def poll(self) -> None:
        """Import alternative products and add online downloads even when the tab is hidden."""
        self._alternative.poll()
        self._panel.add_downloaded()

    def stop_alternative(self) -> None:
        self._alternative.stop()

    def _set_space(self, space_id: int | None) -> None:
        self._api.project.device_target_space = space_id

    def _notify(self, text: str) -> None:
        if self._api.notify is not None:
            self._api.notify(text)

    def _add_to_chosen_line(
        self, product: ProductSummary, space_id: int | None = None
    ) -> None:
        """Add ``product`` on the line chosen in the catalog now: another one can be chosen before
        the device is added."""
        self._on_select(product, space_id, self._api.project.device_target[0])

    def _on_select(
        self,
        product: ProductSummary,
        space_id: int | None = None,
        segment_id: int | None = None,
        count: int = 1,
        device_name: str = "",
    ) -> None:
        """Add ``product`` to the project (in the space ``space_id``), on the line (segment)
        ``segment_id``, else ("Automatic") on the space's Current Line or the first TP line
        below a main line; ``count`` devices of it, named ``device_name`` (several with a
        running number)."""
        # "Add device" needs a project to add into; without one add_device is a silent no-op, so give
        # explicit feedback instead of the button appearing to do nothing.
        if not self._api.project.is_open:
            self._log.warning(
                "cannot add device: no project open",
                product=product.product_ref_id,
                told=S.CATALOG_ADD_NEEDS_PROJECT,
            )
            self._api.tell_refused(S.CATALOG_ADD_NEEDS_PROJECT)
            return
        # Loading a large application program and building the device take seconds: behind the
        # progress dialog, not in the user interface's frames.
        session = self._api.project.download_generation
        self._in_background(
            lambda: self._load_and_add(
                product, space_id, segment_id, session, count, device_name
            ),
            count,
        )

    def _add_several(
        self,
        product: ProductSummary,
        segment_id: int | None,
        space_id: int | None,
        count: int,
        device_name: str = "",
    ) -> None:
        self._on_select(product, space_id, segment_id, count, device_name)

    def _in_background(self, work: Callable[[], None], count: int) -> None:
        """Run ``work``, which adds ``count`` devices, behind the progress dialog, or directly
        without one."""
        if self._api.run_background is not None:
            text = (
                S.ADDING_DEVICE
                if count == 1
                else S.ADDING_DEVICES(count).format(count=count)
            )
            self._api.run_background(text, work)
        else:
            work()

    def _on_main(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` (it asks the user) on the user interface's thread."""
        if self._api.main_thread is not None:
            self._api.main_thread.submit(fn)
        else:
            fn()

    def _load_and_add(
        self,
        product: ProductSummary,
        space_id: int | None,
        segment_id: int | None,
        session: int,
        count: int = 1,
        device_name: str = "",
    ) -> None:
        """Load the application program of ``product`` and add the device, or ``count`` of them
        (see _on_select), to the project of ``session``, not to one opened meanwhile."""

        def add(app: Application | None, secure: bool | None = None) -> None:
            # The lock keeps the project open while the device is added.
            with self._api.catalog.io_lock:
                if self._is_open(session):
                    self._add(
                        product,
                        app,
                        space_id,
                        segment_id,
                        secure_commissioning=secure,
                        count=count,
                        device_name=device_name,
                    )

        if product.application_id is None:
            # A product without an application program (e.g. a power supply) is a device with a
            # name and an address only.
            add(None)
            return
        app = self._api.catalog.get_application(product.application_id)
        if app is None:
            # Also None while another thread holds the catalog: asked again once it is free.
            with self._api.catalog.io_lock:
                app = self._api.catalog.get_application(product.application_id)
        if app is None:
            self._log.warning(
                "application not found",
                application_id=product.application_id,
                told=S.CATALOG_ADD_NO_APP,
            )
            self._api.tell_refused(S.CATALOG_ADD_NO_APP)
            return

        # A device that supports KNX Data Secure is commissioned securely by default, which needs
        # a project password: ask for one first; without it the device is added in the clear.
        request = self._api.request_project_password
        if (
            app.facts.is_secure_enabled
            and request is not None
            and self._api.project.project_password is None
        ):

            def ask() -> None:
                if self._is_open(session):
                    request(
                        S.CATALOG_ADD_SECURE_PASSWORD,
                        lambda: self._in_background(lambda: add(app, True), count),
                        lambda: self._in_background(lambda: add(app, False), count),
                    )

            self._on_main(ask)
            return
        add(app)

    def _is_open(self, session: int) -> bool:
        """Whether the project a device is added to is still open. Tells the user if not."""
        if self._api.project.download_generation == session:
            return True
        self._log.warning(
            "device not added: another project is open",
            told=S.CATALOG_ADD_OTHER_PROJECT,
        )
        self._api.tell_refused(S.CATALOG_ADD_OTHER_PROJECT)
        return False

    def _add(
        self,
        product: ProductSummary,
        app: Application | None,
        space_id: int | None,
        segment_id: int | None = None,
        *,
        secure_commissioning: bool | None = None,
        count: int = 1,
        device_name: str = "",
    ) -> None:
        # Without a name of its own a device shows its product's name until renamed. It
        # goes on the line given, else (added to a space) on the space's Current Line; its hardware
        # must support the line's medium. A line or a space that is gone since it was chosen is
        # none, as in the pickers.
        segment_id = _still_there(segment_id, self._api.project.segment_choices())
        space_id = _still_there(space_id, self._space_options())
        # The product's name in the product language, where its file has it.
        product_name = self._api.catalog.product_name(product)
        name = product_name or (app.name if app is not None else "")
        try:
            if count > 1:
                added = self._api.project.add_same_devices(
                    count,
                    lambda number: S.CATALOG_ADDED(number).format(
                        count=number, name=name
                    ),
                    product_ref_id=product.product_ref_id,
                    hardware2program_ref_id=product.hardware2program_ref_id,
                    app=app,
                    product=DeviceProduct.of(product, product_name),
                    name=device_name,
                    secure_commissioning=secure_commissioning,
                    space_id=space_id,
                    segment_id=segment_id,
                )
                self._tell_added(added, count, name)
                return
            device_id = self._api.project.add_device(
                product_ref_id=product.product_ref_id,
                hardware2program_ref_id=product.hardware2program_ref_id,
                name=device_name,
                app=app,
                product=DeviceProduct.of(product, product_name),
                secure_commissioning=secure_commissioning,
                space_id=space_id,
                segment_id=segment_id,
            )
        except MediumError as error:
            text = medium_error_text(error)
            self._log.warning("device not added", error=str(error), told=text)
            self._api.tell_refused(text)
            return
        except ParseError as error:
            # Product data the KNX schema does not allow (a value outside an enumeration).
            self._log.warning(
                "device not added", error=str(error), told=S.CATALOG_ADD_NO_APP
            )
            self._api.tell_refused(S.CATALOG_ADD_NO_APP)
            return
        if device_id:
            ask = self._api.ask_device_certificate
            if ask is not None and self._api.project.secure_commissioning_of(device_id):
                session = self._api.project.download_generation

                def ask_certificate() -> None:
                    # The id is another device in another project.
                    if self._api.project.download_generation == session:
                        ask(device_id)

                self._on_main(ask_certificate)
            self._log.info("device added", name=name, id=device_id)
            self._notify(
                S.CATALOG_ADD_OK.format(name=self._with_addresses(name, [device_id]))
            )

    def _with_addresses(self, name: str, node_ids: list[int]) -> str:
        """The product ``name`` with the individual addresses its new devices got: "Dimmer
        (1.1.3-1.1.5, 1.1.9)"; without the ones that have none."""
        devices = map(self._api.project.find_device_by_node_id, node_ids)
        addresses = address_ranges(d.individual_address for d in devices if d)
        return f"{name} ({addresses})" if addresses else name

    def _tell_added(self, added: AddedDevices, wanted: int, name: str) -> None:
        """One message for ``wanted`` devices: how many were added and, when it is not all of
        them, why not. Their certificates are not asked for here, one dialog after the other, but
        when each device is downloaded."""
        number = len(added.node_ids)
        shown = self._with_addresses(name, added.node_ids)
        if number == wanted:
            self._log.info("devices added", name=name, ids=added.node_ids)
            text = S.CATALOG_ADDED(number).format(count=number, name=shown)
            secure = self._api.project.secure_commissioning_of
            if self._api.ask_device_certificate is not None and any(
                secure(node_id) for node_id in added.node_ids
            ):
                text = f"{text}\n{S.CATALOG_ADD_CERTIFICATES_LATER}"
            self._notify(text)
            return
        reason = S.CATALOG_ADD_LINE_FULL if added.line_full else added.refused
        text = S.CATALOG_ADDED_SOME(wanted).format(
            added=number, count=wanted, name=shown
        )
        text = f"{text}\n{reason}".strip()
        self._log.warning(
            "not all devices added",
            name=name,
            ids=added.node_ids,
            wanted=wanted,
            error=reason,
            told=text,
        )
        self._api.tell_refused(text)

    def _plan_delete_product(self, product: ProductSummary) -> int | None:
        """Number of open-project devices that deleting ``product`` leaves unloadable, or ``None``
        when the product is not in the local catalog."""
        deletion = self._api.catalog.plan_delete_product(
            product.product_ref_id,
            product.hardware2program_ref_id,
            needed=self._api.project.product_data_in_use(),
        )
        if deletion is None:
            return None
        return self._api.project.count_devices_losing_product(deletion)

    def _delete_product(self, product: ProductSummary) -> None:
        """Delete a product from the local catalog (called on a worker thread)."""
        ref = product.product_ref_id
        try:
            # Hold the shared lock across the catalog delete and the device rebuild, so per-frame
            # reads bail instead of seeing the catalog and the project out of step.
            with self._api.catalog.io_lock:
                deletion = self._api.catalog.delete_product(
                    ref,
                    product.hardware2program_ref_id,
                    needed=self._api.project.product_data_in_use(),
                )
                if deletion is not None:
                    self._api.project.forget_deleted_product(deletion, rebuild=True)
        except Exception as exc:
            self._log.error(
                "catalog delete failed",
                product=ref,
                error=f"{type(exc).__name__}: {exc}",
            )
            return
        if deletion is None:
            self._log.warning("product not in local catalog", product=ref)
            return
        self._log.info(
            "product deleted from local catalog",
            product=ref,
            programs=len(deletion.removed_programs),
            applications=len(deletion.removed_applications),
            files=len(deletion.removed_files),
        )
        self._notify(S.DELETE_OK.format(name=product.name or ref))

    def _export_product(self, product: ProductSummary, dest: str) -> None:
        """Write the product data of a local product to ``dest`` as a ``.knxprod``."""
        from xknxeditor.prod.errors import ArchiveError

        name = product.name or product.product_ref_id
        try:
            export = export_products(
                self._api.catalog, product.hardware2program_ref_id, [product]
            )
            write_whole(dest, export.data)
        except ExportRefused as exc:
            self._log.warning(
                "knxprod export refused", product=name, error=str(exc), told=str(exc)
            )
            self._api.tell_refused(str(exc))
            return
        except (OSError, ArchiveError) as exc:
            text = S.EXPORT_KNXPROD_FAILED.format(name=name, error=str(exc))
            self._log.error(
                "knxprod export failed",
                product=name,
                error=f"{type(exc).__name__}: {exc}",
                told=text,
            )
            self._api.tell_refused(text)
            return
        file_dialogs.saved(dest)
        self._log.info("exported knxprod", product=name, dest=dest)
        self._notify(S.EXPORT_KNXPROD_OK.format(name=name))

    def _space_options(self) -> list[tuple[int, str]]:
        """Flattened (space_id, "Building / Floor / Room") pairs for the Add-device room picker,
        in tree order: the spaces that hold devices (stairways, rooms, corridors, cabinets).
        Empty when no project is open or the project has no such space."""
        if not self._api.project.is_open:
            return []
        out: list[tuple[int, str]] = []

        def walk(spaces: list[Any], trail: list[str]) -> None:
            for space in spaces:
                here = [*trail, space.name or space.space_type or "?"]
                if holds_devices(space.space_type):
                    out.append((space.id, " / ".join(here)))
                walk(space.children, here)

        walk(self._api.project.get_space_tree(), [])
        return out

    def _refresh_online(self) -> None:
        """Fetch the online manufacturer list (called on a worker thread)."""
        try:
            manufacturers = self._api.catalog.refresh_online_manufacturers()
        except OnlineCatalogError as exc:
            self._log.error("online catalog refresh failed", error=str(exc))
            raise
        self._log.info("online catalog manufacturers loaded", count=len(manufacturers))

    def _fetch_online_items(self, manufacturer_id: int) -> list[OnlineCatalogItem]:
        """Fetch a manufacturer's downloadable products (called on a worker thread)."""
        try:
            items = self._api.catalog.online_catalog_items(manufacturer_id)
        except OnlineCatalogError as exc:
            self._log.error(
                "online catalog index failed",
                manufacturer=manufacturer_id,
                error=str(exc),
            )
            raise
        self._log.info(
            "online catalog products loaded",
            manufacturer=manufacturer_id,
            count=len(items),
        )
        return items

    def _download_online_item(self, item_id: str) -> None:
        """Download a single product's ``.knxprod`` and import it (called on a worker thread)."""
        differing: list[DifferingProgram] = []
        try:
            added = self._api.catalog.download_online_products(
                [item_id], differing=differing.append
            )
        except Exception as exc:  # also a file that cannot be read
            self._log.error(
                "online product download failed", item=item_id, error=str(exc)
            )
            raise
        self._log.info("online product imported", item=item_id, added=len(added))
        self._tell_kept(differing)

    def _local_product_of(self, item_id: str) -> ProductSummary | None:
        """The local product the online product ``item_id`` was imported as; None while it is
        not in the local catalog. It is added by the normal local path (``_on_select``).

        The online item id is the product's ``hardware2program_ref_id`` and its catalog item
        ("..._HP-..._CI-<product>-<number>"). Products that share a program, such as the colours
        of a push button, are told apart by that and by their order number."""
        matches = [
            p
            for p in self._api.catalog.get_products()
            if _of_program(item_id, p.hardware2program_ref_id)
        ]
        if not matches:
            return None
        longest = max(len(p.hardware2program_ref_id) for p in matches)
        matches = [p for p in matches if len(p.hardware2program_ref_id) == longest]
        for product in matches:
            own = product.product_ref_id.rpartition("_P-")[2]
            if item_id.startswith(f"{product.hardware2program_ref_id}_CI-{own}-"):
                return product
        order = self._api.catalog.online_order_number(item_id)
        if order:
            return next(
                (p for p in matches if _plain(p.order_number) == _plain(order)), None
            )
        # Nothing tells which one it is.
        return matches[0] if len(matches) == 1 else None

    def _build_online_index(
        self,
        progress_cb: Callable[[int, int], None],
        should_cancel: Callable[[], bool],
    ) -> None:
        """Build/refresh the full online product index, logging start and result so the operation
        is visible in the Log. Called on a worker thread after the manufacturer list is fetched."""
        self._log.info("online product index build started")
        try:
            status = self._api.catalog.build_online_index(progress_cb, should_cancel)
        except OnlineCatalogError as exc:
            self._log.error("online product index build failed", error=str(exc))
            raise
        self._log.info(
            "online product index built",
            manufacturers=status.manufacturers,
            products=status.products,
        )
        if status.failed:
            self._log.warning(
                "online product index incomplete: manufacturers not fetched",
                manufacturers=status.failed,
            )

    def _missing_app_count(self) -> int:
        return len(self._api.project.missing_program_refs())

    def _fetch_missing_apps(self) -> None:
        """Download+import online-catalog products for project devices whose application is missing.

        A device's ``hardware2program_ref_id`` (``M-0002_H-…_HP-…``) is a prefix of the matching
        online catalog item id, so each missing ref maps to exactly one product. Called on a worker
        thread (network + import)."""
        refs = self._api.project.missing_program_refs()
        by_mfr: dict[int, list[str]] = {}
        for ref in refs:
            try:
                mid = int(
                    ref[2:6], 16
                )  # "M-0083_…" -> 0x0083 -> 131 (hex, not decimal)
            except ValueError:
                continue
            by_mfr.setdefault(mid, []).append(ref)
        self._log.debug(
            "fetch missing apps: resolving refs online",
            refs=len(refs),
            manufacturers=len(by_mfr),
        )
        item_ids: list[str] = []
        unreachable: OnlineCatalogError | None = None
        for mid, mrefs in by_mfr.items():
            try:
                items = self._api.catalog.online_catalog_items(mid)
            except OnlineCatalogError as exc:
                self._log.error("online index failed", manufacturer=mid, error=str(exc))
                unreachable = exc
                continue
            for ref in mrefs:
                matches = [it for it in items if _of_program(it.id, ref)]
                # Never block a download client-side: prefer a freely-downloadable match, else
                # attempt the first match anyway (gated by plugin/market). The server decides; a
                # refusal surfaces as a normal download error rather than a hidden product.
                chosen = next((it for it in matches if it.downloadable), None) or (
                    matches[0] if matches else None
                )
                if chosen is not None:
                    item_ids.append(chosen.id)
                    if not chosen.downloadable:
                        self._log.info(
                            "online product download-gated; attempting anyway",
                            ref=ref,
                            reason=chosen.download_block_reason or "server policy",
                        )
                else:
                    self._log.warning("no online product for application", ref=ref)
        if item_ids:

            def failed(item_id: str, exc: Exception) -> None:
                self._log.error(
                    "online product download failed", item=item_id, error=str(exc)
                )

            differing: list[DifferingProgram] = []
            try:
                with self._api.catalog.io_lock:
                    added = self._api.catalog.download_online_products(
                        item_ids, on_failure=failed, differing=differing.append
                    )
            except Exception as exc:
                self._log.error(
                    "fetching missing applications failed",
                    items=item_ids,
                    error=str(exc),
                )
                raise
            self._log.info(
                "fetched missing applications", products=len(item_ids), added=len(added)
            )
            self._tell_kept(differing)
        # rebuild=True: rebuild the device views here on this worker thread (behind the shared lock),
        # not lazily on the next UI frame — otherwise the full DynamicUI re-parse freezes the UI.
        self._api.project.refresh_catalog_resolution(rebuild=True)
        if unreachable is not None and not item_ids:
            raise unreachable

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def settings(self) -> list[Setting]:
        """The Catalog page of the Settings window: the alternative catalog's server and login
        (the same form and state as the Alternative catalog tab)."""
        return [
            Setting(
                "alternative_catalog",
                lambda: S.ALTERNATIVE_SETTINGS,
                "custom",
                render=self._alternative.render_settings_form,
                wide=True,
            )
        ]

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
