"""Native configuration setup and file actions."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from xknxeditor.app.plugin_providers import provider_named
from xknxeditor.app.plugins.project.failure_text import failure
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.whole_file import write_whole

from .plugin_changes import LinksQuestion
from .plugin_files import ButtonRows, PluginFilesPanel

if TYPE_CHECKING:
    from collections.abc import Callable

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_providers import PluginCapabilities
    from xknxeditor.app.plugins.project.service import ProjectService


class NativePluginPanel:
    def __init__(self) -> None:
        self._files = PluginFilesPanel()
        self._rows = ButtonRows()
        self._open: file_dialogs.OpenFileDialog | None = None
        self._save: file_dialogs.SaveFileDialog | None = None
        self._target: tuple[int, int] | None = None
        self._data: bytes = b""
        self._errors: dict[tuple[int, int], str] = {}
        self._generation: int | None = None
        self._save_target: tuple[int, int] | None = None
        self._question = LinksQuestion()

    def render(self, device: Device, project: ProjectService) -> None:
        if self._generation != project.generation:
            self._errors.clear()
            self._generation = project.generation
        self._poll(project)
        key = (project.generation, device.node_id)
        try:
            capabilities = project.plugin_capabilities(device)
            mapping = project.plugin_mapping(device)
            if mapping is None or not mapping.provider:
                return
            provider = provider_named(mapping.provider)
        except ValueError as exc:
            imgui.text_colored(status_color("error"), str(exc))
            return
        if capabilities is None:
            return
        self._files.poll(project)
        if capabilities.supported and device.native_error:
            imgui.text_wrapped(device.native_error)
        elif capabilities.reason:
            imgui.text_wrapped(capabilities.reason)
        rows = self._rows
        rows.frame()
        self._files.render_products(provider, capabilities, rows)
        if capabilities.supported:
            self._setup(device, project, capabilities, rows)
        self._files.render_files(device, project, capabilities, rows)
        if capabilities.supported and capabilities.plugin_config_files:
            self._config_files(device, project, capabilities, rows, provider.id)
        self._files.render_status(device, project, provider, capabilities)
        self._files.render_missing_group_addresses(device, project, capabilities)
        self._files.render_question(device, project)
        if not capabilities.supported:
            return
        stamp = (project.generation, project.revision)
        if call := self._question.render(device.node_id, stamp):
            self._change(project, key, call, confirmed=True)
        if device.last_lost_links:
            imgui.text_wrapped(S.PLUGIN_NATIVE_LOST_LINKS)
            for link in device.last_lost_links:
                imgui.text_unformatted(str(link["address"]))
        if error := self._errors.get(key):
            imgui.text_colored(status_color("error"), error)

    def _setup(
        self,
        device: Device,
        project: ProjectService,
        capabilities: PluginCapabilities,
        rows: ButtonRows,
    ) -> None:
        if capabilities.configured:
            return
        if rows.button(M.PLUGIN_NATIVE_SETUP):
            key = (project.generation, device.node_id)
            self._change(project, key, lambda: project.setup_plugin(device))
        rows.explain(S.PLUGIN_NATIVE_SETUP_HINT)

    def _config_files(
        self,
        device: Device,
        project: ProjectService,
        capabilities: PluginCapabilities,
        rows: ButtonRows,
        provider_id: str,
    ) -> None:
        key = (project.generation, device.node_id)
        if rows.button(S.PLUGIN_NATIVE_IMPORT):
            self._target = key
            self._open = file_dialogs.open_file(
                title=S.PLUGIN_NATIVE_IMPORT, filters=["JSON", "*.json"]
            )
        if capabilities.configured and rows.button(S.PLUGIN_NATIVE_EXPORT):
            try:
                self._data = project.export_plugin_config(device)
                self._save_target = key
                self._save = file_dialogs.save_file(
                    title=S.PLUGIN_NATIVE_EXPORT,
                    default_path=f"{provider_id}-config.json",
                    filters=["JSON", "*.json"],
                )
            except Exception as exc:
                self._errors[key] = failure(exc)
        rows.explain(S.PLUGIN_NATIVE_CONFIG_HINT)

    def _change(
        self,
        project: ProjectService,
        key: tuple[int, int],
        call: Callable[[], object],
        *,
        confirmed: bool = False,
    ) -> None:
        """Make a change of the device ``key``; one that removes group address links only once
        the user has ``confirmed`` it. Its refusal or failure is shown with the device."""
        from xknxeditor.app.plugins.project.service import RemovesLinks

        self._question.drop(key[1])
        self._errors.pop(key, None)
        try:
            with nullcontext() if confirmed else project.refuse_removed_links():
                call()
        except RemovesLinks as refused:
            stamp = (project.generation, project.revision)
            self._question.ask(key[1], stamp, refused, call)
        except Exception as exc:
            self._errors[key] = failure(exc)

    def _poll(self, project: ProjectService) -> None:
        if self._open is not None and self._open.ready():
            result = self._open.result()
            self._open = None
            if (
                result
                and self._target is not None
                and self._target[0] == project.generation
            ):
                key = self._target
                device = project.find_device_by_node_id(key[1])
                if device is not None:
                    try:
                        data = Path(result[0]).read_bytes()
                    except OSError as exc:
                        self._errors[key] = str(exc)
                    else:
                        self._change(
                            project,
                            key,
                            lambda: project.import_plugin_config(device, data),
                        )
        if self._save is not None and self._save.ready():
            result = self._save.result()
            self._save = None
            if result and self._save_target is not None:
                key = self._save_target
                try:
                    write_whole(result, self._data)
                    file_dialogs.saved(result)
                    self._errors.pop(key, None)
                except OSError as exc:
                    self._errors[key] = str(exc)
