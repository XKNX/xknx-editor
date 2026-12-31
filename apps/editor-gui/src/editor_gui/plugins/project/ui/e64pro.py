"""Offline workspace for IPAS DaliControl e64 Pro, Theben P64 V2 and MDT Pro64, and for the scenes
and the time control of the gateways with a gc16 backup (MDT SCN-DA641.04 and SCN-DA642.04 and
those built like them)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.e64pro_colour import (
    Colour,
    edit_colour,
    swatch,
)
from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
)
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.tree import collapsing_header
from editor_gui.widgets.x_button import x_button
from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.plugin_blob_readers.dali_backup import COLOUR_FADE, EDITABLE_ENUMS
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro as dca
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from editor_gui.plugins.project.ui.dali_commissioning import DaliRunner
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.dali import MdtDaliCommissioner

EditHandler = Callable[[Device, bytes, dca.Edit | list[dca.Edit]], object]


@contextmanager
def table(
    name: str,
    columns: list[str],
    *,
    height: float = 260,
    min_width: float = 630,
    weights: list[float] | None = None,
    needed_height: float = 0.0,
    needed_width: float = 0.0,
    actions_width: float = 0.0,
) -> Generator[bool]:
    """A table ``height`` high (at 100 % scaling) with columns sharing its width by ``weights``.

    In pixels: it is at least ``needed_height`` high, scrolls sideways where it has less than
    ``needed_width``, and its last column starts ``actions_width`` wide if given."""
    flags = (
        imgui.TableFlags_.row_bg
        | imgui.TableFlags_.borders_inner
        | imgui.TableFlags_.resizable
    )
    opened = begin_data_table(
        name,
        len(columns),
        flags | imgui.TableFlags_.scroll_y,
        imgui.ImVec2(0, max(px(height), needed_height)),
        min_width=min_width,
        needed_width=needed_width,
    )
    try:
        if opened:
            imgui.table_setup_scroll_freeze(1, 1)
            for index, column in enumerate(columns):
                if actions_width and index == len(columns) - 1:
                    imgui.table_setup_column(
                        column, imgui.TableColumnFlags_.width_fixed, actions_width
                    )
                    continue
                imgui.table_setup_column(
                    column,
                    imgui.TableColumnFlags_.width_stretch,
                    weights[index] if weights is not None else 1.0,
                )
            data_table_headers()
        yield opened
    finally:
        if opened:
            imgui.end_table()


def cells(values: list[str]) -> None:
    imgui.table_next_row()
    for value in values:
        imgui.table_next_column()
        imgui.text_unformatted(value)


def row_buttons_width(section: str) -> float:
    """The width of the buttons at the end of a row of ``section``, side by side."""
    if section == "effects":
        widths = [imgui.get_frame_height()] * 3  # two arrows and an "x"
    elif section == "templates":
        widths = [button_width(t) for t in (S.E64_INSERT, S.E64_COPY, S.E64_REMOVE)]
    else:
        widths = [button_width(S.E64_REMOVE)]
    return sum(widths) + imgui.get_style().item_spacing.x * (len(widths) - 1)


def shown_colour(value: str, fmt: dca.Format) -> str:
    """A stored colour as :class:`Colour` reads it."""
    return value if fmt.complete else dca.decimal_point(value)


def colour_buttons_width(
    root: ET.Element,
    section: str,
    item: ET.Element,
    fmt: dca.Format = dca.E64PRO,
    colour_types: Mapping[int, int] | None = None,
) -> float:
    """The width of the widest colour button in the rows of ``item``; 0 without one."""
    widths = [0.0]
    for entry in dca.rows(item, section):
        if section == "templates":
            mode = dca.TEMPLATE_COLOURS.get(entry.get("func", ""), "")
            if not mode:
                continue
            value = shown_colour(entry.get("value", ""), fmt)
            if mode == "2":
                value = value.removesuffix(dca.LEGACY_KELVIN_SUFFIX)
        else:
            mode = entry.get("color-type", "")
            value = shown_colour(entry.get("color", ""), fmt)
            if not value and not dca.colour_modes(root, entry, fmt, colour_types):
                continue
        colour = Colour.parse(mode, value)
        widths.append(button_width(colour.summary if colour else M.E64_COLOR + "…"))
    return max(widths)


def pick(label: str, current: str, options: dict[str, str]) -> str:
    keys = list(options)
    if current not in keys:
        keys.insert(0, current)
    changed, i = combo(label, keys.index(current), [options.get(k, k) for k in keys])
    return keys[i] if changed else current


def objects(root: ET.Element, section: str) -> dict[str, ET.Element]:
    return {
        e.attrib["index"]: e
        for e in root.findall(section + "/*")
        if "index" in e.attrib
    }


def number(index: str) -> str:
    return str(int(index) + 1) if index.isdecimal() else index


def named(prefix: str, index: str, e: ET.Element) -> str:
    return f"{prefix} {number(index)}  {e.get('description', '')}".strip()


def targets(root: ET.Element) -> dict[str, str]:
    return {
        f"{key}:{idx}": named(prefix, idx, e)
        for key, prefix in (("groups", S.E64_GROUP), ("ecgs", M.E64_ECG))
        for idx, e in objects(root, key).items()
    }


def target_key(e: ET.Element, fmt: dca.Format = dca.E64PRO) -> str:
    kind = e.get("itemtype", "")
    prefix = next((k for k, v in fmt.targets().items() if kind == v), kind)
    return prefix + ":" + e.get("itemindex", "?")


def failure(operation: QueueItem | None) -> str:
    """Why an operation that has ended did not finish, also when it never reached the gateway:
    refused, canceled while it waited, or no connection. Empty when it finished."""
    if operation is None:
        return ""
    if operation.state is OperationState.CANCELED:
        return operation.message or M.OPERATION_CANCELED
    if operation.state is OperationState.FAILED:
        return operation.message or M.OPERATION_FAILED
    return ""


@contextmanager
def refusals_raised() -> Generator[None]:
    """An edit the project refuses (the device is being programmed) raises ``ValueError`` inside,
    so that it is not taken for stored."""
    token = raise_on_refusal.set(True)
    try:
        yield
    finally:
        raise_on_refusal.reset(token)


def _xml_text(payload: bytes, parser: ET.XMLParser | None = None) -> str:
    """The XML of a chosen file as text."""
    try:
        return ET.tostring(ET.fromstring(payload, parser=parser), encoding="unicode")
    except (ValueError, LookupError, ET.ParseError) as exc:
        # LookupError: an encoding Python does not know.
        raise ValueError(M.E64_INVALID_CONFIGURATION) from exc


def _plain_text(payload: bytes) -> str:
    try:
        return payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(M.E64_INVALID_CONFIGURATION) from exc


@dataclass
class XmlExchange:
    descriptions: bool = False
    format: str = "xml"
    open_dialog: file_dialogs.OpenFileDialog | None = None
    save_dialog: file_dialogs.SaveFileDialog | None = None
    expected: bytes | None = None
    export_data: bytes = b""
    pending: Path | None = None
    message: str = ""
    selection: tuple[str, str] | None = None
    visible_selection: tuple[str, str] | None = None
    # What the import replaces, as the user reads it: another slot can be chosen meanwhile.
    target: str = ""

    def render(
        self,
        device: Device,
        data: bytes | None,
        project: ProjectService,
        selection: tuple[str, str] | None = None,
        target: str = "",
        locked: bool = False,
        read_only: bool = False,
    ) -> None:
        """``target`` names the ``selection``; ``locked`` disables the buttons, not a question
        that is open already. ``read_only``: only the export is offered."""
        if self.visible_selection != selection:
            self.message = ""
            self.visible_selection = selection
        filters = (
            ["XML / TXT", "*.xml *.txt"] if self.descriptions else ["XML", "*.xml"]
        )
        import_label = (
            S.E64_IMPORT_DESCRIPTIONS if self.descriptions else M.E64_IMPORT_XML
        )
        export_label = (
            S.E64_EXPORT_DESCRIPTIONS if self.descriptions else S.E64_EXPORT_XML
        )
        title = S.E64_IMPORT_TITLE + "###e64_import_confirm"
        if self.open_dialog is not None and self.open_dialog.ready():
            paths = self.open_dialog.result()
            self.open_dialog = None
            if paths:
                self.pending = Path(paths[0])
                imgui.open_popup(title)
        if self.save_dialog is not None and self.save_dialog.ready():
            path = self.save_dialog.result()
            self.save_dialog = None
            if path:
                try:
                    write_whole(path, self.export_data)
                    file_dialogs.saved(path)
                    self.message = S.E64_EXPORTED if selection == self.selection else ""
                except OSError as exc:
                    self.message = str(exc)
            self.export_data = b""

        imgui.begin_disabled(
            locked or self.open_dialog is not None or self.save_dialog is not None
        )
        if self.descriptions:
            self.format = pick(
                "##description_format", self.format, {"xml": "XML", "txt": "TXT"}
            )
        if not read_only:
            if imgui.button(import_label):
                self.expected = data
                self.selection = selection
                self.target = target
                self.open_dialog = file_dialogs.open_file(import_label, filters=filters)
            same_line_if_fits(button_width(export_label))
        imgui.begin_disabled(data is None)
        if imgui.button(export_label):
            self.selection = selection
            try:
                if self.descriptions and data is not None and selection is not None:
                    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro_descriptions import (
                        export_descriptions,
                    )

                    self.export_data = export_descriptions(
                        data, selection[0], self.format
                    )
                else:
                    self.export_data = (
                        dca.export_slot(data, *selection)
                        if data is not None and selection is not None
                        else project.export_e64pro(device)
                    )
                self.save_dialog = file_dialogs.save_file(
                    export_label,
                    default_path=f"e64pro-{device.individual_address or device.node_id}{'-' + '-'.join(filter(None, selection)) if selection else ''}.{self.format if self.descriptions else 'xml'}",
                    filters=[self.format.upper(), "*." + self.format]
                    if self.descriptions
                    else filters,
                )
            except (ValueError, OSError) as exc:
                self.message = str(exc)
        imgui.end_disabled()
        imgui.end_disabled()

        if begin_dialog(title, width=QUESTION_WIDTH):
            if self.target:
                imgui.text_unformatted(self.target)
            imgui.text_wrapped(
                S.E64_IMPORT_DESCRIPTIONS_CONFIRM
                if self.descriptions
                else S.E64_IMPORT_SLOT_CONFIRM
                if self.selection
                else S.E64_IMPORT_CONFIRM.format(device=device.display_name)
            )
            clicked = dialog_buttons(S.DALI_CONTINUE, S.BTN_CANCEL)
            if clicked == 0 and self.pending is not None:
                try:
                    with refusals_raised():
                        if self.selection is None:
                            project.import_e64pro(
                                device, self.expected, self.pending.read_bytes()
                            )
                        elif self.expected is not None and self.descriptions:
                            payload = self.pending.read_bytes()
                            format = (
                                "txt"
                                if self.pending.suffix.lower() == ".txt"
                                else "xml"
                            )
                            text = (
                                _plain_text(payload)
                                if format == "txt"
                                else _xml_text(payload)
                            )
                            project.edit_e64pro(
                                device,
                                self.expected,
                                dca.Edit(
                                    self.selection[0],
                                    "",
                                    "import_descriptions",
                                    field=format,
                                    value=text,
                                ),
                            )
                        elif self.expected is not None:
                            parser = ET.XMLParser(
                                target=ET.TreeBuilder(
                                    insert_comments=True, insert_pis=True
                                )
                            )
                            xml = _xml_text(self.pending.read_bytes(), parser)
                            project.edit_e64pro(
                                device,
                                self.expected,
                                dca.Edit(*self.selection, "import", value=xml),
                            )
                    self.message = S.E64_IMPORTED if selection == self.selection else ""
                except (ValueError, OSError) as exc:
                    self.message = str(exc)
            if clicked is not None:
                self.pending = None
                self.expected = None
                imgui.close_current_popup()
            end_dialog()
        if self.message:
            imgui.text_wrapped(self.message)


@dataclass
class Workspace:
    xml: XmlExchange = field(default_factory=XmlExchange)
    slot_xml: XmlExchange = field(default_factory=XmlExchange)
    description_xml: XmlExchange = field(
        default_factory=lambda: XmlExchange(descriptions=True)
    )
    descriptions: dict[tuple[str, str], str] = field(
        default_factory=dict[tuple[str, str], str]
    )
    description_origin: bytes | None = None
    selections: dict[str, str] = field(default_factory=dict[str, str])
    drafts: dict[str, tuple[str, str]] = field(
        default_factory=dict[str, tuple[str, str]]
    )
    error: str = ""
    snapshot: bytes | None = None
    input_revision: int = 0
    target_query: str = ""
    colour_draft: Colour | None = None
    colour_origin: tuple[str, int, Colour | None] | None = None
    colour_modes: tuple[str, ...] = ()
    open_colour: bool = False
    programming: bool = False
    # The queue's entry of the last programming, and why that did not succeed.
    operation: QueueItem | None = None
    program_error: str = ""
    # The project the open question was asked for: which one, and its state.
    asked_for: tuple[int, int] | None = None
    # What is shown, set by ``render``: the format, the colour types of its targets where the data
    # does not hold them, and whether it is only shown.
    fmt: dca.Format = dca.E64PRO
    colour_types: Mapping[int, int] | None = None
    read_only: bool = False

    def program(self, device: Device, project: ProjectService, run: DaliRunner) -> None:
        if not self.programming and (reason := failure(self.operation)):
            # An error of the operation itself says more than the queue's.
            self.program_error = self.program_error or reason
            self.operation = None
        imgui.begin_disabled(self.programming)
        title = f"{S.DALI_CONFIRM_TITLE}###e64_program_{device.node_id}"
        if imgui.button(S.E64_PROGRAM):
            from xknxeditor.app.programming_dali import prepare_dali_configuration

            self.program_error = ""
            try:
                prepare_dali_configuration(device)
                self.asked_for = (project.generation, project.revision)
                imgui.open_popup(title)
            except Exception as exc:
                self.program_error = str(exc)
        imgui.end_disabled()
        if begin_dialog(title, width=QUESTION_WIDTH):
            imgui.text_wrapped(
                S.E64_PROGRAM_CONFIRM.format(device=device_label(device))
            )
            clicked = dialog_buttons(S.DALI_CONTINUE, S.DALI_CANCEL)
            changed = self.asked_for != (project.generation, project.revision)
            if changed or clicked is not None:
                self.asked_for = None
                imgui.close_current_popup()
            if changed:
                self.program_error = S.E64_PROGRAM_CHANGED
            elif clicked == 0:
                self._start_program(device, project, run)
            end_dialog()
        if self.program_error:
            imgui.text_wrapped(self.program_error)

    def _start_program(
        self, device: Device, project: ProjectService, run: DaliRunner
    ) -> None:
        from xknxeditor.app.programming_dali import (
            GuardedDaliOperation,
            complete_dali_configuration,
            prepare_dali_configuration,
        )

        try:
            plan = prepare_dali_configuration(device)
            generation = project.generation
            self.programming = True
            self.program_error = ""
            self.operation = None
            completed = False

            async def operation(commissioner: MdtDaliCommissioner) -> object:
                nonlocal completed
                try:
                    result = await commissioner.write_configuration(plan.configuration)
                    completed = True
                    return result
                except Exception as exc:
                    self.program_error = str(exc)
                    raise

            def ended() -> None:
                self.programming = False
                if completed:
                    try:
                        complete_dali_configuration(project, device, plan, generation)
                    except Exception as exc:
                        self.program_error = str(exc)
                        if raise_on_refusal.get():
                            raise

            self.operation = run(
                device,
                GuardedDaliOperation(
                    project,
                    device,
                    plan.expected,
                    generation,
                    # It also gives the lamps the ECG numbers the project has for them.
                    project.dali_lamps.renumbering(device.node_id, 0, operation),
                ),
                0,
                M.PLUGIN_PARAMS_PROGRAM_DCA,
                ended,
                True,
            )
        except Exception as exc:
            self.programming = False
            self.program_error = str(exc)

    def choice(self, key: str, label: str, options: dict[str, str]) -> str:
        current = self.selections.get(key, "")
        if current not in options:
            current = next(iter(options), "")
        self.selections[key] = pick(label, current, options)
        return self.selections[key]

    def text(self, key: str, stored: str, label: str) -> str | None:
        origin, value = self.drafts.get(key, (stored, stored))
        if origin != stored:
            value = stored
        confirmed, new = imgui.input_text(
            f"{label}##revision{self.input_revision}",
            value,
            imgui.InputTextFlags_.enter_returns_true,
        )
        if confirmed or imgui.is_item_deactivated_after_edit():
            self.drafts.pop(key, None)
            return new if new != stored else None
        if new != stored:
            self.drafts[key] = (stored, new)
        return None

    def render(
        self,
        device: Device,
        data: bytes,
        root: ET.Element,
        write: EditHandler,
        details: Callable[[], None] | None = None,
        project: ProjectService | None = None,
        report: Callable[[], None] | None = None,
        service: Callable[[], None] | None = None,
        *,
        fmt: dca.Format = dca.E64PRO,
        colour_types: Mapping[int, int] | None = None,
        read_only: bool = False,
        above: Callable[[], None] | None = None,
    ) -> None:
        """``above`` draws what stands above the slots, such as the choice of the channel."""
        self.fmt, self.colour_types, self.read_only = fmt, colour_types, read_only
        if self.snapshot != data:
            self.drafts.clear()
            self.colour_draft = None
            self.colour_origin = None
            self.open_colour = False
            self.input_revision += 1
            self.snapshot = data
        views = {
            "ecgs": S.E64_CONTROL_GEAR_AND_GROUPS,
            "inputs": M.E64_INPUT_DEVICES,
            "scenes": S.E64_SCENES,
            "effects": M.E64_EFFECTS,
            "templates": S.E64_TIME_CONTROL,
            "descriptions": S.E64_DESCRIPTIONS,
        }
        if not fmt.complete:
            views = {
                "scenes": S.E64_SCENES,
                "templates": S.E64_TIME_CONTROL,
            }
        if report is not None:
            views["report"] = S.E64_REPORT
        if service is not None:
            views["service"] = S.E64_SERVICE
        if details is not None:
            views["raw"] = S.E64_DCA_DETAILS
        if not begin_tab_bar(
            "##dali_workspace", imgui.TabBarFlags_.fitting_policy_scroll
        ):
            return
        try:
            for section, label in views.items():
                if imgui.begin_tab_item(f"{label}##{section}")[0]:
                    try:
                        if section == "raw" and details is not None:
                            details()
                        elif section == "report" and report is not None:
                            report()
                        elif section == "service" and service is not None:
                            service()
                        else:
                            if above is not None:
                                above()
                            self._render_view(
                                device, data, root, write, section, label, project
                            )
                    finally:
                        imgui.end_tab_item()
        finally:
            imgui.end_tab_bar()

    def _render_view(
        self,
        device: Device,
        data: bytes,
        root: ET.Element,
        write: EditHandler,
        section: str,
        label: str,
        project: ProjectService | None = None,
    ) -> None:
        if self.error:
            imgui.text_wrapped(self.error)
        if section == "ecgs":
            self.gear(root)
        elif section == "inputs":
            self.inputs(
                root,
                None if self.read_only else lambda edit: write(device, data, edit),
            )
        elif section == "descriptions":
            self.edit_descriptions(device, data, root, write, project)
        else:
            slots = objects(root, section)
            if not slots:
                imgui.text_disabled(M.E64_NO_ENTRIES)
                return
            imgui.set_next_item_width(
                min(px(220), imgui.get_content_region_avail().x * 0.65)
            )
            idx = self.choice(
                section, label, {k: named("", k, e) for k, e in slots.items()}
            )
            item = slots[idx]

            def submit(
                action: str,
                row: int = -1,
                field: str = "",
                value: str = "",
                target: str = "",
                index: str = "",
            ) -> None:
                try:
                    write(
                        device,
                        data,
                        dca.Edit(
                            section, idx, action, row, field, value, target, index
                        ),
                    )
                    self.error = ""
                    self.drafts.clear()
                except ValueError as exc:
                    self.error = refused(str(exc))

            imgui.push_id(section + idx)
            try:
                if project is not None:
                    self.slot_xml.render(
                        device,
                        data,
                        project,
                        (section, idx),
                        f"{label}: {named('', idx, item)}",
                        read_only=self.read_only,
                    )
                self._configuration(root, section, item, targets(root), submit)
            finally:
                imgui.pop_id()

    def gear(self, root: ET.Element) -> None:
        groups = objects(root, "groups")
        options = {
            "*": S.E64_ALL,
            **{k: named(S.E64_GROUP, k, g) for k, g in groups.items()},
            "16": S.E64_SINGLE_ECG,
            "255": S.E64_UNASSIGNED,
        }
        if imgui.get_content_region_avail().x < px(840):
            selected = self.choice("group", S.E64_GROUP, options)
            self.gear_rows(root, options, selected)
            return
        if imgui.begin_table("layout", 2):
            try:
                imgui.table_setup_column(
                    "##groups", imgui.TableColumnFlags_.width_fixed, px(192)
                )
                imgui.table_setup_column("##devices")
                imgui.table_next_row()
                imgui.table_next_column()
                selected = self.selections.get("group", "*")
                for key, label in options.items():
                    if imgui.selectable(label + "##group" + key, key == selected)[0]:
                        selected = key
                        self.selections["group"] = key
                imgui.table_next_column()
                self.gear_rows(root, options, selected)
            finally:
                imgui.end_table()

    def gear_rows(
        self, root: ET.Element, options: dict[str, str], selected: str
    ) -> None:
        physical = root.findall("devecgs/*")
        logical = root.findall("ecgs/*")
        addresses = Counter(e.get("short-address", "255") for e in logical)
        indexes = Counter(e.get("index", "") for e in logical)
        by_slot: dict[str, list[ET.Element]] = {}
        for e in physical:
            by_slot.setdefault(e.get("index", ""), []).append(e)
        assigned: dict[str, ET.Element] = {}
        for e in logical:
            index = e.get("index", "")
            address = e.get("short-address", "255")
            matches = by_slot.get(address, [])
            if (
                not index.isdecimal()
                or not 0 <= int(index) < 64
                or indexes[index] != 1
                or not address.isdecimal()
                or not 0 <= int(address) < 64
                or addresses[address] != 1
                or len(matches) != 1
            ):
                continue
            item = matches[0]
            group = item.get("groupindex", "255")
            if (
                item.get("short-address") == index
                and group.isdecimal()
                and 0 <= int(group) <= 255
                and int(group) & 63 <= 16
            ):
                assigned[index] = item
        with table(
            "gear",
            [
                M.E64_ECG,
                S.E64_DESCRIPTION,
                S.E64_GROUP,
                M.E64_SHORT_ADDRESS,
                S.E64_TYPE,
                S.E64_FLAG,
                "GTIN",
            ],
            min_width=620,
            weights=[0.55, 2.15, 2.15, 1.2, 0.55, 0.55, 1.35],
        ) as show:
            if show:
                for e in logical:
                    group = e.get("groupindex", "?")
                    if selected not in ("*", group):
                        continue
                    addr = e.get("short-address", "255")
                    item = assigned.get(e.get("index", ""))
                    gtin = item.get("gtin", "—") if item is not None else "—"
                    cells(
                        [
                            number(e.get("index", "?")),
                            e.get("description", ""),
                            options.get(group, group),
                            addr if addr.isdecimal() and 0 <= int(addr) < 64 else "—",
                            e.get("type", "?"),
                            e.get("flags", "?"),
                            gtin,
                        ]
                    )
        if not collapsing_header(S.E64_PHYSICAL_DEVICES_WITHOUT_A_UNIQUE_ASSIGNMENT):
            return
        with table(
            "physical", [S.E64_DEVICE, M.E64_SHORT_ADDRESS, S.E64_LONG_ADDRESS, "GTIN"]
        ) as show:
            if show:
                for e in physical:
                    if e not in assigned.values():
                        cells(
                            [
                                number(e.get("index", "?")),
                                e.get("index", "?"),
                                e.get("long-address", ""),
                                e.get("gtin", ""),
                            ]
                        )

    def inputs(
        self, root: ET.Element, write: Callable[[dca.Edit], object] | None = None
    ) -> None:
        """Without ``write`` the assignments are only shown."""
        for tag, label in (
            ("mds", S.E64_MOTION_BRIGHTNESS),
            ("gis", S.E64_GENERAL_INPUTS),
            ("pbs", S.E64_PUSH_BUTTONS),
            ("inputs", S.E64_PHYSICAL_INPUTS),
        ):
            if not collapsing_header(
                label, imgui.TreeNodeFlags_.default_open if tag != "inputs" else 0
            ):
                continue
            entries = objects(root, tag)
            if not entries:
                imgui.text_disabled(M.E64_NO_ENTRIES)
                continue
            imgui.push_id(tag)
            try:
                with table(
                    "inputs",
                    [S.E64_DESCRIPTION, S.E64_TYPE, S.E64_ADDRESS, S.E64_INSTANCE],
                    height=min(235, 45 + 27 * len(entries)),
                    min_width=440,
                    weights=[2.2, 1.3, 1, 1],
                ) as show:
                    if show:
                        for index, entry in entries.items():
                            instances = entry.findall("Instances/EtsInstance")
                            if tag == "inputs" or not instances:
                                cells(
                                    [
                                        named(label, index, entry),
                                        entry.get("type", label),
                                        entry.get(
                                            "short-address",
                                            index if tag == "inputs" else "",
                                        ),
                                        str(len(entry.findall("Instances/*"))),
                                    ]
                                )
                                continue
                            from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro_inputs import (
                                compatible,
                                physical_inputs,
                            )
                            from xknxeditor.dali.input_configuration import input_type

                            for row, instance in enumerate(instances):
                                imgui.push_id(f"{index}:{row}")
                                imgui.table_next_row()
                                imgui.table_next_column()
                                imgui.text_unformatted(named(label, index, entry))
                                imgui.table_next_column()
                                imgui.text_unformatted(
                                    S.E64_INPUT_TYPES.get(
                                        input_type(instance), S.E64_INPUT_TYPES[255]
                                    )
                                )
                                imgui.table_next_column()
                                options = {"": S.E64_UNASSIGNED}
                                for physical, child in physical_inputs(root):
                                    if compatible(instance, child):
                                        options[child.get("index", "")] = (
                                            f"{physical.get('index', '?')} / {child.get('number', '?')}"
                                        )
                                current = instance.get("ref-idx", "-1")
                                if current in ("-1", "254", "255"):
                                    current = ""
                                selected = current
                                if write is None:
                                    imgui.text_unformatted(
                                        options.get(current, current)
                                    )
                                else:
                                    imgui.set_next_item_width(-1)
                                    selected = pick("##assignment", current, options)
                                if selected != current and write is not None:
                                    try:
                                        write(
                                            dca.Edit(
                                                tag,
                                                index,
                                                "assign",
                                                row=row,
                                                index=selected,
                                            )
                                        )
                                        self.error = ""
                                    except ValueError as exc:
                                        self.error = str(exc)
                                imgui.table_next_column()
                                imgui.text_unformatted(str(row + 1))
                                imgui.pop_id()
            finally:
                imgui.pop_id()

    def edit_descriptions(
        self,
        device: Device,
        data: bytes,
        root: ET.Element,
        write: EditHandler,
        project: ProjectService | None = None,
    ) -> None:
        if self.description_origin != data and not self.descriptions:
            self.description_origin = data
        labels = {
            "groups": S.E64_GROUPS,
            "ecgs": S.E64_CONTROL_GEAR_AND_GROUPS,
            "mds": S.E64_MOTION_BRIGHTNESS,
            "pbs": S.E64_PUSH_BUTTONS,
            "gis": S.E64_GENERAL_INPUTS,
            "scenes": S.E64_SCENES,
            "effects": M.E64_EFFECTS,
            "templates": S.E64_TIME_CONTROL,
        }
        section = self.choice("description_section", S.E64_TYPE, labels)
        if not self.read_only:
            imgui.text_wrapped(S.E64_DESCRIPTIONS_HINT)
        with table(
            "descriptions",
            [S.E64_INSTANCE, S.E64_DESCRIPTION],
            min_width=340,
            weights=[0.3, 2],
        ) as show:
            if show:
                for index, item in objects(root, section).items():
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text_unformatted(number(index))
                    imgui.table_next_column()
                    stored = item.get("description", "")
                    if self.read_only:
                        imgui.text_unformatted(stored)
                        continue
                    value = self.descriptions.get((section, index), stored)
                    imgui.set_next_item_width(-1)
                    changed, value = imgui.input_text(f"##{section}-{index}", value)
                    if changed:
                        if value == stored:
                            self.descriptions.pop((section, index), None)
                        else:
                            self.descriptions[section, index] = value
        if not self.read_only:
            self._description_buttons(device, root, data, write, section)
        if project is not None and section in ("groups", "ecgs", "mds", "pbs", "gis"):
            self.description_xml.render(
                device,
                data,
                project,
                (section, ""),
                labels[section],
                locked=bool(self.descriptions),
                read_only=self.read_only,
            )

    def _description_buttons(
        self,
        device: Device,
        root: ET.Element,
        data: bytes,
        write: EditHandler,
        section: str,
    ) -> None:
        imgui.begin_disabled(not self.descriptions)
        if imgui.button(S.E64_APPLY):
            try:
                with refusals_raised():
                    write(
                        device,
                        self.description_origin
                        if self.description_origin is not None
                        else data,
                        [
                            dca.Edit(section, index, "description", value=value)
                            for (section, index), value in self.descriptions.items()
                        ],
                    )
                self.descriptions.clear()
                self.description_origin = None
                self.error = ""
            except ValueError as exc:
                self.error = str(exc)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.E64_CANCEL))
        if imgui.button(S.E64_CANCEL):
            self.descriptions.clear()
            self.description_origin = data
            self.error = ""
        same_line_if_fits(button_width(S.E64_CLEAR_DESCRIPTIONS))
        if imgui.button(S.E64_CLEAR_DESCRIPTIONS):
            for index, item in objects(root, section).items():
                if item.get("description", ""):
                    self.descriptions[section, index] = ""
                else:
                    self.descriptions.pop((section, index), None)

    def _configuration(
        self,
        root: ET.Element,
        section: str,
        item: ET.Element,
        names: dict[str, str],
        submit: Callable[..., None],
    ) -> None:
        offered = {} if self.read_only else self._offered(root, section, item, names)
        if (
            offered
            and imgui.get_content_region_avail().x >= px(1120)
            and imgui.begin_table("##section_layout", 2, imgui.TableFlags_.resizable)
        ):
            try:
                imgui.table_setup_column(
                    "##data", imgui.TableColumnFlags_.width_stretch, 1
                )
                imgui.table_setup_column(
                    "##targets", imgui.TableColumnFlags_.width_fixed, px(248)
                )
                imgui.table_next_column()
                self.editor(root, section, item, names, submit)
                imgui.table_next_column()
                self._target_picker(section, item, offered, submit)
            finally:
                imgui.end_table()
        else:
            if offered:
                button = (
                    S.E64_ASSIGNED_GROUPS_AND_ECGS
                    if section == "templates"
                    else S.E64_ADD_TARGET
                )
                if imgui.button(button):
                    imgui.open_popup("##target_picker")
                if imgui.begin_popup("##target_picker"):
                    try:
                        self._target_picker(section, item, offered, submit)
                    finally:
                        imgui.end_popup()
            imgui.begin_disabled(self.read_only)
            self.editor(root, section, item, names, submit)
            imgui.end_disabled()
        self._colour_popup(section, submit)

    def _offered(
        self,
        root: ET.Element,
        section: str,
        item: ET.Element,
        names: dict[str, str],
    ) -> dict[str, str]:
        """The groups and ECGs that can be added to a slot, or taken out of a template."""
        if self.fmt.complete:
            return names
        # No known gc16 file shows a single ECG in a scene. A template can have one that is in no
        # group; another one that is there already can be taken out.
        ecgs: set[str] = set()
        if section == "templates":
            ecgs = {target_key(e, self.fmt) for e in item.findall("Members/TplItem")}
            ecgs |= {
                f"ecgs:{index}"
                for index, ecg in objects(root, "ecgs").items()
                if not dca.is_grouped(ecg)
            }
        return {k: v for k, v in names.items() if k.startswith("groups:") or k in ecgs}

    def _target_picker(
        self,
        section: str,
        item: ET.Element,
        names: dict[str, str],
        submit: Callable[..., None],
    ) -> None:
        window = imgui.get_io().display_size
        width = min(px(248), max(px(110), window.x - px(32)))
        height = min(px(325), max(px(110), window.y * 0.53))
        opened = imgui.begin_child(
            "##target_list", imgui.ImVec2(width, height), imgui.ChildFlags_.borders
        )
        try:
            if not opened:
                return
            self.target_query = filter_box(
                "##target_search", S.E64_SEARCH, self.target_query
            )
            query = self.target_query.strip().casefold()
            members = {
                target_key(entry, self.fmt)
                for entry in (
                    item.findall("Members/TplItem")
                    if section == "templates"
                    else dca.rows(item, section)
                )
            }
            for kind, heading in (("groups", S.E64_GROUPS), ("ecgs", M.E64_ECG)):
                matching = [
                    (key, label)
                    for key, label in names.items()
                    if key.startswith(kind + ":") and query in label.casefold()
                ]
                if not matching:
                    continue
                imgui.separator_text(heading)
                for key, label in matching:
                    index = key.split(":", 1)[1]
                    if section == "templates":
                        changed, selected = checkbox(f"{label}##{key}", key in members)
                        if changed:
                            submit(
                                "member", value=str(selected), target=kind, index=index
                            )
                    else:
                        assigned = section == "scenes" and key in members
                        flags = imgui.SelectableFlags_.no_auto_close_popups
                        imgui.begin_disabled(assigned)
                        clicked, _selected = imgui.selectable(
                            f"{label}##{key}", assigned, flags
                        )
                        imgui.end_disabled()
                        if clicked:
                            submit("add", target=kind, index=index)
        finally:
            imgui.end_child()

    def _colour_cell(
        self,
        section: str,
        row: int,
        mode: str,
        value: str,
        modes: tuple[str, ...],
        keep: bool = False,
    ) -> None:
        colour = Colour.parse(mode, value)
        verified = tuple(
            candidate for candidate in modes if candidate in dca.VERIFIED_COLOUR_MODES
        )
        if (
            not self.fmt.complete
            and value
            and verified
            and not keep
            and (colour is None or mode not in verified)
        ):
            # The parameters give the target another color type now, or the value is unreadable:
            # choosing a new color sets both.
            text = colour.summary if colour else value
            if not imgui.button(f"{text}##colour", imgui.ImVec2(-1, 0)):
                return
            draft = Colour.parse(verified[0], dca.DEFAULT_COLOURS[verified[0]])
            colour = None
        elif colour is None:
            if value:
                imgui.text_unformatted(
                    f"{dca.COLOURS.get(mode, mode)}  {value}".strip()
                )
                return
            if keep or not verified or (mode and mode not in verified):
                imgui.text_disabled("—")
                return
            if not imgui.button(M.E64_COLOR + "…##colour"):
                return
            initial = mode or verified[0]
            draft = Colour.parse(initial, dca.DEFAULT_COLOURS[initial])
        else:
            editable = mode in verified and not keep
            imgui.begin_disabled(not editable)
            if editable:
                preview = swatch(colour)
                red, green, blue = colour.rgb
                foreground = (
                    0.04 if 0.299 * red + 0.587 * green + 0.114 * blue > 0.55 else 1.0
                )
                imgui.push_style_color(imgui.Col_.button, preview)
                imgui.push_style_color(imgui.Col_.button_hovered, preview)
                imgui.push_style_color(imgui.Col_.button_active, preview)
                imgui.push_style_color(
                    imgui.Col_.text,
                    imgui.ImVec4(foreground, foreground, foreground, 1.0),
                )
            pressed = imgui.button(f"{colour.summary}##colour", imgui.ImVec2(-1, 0))
            if editable:
                imgui.pop_style_color(4)
            imgui.end_disabled()
            if not pressed:
                return
            draft = colour
        self.colour_origin = (section, row, colour)
        self.colour_draft = draft
        self.colour_modes = verified
        self.open_colour = True

    def _colour_popup(self, section: str, submit: Callable[..., None]) -> None:
        if self.open_colour:
            self.open_colour = False
            imgui.open_popup("##colour_dialog")
        if not imgui.begin_popup("##colour_dialog"):
            return
        try:
            origin, colour = self.colour_origin, self.colour_draft
            if origin is None or colour is None or origin[0] != section:
                imgui.close_current_popup()
                return
            imgui.separator_text(M.E64_COLOR)
            modes = self.colour_modes
            if len(modes) > 1:
                mode = pick(S.E64_MODE, colour.mode, {m: dca.COLOURS[m] for m in modes})
                if mode != colour.mode:
                    colour = Colour.parse(mode, dca.DEFAULT_COLOURS[mode]) or colour
            imgui.push_item_width(
                min(px(246), max(px(128), imgui.get_io().display_size.x - px(114)))
            )
            try:
                colour = edit_colour(colour)
            finally:
                imgui.pop_item_width()
            self.colour_draft = colour
            imgui.color_button(
                "##preview",
                swatch(colour),
                imgui.ColorEditFlags_.no_tooltip,
                imgui.ImVec2(px(34), px(20)),
            )
            imgui.same_line()
            imgui.text_unformatted(colour.summary)
            if colour.mode in ("1", "2"):
                imgui.text_disabled(S.E64_APPROXIMATE_PREVIEW)
            if imgui.button(S.E64_APPLY):
                if colour != origin[2]:
                    if section == "templates":
                        submit("set", origin[1], "value", colour.raw)
                    else:
                        submit("colour", origin[1], colour.mode, colour.raw)
                imgui.close_current_popup()
            imgui.same_line()
            if imgui.button(S.E64_CANCEL):
                self.colour_draft = None
                imgui.close_current_popup()
        finally:
            imgui.end_popup()

    def editor(
        self,
        root: ET.Element,
        section: str,
        item: ET.Element,
        names: dict[str, str],
        submit: Callable[..., None],
    ) -> None:
        def edit(
            e: ET.Element,
            field: str,
            label: str,
            row: int = -1,
            options: dict[str, str] | None = None,
        ) -> None:
            stored = e.get(field, "")
            if label.startswith("##"):
                imgui.set_next_item_width(-1.0)
            if options is not None:
                value = pick(label, stored, options)
            else:
                value = self.text(
                    f"{section}/{item.get('index')}/{row}/{field}", stored, label
                )
            if value is not None and value != stored:
                submit("header" if row < 0 else "set", row, field, value)

        def tick(label: str, value: bool, action: Callable[[bool], None]) -> None:
            changed, new = checkbox(label, value)
            if changed:
                action(new)

        width = imgui.get_content_region_avail().x
        description_width = (
            width - px(376)
            if section == "scenes" and width >= px(660)
            else min(px(390), width * 0.65)
        )
        imgui.set_next_item_width(description_width)
        edit(item, "description", S.E64_DESCRIPTION)
        if section == "scenes":
            if width >= px(660):
                imgui.same_line()
            imgui.set_next_item_width(px(55))
            edit(item, "knxScene", S.E64_KNX_SCENE)
            if width >= px(350):
                imgui.same_line()
            imgui.set_next_item_width(px(80))
            edit(item, "fadeTime", S.E64_FADE_TIME, options=COLOUR_FADE)
        if section == "effects":
            mode = item.get("mode", "0")
            if mode in ("0", "1"):
                tick(
                    S.E64_LOOP,
                    mode == "1",
                    lambda v: submit("header", -1, "mode", str(int(v))),
                )
            else:
                imgui.text_unformatted(mode)
        if section == "templates":
            edit(
                item,
                "mode",
                S.E64_MODE,
                options={
                    "Disabled": S.E64_OFF,
                    "Enabled": S.E64_ACTIVE,
                    "Controlled": S.E64_CONTROLLED,
                },
            )
            for attr, label in (
                ("isOverwritable", S.E64_MANUAL_OVERRIDE),
                ("resetOnMidnight", S.E64_MIDNIGHT_RESET),
            ):
                if attr == "resetOnMidnight" and not self.fmt.complete:
                    continue  # these gateways do not have it
                raw = item.get(attr, "True" if attr == "resetOnMidnight" else "False")
                if width >= px(620):
                    imgui.same_line()
                if raw in ("True", "False"):
                    tick(
                        label,
                        raw == "True",
                        lambda v, a=attr: submit("header", -1, a, str(v)),
                    )
                else:
                    imgui.text_unformatted(label + ": " + raw)
            members = dict.fromkeys(
                target_key(e, self.fmt) for e in item.findall("Members/TplItem")
            )
            if members:
                imgui.text_wrapped(", ".join(names.get(key, key) for key in members))
        sequence = dca.rows(item, section)
        weekdays = list(S.E64_WEEKDAYS.values())
        if section == "templates":
            columns = [
                S.E64_FUNCTION,
                S.E64_VALUE,
                M.E64_TIME,
                S.E64_FADE_TIME,
                *weekdays,
                S.E64_ACTIONS,
            ]
            weights = [2.7, 1.2, 1.1, 1.1, *([0.52] * 7), 1.4]
            functions = {
                "CallScene": M.E64_CALL_SCENE,
                "CallEffect": S.E64_CALL_EFFECT,
                "SetValue": M.E64_BRIGHTNESS,
                "SetMinValue": S.E64_MIN_BRIGHTNESS,
                "SetMaxValue": S.E64_MAX_BRIGHTNESS,
                "SetMaxOnValue": S.E64_SWITCH_ON_LIMIT,
                "ColourTemp": M.E64_COLOR_TEMPERATURE,
                **{
                    func: dca.COLOURS[mode]
                    for func, mode in dca.TEMPLATE_COLOURS.items()
                    if func != "ColourTemp"
                },
            }
            offered = dca.template_functions(root, item, self.fmt, self.colour_types)
        else:
            functions = {}
            offered = ()
            columns = [
                S.E64_TARGET,
                S.E64_VALUE + " (%)",
                M.E64_COLOR,
                S.E64_KEEP_VALUE,
                M.E64_KEEP_COLOR,
            ]
            if section == "effects":
                columns += [S.E64_FADE_TIME, S.E64_DELAY]
            columns.append(S.E64_ACTIONS)
            weights = [
                2.7,
                0.9,
                2.2,
                1.15,
                1.15,
                *([1.0, 1.0] if section == "effects" else []),
                1.45 if section == "effects" else 1.25,
            ]
        min_width = {"scenes": 690, "effects": 835, "templates": 780}[section]
        actions_width = row_buttons_width(section)
        # The other columns share the rest: as wide as before, and wide enough for the colour.
        shared = sum(weights[:-1])
        colour_weight = weights[1 if section == "templates" else 2]
        others_width = max(
            px(min_width) * shared / sum(weights),
            colour_buttons_width(root, section, item, self.fmt, self.colour_types)
            * shared
            / colour_weight,
        )
        style = imgui.get_style()
        row_height = imgui.get_frame_height() + 2 * style.cell_padding.y
        with table(
            "sequence",
            columns,
            height=min(450, 55 + 30 * len(sequence)),
            min_width=min_width,
            weights=weights,
            needed_height=min(
                px(450), row_height * (len(sequence) + 1) + style.scrollbar_size
            ),
            needed_width=columns_width(
                [others_width, *([0.0] * (len(columns) - 2)), actions_width]
            )
            + style.scrollbar_size,
            actions_width=actions_width,
        ) as show:
            if show:
                for n, e in enumerate(sequence):
                    imgui.push_id(n)
                    imgui.table_next_row()
                    imgui.table_next_column()
                    if section == "templates":
                        edit(
                            e,
                            "func",
                            "##func",
                            n,
                            {
                                func: label
                                for func, label in functions.items()
                                if func in offered or func == e.get("func")
                            },
                        )
                        imgui.table_next_column()
                        function = e.get("func", "")
                        mode = dca.TEMPLATE_COLOURS.get(function)
                        if mode is not None:
                            raw = shown_colour(e.get("value", ""), self.fmt)
                            if mode == "2":
                                raw = raw.removesuffix(dca.LEGACY_KELVIN_SUFFIX)
                            self._colour_cell(section, n, mode, raw, (mode,))
                        elif function in dca.CALL_FUNCTIONS and (
                            self.fmt.complete or function != "CallEffect"
                        ):
                            target_section = dca.CALL_FUNCTIONS[function]
                            choices = {
                                entry.get(
                                    "index", ""
                                ): f"{int(entry.get('index', '0')) + 1}: {entry.get('description', '')}"
                                for entry in root.findall(target_section + "/*")
                                if entry.get("index", "").isdecimal()
                                and 0 <= int(entry.get("index", "0")) < 16
                            }
                            edit(e, "value", "##value", n, choices)
                            if function == "CallEffect":
                                edit(
                                    e,
                                    "scaleMode",
                                    "##effect-action",
                                    n,
                                    {
                                        "ScaleNoneEffectStop": M.DALI_STOP,
                                        "ScaleNoneEffectStart": S.E64_START,
                                    },
                                )
                        elif (
                            function in dca.COMMAND_DEFAULTS
                            and function not in dca.CALL_FUNCTIONS
                        ):
                            edit(e, "value", "##value", n)
                        else:
                            imgui.text_unformatted(e.get("value", "—"))
                        imgui.table_next_column()
                        edit(e, "time", "##time", n)
                        imgui.table_next_column()
                        edit(
                            e,
                            "fadeIn",
                            "##fade",
                            n,
                            {
                                k: k.removeprefix("CFadeIn").removeprefix("VFadeIn")
                                + " s"
                                for k in dca.fade_choices(e)
                            },
                        )
                        days = e.get("weekdays", "")
                        valid_days = len(days) == 7 and set(days) <= {"1", "0"}
                        for day, _label in enumerate(weekdays):
                            imgui.table_next_column()
                            if valid_days:
                                position = 6 - day
                                tick(
                                    f"##day{day}",
                                    days[position] == "1",
                                    lambda v, i=position, row=n, mask=days: submit(
                                        "set",
                                        row,
                                        "weekdays",
                                        mask[:i] + str(int(v)) + mask[i + 1 :],
                                    ),
                                )
                            else:
                                imgui.text_disabled("—")
                    else:
                        key = target_key(e, self.fmt)
                        target = names.get(key, key)
                        imgui.text_unformatted(
                            f"{n + 1}. {target}" if section == "effects" else target
                        )
                        flags = e.get("setting", "0")
                        mask = int(flags) if flags.isdecimal() else 0
                        imgui.table_next_column()
                        imgui.begin_disabled(bool(mask & 2))
                        edit(e, "value", "##value", n)
                        imgui.end_disabled()
                        imgui.table_next_column()
                        self._colour_cell(
                            section,
                            n,
                            e.get("color-type", ""),
                            shown_colour(e.get("color", ""), self.fmt),
                            dca.colour_modes(root, e, self.fmt, self.colour_types),
                            # No gc16 file shows what a color beside a temperature looks like.
                            bool(mask & (1 if self.fmt.complete else 5)),
                        )
                        for flag, mask in (("keepValue", 2), ("keepColor", 1)):
                            imgui.table_next_column()
                            if flags.isdecimal() and (mask == 2 or "color" in e.attrib):
                                # A gc16 file never has these set, so they are only shown.
                                imgui.begin_disabled(not self.fmt.complete)
                                tick(
                                    "##" + flag,
                                    bool(int(flags) & mask),
                                    lambda v, f=flag, row=n: submit(
                                        "set", row, f, str(v)
                                    ),
                                )
                                imgui.end_disabled()
                            else:
                                imgui.text_disabled("—")
                        if section == "effects":
                            for field_name in ("fadetime", "delay"):
                                imgui.table_next_column()
                                edit(
                                    e,
                                    field_name,
                                    "##" + field_name,
                                    n,
                                    EDITABLE_ENUMS[field_name],
                                )
                    imgui.table_next_column()
                    # The buttons wrap in a column made narrower than they are side by side.
                    start = imgui.get_cursor_screen_pos()
                    right = start.x + imgui.get_content_region_avail().x
                    # Sizing the column to its content makes it wide enough for all of them.
                    imgui.dummy(imgui.ImVec2(actions_width, 0))
                    imgui.set_cursor_screen_pos(start)
                    if section == "templates":
                        if imgui.button(S.E64_INSERT):
                            submit("insert", n)
                        same_line_if_fits(button_width(S.E64_COPY), right=right)
                        if imgui.button(S.E64_COPY):
                            submit("copy", n)
                        same_line_if_fits(button_width(S.E64_REMOVE), right=right)
                    if section == "effects":
                        size = imgui.get_frame_height()
                        imgui.begin_disabled(n == 0)
                        if imgui.arrow_button("##previous_step", imgui.Dir.up):
                            submit("up", n)
                        imgui.end_disabled()
                        same_line_if_fits(size, right=right)
                        imgui.begin_disabled(n + 1 == len(sequence))
                        if imgui.arrow_button("##next_step", imgui.Dir.down):
                            submit("down", n)
                        imgui.end_disabled()
                        same_line_if_fits(size, right=right)
                        removed = x_button("remove_step", imgui.ImVec2(size, size))
                        if imgui.is_item_hovered():
                            imgui.set_tooltip(S.E64_REMOVE)
                    else:
                        removed = imgui.button(S.E64_REMOVE)
                    if removed:
                        submit("remove", n)
                    imgui.pop_id()
        if section == "templates" and imgui.button(S.E64_ADD_COMMAND):
            submit("add")
        if section == "templates":
            for action, label in (
                ("sort_time", S.E64_SORT_TIME),
                ("sort_function", S.E64_SORT_FUNCTION),
                ("clear", S.E64_CLEAR_COMMANDS),
            ):
                same_line_if_fits(button_width(label))
                imgui.begin_disabled(not sequence)
                if imgui.button(label):
                    submit(action)
                imgui.end_disabled()
