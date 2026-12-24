"""Project file exchange and user-supplied product data for native providers."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs, os_open
from editor_gui.plugin_providers import ProjectFileProvider
from editor_gui.plugins.project.strings import S
from editor_gui.strings import S as AppS
from editor_gui.theme import status_color
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import button_width, right_edge, same_line_if_fits
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from editor_gui.device import Device
    from editor_gui.plugin_providers import PluginCapabilities, PluginProvider
    from editor_gui.plugins.project.service import ProjectService

_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="product-data")
# The narrowest an explanation may get beside its buttons before it goes below them.
_EXPLANATION_WIDTH = 240.0


class ButtonRows:
    """Rows of buttons, each with what its buttons do beside them. A row's buttons go on in the
    next line where the panel is too narrow; the explanations start in one column, right of the
    widest row of the last frame, or below their row where they do not fit beside it."""

    def __init__(self) -> None:
        self._column = 0.0
        self._widest = 0.0
        self._started = False

    def frame(self) -> None:
        """Start the rows of a new frame."""
        self._column, self._widest = self._widest, 0.0
        self._started = False

    def button(self, label: str) -> bool:
        if self._started:
            same_line_if_fits(button_width(label))
        self._started = True
        return imgui.button(label)

    def explain(self, text: str) -> None:
        """End the row with ``text``; a row without a button shows nothing."""
        if not self._started:
            return
        self._started = False
        origin = imgui.get_window_pos().x - imgui.get_scroll_x()
        end = imgui.get_item_rect_max().x - origin
        self._widest = max(self._widest, end)
        column = max(self._column, end) + imgui.get_style().item_spacing.x * 2
        if origin + column + px(_EXPLANATION_WIDTH) <= right_edge():
            imgui.same_line(column)
            imgui.align_text_to_frame_padding()
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(text)
        imgui.pop_style_color()


class PluginFilesPanel:
    def __init__(self) -> None:
        self._open: file_dialogs.OpenFileDialog | None = None
        self._save: file_dialogs.SaveFileDialog | None = None
        self._folder: file_dialogs.SelectFolderDialog | None = None
        self._target: tuple[int, int] | None = None
        self._operation = ""
        self._data = b""
        self._error = ""
        self._imported = False
        self._future: Future[list[dict[str, Any]]] | None = None
        # (products read, products) of the running import, set by its thread.
        self._progress: tuple[int, int] | None = None
        self._provider: ProjectFileProvider | None = None
        # A project file whose group addresses the project lacks: (target, data, message).
        self._missing: tuple[tuple[int, int], bytes, str] | None = None

    def render_products(
        self,
        provider: PluginProvider,
        capabilities: PluginCapabilities,
        rows: ButtonRows,
    ) -> None:
        """The rows that get the provider's product data: download and import it, or import it
        from an installed tool's folder."""
        if not capabilities.product_data_import:
            return
        file_provider = cast(ProjectFileProvider, provider)
        imgui.push_id("provider_products")
        try:
            if capabilities.product_data_url and rows.button(S.PLUGIN_PRODUCT_DOWNLOAD):
                os_open.open_url(capabilities.product_data_url)
            if rows.button(S.PLUGIN_PRODUCT_IMPORT) and self._future is None:
                self._provider = file_provider
                self._operation = "products"
                self._open = file_dialogs.open_file(
                    title=S.PLUGIN_PRODUCT_IMPORT,
                    filters=list(capabilities.product_data_filter),
                    options=pfd.opt.multiselect,
                )
            rows.explain(capabilities.product_data_hint or S.PLUGIN_FILES_PRODUCT_HINT)
            if rows.button(AppS.URL_PROMPT_BROWSE_FOLDER) and self._future is None:
                self._provider = file_provider
                self._folder = file_dialogs.select_folder(S.PLUGIN_PRODUCT_IMPORT)
            rows.explain(
                capabilities.product_data_folder_hint or S.PLUGIN_FILES_FOLDER_HINT
            )
        finally:
            imgui.pop_id()

    def render_files(
        self,
        device: Device,
        project: ProjectService,
        capabilities: PluginCapabilities,
        rows: ButtonRows,
    ) -> None:
        """The rows of the provider's project file and of the compiled image."""
        imgui.push_id("provider_files")
        try:
            if extension := capabilities.project_file_extension:
                if rows.button(S.SMARTTOUCH_BTN_IMPORT_PROJECT):
                    self._target = (project.generation, device.node_id)
                    self._missing = None
                    self._operation = "project"
                    extensions = [extension]
                    if capabilities.compiled_file_import:
                        extensions.append(capabilities.compiled_file_extension)
                    self._open = file_dialogs.open_file(
                        title=S.SMARTTOUCH_BTN_IMPORT_PROJECT,
                        filters=[
                            ", ".join(extensions),
                            " ".join("*" + e for e in extensions),
                        ],
                    )
                if (
                    capabilities.configured
                    and capabilities.project_file_export
                    and rows.button(S.SMARTTOUCH_BTN_EXPORT_PROJECT)
                ):
                    try:
                        self._data = project.export_plugin_project(device)
                        self._save = file_dialogs.save_file(
                            title=S.SMARTTOUCH_BTN_EXPORT_PROJECT,
                            default_path="panel" + extension,
                            filters=[extension, "*" + extension],
                        )
                    except ValueError as exc:
                        self._error = str(exc)
                rows.explain(
                    S.PLUGIN_FILES_PROJECT_IMAGE_HINT.format(
                        extension=extension,
                        image=capabilities.compiled_file_extension,
                    )
                    if capabilities.compiled_file_import
                    else S.PLUGIN_FILES_PROJECT_HINT.format(extension=extension)
                )
            if capabilities.configured and (
                extension := capabilities.compiled_file_extension
            ):
                if rows.button(S.PLUGIN_EXPORT_IMAGE):
                    try:
                        self._data = project.export_plugin_image(device)
                        self._save = file_dialogs.save_file(
                            title=S.PLUGIN_EXPORT_IMAGE,
                            default_path="panel" + extension,
                            filters=[extension, "*" + extension],
                        )
                    except ValueError as exc:
                        self._error = str(exc)
                rows.explain(S.PLUGIN_FILES_IMAGE_HINT.format(extension=extension))
        finally:
            imgui.pop_id()

    def render_status(
        self, provider: PluginProvider, capabilities: PluginCapabilities
    ) -> None:
        """A running product import, its result, the imported product data and the last
        error."""
        if capabilities.product_data_import:
            if self._future is not None:
                progress = self._progress
                imgui.text_unformatted(
                    S.PLUGIN_PRODUCT_IMPORTING
                    if progress is None
                    else S.PLUGIN_PRODUCT_IMPORTING_PROGRESS.format(
                        done=progress[0], total=progress[1]
                    )
                )
            elif self._imported:
                imgui.text_colored(status_color("success"), S.PLUGIN_PRODUCT_IMPORTED)
            try:
                entries = cast(ProjectFileProvider, provider).product_data_status()
            except ValueError as exc:
                self._error = str(exc)
                entries = []
            supported = [_product(e) for e in entries if e.get("supported", True)]
            unsupported = [_product(e) for e in entries if not e.get("supported", True)]
            if supported:
                imgui.text_wrapped(
                    S.PLUGIN_PRODUCT_LIST.format(products=", ".join(supported))
                )
            if unsupported:
                imgui.text_wrapped(
                    S.PLUGIN_PRODUCT_UNSUPPORTED.format(products=", ".join(unsupported))
                )
        if self._error:
            imgui.text_colored(status_color("error"), self._error)

    def render_missing_group_addresses(
        self,
        device: Device,
        project: ProjectService,
        capabilities: PluginCapabilities,
    ) -> None:
        """The choice for an imported project file that links group addresses the project
        lacks: create them, import without links, or cancel; shown with the device it was
        imported into."""
        if self._missing is None:
            return
        target, data, message = self._missing
        if target[0] != project.generation:
            self._missing = None
            return
        if target[1] != device.node_id:
            return
        imgui.push_id("missing_group_addresses")
        question = (
            S.PLUGIN_IMPORT_MISSING_GROUP_ADDRESSES
            if capabilities.import_without_links
            else S.PLUGIN_IMPORT_CREATE_MISSING_GROUP_ADDRESSES
        )
        imgui.text_wrapped(question.format(message=message))
        choice = None
        if imgui.button(S.PLUGIN_IMPORT_CREATE_GROUP_ADDRESSES):
            choice = "create"
        if capabilities.import_without_links:
            same_line_if_fits(button_width(S.PLUGIN_IMPORT_WITHOUT_GROUP_ADDRESSES))
            if imgui.button(S.PLUGIN_IMPORT_WITHOUT_GROUP_ADDRESSES):
                choice = "none"
        same_line_if_fits(button_width(S.BTN_CANCEL))
        if imgui.button(S.BTN_CANCEL):
            self._missing = None
        imgui.pop_id()
        if choice is not None:
            self._missing = None
            self._import_project(project, target, data, choice)

    def _import_project(
        self,
        project: ProjectService,
        target: tuple[int, int],
        data: bytes,
        group_addresses: str = "link",
    ) -> None:
        from editor_gui.plugins.project.service import MissingGroupAddresses

        if target[0] != project.generation:
            return
        device = project.find_device_by_node_id(target[1])
        if device is None:
            return
        try:
            project.import_plugin_project(device, data, group_addresses=group_addresses)
            self._error = ""
        except MissingGroupAddresses as missing:
            self._error = ""
            self._missing = (target, data, str(missing))
        except ValueError as exc:
            self._error = str(exc)

    def _report(self, done: int, total: int) -> None:
        self._progress = (done, total)

    def _import_products(self, paths: tuple[str, ...]) -> None:
        assert self._provider is not None
        self._progress = None
        self._imported = False
        self._error = ""
        self._future = _WORKER.submit(
            self._provider.import_product_data, paths, self._report
        )

    def poll(self, project: ProjectService) -> None:
        """Take the results of the dialogs and of the product import; once per frame."""
        if self._folder is not None and self._folder.ready():
            path = self._folder.result()
            self._folder = None
            if path and self._provider is not None:
                self._import_products((path,))
        if self._future is not None and self._future.done():
            try:
                self._future.result()
                project.refresh_plugin_product_data()
                self._imported = True
                self._error = ""
            except (ValueError, OSError) as exc:
                self._error = str(exc)
            self._future = None
        if self._open is not None and self._open.ready():
            paths = self._open.result()
            self._open = None
            if paths:
                if self._operation == "products" and self._provider is not None:
                    self._import_products(tuple(paths))
                elif self._target is not None and self._target[0] == project.generation:
                    try:
                        with Path(paths[0]).open("rb") as source:
                            data = source.read((64 << 20) + 1)
                    except OSError as exc:
                        self._error = str(exc)
                    else:
                        self._import_project(project, self._target, data)
        if self._save is not None and self._save.ready():
            target = self._save.result()
            self._save = None
            if target:
                try:
                    write_whole(target, self._data)
                    self._error = ""
                except OSError as exc:
                    self._error = str(exc)


def _product(entry: dict[str, Any]) -> str:
    return f"{entry['order_number']} ({entry['version']})"
