from pathlib import Path

from editor_gui.strings import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("catalog", _locale_dir)


class CatalogStrings:
    @property
    def ALTERNATIVE_VERSION(self) -> str:
        return _("Version")

    @property
    def ALTERNATIVE_FILE(self) -> str:
        return _("Filename")

    @property
    def ALTERNATIVE_MASK(self) -> str:
        return _("Mask Version")

    @property
    def ALTERNATIVE_SIZE(self) -> str:
        return _("Size")

    @property
    def ALTERNATIVE_UPDATED(self) -> str:
        return _("Updated")

    @property
    def TAB_ALTERNATIVE(self) -> str:
        return _("Alternative")

    @property
    def ALTERNATIVE_URL(self) -> str:
        return _("Server URL")

    @property
    def ALTERNATIVE_USER(self) -> str:
        return _("Username")

    @property
    def ALTERNATIVE_EMAIL(self) -> str:
        return _("Email")

    @property
    def ALTERNATIVE_SAVE(self) -> str:
        return _("Save")

    @property
    def ALTERNATIVE_SETTINGS(self) -> str:
        return _("Alternative Catalog")

    @property
    def ALTERNATIVE_REGISTER(self) -> str:
        return _("Register")

    @property
    def ALTERNATIVE_REGISTER_OPEN(self) -> str:
        return _("Register…")

    @property
    def ALTERNATIVE_RESUME(self) -> str:
        return _("Continue Registration")

    @property
    def ALTERNATIVE_CODE(self) -> str:
        return _("Verification Code")

    @property
    def ALTERNATIVE_VERIFY(self) -> str:
        return _("Verify Email")

    @property
    def ALTERNATIVE_RESEND(self) -> str:
        return _("Resend Code")

    @property
    def ALTERNATIVE_WEBSITE(self) -> str:
        return _("Open Website")

    def ALTERNATIVE_IMPORTED(self, count: int) -> str:
        return _.plural(
            "Imported {count} product version. Find it in the Local tab.",
            "Imported {count} product versions. Find them in the Local tab.",
            count,
        )

    @property
    def ALTERNATIVE_PASSWORD_HINT(self) -> str:
        return _(
            "Login is saved on this computer. Leave the password empty to keep it for the same server and user."
        )

    @property
    def ALTERNATIVE_REGISTRATION_HINT(self) -> str:
        return _(
            "Registration sends an email code. Password: at least 10 characters, uppercase, lowercase, digit and special character; at most 72 UTF-8 bytes."
        )

    @property
    def ALTERNATIVE_VERIFY_HINT(self) -> str:
        return _("Enter the six-digit code from your email to complete registration.")

    @property
    def ALTERNATIVE_ERROR_LOGIN(self) -> str:
        return _(
            "The login was refused: the username or password is wrong, or the account is not "
            "approved yet."
        )

    @property
    def ALTERNATIVE_ERROR_NO_ACCOUNT(self) -> str:
        return _(
            "Register an account for the alternative catalog, or enter your username and "
            "password, before downloading."
        )

    @property
    def ALTERNATIVE_ERROR_DAILY_LIMIT(self) -> str:
        return _("The daily download limit is reached. Try again tomorrow.")

    @property
    def ALTERNATIVE_ERROR_BUSY(self) -> str:
        return _("The catalog server is busy. Try again in a moment.")

    @property
    def ALTERNATIVE_ERROR_USERNAME(self) -> str:
        return _(
            "Enter an email address and a username of 3 to 32 letters, digits, dots, underscores "
            "or hyphens."
        )

    @property
    def ALTERNATIVE_ERROR_PASSWORD(self) -> str:
        return _(
            "The password needs at least 10 characters with upper and lower case letters, a digit "
            "and a special character."
        )

    @property
    def ALTERNATIVE_ERROR_CODE(self) -> str:
        return _("Enter the six-digit code from the email.")

    @property
    def ALTERNATIVE_PENDING(self) -> str:
        return _(
            "Email verified. Downloads become available after administrator approval."
        )

    @property
    def PANEL_CATALOG(self) -> str:
        return _("Catalog")

    @property
    def ARCHIVE_FAILED_TO_LOAD(self) -> str:
        return _("Failed to load archive")

    @property
    def ARCHIVE_LOADED(self) -> str:
        return _("Loaded: {path}")

    def ARCHIVE_FOUND_APPS(self, count: int) -> str:
        return _.plural(
            "Found {count} application", "Found {count} applications", count
        )

    def ARCHIVE_COM_OBJECTS(self, count: int) -> str:
        return _.plural("({count} group object)", "({count} group objects)", count)

    @property
    def BTN_ONLINE_CATALOG(self) -> str:
        return _("Fetch Online Catalog")

    @property
    def ONLINE_LOADING(self) -> str:
        return _("Loading manufacturer list…")

    @property
    def ONLINE_FAILED(self) -> str:
        return _("Online catalog not reachable")

    def ONLINE_MATCH_COUNT(self, count: int) -> str:
        return _.plural("{count} match", "{count} matches", count)

    @property
    def ONLINE_LOADING_PRODUCTS(self) -> str:
        return _("Loading products…")

    @property
    def ONLINE_NO_PRODUCTS(self) -> str:
        return _("No downloadable products")

    @property
    def ONLINE_DOWNLOADING(self) -> str:
        return _("Downloading {name}…")

    @property
    def ONLINE_NOT_DOWNLOADABLE(self) -> str:
        return _("(plugin required)")

    @property
    def ONLINE_NOT_OFFERED(self) -> str:
        return _("(not offered for download)")

    @property
    def ONLINE_NOT_OFFERED_HELP(self) -> str:
        return _(
            "The online catalog offers this product for download in no market. Load the "
            "manufacturer's .knxprod file with {menu} > {command} instead."
        )

    @property
    def ONLINE_ALREADY_IMPORTED(self) -> str:
        return _("(in local catalog)")

    @property
    def ONLINE_SEARCH_HINT(self) -> str:
        return _("Search products, order number…")

    @property
    def ONLINE_INDEX_STATUS(self) -> str:
        # {manufacturers}: ONLINE_INDEX_MANUFACTURERS, {products}: ONLINE_INDEX_PRODUCTS.
        return _("Product Index ({date}): {manufacturers}, {products}")

    def ONLINE_INDEX_MANUFACTURERS(self, count: int) -> str:
        return _.plural("{count} manufacturer", "{count} manufacturers", count)

    def ONLINE_INDEX_PRODUCTS(self, count: int) -> str:
        return _.plural("{count} product", "{count} products", count)

    @property
    def ONLINE_INDEX_NONE(self) -> str:
        return _("No Product Index yet - fetch the online catalog to build it")

    @property
    def ONLINE_INDEX_BUILDING(self) -> str:
        return _("Building Product Index… {done}/{total} manufacturers")

    @property
    def ONLINE_INDEX_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def ONLINE_SEARCH_BUILD_HINT(self) -> str:
        return _("Fetch the online catalog to search across all manufacturers.")

    def ONLINE_FLAT_CAPPED(self, total: int) -> str:
        return _.plural(
            "Showing {shown} of {total} match - refine the search",
            "Showing {shown} of {total} matches - refine the search",
            total,
        )

    @property
    def CATALOG_DETAIL_TITLE(self) -> str:
        return _("Product Details")

    @property
    def CATALOG_DETAIL_NAME(self) -> str:
        return _("Name")

    @property
    def CATALOG_DETAIL_ORDER(self) -> str:
        return _("Order Number")

    @property
    def CATALOG_DETAIL_MANUFACTURER(self) -> str:
        return _("Manufacturer")

    @property
    def CATALOG_DETAIL_APPLICATION(self) -> str:
        return _("Application")

    @property
    def CATALOG_DETAIL_VERSION(self) -> str:
        return _("Program Version")

    @property
    def CATALOG_DETAIL_APPLICATION_ID(self) -> str:
        return _("Application ID")

    @property
    def CATALOG_DETAIL_RAIL(self) -> str:
        return _("DIN Rail Mounting")

    @property
    def CATALOG_DETAIL_BUS_CURRENT(self) -> str:
        return _("Bus Current")

    @property
    def CATALOG_BUS_CURRENT_ESTIMATED(self) -> str:
        # After a bus current the product gives none of: "10 mA (estimated)".
        return _("(estimated)")

    @property
    def CATALOG_YES(self) -> str:
        return _("Yes")

    @property
    def CATALOG_NO(self) -> str:
        return _("No")

    @property
    def CATALOG_DETAIL_PRODUCT_REF(self) -> str:
        return _("Product Ref")

    @property
    def CATALOG_DETAIL_ADD(self) -> str:
        return _("Add Device")

    @property
    def CATALOG_ADD_SPACE_LABEL(self) -> str:
        return _("Room")

    @property
    def CATALOG_ADD_SPACE_NONE(self) -> str:
        return _("(no room)")

    @property
    def CATALOG_ADD_TO(self) -> str:
        # A product's menu: its submenu lists the lines to add it on.
        return _("Add to")

    @property
    def CATALOG_ADD_LINE_LABEL(self) -> str:
        return _("Line")

    @property
    def CATALOG_ADD_LINE_AUTO(self) -> str:
        # The line a new device goes on: the room's Current Line, else the first TP line.
        return _("Automatic")

    @property
    def CATALOG_ADD_LINE_AUTO_HINT(self) -> str:
        # The tooltip of the "Line" drop-down.
        return _(
            "Automatic: the device goes on the Current Line of the room chosen, without one on "
            "the first TP line."
        )

    @property
    def ONLINE_DOWNLOAD(self) -> str:
        # An online product's menu: only into the local catalog, not into the project.
        return _("Download to Local Catalog")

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

    @property
    def CATALOG_ADD_COUNT_LABEL(self) -> str:
        # The number of devices "Add Device" adds; beside its field, below "Line" and "Room".
        return _("Quantity")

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
    def TAB_LOCAL(self) -> str:
        return _("Local")

    @property
    def TAB_ONLINE(self) -> str:
        return _("Online")

    @property
    def LOCAL_EMPTY(self) -> str:
        return _("No products imported yet — import a .knxprod or use the Online tab.")

    def MISSING_APPS_FETCH(self, count: int) -> str:
        return _.plural(
            "Fetch {count} Missing Application Online",
            "Fetch {count} Missing Applications Online",
            count,
        )

    @property
    def MISSING_APPS_FETCHING(self) -> str:
        return _("Fetching missing applications…")

    @property
    def CONTEXT_DELETE(self) -> str:
        return _("Delete")

    @property
    def DELETE_TITLE(self) -> str:
        return _("Delete from Local Catalog")

    @property
    def DELETE_CONFIRM(self) -> str:
        return _(
            "Are you sure you want to delete the selected device? This cannot be undone."
        )

    def DELETE_AFFECTED(self, count: int) -> str:
        return _.plural(
            "{count} device in the open project uses this product. It can't be loaded "
            "until the product is imported again.",
            "{count} devices in the open project use this product. They can't be loaded "
            "until the product is imported again.",
            count,
        )

    @property
    def BTN_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def DELETING(self) -> str:
        return _("Deleting {name}…")

    @property
    def DELETE_OK(self) -> str:
        return _("Deleted from the local catalog: {name}")

    @property
    def CONTEXT_EXPORT_KNXPROD(self) -> str:
        return _("Export .knxprod…")

    @property
    def EXPORT_KNXPROD_TITLE(self) -> str:
        return _("Export .knxprod")

    @property
    def EXPORT_KNXPROD_FILTER(self) -> str:
        return _("KNX product (*.knxprod)")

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

    @property
    def LOCAL_SEARCH_HINT(self) -> str:
        return _("Search…")

    @property
    def ONLINE_MARKET(self) -> str:
        return _("Market:")

    @property
    def ONLINE_ALL_MARKETS(self) -> str:
        return _("All Markets")

    @property
    def ONLINE_ONLY_PRODUCT_LANGUAGE(self) -> str:
        return _("Only Products in {language}")

    @property
    def ONLINE_FILTERED_COUNT(self) -> str:
        return _("{shown} of {total} shown")


S = CatalogStrings()
