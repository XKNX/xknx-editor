"""Live application settings shared by the Settings pages and MCP."""

from editor_gui.app._declared import Declared
from xknxeditor.app.languages import product_language
from xknxeditor.app.settings import load_settings, save_settings


class SettingsValuesMixin(Declared):
    def _memory_use(self) -> str:
        from xknxeditor.app.memory_use import normalized

        return normalized(load_settings("app").get("memory_use"))

    def _set_memory_use(self, mode: str) -> None:
        from xknxeditor.app.memory_use import normalized

        data = load_settings("app")
        data["memory_use"] = normalized(mode)
        save_settings("app", data)
        self._apply_memory_use()

    def _apply_memory_use(self) -> None:
        """Size what stays in memory to switch between devices (see :mod:`memory_use`):
        at the start and when the setting changes."""
        from xknxeditor.app.memory_use import (
            applications_now,
            available_memory,
            memory_use,
        )
        from xknxeditor.prod.application import set_resident_budget

        mode = self._memory_use()
        use = memory_use(mode, available_memory() if mode == "automatic" else None)
        set_resident_budget(
            use.applications, now=applications_now if mode == "automatic" else None
        )
        self._project_service.set_resident_devices(use.devices)
        self._log.info(
            "memory use",
            mode=mode,
            applications_mb=use.applications // 1_000_000,
            devices=use.devices,
        )

    def _open_last_project_enabled(self) -> bool:
        return bool(load_settings("app").get("open_last_project", False))

    def _set_open_last_project_enabled(self, enabled: bool) -> None:
        data = load_settings("app")
        data["open_last_project"] = enabled
        save_settings("app", data)

    def _set_description_first(self, enabled: bool) -> None:
        self._project_plugin.description_first = enabled
        data = load_settings("app")
        data["description_first"] = enabled
        save_settings("app", data)

    def _context_help_setting(self) -> tuple[str, bool]:
        """The setting whether the editor shows its context help, and its default: on a phone
        (navigation and one section) apart and off at first, as there is little room."""
        if self._form in ("rows", "columns"):
            return "show_context_help_phone", False
        return "show_context_help", True

    def _set_context_help(self, shown: bool) -> None:
        self._project_plugin.show_context_help = shown
        data = load_settings("app")
        data[self._context_help_setting()[0]] = shown
        save_settings("app", data)

    def _set_product_language(self, code: object) -> None:
        if str(code) != product_language():
            self._switch_product_language(str(code))

    def _set_fps(self, shown: object) -> None:
        self._show_status_fps = bool(shown)
