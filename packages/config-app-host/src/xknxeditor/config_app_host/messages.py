from pathlib import Path

from xknxeditor.app.i18n import create_translator

_ = create_translator("config_app_host", Path(__file__).parent / "locales")


def title() -> str:
    return _("ETSApp")


def cache_error() -> str:
    return _("Could not add the app file.")


def no_changes() -> str:
    return _("No changes")


def labels() -> dict[str, str]:
    return {
        "bcu": _("BCU Key"),
        "bcu_prompt": _("BCU key of the devices (8 hexadecimal digits)"),
        "ok": _("OK"),
        "help": _("Help File"),
        "no_help": _("The app has no help."),
        "agent": _("MCP is controlling the app."),
        "take": _("Take Over"),
        "done": _("Done"),
        "apply": _("Apply and Close"),
        "cancel": _("Cancel"),
        # The desktop window credits the author of the host it derives from.
        "title": f"{title()} by shabunin",
    }
