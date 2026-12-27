"""Catalog texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("catalog", _locale_dir)


class CatalogMessages:
    @property
    def ALTERNATIVE_SETTINGS(self) -> str:
        return _("Alternative Catalog")

    @property
    def PANEL_CATALOG(self) -> str:
        return _("Catalog")

    @property
    def CATALOG_ADD_NEEDS_PROJECT(self) -> str:
        return _("Open or create a project first to add a device.")

    @property
    def CATALOG_ADD_OTHER_PROJECT(self) -> str:
        return _(
            "The device was not added: its project was closed, or another one was opened "
            "meanwhile."
        )

    @property
    def CATALOG_ADD_NO_APP(self) -> str:
        return _("This product has no usable application program.")

    @property
    def ADDING_DEVICE(self) -> str:
        return _("Adding device…")

    def ADDING_DEVICES(self, count: int) -> str:
        return _.plural("Adding {count} device…", "Adding {count} devices…", count)

    def CATALOG_ADDED(self, count: int) -> str:
        # Also the undo step's name in the history. {name}: the product.
        return _.plural(
            "Added {count} device: {name}", "Added {count} devices: {name}", count
        )

    def CATALOG_ADDED_SOME(self, count: int) -> str:
        # Followed by the reason, a sentence of its own. {count}: how many were to be added.
        return _.plural(
            "Added {added} of {count} device: {name}.",
            "Added {added} of {count} devices: {name}.",
            count,
        )

    @property
    def CATALOG_ADD_LINE_FULL(self) -> str:
        return _("The line has no free individual address left.")

    @property
    def CATALOG_ADD_CERTIFICATES_LATER(self) -> str:
        # KNX Secure: after several devices were added at once.
        return _("The certificate of each device is asked for when it is downloaded.")

    @property
    def CATALOG_ADD_OK(self) -> str:
        return _("Added device: {name}")

    @property
    def DELETE_OK(self) -> str:
        return _("Deleted from the local catalog: {name}")

    @property
    def EXPORT_KNXPROD_OK(self) -> str:
        return _("Exported {name}")

    @property
    def EXPORT_KNXPROD_FAILED(self) -> str:
        return _("Could not export {name}: {error}")

    @property
    def EXPORT_KNXPROD_UNAVAILABLE(self) -> str:
        return _("No stored archive for {name}")

    @property
    def EXPORT_KNXPROD_NO_CATALOG(self) -> str:
        return _(
            "The product data of {name} comes from a project without a catalog (Catalog.xml), so it cannot be exported as a .knxprod"
        )

    @property
    def CATALOG_ADD_SECURE_PASSWORD(self) -> str:
        return _(
            "This device supports KNX Data Secure. Set a project password to commission it securely; without one it is added and commissioned in the clear."
        )


S = CatalogMessages()
