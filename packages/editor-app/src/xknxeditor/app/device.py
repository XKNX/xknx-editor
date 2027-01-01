from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import InitVar, dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from xknxeditor.app.device_channels import ComObjectModule, com_object_modules
from xknxeditor.app.dpt import DPT
from xknxeditor.app.native_pages import native_pages
from xknxeditor.prod import Application

if TYPE_CHECKING:
    from xknxeditor.catalog.core.hardware import FactoryData
    from xknxeditor.download.tables import GroupTableLimits
    from xknxeditor.namespaces.intermediate.com_object_instance_ref_t import (
        ComObjectInstanceRef,
    )
    from xknxeditor.namespaces.intermediate.module_instance_t import ModuleInstance
    from xknxeditor.namespaces.intermediate.parameter_instance_ref_t import (
        ParameterInstanceRef,
    )
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiNode, UiParameter


class PinDir(Enum):
    INPUT = "input"
    OUTPUT = "output"


@dataclass
class ComObjectFlags:
    communication: bool = True
    read: bool = False
    write: bool = False
    transmit: bool = False
    update: bool = False
    read_on_init: bool = False
    read_locked: bool = False
    write_locked: bool = False
    transmit_locked: bool = False
    update_locked: bool = False
    read_on_init_locked: bool = False

    @classmethod
    def default_input(cls) -> ComObjectFlags:
        return cls(communication=True, write=True)

    @classmethod
    def default_output(cls) -> ComObjectFlags:
        return cls(communication=True, read=True, transmit=True)


class ObjectDirection(Enum):
    """How a group object uses the bus: ``INPUT`` receives, ``OUTPUT`` sends."""

    INPUT = "input"
    OUTPUT = "output"
    INPUT_OUTPUT = "input_output"
    NONE = "none"


def object_direction(flags: ComObjectFlags) -> ObjectDirection:
    """The direction of a group object by its flags: it sends with Transmit or Read, receives with
    Write or Update, and does neither without Communication. Which of its group addresses is the
    sending one does not matter here (see ``link_direction`` for a single link)."""
    if not flags.communication:
        return ObjectDirection.NONE
    sends = flags.transmit or flags.read
    receives = flags.write or flags.update
    if sends and receives:
        return ObjectDirection.INPUT_OUTPUT
    if sends:
        return ObjectDirection.OUTPUT
    return ObjectDirection.INPUT if receives else ObjectDirection.NONE


def default_flags_for(direction: PinDir) -> ComObjectFlags:
    if direction == PinDir.INPUT:
        return ComObjectFlags.default_input()
    return ComObjectFlags.default_output()


@dataclass
class ComObject:
    id: str
    name: str
    dpt: DPT
    flags: ComObjectFlags
    function_text: str = (
        ""  # object function (e.g. "Switch"); distinguishes same-channel objects
    )
    number: int = 0
    supported_dpts: list[DPT] = field(default_factory=list[DPT])
    object_size: str = ""  # resolved ComObjectSize, e.g. "1 Bit" / "1 Byte"
    priority: str = ""  # resolved ComObjectPriority, e.g. "Low"
    db_id: int | None = None
    # Per-instance text overrides (``@Text``/``@FunctionText``/``@Description``). ``None`` inherits
    # the application default; ``@Text``/``@FunctionText`` are preferred over the app default for
    # ``name``/``function_text``, ``@Description`` is a free-text note shown as a tooltip. Populated
    # from the stored ComObject row (see project/service.py).
    text_override: str | None = None
    function_text_override: str | None = None
    description: str = ""
    # Per-instance DatapointType override (``@DatapointType``). ``None`` inherits the application
    # default; a value pins a specific type and is preferred for ``dpt``.
    datapoint_type_override: str | None = None


def device_label(device: Device | UnloadedDevice) -> str:
    """``address  name`` as the device lists show it; an unnamed device shows its product (or
    application) name."""
    primary = device.display_name or "?"
    if device.individual_address:
        return f"{device.individual_address}  {primary}"
    return primary


def priority_text(priority: str) -> str:
    """The shown name of a group object priority (stored as Low, High or Alert)."""
    from xknxeditor.app.widgets.messages import S

    names = {
        "Low": S.GROUP_OBJECTS_PRIORITY_LOW,
        "High": S.GROUP_OBJECTS_PRIORITY_HIGH,
        "Alert": S.GROUP_OBJECTS_PRIORITY_ALERT,
    }
    return names.get(priority, priority)


def object_size_text(object_size: str) -> str:
    """A ``ComObjectSize`` as the group object lists show it: as it is (``"1 Bit"``,
    ``"2 Bytes"``), the variable-length ``"LegacyVarData"`` as ``"Variable"``, its spelling in
    product data."""
    return "Variable" if object_size == "LegacyVarData" else object_size


def com_object_display_name(co: ComObject) -> str:
    """The object's name, plus its function when that adds information.

    Many devices name every com-object in a channel the same (e.g. a heating actuator's
    'G: Schlafzimmer' repeated 20 times); the object function ('Heizen', 'Status', ...) is what
    tells channel-siblings apart, so append it when it differs from the name."""
    function = co.function_text
    return f"{co.name}  ·  {function}" if function and function != co.name else co.name


def com_object_search_texts(co: ComObject) -> list[str]:
    """The texts of a group object's row in the Group Objects tab that a search looks through,
    besides its group addresses: number, name, description, data type, length and priority."""
    return [
        str(co.number),
        com_object_display_name(co),
        co.description,
        f"{co.dpt.code} {co.dpt.name}" if co.dpt.major else "",
        object_size_text(co.object_size),
        priority_text(co.priority),
    ]


def address_order(individual_address: str | None) -> tuple[int, int, int]:
    """Sort key for numeric individual-address order (1.0.5 before 1.0.49); a missing or invalid
    address sorts after all valid ones."""
    try:
        area, line, number = (int(p) for p in (individual_address or "").split("."))
    except ValueError:
        return (1 << 16, 0, 0)
    return (area, line, number)


FLAG_LABELS = [
    ("communication", "C", "Communication"),
    ("read", "R", "Read"),
    ("write", "W", "Write"),
    ("transmit", "T", "Transmit"),
    ("update", "U", "Update"),
    ("read_on_init", "I", "Read on Init"),
]


def flag_letter(attr: str) -> str:
    """The flag's column letter in the current language (C R W T U I in English)."""
    from xknxeditor.app.messages import S

    return {
        "communication": S.FLAG_LETTER_COMMUNICATION,
        "read": S.FLAG_LETTER_READ,
        "write": S.FLAG_LETTER_WRITE,
        "transmit": S.FLAG_LETTER_TRANSMIT,
        "update": S.FLAG_LETTER_UPDATE,
        "read_on_init": S.FLAG_LETTER_READ_ON_INIT,
    }[attr]


def flag_name(attr: str) -> str:
    """The flag's name in the current language."""
    from xknxeditor.app.messages import S

    return {
        "communication": S.FLAG_NAME_COMMUNICATION,
        "read": S.FLAG_NAME_READ,
        "write": S.FLAG_NAME_WRITE,
        "transmit": S.FLAG_NAME_TRANSMIT,
        "update": S.FLAG_NAME_UPDATE,
        "read_on_init": S.FLAG_NAME_READ_ON_INIT,
    }[attr]


def flag_diff_letters(
    flags: ComObjectFlags, direction: PinDir
) -> list[tuple[str, bool]]:
    default = default_flags_for(direction)
    diffs: list[tuple[str, bool]] = []
    for attr, letter, _ in FLAG_LABELS:
        if getattr(flags, attr) != getattr(default, attr):
            diffs.append((letter, getattr(flags, attr)))
    return diffs


def com_object_has_input(co: ComObject) -> bool:
    return co.flags.write or co.flags.update


def com_object_has_output(co: ComObject) -> bool:
    return co.flags.transmit or co.flags.read


@dataclass
class PinRow:
    left: ComObject | None = None
    right: ComObject | None = None


def generate_rows(com_objects: list[ComObject]) -> list[PinRow]:
    rows: list[PinRow] = []
    pending_input: ComObject | None = None

    for co in com_objects:
        has_in = com_object_has_input(co)
        has_out = com_object_has_output(co)
        if has_in and has_out:
            if pending_input is not None:
                rows.append(PinRow(left=pending_input))
                pending_input = None
            rows.append(PinRow(left=co, right=co))
        elif has_in:
            if pending_input is not None:
                rows.append(PinRow(left=pending_input))
            pending_input = co
        elif has_out:
            if pending_input is not None:
                rows.append(PinRow(left=pending_input, right=co))
                pending_input = None
            else:
                rows.append(PinRow(right=co))
    if pending_input is not None:
        rows.append(PinRow(left=pending_input))
    return rows


def _collect_ui_com_objects(
    nodes: list[UiNode] | tuple[UiNode, ...],
) -> list[UiComObject]:
    from xknxeditor.prod.parser_v2.ui import UiComObject as _UiComObject
    from xknxeditor.prod.parser_v2.ui import UiParameterBlock as _UiParameterBlock
    from xknxeditor.prod.parser_v2.ui import UiTab as _UiTab

    result: list[UiComObject] = []
    for node in nodes:
        if isinstance(node, _UiComObject):
            result.append(node)
        elif isinstance(node, (_UiTab, _UiParameterBlock)):
            result.extend(_collect_ui_com_objects(node.children))
    return result


def collect_ui_parameters(
    nodes: list[UiNode] | tuple[UiNode, ...],
) -> list[UiParameter]:
    """Flatten a device UI tree to its parameter leaves (imgui-free), recursing tabs and blocks.
    A hidden block (Access None) is left out with its content, as the parameter view never
    shows it."""
    from xknxeditor.prod.parser_v2.ui import UiParameter as _UiParameter
    from xknxeditor.prod.parser_v2.ui import UiParameterBlock as _UiParameterBlock
    from xknxeditor.prod.parser_v2.ui import UiTab as _UiTab

    result: list[UiParameter] = []
    for node in nodes:
        if isinstance(node, _UiParameter):
            result.append(node)
        elif isinstance(node, _UiTab) or (
            isinstance(node, _UiParameterBlock) and not node.hidden
        ):
            result.extend(collect_ui_parameters(node.children))
    return result


@dataclass(frozen=True)
class UnloadedDevice:
    """A project device whose application could not be loaded (product data missing or broken)."""

    node_id: int
    name: str
    product_name: str
    individual_address: str
    program_ref: str | None
    description: str = ""
    # The application program the project names for it, None when it does not.
    application_ref: str | None = None

    @property
    def display_name(self) -> str:
        return self.name or self.product_name


@dataclass(frozen=True, slots=True)
class Evaluation:
    """A device's parameters evaluated apart from the device (see :meth:`Device.evaluation`):
    the evaluator (``None`` for an application without parameters), what calculating the device
    anew changed with the parameter-driven group objects active before it (``None`` when it was
    not calculated anew), and the groups of its group objects (``None`` when not known)."""

    dynamic_ui: DynamicUI | None
    calculated: tuple[ChangeSet, set[str]] | None = None
    modules: list[ComObjectModule] | None = None


def _new_dynamic_ui(
    app: Application,
    parameter_instance_refs: list[ParameterInstanceRef],
    module_instances: list[ModuleInstance],
    com_object_instance_refs: list[ComObjectInstanceRef],
) -> DynamicUI:
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI as _DynamicUI

    program, tree_builder, program_pin = app.resolved(pin=True)
    if pages := native_pages(app.id):
        tree_builder = pages.parameter_tree(tree_builder)
    # The stored values are what the device's evaluation left (it is built again after
    # each edit and after a release): an Assign target set directly keeps its value,
    # unless the device is calculated anew (see calculate_anew).
    dynamic_ui = _DynamicUI(
        program,
        parameter_instance_refs=parameter_instance_refs or None,
        module_instances=module_instances or None,
        com_object_instance_refs=com_object_instance_refs or None,
        tree_builder=tree_builder,
        keep_assigned=True,
        program_pin=program_pin,
    )
    if pages is not None:
        pages.initialize_parameters(dynamic_ui)
    return dynamic_ui


def _calculate_anew(dynamic_ui: DynamicUI) -> tuple[ChangeSet, set[str]]:
    """Calculate anew: what that changed, and the parameter-driven group objects active
    before it."""
    before = (
        dynamic_ui.active_parameter_driven_com_object_ref_ids()
        if dynamic_ui.has_assigns
        else set[str]()
    )
    return dynamic_ui.calculate_anew(), before


def _parameter_pages(app: Application | None, dynamic_ui: DynamicUI) -> list[UiNode]:
    if pages := native_pages(app.id if app else None):
        return pages.parameter_ui(dynamic_ui)
    # Inactive channels are pruned centrally in DynamicUI.ui() (from the device's
    # instantiated group objects), so both display and encoding stay consistent.
    return dynamic_ui.ui()


@dataclass
class Device:
    node_id: int
    name: str
    # ``None`` for a product without an application program (e.g. a power supply).
    app: Application | None
    individual_address: str
    description: str = ""
    product_name: str = ""
    com_objects: list[ComObject] = field(default_factory=list[ComObject])
    parameter_instance_refs: list[ParameterInstanceRef] = field(
        default_factory=list["ParameterInstanceRef"], repr=False, compare=False
    )
    module_instances: list[ModuleInstance] = field(
        default_factory=list["ModuleInstance"], repr=False, compare=False
    )
    com_object_instance_refs: list[ComObjectInstanceRef] = field(
        default_factory=list["ComObjectInstanceRef"], repr=False, compare=False
    )
    # Per-device raw blobs the ETS plug-in stores alongside parameters (e.g. the Siemens
    # N141/03 DCA ``BLOB_PARA`` holds the full sensor commissioning tree). Direct references
    # to the SQLAlchemy-mapped ``DeviceBinaryData`` rows so a mutation on ``.data`` lands in
    # the session and persists on commit.
    binary_data: list[Any] = field(
        default_factory=list["Any"], repr=False, compare=False
    )
    _dynamic_ui: DynamicUI | None = field(
        default=None, repr=False, compare=False, init=False
    )
    _cached_visible_cos: list[ComObject] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    _cached_modules: list[ComObjectModule] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    _cached_rows: list[PinRow] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # True once a parameter/com-object was edited in this session: the live DynamicUI then holds
    # state not reflected in parameter_instance_refs, so it must NOT be released (a rebuild would
    # lose the edit until the next full device-view rebuild).
    _dynamic_ui_dirty: bool = field(
        default=False, repr=False, compare=False, init=False
    )
    # Changed in place since it was built, so it no longer mirrors the data it was built from.
    edited_in_place: bool = field(default=False, repr=False, compare=False, init=False)
    # The next evaluation of its parameters calculates the device anew (see
    # ``DynamicUI.calculate_anew``): its first one after the project opened and the one after
    # an undo or redo of its parameters. Every other evaluation goes on from its stored values.
    calculate_anew: bool = field(default=False, repr=False, compare=False, init=False)
    # Told the device, the values such a calculation changed (none, too) and the
    # parameter-driven group objects active before it, to store what it changed.
    calculated_anew: Callable[[Device, ChangeSet, set[str]], None] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # The hardware must only be programmed with the manufacturer's plugin (NoDownloadWithoutPlugin).
    download_plugin_required: bool = field(
        default=False, repr=False, compare=False, init=False
    )
    # How many group addresses and links a download accepts for the application; None: not known
    # (a device opened from a snapshot without them, until it is evaluated again).
    table_limits: GroupTableLimits | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # Gives the image the device leaves the factory with (its product's ``LoadedImage``, the
    # base of the properties a download writes) and its stamp; read when a download needs it.
    factory_image: Callable[[], FactoryData | None] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # Gives the product's second application program (its PEI program), which a download loads
    # with the application; read when a download needs it.
    second_application: Callable[[], Application | None] | None = field(
        default=None, repr=False, compare=False
    )
    # The ``Hardware2ProgramRefId`` of its product, whose manufacturer a download accepts too.
    hardware2program_ref: str | None = field(default=None, repr=False, compare=False)
    plugin_baggage: Callable[[str], bytes | None] | None = field(
        default=None, repr=False, compare=False
    )
    order_number: str = ""
    # Name of a device configuration app the project carries for this device's application.
    configuration_app: str | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # Gives the project's current ``CodePage`` (None: the system language), which some
    # applications encode their text parameters with.
    project_code_page: Callable[[], str | None] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # Told each time the device's evaluated parameters are used, so those of a device outside
    # the selection are released once unused (see ProjectService.release_unused_dynamic_ui).
    dynamic_ui_used: Callable[[Device], None] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # UI frozen while a script changes this device's parameters on the script worker.
    _script_ui: list[UiNode] | None = field(
        default=None, repr=False, compare=False, init=False
    )
    # Message of the last rejected edit per parameter, shown until it is edited again.
    param_errors: dict[str, str] = field(
        default_factory=dict[str, str], repr=False, compare=False, init=False
    )
    # The rejected input per parameter, kept in its field and submitted again after later edits.
    param_inputs: dict[str, str] = field(
        default_factory=dict[str, str], repr=False, compare=False, init=False
    )
    # Links dropped by the most recent parameter edit's com-object reconcile (a function/mode change
    # that deactivates linked objects); each entry is {com_object_ref_id, group_address_id, address}.
    # Set per edit so a reader (e.g. the MCP set tool) can report what a change cost.
    last_lost_links: list[dict[str, Any]] = field(
        default_factory=list[dict[str, Any]], repr=False, compare=False, init=False
    )
    # The group objects as a snapshot of an earlier evaluation, restored with ``visible`` (their
    # positions in ``com_objects``): the application is then only loaded when it is used.
    native_objects: list[ComObject] | None = field(default=None, repr=False, init=False)
    native_modules: list[ComObjectModule] = field(
        default_factory=list[ComObjectModule], repr=False, init=False
    )
    native_error: str | None = field(default=None, init=False)
    visible: InitVar[list[int] | None] = None

    @property
    def display_name(self) -> str:
        """The device's name, else its product's name, else its application's name."""
        return self.name or self.product_name or (self.app.name if self.app else "")

    @property
    def evaluated(self) -> bool:
        """Whether the device's parameters are evaluated (it then needs no application loaded)."""
        return self._dynamic_ui is not None

    @property
    def has_application(self) -> bool:
        """Whether the product has an application program (with parameters and objects)."""
        return self.app is not None

    def __post_init__(self, visible: list[int] | None) -> None:
        from xknxeditor.app.plugin_providers import (
            apply_stored_object_dpts,
            install_view,
        )

        if visible is None:
            install_view(self)
        if self.native_objects is not None:
            return
        if visible is not None:
            self._cached_visible_cos = [self.com_objects[i] for i in visible]
            return
        self._ensure_dynamic_ui()
        if not self.com_objects:
            self.com_objects = self._create_com_objects_from_app()
        apply_stored_object_dpts(self)

    def _ensure_dynamic_ui(self) -> DynamicUI | None:
        """Build the (heavy) DynamicUI evaluator on demand; ``None`` if the app has no dynamic
        section. It is released for inactive devices to save memory (see :meth:`release_dynamic_ui`),
        so it may need rebuilding when a device is inspected or edited again."""
        if (
            self._dynamic_ui is None
            and self.app is not None
            and self.app.program.dynamic is not None
        ):
            self._dynamic_ui = _new_dynamic_ui(
                self.app,
                self.parameter_instance_refs,
                self.module_instances,
                self.com_object_instance_refs,
            )
        if self._dynamic_ui is not None and self.project_code_page is not None:
            # Read every time: the project's code page can change (and be undone) any time.
            self._dynamic_ui.project_code_page = self.project_code_page()
        if self._dynamic_ui is not None and self.calculate_anew:
            self.calculate_anew = False
            self._take_calculated(*_calculate_anew(self._dynamic_ui))
        # Read once: the UI thread may release it at any time (release_unused_dynamic_ui).
        dynamic_ui = self._dynamic_ui
        used = self.dynamic_ui_used
        if dynamic_ui is not None and used is not None:
            used(self)
        return dynamic_ui

    def _take_calculated(self, changes: ChangeSet, before: set[str]) -> None:
        if changes:
            # Not in the stored values until they are stored: kept resident till then.
            self._touched()
        if self.calculated_anew is not None:
            self.calculated_anew(self, changes, before)

    @property
    def parameters_ready(self) -> bool:
        """Whether the parameters can be read without loading the application or evaluating
        them first."""
        if self.app is None or self.evaluated:
            return True
        return self.app.loaded and self.app.program.dynamic is None

    def evaluation(
        self,
    ) -> tuple[Callable[[], Evaluation], Callable[[Evaluation], bool]]:
        """What evaluates the parameters as they are now, on any thread and without changing the
        device, and what gives the device the result (on the thread that owns the device):
        ``False`` when it was edited, evaluated or changed otherwise meanwhile, which leaves it
        as it is."""
        app = self.app
        refs = self.parameter_instance_refs
        instances = self.module_instances
        objects = self.com_object_instance_refs
        anew = self.calculate_anew
        code_page = self.project_code_page
        visible = self._cached_visible_cos if self.native_objects is None else None
        shown = None if visible is None else {co.id for co in visible}

        def evaluate() -> Evaluation:
            if app is None or app.program.dynamic is None:
                return Evaluation(None)
            dynamic_ui = _new_dynamic_ui(app, refs, instances, objects)
            if code_page is not None:
                dynamic_ui.project_code_page = code_page()
            calculated = _calculate_anew(dynamic_ui) if anew else None
            pages = _parameter_pages(app, dynamic_ui)
            modules = None
            if shown is not None and not (calculated and calculated[0]):
                modules = com_object_modules(
                    dynamic_ui.group_object_tree(), pages, shown
                )
            return Evaluation(dynamic_ui, calculated, modules)

        def take(evaluation: Evaluation) -> bool:
            if (
                self._dynamic_ui is not None
                or self._dynamic_ui_dirty
                or self.app is not app
                or self.parameter_instance_refs is not refs
                or self.module_instances is not instances
                or self.com_object_instance_refs is not objects
                or self.calculate_anew is not anew
            ):
                return False
            self._dynamic_ui = evaluation.dynamic_ui
            if self._cached_modules is None and self._cached_visible_cos is visible:
                self._cached_modules = evaluation.modules
            if evaluation.calculated is not None:
                self.calculate_anew = False
                self._take_calculated(*evaluation.calculated)
            used = self.dynamic_ui_used
            if self._dynamic_ui is not None and used is not None:
                # Released again when nobody comes to show it.
                used(self)
            return True

        return evaluate, take

    def release_dynamic_ui(self) -> None:
        """Drop the heavy DynamicUI evaluator to free memory, keeping the lightweight cached views.
        No-op for a device with unsaved in-session edits (its live state can't be rebuilt from the
        stored parameter refs). Rebuilt lazily on the next :meth:`_ensure_dynamic_ui`."""
        if not self._dynamic_ui_dirty:
            self._dynamic_ui = None

    def _create_com_objects_from_app(self) -> list[ComObject]:
        if self._dynamic_ui is None:
            return []
        from xknxeditor.app.dpt import lookup_or_make_dpt, primary_dpt
        from xknxeditor.app.plugin_providers import fixed_priority

        ui_cos = _collect_ui_com_objects(self._dynamic_ui.ui())
        # An imported device carries the exact set of com objects it instantiated
        # (its group object tree). Constrain the visible set to those so channel-mode
        # products do not show the individual per-channel objects that the raw
        # parameter defaults would otherwise activate (matches genuine exports and the download).
        # A device configured from scratch has no saved instances -> keep the full
        # parameter-driven set.
        instantiated = self._dynamic_ui.instantiated_com_object_ref_ids()
        if instantiated:
            ui_cos = [co for co in ui_cos if co.ref_id in instantiated]
        # A product may reference one object at several places of its parameter tree; it is still
        # one object.
        first: dict[str, UiComObject] = {}
        for co in ui_cos:
            first.setdefault(co.ref_id, co)
        ui_cos = list(first.values())
        fixed = fixed_priority(self)
        result: list[ComObject] = []
        for ui_co in ui_cos:
            supported = [lookup_or_make_dpt(code) for code in ui_co.dpt_codes]
            seen: set[tuple[int, int, bool]] = set()
            unique_supported: list[DPT] = []
            for dpt in supported:
                key = (dpt.major, dpt.minor, dpt.has_subtype)
                if key not in seen:
                    seen.add(key)
                    unique_supported.append(dpt)
            primary = primary_dpt(unique_supported)
            result.append(
                ComObject(
                    id=ui_co.ref_id,
                    name=ui_co.name,
                    function_text=ui_co.function_text,
                    dpt=primary,
                    number=ui_co.number,
                    flags=ComObjectFlags(
                        communication=ui_co.communication,
                        read=ui_co.read,
                        write=ui_co.write,
                        transmit=ui_co.transmit,
                        update=ui_co.update,
                        read_on_init=ui_co.read_on_init,
                        read_locked=ui_co.read_locked,
                        write_locked=ui_co.write_locked,
                        transmit_locked=ui_co.transmit_locked,
                        update_locked=ui_co.update_locked,
                        read_on_init_locked=ui_co.read_on_init_locked,
                    ),
                    supported_dpts=unique_supported,
                    object_size=ui_co.object_size,
                    priority=fixed or ui_co.priority,
                )
            )
        return result

    @property
    def rows(self) -> list[PinRow]:
        if self._cached_rows is None:
            self._cached_rows = generate_rows(self.get_visible_com_objects())
        return self._cached_rows

    @property
    def script_running(self) -> bool:
        return self._script_ui is not None

    def begin_script(self) -> DynamicUI | None:
        """Freeze what is rendered while a script changes parameters on another thread; the
        returned evaluator must only be used by that script until :meth:`end_script`."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return None
        self._script_ui = dyn.ui()
        self.get_visible_com_objects()
        self._dynamic_ui_dirty = True
        self.edited_in_place = True
        return dyn

    def end_script(self) -> None:
        self._script_ui = None
        self._touched()

    def get_ui(self) -> list[UiNode]:
        if self._script_ui is not None:
            return self._script_ui
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return []
        return _parameter_pages(self.app, dyn)

    def get_visible_com_objects(self) -> list[ComObject]:
        if self.native_objects is not None:
            return self.native_objects
        if self._cached_visible_cos is not None:
            return self._cached_visible_cos
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return list(self.com_objects)
        from xknxeditor.app.plugin_providers import fixed_priority

        fixed = fixed_priority(self)
        ui_cos = _collect_ui_com_objects(dyn.ui())
        ui_by_id = {co.ref_id: co for co in ui_cos}
        result: list[ComObject] = []
        for co in self.com_objects:
            ui_co = ui_by_id.get(co.id)
            if ui_co is None:
                continue
            # Prefer the per-instance override (@Text/@FunctionText) over the app default.
            co.name = co.text_override or ui_co.name
            co.function_text = co.function_text_override or ui_co.function_text
            co.number = ui_co.number
            co.object_size = ui_co.object_size
            co.priority = fixed or ui_co.priority
            co.flags.communication = ui_co.communication
            co.flags.read = ui_co.read
            co.flags.write = ui_co.write
            co.flags.transmit = ui_co.transmit
            co.flags.update = ui_co.update
            co.flags.read_on_init = ui_co.read_on_init
            result.append(co)
        self._cached_visible_cos = result
        return result

    @property
    def known_com_objects(self) -> list[ComObject] | None:
        """The visible group objects as far as they are known without evaluating the
        parameters (from the device's snapshot, or an evaluation released since)."""
        if self.native_objects is not None:
            return self.native_objects
        return self._cached_visible_cos

    @property
    def modules_known(self) -> bool:
        """Whether the filter groups are known without evaluating the parameters."""
        return (
            self.native_objects is not None
            or self._cached_modules is not None
            or self.parameters_ready
        )

    def get_com_object_modules(self) -> dict[str, str]:
        """Available KO filter groups as stable id -> label; empty id means no module."""
        groups = {group.id: group.name for group in self._com_object_modules()}
        repeated = Counter(groups.values())
        return {
            key: f"{label} ({index})" if label and repeated[label] > 1 else label
            for index, (key, label) in enumerate(groups.items(), 1)
        }

    def get_com_object_module_parents(self) -> dict[str, str | None]:
        """Parent group IDs in tree order; None means a root group."""
        return {group.id: group.parent_id for group in self._com_object_modules()}

    def _com_object_modules(self) -> list[ComObjectModule]:
        if self.native_objects is not None:
            return self.native_modules
        if self._cached_modules is None:
            from xknxeditor.prod.parser_v2.context import ObjectTreeNode

            dyn = self._ensure_dynamic_ui()
            tree = dyn.group_object_tree() if dyn else ObjectTreeNode("", "", [], [])
            self._cached_modules = com_object_modules(
                tree, self.get_ui(), {co.id for co in self.get_visible_com_objects()}
            )
        return self._cached_modules

    def get_filtered_com_objects(
        self, module_ids: Sequence[str] | None = None
    ) -> list[ComObject]:
        """Visible objects in selected modules. None selects all; an empty list selects none."""
        objects = self.get_visible_com_objects()
        if module_ids is None:
            return objects
        selected = set(module_ids)
        ids = {
            ref
            for group in self._com_object_modules()
            if group.id in selected
            for ref in group.object_ids
        }
        return [co for co in objects if co.id in ids]

    def active_parameter_driven_com_object_ref_ids(self) -> set[str]:
        """The parameter-driven active com-object set for the current parameter values (chain-AND:
        objects whose every gate is driven by an active parameter, plus unconditional objects — see
        :meth:`DynamicUI.active_parameter_driven_com_object_ref_ids`). Used for the ADD side of a
        reconcile. NOTE: for some applications the parser under-derives (e.g. an app whose tree yields
        an empty active set); callers must treat an empty result as "cannot derive" and not remove
        objects on its basis."""
        dyn = self._ensure_dynamic_ui()
        return (
            set() if dyn is None else dyn.active_parameter_driven_com_object_ref_ids()
        )

    def get_segment_base_addrs(self) -> dict[str, int]:
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return {}
        return dyn.segment_base_addrs()

    def encode_to_memory(self) -> dict[str, bytes]:
        """Build per-segment byte images from the live parameter state."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return {}
        return dyn.encode_to_memory()

    def get_memory_param_map(self) -> dict[str, dict[int, tuple[str, str]]]:
        """Per-segment offset-to-parameter map for the hex viewer."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return {}
        return dyn.memory_param_map()

    def set_com_obj_instance_ref(self, ref_id: str, coir: ComObjectInstanceRef) -> None:
        self.com_object_instance_refs = [
            r for r in self.com_object_instance_refs if r.ref_id != ref_id
        ] + [coir]
        dyn = self._ensure_dynamic_ui()
        if dyn is not None:
            dyn.set_com_obj_instance_ref(ref_id, coir)
            self._touched()

    def set_com_obj_instance_refs(self, coirs: list[ComObjectInstanceRef]) -> None:
        """Make ``coirs`` the instantiated com objects of the live state, replacing those it
        had (the com objects of the project stay as they are)."""
        self.com_object_instance_refs = coirs
        dyn = self._ensure_dynamic_ui()
        if dyn is not None:
            dyn.set_com_obj_instance_refs(coirs)
            self._touched()

    def _touched(self) -> None:
        self._dynamic_ui_dirty = (
            True  # live edit not in the stored refs -> keep resident
        )
        self.edited_in_place = True
        self._cached_visible_cos = None
        self._cached_modules = None
        self._cached_rows = None

    def take_objects(self, other: Device) -> None:
        """Take over the group objects and module instances of ``other``, the same device built
        from what the project has now."""
        self.com_objects = other.com_objects
        self.module_instances = other.module_instances
        self.com_object_instance_refs = other.com_object_instance_refs
        self._touched()

    def set_param_value(self, ref_id: str, value: str) -> None:
        if native_pages(self.app.id if self.app else None) is not None:
            self.change_param_values([(ref_id, value)], validate=False)
            return
        dyn = self._ensure_dynamic_ui()
        if dyn is not None:
            dyn.set_parameter_ref(ref_id, value)
            self._touched()

    def change_param_values(
        self,
        edits: Sequence[tuple[str, str]],
        *,
        validate: bool,
        skip_invalid: bool = False,
        together: bool = False,
    ) -> ChangeSet:
        """Apply edits with their calculations (and validations); all-or-nothing unless
        ``skip_invalid``, which drops the edits that fail. All direct edits are applied before any
        calculation runs, so a calculation shared by several edits runs once (not once per edit).
        ``together``: see ``DynamicUI.edit_parameters`` (not for a device with native pages)."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return {}
        try:
            if pages := native_pages(self.app.id if self.app else None):
                return pages.edit_parameters(
                    dyn, edits, validate=validate, skip_invalid=skip_invalid
                )
            return dyn.edit_parameters(
                edits,
                validate=validate,
                skip_invalid=skip_invalid,
                together=together,
            )
        finally:
            self._touched()

    def check_param_value(self, ref_id: str, value: str) -> None:
        """Raise the ``ValueError`` an edit is rejected with, where that shows without making it
        (see ``DynamicUI.check_edit``; not for a device with native pages)."""
        dyn = self._ensure_dynamic_ui()
        if dyn is not None and native_pages(self.app.id if self.app else None) is None:
            dyn.check_edit(ref_id, value)

    def apply_param_values(self, values: Mapping[str, str | None]) -> None:
        """Set (``None``: clear) values as they are, without calculations."""
        dyn = self._ensure_dynamic_ui()
        if dyn is not None:
            dyn.apply_parameter_values(values)
            self._touched()

    def recalculate_params(
        self, ref_ids: Iterable[str], *, stored: bool = False
    ) -> ChangeSet:
        """Run the calculations depending on ``ref_ids`` (``stored``: values read from the
        device, which keep their values, see ``DynamicUI.recalculate``)."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return {}
        if (
            not stored
            and (pages := native_pages(self.app.id if self.app else None)) is not None
        ):
            changes = pages.edit_parameters(
                dyn,
                [
                    (ref, value)
                    for ref in ref_ids
                    if (value := dyn.get_parameter_ref(ref)) is not None
                ],
                validate=False,
                recalculate=True,
            )
            self._touched()
            return changes
        changes = dyn.recalculate(ref_ids, stored=stored, keep=stored)
        self._touched()
        return changes

    def get_param_value(self, ref_id: str) -> str | None:
        """Current value of a parameter ref in the live dynamic UI (for logging/diagnostics)."""
        dyn = self._ensure_dynamic_ui()
        return None if dyn is None else dyn.get_parameter_ref(ref_id)

    def get_module_instances(self) -> list[tuple[str, str]]:
        """Top-level module instances as ``(instance_id, ref_id)`` pairs."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return []
        return dyn.get_module_instances()

    def get_module_instance_arguments(self) -> dict[str, list[tuple[str, str]]]:
        """The arguments of each top-level module instance, by instance id (see
        :meth:`DynamicUI.get_module_instance_arguments`)."""
        dyn = self._ensure_dynamic_ui()
        if dyn is None:
            return {}
        return dyn.get_module_instance_arguments()

    def product_com_objects(self) -> dict[str, UiComObject]:
        """The visible group objects by reference as the product gives them for the device's
        parameters: without the texts, flags and priorities changed on them, and with the
        product's own texts where a text parameter names them. Evaluates the parameters on
        their own each time, so keep the result."""
        from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
            ParameterTypeTypeText,
        )

        if self.app is None or self.app.program.dynamic is None:
            return {}
        dyn = _new_dynamic_ui(
            self.app, self.parameter_instance_refs, self.module_instances, []
        )
        type_of = dyn.indexer.type_of
        typed = {
            ref: None
            for ref in dyn.explicit_values()
            if isinstance(type_of(dyn.local_ref_id(ref)), ParameterTypeTypeText)
        }
        if typed:
            dyn.apply_parameter_values(typed)
        return {co.ref_id: co for co in _collect_ui_com_objects(dyn.ui())}

    def find_com_object(self, co_id: str) -> ComObject | None:
        for co in self.com_objects:
            if co.id == co_id:
                return co
        return None

    @property
    def dynamic_ui(self) -> DynamicUI | None:
        """The live evaluator holding this device's current parameter state (built on demand)."""
        return self._ensure_dynamic_ui()
