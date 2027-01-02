from xknxeditor.config_app_host.cache import Refused
from xknxeditor.config_app_host.messages import _, cache_error, title


class ConfigAppStrings:
    @property
    def TAB(self) -> str:
        return title()

    @property
    def ADD(self) -> str:
        return _("Add App File…")

    @property
    def ADDED(self) -> str:
        return _("App added.")

    @property
    def ADD_ERROR(self) -> str:
        return cache_error()

    def refused(self, error: Exception) -> str:
        if not isinstance(error, Refused):
            return f"{self.ADD_ERROR} {error}"
        if error.reason == "project":
            return _(
                "“{name}” is an app for the whole project, not for configuring a "
                "device. It cannot be opened here."
            ).format(name=error.name)
        if error.reason == "no_application":
            return _(
                "“{name}” names no application program that it configures."
            ).format(name=error.name)
        return _("The file is not a valid app file (.etsapp).")

    @property
    def CACHED(self) -> str:
        return _("From the app cache")

    @property
    def OPEN(self) -> str:
        return _("Open in ETSApp…")

    @property
    def TRUST(self) -> str:
        return _("Approve and Open")

    @property
    def NATIVE(self) -> str:
        return _("Use the {tab} tab first. ETSApp is an alternative.")

    @property
    def WARNING(self) -> str:
        return _("Experimental. The editor provides no bus connection.")

    @property
    def EMBEDDED(self) -> str:
        return _("In the project")

    @property
    def OUTSIDE(self) -> str:
        return _(
            "The app changed the following outside this device. These changes are excluded."
        )

    @property
    def DISCARD(self) -> str:
        return _("Discard")

    @property
    def CANCEL(self) -> str:
        return _("Cancel")

    @property
    def APPLY(self) -> str:
        return _("Apply")

    @property
    def ERROR(self) -> str:
        return _("Error")

    @property
    def FAILED(self) -> str:
        return _("Could not open the app or apply its changes.")

    def reason(self, code: str) -> str:
        if code == "project_revision":
            return _("The project changed. Reopen the app.")
        if code == "SecretInProject":
            return _("The result contains protected data.")
        if code in {"ProductRefId", "ApplicationProgram"}:
            return _("Product data is missing.")
        if code == "Verification":
            return _("The preview could not reproduce the changes.")
        from editor_gui.plugins.project.strings import S as project_strings

        if code in {"GroupAddress", "Acknowledges"}:
            category = project_strings.TOOLS_DIFF_GAS
        elif (
            code == "Project"
            or code.startswith(("P-", "M-"))
            or code == "knx_master.xml"
        ):
            category = project_strings.TOOLS_DIFF_PROJECT
        else:
            category = self.CATEGORIES.get(
                code.partition("/")[0], self.CATEGORIES["Device"]
            )
        return _("Unsupported changes in {category}.").format(category=category)

    @property
    def NO_VERSION(self) -> str:
        return _("Version unknown")

    @property
    def CATEGORIES(self) -> dict[str, str]:
        return {
            "Device": _("Device"),
            "ParameterInstanceRef": _("Parameters"),
            "ModuleInstance": _("Module Instances"),
            "BinaryData": _("Binary Data"),
            "ComObjectInstanceRef": _("Group Objects"),
        }

    @property
    def STATUS(self) -> dict[str, str]:
        return {
            "open": _("The app is open in its own window."),
            "exporting": _("Exporting the project…"),
            "starting": _("Starting the app…"),
            "checking": _("Checking…"),
            "review": _("Changes"),
            "unchanged": _("No changes"),
            "canceled": _("Canceled"),
            "blocked": _("Blocked"),
            "error": self.ERROR,
        }


S = ConfigAppStrings()
