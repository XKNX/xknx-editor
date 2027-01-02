"""Gira gateway parameter pages and atomic parameter calculations."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass, replace
from datetime import date
from html import escape
from secrets import randbits
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from xknx.dpt.payload import DPTBinary
from xknx.telegram import GroupAddress

from xknxeditor.app.dpt import transcoder_for
from xknxeditor.app.identifying import Identifies, IdentifyingOperation
from xknxeditor.dali import gira_xml
from xknxeditor.dali.gira_gateway import (
    GiraGateway,
    GiraGatewayBusState,
    GiraGatewaySelectionTest,
)
from xknxeditor.dali.gira_gateway_model import (
    ADDRESSING_MODE,
    CHANNEL_ENABLED,
    CHANNEL_NAME,
    COMMISSIONING_COMPLETE,
    COMMON_PAGE,
    COMPATIBILITY_MODE,
    DOWNLOAD_REVISION,
    ECG_ADDRESS_BASE,
    ECG_ASSIGNED_BASE,
    ECG_DEVICE_TYPE,
    ECG_FOUND_TYPE_BASE,
    ECG_GROUPS_BASE,
    ECG_LOCATION_BASE,
    ECG_NAME_BASE,
    ECG_STORED_TYPE_BASE,
    EFFECT_BEHAVIOUR_BASE,
    EFFECT_COLOUR_DELAY_BASE,
    EFFECT_COUNT_BASE,
    EFFECT_ENABLED_BASE,
    EFFECT_INDEX_BASE,
    EFFECT_NAME_BASE,
    EFFECT_NUMBER_BASE,
    EFFECT_REPEAT_BASE,
    EFFECT_TRIGGER_BASE,
    ERROR_FEEDBACK_CYCLIC,
    MESSAGE_ASSIGNMENTS_INVALID,
    MESSAGE_ASSOCIATION_CONFLICT,
    MESSAGE_BRIGHTNESS_CLAMP,
    MESSAGE_BRIGHTNESS_MAXIMUM,
    MESSAGE_BRIGHTNESS_MINIMUM,
    MESSAGE_COLOUR_CLAMP,
    MESSAGE_CONTINUE,
    MESSAGE_DELETE_ASSIGNMENTS,
    MESSAGE_DELETE_ASSOCIATIONS,
    MESSAGE_DELETE_CHANNELS,
    MESSAGE_REJECTED_ADDRESSES,
    PARTIAL_COMMISSIONING,
    PROJECT_ID_DAY_MONTH,
    PROJECT_ID_RANDOM,
    PROJECT_ID_YEAR,
    PROJECT_METADATA,
    RETAIN_COLOUR,
    SCENE_ENABLED,
    SCENE_FEEDBACK,
    SCENE_NAME,
    GiraGatewayEffectStep,
    GiraGatewayLeftOut,
    GiraGatewaySceneValue,
    bounded,
    calculated_parameters,
    change_warnings,
    channel_parameter,
    clear_ecg_names,
    configure_ecg,
    copy_channel,
    copy_effect,
    copy_scene,
    effect_parameter,
    emergency_detection,
    exchange_ecg,
    existing_members,
    individual_emergency_type,
    initialized_items,
    paste_scene,
    read_ecgs,
    read_effect,
    read_scene,
    renumber_ecg,
    reset_channel,
    reset_ecg,
    reset_effect,
    set_effect,
    set_effects,
    set_scene_member,
    validate_parameters,
)
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile, gira_gateway_profile
from xknxeditor.download.tables import size_code
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.calculation import ChangeSet
from xknxeditor.prod.parser_v2.context import EvalContext
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder, DynamicUI
from xknxeditor.prod.parser_v2.nodes.base import DynamicNode
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import EnumWidget, resolve_widget
from xknxeditor.prod.script.values import check_value

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.manufacturer_help import HelpFile
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download import DeviceProgrammer


_selection_tests: WeakKeyDictionary[
    ProjectService, dict[tuple[int, int], GiraGatewaySelectionTest]
] = WeakKeyDictionary()


@dataclass
class _DiscoveryProgress:
    counts: tuple[int, int] | None = None


_discovery_counts: WeakKeyDictionary[
    ProjectService, dict[tuple[int, int], _DiscoveryProgress]
] = WeakKeyDictionary()


def discovery_counts(project: ProjectService, device: Device) -> tuple[int, int] | None:
    """Last reported found/new counts for this device in the current project session."""
    progress = _discovery_counts.get(project, {}).get(
        (project.generation, device.node_id)
    )
    return progress.counts if progress is not None else None


def discovery_callback(
    project: ProjectService, device: Device
) -> Callable[[int, int], None]:
    generation = project.generation
    key = (generation, device.node_id)
    counts = {
        k: v
        for k, v in _discovery_counts.get(project, {}).items()
        if k[0] == generation
    }
    progress = _DiscoveryProgress()
    counts[key] = progress
    _discovery_counts[project] = counts

    def update(found: int, new: int) -> None:
        if project.generation == generation:
            progress.counts = (found, new)

    return update


@dataclass(frozen=True)
class GiraGatewayClipboard:
    generation: int
    kind: str
    number: int
    step: int
    values: dict[int, str]
    node_id: int
    cut: bool = False
    group: int | None = None


_clipboards: WeakKeyDictionary[ProjectService, GiraGatewayClipboard] = (
    WeakKeyDictionary()
)
_name_decisions: WeakKeyDictionary[ProjectService, tuple[int, dict[str, bool]]] = (
    WeakKeyDictionary()
)


def name_decisions(project: ProjectService) -> dict[str, bool]:
    """Remember name-removal decisions for the current open project session."""
    generation, decisions = _name_decisions.get(project, (-1, {}))
    return dict(decisions) if generation == project.generation else {}


def set_name_decision(project: ProjectService, key: str, answer: bool | None) -> None:
    if key not in ("all", "removed"):
        raise ValueError("Unknown name-removal decision")
    decisions = name_decisions(project)
    if answer is None:
        decisions.pop(key, None)
    else:
        decisions[key] = answer
    _name_decisions[project] = (project.generation, decisions)


# The bus actions that may give the lamps other ECG numbers.
RENUMBERING = frozenset({"search", "program_addresses", "reset"})


@dataclass(frozen=True)
class GiraGatewayOperation:
    execute: Callable[[GiraGateway], Awaitable[object]]
    messages: Mapping[int, str]
    profile: GiraGatewayProfile
    requires_session: bool = False
    identifies: Identifies | None = None

    async def __call__(self, programmer: DeviceProgrammer) -> object:
        return await self.execute(
            GiraGateway(programmer, messages=self.messages, profile=self.profile)
        )


def clipboard(project: ProjectService) -> GiraGatewayClipboard | None:
    item = _clipboards.get(project)
    return item if item is not None and item.generation == project.generation else None


def capture_session(project: ProjectService) -> Callable[[ProjectService], None]:
    """What was copied and decided in the project's session now, to be given to a copy of it."""
    item, decisions = clipboard(project), name_decisions(project)

    def give(copy: ProjectService) -> None:
        if item is not None:
            _clipboards[copy] = replace(item, generation=copy.generation)
        _name_decisions[copy] = (copy.generation, decisions)

    return give


def tree_candidates(
    values: Mapping[int, str], kind: str, *, profile: GiraGatewayProfile = GIRA_TW
) -> tuple[int, ...]:
    """Slots available in a tree folder for the current addressing mode."""
    if profile.classic:
        return (
            tuple(range(1, 33))
            if kind == "groups"
            else tuple(range(1, 17))
            if kind == "scenes"
            else ()
        )
    mode = int(values.get(ADDRESSING_MODE, "2" if profile.classic else "1"))
    if kind == "groups":
        return tuple(range(1, (1, 16, 32, 16, 32, 0)[mode] + 1))
    if kind == "singles":
        return (
            tuple(
                32 + e.number
                for e in read_ecgs(values, profile=profile)
                if not e.groups
            )
            if mode in (3, 4, 5)
            else ()
        )
    if kind in ("scenes", "effects"):
        return tuple(range(1, 17))
    raise ValueError("Unknown tree folder")


def _tree_gate(kind: str, number: int) -> int:
    if kind in ("groups", "singles", "channel"):
        return channel_parameter(number, CHANNEL_ENABLED)
    if kind in ("scene", "scenes"):
        return number * 1000 + SCENE_ENABLED
    return EFFECT_ENABLED_BASE + number


def tree_actions(
    project: ProjectService,
    device: Device,
    *,
    kind: str,
    number: int = 1,
    step: int = 1,
    group: int | None = None,
) -> tuple[str, ...]:
    """Actions available to the selected tree item, shared by keyboard and menus."""
    values = configuration(device)
    if device_profile(device).classic and kind in (
        "singles",
        "effects",
        "effect",
        "step",
    ):
        return ()
    item = clipboard(project)
    compatible = item is not None and item.kind == {
        "groups": "channel",
        "singles": "channel",
        "scenes": "scene",
        "effects": "effect",
        "members": "ecg",
    }.get(kind, kind)
    if kind in ("groups", "singles", "scenes", "effects"):
        available = any(
            values.get(_tree_gate(kind, n)) != "1"
            for n in tree_candidates(values, kind, profile=device_profile(device))
        )
        return tuple(
            a
            for a, ok in (
                ("new", available),
                ("create_all", available),
                ("paste", available and compatible),
            )
            if ok
        )
    if kind == "members":
        free = any(
            not e.groups
            and values.get(channel_parameter(32 + e.number, CHANNEL_ENABLED)) != "1"
            for e in read_ecgs(values, profile=device_profile(device))
        )
        return tuple(
            a for a, ok in (("new", free), ("paste", free and compatible)) if ok
        )
    if kind == "ecg":
        ecg = read_ecgs(values, profile=device_profile(device))[
            bounded(number, 1, 64, "ECG") - 1
        ]
        return tuple(
            a
            for a, ok in (
                ("copy", True),
                ("cut", group in ecg.groups or len(ecg.groups) == 1),
                ("paste", compatible and item is not None and not item.cut),
                ("rename", True),
                ("delete", bool(ecg.groups)),
            )
            if ok
        )
    if kind not in ("channel", "scene", "effect", "step"):
        return ()
    active = values.get(_tree_gate(kind, number)) == "1"
    if not active:
        return ("new",) if kind != "step" else ()
    deletable = True
    if kind == "channel":
        candidates = tree_candidates(
            values,
            "singles" if number > 32 else "groups",
            profile=device_profile(device),
        )
        deletable = sum(values.get(_tree_gate(kind, n)) == "1" for n in candidates) > 1
    if kind == "step":
        count = len(read_effect(values, number, profile=device_profile(device)))
        bounded(step, 1, count, "Step")
        return tuple(
            a
            for a, ok in (
                ("copy", True),
                ("paste", compatible),
                ("new", count < 16),
                ("delete", step < count),
            )
            if ok
        )
    return tuple(
        a
        for a, ok in (
            ("copy", True),
            ("paste", compatible),
            ("rename", True),
            ("delete", deletable),
            (
                "new",
                kind == "effect"
                and len(read_effect(values, number, profile=device_profile(device)))
                < 16,
            ),
        )
        if ok
    )


def tree_action(
    project: ProjectService,
    device: Device,
    *,
    action: str,
    kind: str,
    number: int = 1,
    step: int = 1,
    name: str = "",
    group: int | None = None,
    on_left_out: Callable[[GiraGatewayLeftOut], None] | None = None,
) -> int:
    """Edit a channel, gear, scene, effect or step from the shared tree clipboard. A pasted scene,
    effect or step gets only the channels and scenes the gateway has; ``on_left_out`` is told the
    others once the item is saved."""
    from xknxeditor.app.plugins.project.messages import S

    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError("Device no longer exists")
    device = current
    values = configuration(device)
    assert device.dynamic_ui is not None
    defaults = parameter_defaults(device.dynamic_ui)
    if device_profile(device).classic and kind in (
        "singles",
        "effects",
        "effect",
        "step",
    ):
        raise ValueError(
            f"Tree item kind '{kind}' is not available for the classic gateway"
        )
    if kind in ("groups", "singles", "scenes", "effects"):
        candidates = tree_candidates(values, kind, profile=device_profile(device))
        available = [n for n in candidates if values.get(_tree_gate(kind, n)) != "1"]
        if action == "create_all":
            return save_configuration(
                project, device, {_tree_gate(kind, n): "1" for n in available}
            )
        if action not in ("new", "paste") or not available:
            raise ValueError("No free tree item")
        number = available[0]
        kind = {
            "groups": "channel",
            "singles": "channel",
            "scenes": "scene",
            "effects": "effect",
        }[kind]
    elif (
        kind == "effect"
        and action == "new"
        and values.get(EFFECT_ENABLED_BASE + number) == "1"
    ):
        kind, step = (
            "step",
            len(read_effect(values, number, profile=device_profile(device))),
        )
    limits = {
        "channel": device_profile(device).channel_count,
        "ecg": 64,
        "members": 32,
        "scene": 16,
        "effect": 16,
        "step": 16,
    }
    if kind not in limits:
        raise ValueError("Unknown tree item kind")
    bounded(number, 1, limits[kind], "Item")
    if group is not None:
        bounded(group, 1, 32, "Group")
        if (
            kind != "ecg"
            or group
            not in read_ecgs(values, profile=device_profile(device))[number - 1].groups
        ):
            raise ValueError("ECG does not belong to the group")
    gate = (
        channel_parameter(number, CHANNEL_ENABLED)
        if kind == "channel"
        else number * 1000 + SCENE_ENABLED
        if kind == "scene"
        else EFFECT_ENABLED_BASE + number
        if kind in ("effect", "step")
        else None
    )
    if kind == "step":
        bounded(
            step,
            1,
            len(read_effect(values, number, profile=device_profile(device))),
            "Step",
        )
    if action in ("copy", "cut"):
        if kind == "members":
            raise ValueError("Select an ECG first")
        if gate is not None and values.get(gate) != "1":
            raise ValueError("Create the item first")
        if action == "cut":
            if kind != "ecg":
                raise ValueError("Only ECGs can be cut")
            groups = read_ecgs(values, profile=device_profile(device))[
                number - 1
            ].groups
            if group is None:
                if len(groups) != 1:
                    raise ValueError("Select the group membership to cut")
                group = groups[0]
        _clipboards[project] = GiraGatewayClipboard(
            project.generation,
            kind,
            number,
            step,
            dict(values),
            device.node_id,
            action == "cut",
            group,
        )
        return 0
    updates: dict[int, str] = {}
    left_out = GiraGatewayLeftOut()
    if action == "paste":
        item = clipboard(project)
        if item is None or item.kind != ("ecg" if kind == "members" else kind):
            raise ValueError("Clipboard does not contain a compatible item")
        if item.cut and kind != "members":
            raise ValueError("Paste a cut ECG into a group's device list")
        if kind == "members":
            if item.cut and (item.node_id != device.node_id or item.values != values):
                raise ValueError("The cut configuration changed; cut the ECG again")
            ecgs = read_ecgs(values, profile=device_profile(device))
            target = next(
                (
                    e
                    for e in ecgs
                    if not e.groups
                    and values.get(channel_parameter(e.number + 32, CHANNEL_ENABLED))
                    != "1"
                ),
                None,
            )
            if target is None:
                raise ValueError("No free ECG slot")
            source = read_ecgs(item.values, profile=device_profile(device))[
                item.number - 1
            ]
            updates.update(
                configure_ecg(
                    values,
                    replace(
                        target,
                        name=source.name,
                        device_type=source.device_type,
                        groups=(number,),
                        assigned=True,
                    ),
                    profile=device_profile(device),
                )
            )
            if item.cut:
                groups = tuple(g for g in source.groups if g != item.group)
                if groups:
                    updates.update(
                        configure_ecg(
                            values,
                            replace(source, groups=groups),
                            profile=device_profile(device),
                        )
                    )
                else:
                    updates.update(reset_ecg(values, defaults, source.number))
            changed = save_configuration(project, device, updates)
            if item.cut:
                _clipboards.pop(project, None)
            return changed
        if kind == "channel":
            updates.update(copy_channel(item.values, item.number, number))
        elif kind == "scene":
            updates, left_out = paste_scene(
                item.values,
                values,
                item.number,
                number,
                profile=device_profile(device),
            )
        elif kind == "effect":
            updates, left_out = copy_effect(
                item.values,
                values,
                item.number,
                number,
                profile=device_profile(device),
            )
        elif kind == "step":
            steps = list(read_effect(values, number, profile=device_profile(device)))
            source_steps = read_effect(
                item.values, item.number, profile=device_profile(device)
            )
            (steps[step - 1],), left_out = existing_members(
                values, [source_steps[item.step - 1]]
            )
            updates.update(
                set_effect(values, number, steps, profile=device_profile(device))
            )
        else:
            updates[ECG_NAME_BASE + number] = item.values.get(
                ECG_NAME_BASE + item.number, ""
            )
            if not device_profile(device).classic:
                updates[number * 1000 + ECG_DEVICE_TYPE] = item.values.get(
                    item.number * 1000 + ECG_DEVICE_TYPE, "0"
                )
        if gate is not None:
            updates[gate] = "1"
    elif action == "rename":
        field = (
            channel_parameter(number, CHANNEL_NAME)
            if kind == "channel"
            else number * 1000 + SCENE_NAME
            if kind == "scene"
            else EFFECT_NAME_BASE + number
            if kind == "effect"
            else ECG_NAME_BASE + number
            if kind == "ecg"
            else None
        )
        if field is None:
            raise ValueError("Steps have no names")
        updates[field] = name
    elif action in ("new", "delete"):
        if kind == "step":
            steps = list(read_effect(values, number, profile=device_profile(device)))
            if action == "new":
                if len(steps) == 16:
                    raise ValueError("An effect has at most 16 steps")
                steps.insert(step - 1, GiraGatewayEffectStep())
            else:
                if step == len(steps):
                    raise ValueError("The stop step cannot be deleted")
                del steps[step - 1]
            updates.update(
                set_effect(values, number, steps, profile=device_profile(device))
            )
        elif kind == "channel":
            return edit_configuration(
                project,
                device,
                action="channel",
                number=number,
                enabled=action == "new",
            )
        elif kind == "ecg":
            if action == "new":
                raise ValueError("ECG slots already exist")
            ecg = read_ecgs(values, profile=device_profile(device))[number - 1]
            if group is not None and len(ecg.groups) > 1:
                updates.update(
                    configure_ecg(
                        values,
                        replace(ecg, groups=tuple(g for g in ecg.groups if g != group)),
                        profile=device_profile(device),
                    )
                )
            elif group is not None:
                updates.update(reset_ecg(values, defaults, number))
            else:
                updates.update(reset_channel(values, defaults, number + 32))
        elif kind == "members":
            if action != "new":
                raise ValueError("Select an ECG first")
            target = next(
                (
                    e
                    for e in read_ecgs(values, profile=device_profile(device))
                    if not e.groups
                    and values.get(channel_parameter(e.number + 32, CHANNEL_ENABLED))
                    != "1"
                ),
                None,
            )
            if target is None:
                raise ValueError("No free ECG slot")
            updates.update(
                configure_ecg(
                    values,
                    replace(target, groups=(number,), assigned=True),
                    profile=device_profile(device),
                )
            )
        elif kind == "scene":
            if action == "delete":
                updates.update(copy_scene(defaults, 1, number))
            updates[number * 1000 + SCENE_ENABLED] = str(int(action == "new"))
        elif kind == "effect":
            if action == "delete":
                updates.update(
                    reset_effect(
                        values, defaults, number, profile=device_profile(device)
                    )
                )
            updates[EFFECT_ENABLED_BASE + number] = str(int(action == "new"))
    elif action == "create_all":
        if kind == "channel":
            mode = int(
                values.get(
                    ADDRESSING_MODE, "2" if device_profile(device).classic else "1"
                )
            )
            for channel in range(1, 97):
                available = channel <= (1, 16, 32, 16, 32, 0)[mode]
                available |= (
                    channel > 32
                    and mode in (3, 4, 5)
                    and not read_ecgs(values, profile=device_profile(device))[
                        channel - 33
                    ].groups
                )
                if available:
                    updates[channel_parameter(channel, CHANNEL_ENABLED)] = "1"
        elif kind in ("scene", "effect"):
            for n in range(1, 17):
                updates[
                    n * 1000 + SCENE_ENABLED
                    if kind == "scene"
                    else EFFECT_ENABLED_BASE + n
                ] = "1"
        else:
            raise ValueError("Create all applies to channels, scenes or effects")
    elif action == "reset_all":
        with project.one_undo_step(S.GIRA_DALI_EDIT_LABEL, atomic=True):
            for co in device.com_objects:
                if co.db_id is not None:
                    for link in project.get_links_for_com_object(co.db_id):
                        project.unlink_com_object_from_ga(link.id)
            changed = save_configuration(project, device, defaults)
            from xknxeditor.app.device import Device

            fresh = Device(node_id=-1, name="", individual_address="", app=device.app)
            for co in fresh.com_objects:
                for flag in _OBJECT_FLAGS:
                    project.set_flag(device, co.id, flag, getattr(co.flags, flag))
        return changed
    else:
        raise ValueError("Unknown tree action")
    changed = save_configuration(project, device, updates)
    if left_out and on_left_out is not None:
        on_left_out(left_out)
    return changed


def selection_test(
    project: ProjectService, device: Device
) -> GiraGatewaySelectionTest | None:
    """Read the shared GUI/MCP test session for this project device."""
    return _selection_tests.get(project, {}).get((project.generation, device.node_id))


def start_selection_test(
    project: ProjectService,
    device: Device,
    numbers: Sequence[int],
    *,
    function: int,
    data: int,
) -> tuple[
    GiraGatewaySelectionTest,
    IdentifyingOperation[DeviceProgrammer, object],
]:
    """Prepare an indefinite ECG test; the normal bus runner owns its connection."""
    values = configuration(device)
    if not device.individual_address:
        raise ValueError("Device has no individual address")
    current = selection_test(project, device)
    if current is not None and not current.finished:
        raise ValueError("A test session is already running")
    session = GiraGatewaySelectionTest(profile=device_profile(device))
    if numbers:
        session.select(numbers, function=function, data=data)
    generation = project.generation
    sessions = _selection_tests.setdefault(project, {})
    for key, previous in tuple(sessions.items()):
        if key[0] != generation or previous.finished:
            previous.stop()
            del sessions[key]
    sessions[(generation, device.node_id)] = session

    async def run(programmer: DeviceProgrammer) -> object:
        await session.run(
            GiraGateway(programmer, messages=values, profile=device_profile(device)),
            valid=lambda: project.generation == generation,
        )
        return None

    return session, IdentifyingOperation(run, Identifies(until_canceled=True))


def parameter_number(ref_id: str) -> int:
    return int(ref_id.rsplit("_P-", 1)[1].split("_", 1)[0])


def parameter_refs(dyn: DynamicUI) -> dict[int, str]:
    """Resolve declared parameter numbers, including applications with ref aliases."""
    result: dict[int, str] = {}
    for ref_id, ref in dyn.indexer.parameter_refs.items():
        number = parameter_number(ref.ref_id)
        if number not in result or ref_id.endswith(f"_R-{number}"):
            result[number] = ref_id
    return result


def parameter_values(dyn: DynamicUI) -> dict[int, str]:
    return {
        number: dyn.get_parameter_ref(ref) or ""
        for number, ref in parameter_refs(dyn).items()
    }


def parameter_defaults(dyn: DynamicUI) -> dict[int, str]:
    return {
        n: dyn.indexer.default_value(ref) or ""
        for n, ref in parameter_refs(dyn).items()
    }


def _project_stamp(
    refs: Mapping[int, str], values: Mapping[int, str]
) -> dict[int, str]:
    today = date.today()
    return {
        n: str(value)
        for n, value in (
            (PROJECT_ID_RANDOM, randbits(15)),
            (PROJECT_ID_DAY_MONTH, today.day << 8 | today.month),
            (PROJECT_ID_YEAR, today.year),
            (DOWNLOAD_REVISION, (int(values.get(DOWNLOAD_REVISION, "0")) + 1) & 255),
        )
        if n in refs
    }


def _effect_count_edits(
    current: Mapping[int, str],
    edits: Mapping[int, str],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    result = initialized_items(current, edits)
    resized: dict[int, Sequence[GiraGatewayEffectStep]] = {}
    for effect in range(1, 17):
        number = EFFECT_COUNT_BASE + effect
        if number not in edits or any(
            EFFECT_INDEX_BASE + (effect - 1) * 16 + slot in edits
            for slot in range(1, 17)
        ):
            continue
        count = bounded(int(edits[number]), 1, 16, "Step count")
        before = read_effect(current, effect, profile=profile)
        resized[effect] = (
            *((list(before[:-1]) + [GiraGatewayEffectStep()] * 16)[: count - 1]),
            before[-1],
        )
    if resized:
        result.update(set_effects(dict(current) | result, resized, profile=profile))
        for effect in resized:
            result[EFFECT_ENABLED_BASE + effect] = edits.get(
                EFFECT_ENABLED_BASE + effect,
                current.get(EFFECT_ENABLED_BASE + effect, "0"),
            )
    return result


class _ParameterPages(DynamicNode):
    def __init__(self, builder: DynamicTreeBuilder) -> None:
        self.tree = builder.tree
        self.additional: dict[int, list[UiParameter]] = {}
        editable = {SCENE_FEEDBACK: COMMON_PAGE, ERROR_FEEDBACK_CYCLIC: COMMON_PAGE}
        editable.update(
            {
                channel_parameter(channel, offset): channel_parameter(channel, page)
                for channel in range(1, 97)
                for offset, page in ((111, 100), (238, 200))
            }
        )
        idx = builder.idx
        profile = gira_gateway_profile(next(iter(idx.parameters), "").split("_P-")[0])
        if profile is not None and profile.classic:
            editable.update({16103: 16100, 16108: 16100, 16420: 16500})
        for ref_id, ref in idx.parameter_refs.items():
            if parameter_number(ref.ref_id) not in editable:
                continue
            parameter = idx.parameters[ref.ref_id]
            if (
                profile is not None
                and profile.classic
                and parameter.access != Access.NONE
            ):
                continue
            self.additional.setdefault(
                editable[parameter_number(ref.ref_id)], []
            ).append(
                UiParameter(
                    ref_id=ref_id,
                    label=ref.text or parameter.text or parameter.name,
                    value="",
                    default_value=idx.default_value(ref_id) or "",
                    widget=resolve_widget(
                        idx.parameter_types[parameter.parameter_type]
                    ),
                    access=Access.READ_WRITE,
                )
            )

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        def expose(nodes: Sequence[UiNode]) -> tuple[UiNode, ...]:
            result: list[UiNode] = []
            refs: set[str] = set()
            for node in nodes:
                if isinstance(node, UiParameter):
                    if node.ref_id in refs:
                        continue
                    refs.add(node.ref_id)
                if isinstance(node, UiTab):
                    node = replace(node, children=expose(node.children))
                elif isinstance(node, UiParameterBlock):
                    children = list(expose(node.children))
                    seen = {c.ref_id for c in children if isinstance(c, UiParameter)}
                    number = (
                        parameter_number(node.param_ref_id) if node.param_ref_id else 0
                    )
                    for extra in self.additional.get(number, ()):
                        if extra.ref_id in seen:
                            continue
                        seen.add(extra.ref_id)
                        ctx.mark_active_param(extra.ref_id)
                        value = ctx.get(extra.ref_id)
                        children.append(
                            replace(
                                extra,
                                value=value
                                if value is not None
                                else extra.default_value,
                            )
                        )
                    node = replace(
                        node,
                        children=tuple(children),
                        hidden=False,
                    )
                result.append(node)
            return tuple(result)

        return list(expose(self.tree.eval(ctx)))


def parameter_tree(builder: DynamicTreeBuilder) -> DynamicTreeBuilder:
    """Expose native pages without modifying the shared application template."""
    native = copy(builder)
    native.tree = _ParameterPages(builder)
    return native


def initialize_parameters(dyn: DynamicUI) -> None:
    if _profile(dyn).classic:
        return
    refs = parameter_refs(dyn)
    dyn.apply_parameter_values(
        {
            refs[n]: v
            for n, v in emergency_detection(parameter_values(dyn)).items()
            if n in refs
        }
    )


def help_file(project: ProjectService, device: Device) -> HelpFile:
    from xknxeditor.app.i18n import get_locale

    configuration(device)
    return project.manufacturer_help(
        device,
        device_profile(device).help_files,
        get_locale(),
    )


def parameter_ui(dyn: DynamicUI) -> list[UiNode]:
    """Keep channel pages together and omit empty placeholder pages."""
    refs = parameter_refs(dyn)
    values = parameter_values(dyn)
    channel_pages = {
        (
            channel_parameter(channel, offset)
            if offset != 500 or channel <= 32
            else (channel - 32) * 1000 + 540
        ): channel
        for channel in range(1, 97)
        for offset in (100, 200, 300, 400, 500)
    }

    def arrange(nodes: Sequence[UiNode]) -> tuple[UiNode, ...]:
        result: list[UiNode] = []
        grouped: dict[int, list[UiNode]] = {}
        for node in nodes:
            if isinstance(node, UiTab):
                node = replace(node, children=arrange(node.children))
            elif isinstance(node, UiParameterBlock):
                if node.param_ref_id and parameter_number(node.param_ref_id) == 707:
                    continue
                node = replace(node, children=arrange(node.children))
                if not node.children:
                    continue
                channel = (
                    channel_pages.get(parameter_number(node.param_ref_id))
                    if node.param_ref_id
                    else None
                )
                if channel is not None:
                    grouped.setdefault(channel, []).append(node)
                    continue
            result.append(node)
        for channel, pages in grouped.items():
            ref = refs.get(channel_parameter(channel, CHANNEL_ENABLED))
            parameter = dyn.indexer.parameter_refs.get(ref) if ref else None
            declaration = (
                dyn.indexer.parameters.get(parameter.ref_id) if parameter else None
            )
            label = (declaration.text if declaration else None) or str(channel)
            name = values.get(channel_parameter(channel, CHANNEL_NAME), "")
            result.append(
                UiParameterBlock(
                    id=f"gira-gateway-channel-{channel}",
                    text=f"{label}: {name}",
                    children=tuple(pages),
                )
            )
        return tuple(result)

    return list(arrange(dyn.ui()))


def change_confirmation(dyn: DynamicUI, changes: ChangeSet, lost_links: bool) -> str:
    from xknxeditor.namespaces.intermediate import ParameterTypeTypeRestriction

    values = parameter_values(dyn)
    refs = parameter_refs(dyn)
    before = dict(values)
    for ref, (old, _) in changes.items():
        if old is not None:
            before[parameter_number(dyn.indexer.parameter_refs[ref].ref_id)] = old
    messages: list[str] = []
    if lost_links:
        messages.append(
            values.get(
                MESSAGE_DELETE_ASSOCIATIONS,
                "Group-address associations will be deleted.",
            )
        )
    warnings = change_warnings(before, values, profile=_profile(dyn))
    for message, parameter in warnings:
        text = values.get(
            message,
            {
                MESSAGE_DELETE_CHANNELS: "Configured channels will be deleted.",
                MESSAGE_DELETE_ASSIGNMENTS: "DALI assignments will be deleted.",
                MESSAGE_ASSIGNMENTS_INVALID: "Scene/effect assignments will be deleted.",
            }.get(message, "Configured values exceed the new limit (%s)."),
        )
        if parameter is not None:
            label = values[parameter]
            constraint = dyn.indexer.type_of(refs[parameter])
            if isinstance(constraint, ParameterTypeTypeRestriction):
                label = next(
                    (
                        e.text
                        for e in constraint.enumeration
                        if str(e.value) == label and e.text
                    ),
                    label,
                )
            text = text.replace("%s", label)
            continuation = (
                MESSAGE_BRIGHTNESS_CLAMP
                if message in (MESSAGE_BRIGHTNESS_MINIMUM, MESSAGE_BRIGHTNESS_MAXIMUM)
                else MESSAGE_COLOUR_CLAMP
            )
            if values.get(continuation):
                text += "\n" + values[continuation]
        messages.append(text)
    if lost_links or any(parameter is None for _, parameter in warnings):
        messages.append(values.get(MESSAGE_CONTINUE, "Continue?"))
    return "\n\n".join(messages)


def edit_parameters(
    dyn: DynamicUI,
    edits: Sequence[tuple[str, str]],
    *,
    validate: bool,
    skip_invalid: bool = False,
    recalculate: bool = False,
) -> ChangeSet:
    """Apply direct and derived values together, restoring both on failure."""
    if skip_invalid:
        merged: ChangeSet = {}
        for edit in edits:
            try:
                changes = edit_parameters(
                    dyn, [edit], validate=validate, recalculate=recalculate
                )
            except ValueError:
                continue
            for ref, (old, new) in changes.items():
                merged[ref] = (merged[ref][0] if ref in merged else old, new)
        return merged
    refs = parameter_refs(dyn)
    current = parameter_values(dyn)
    edits = [
        (ref, value)
        for ref, value in edits
        if ref not in dyn.indexer.parameter_refs
        or value != ""
        or dyn.get_parameter_ref(ref) not in (None, "")
    ]
    if not edits:
        return {}
    values = dict(current)
    changed: set[int] = set()
    for ref, value in edits:
        declaration = dyn.indexer.parameter_refs.get(ref)
        if declaration is None:
            raise ValueError(f"Unknown parameter {ref}")
        number = parameter_number(declaration.ref_id)
        values[number] = value
        changed.add(number)
        constraint = dyn.indexer.type_of(ref)
        if not individual_emergency_type(number, value):
            check_value(value, constraint, text_encoding=dyn.text_encoding)
    validate_parameters(values, changed, profile=_profile(dyn))
    expanded = _effect_count_edits(
        current, {n: values[n] for n in changed}, profile=_profile(dyn)
    )
    values.update(expanded)
    calculated = expanded | calculated_parameters(
        values,
        {n for n, v in expanded.items() if recalculate or current.get(n) != v},
        defaults=parameter_defaults(dyn),
        profile=_profile(dyn),
    )
    if any(current.get(n) != values[n] for n in changed - PROJECT_METADATA):
        calculated.update(_project_stamp(refs, current))
    derived = {refs[n]: v for n, v in calculated.items() if n in refs}
    changes = dyn.edit_parameters(edits, validate=validate)
    try:
        for ref, value in derived.items():
            old = changes[ref][0] if ref in changes else dyn.get_parameter_ref(ref)
            if old != value:
                changes[ref] = (old, value)
        dyn.apply_parameter_values(derived)
        dyn.ui()
    except BaseException:
        dyn.apply_parameter_values({ref: old for ref, (old, _) in changes.items()})
        raise
    return changes


def parameter_edits(dyn: DynamicUI, values: Mapping[int, str]) -> list[tuple[str, str]]:
    refs = parameter_refs(dyn)
    missing = values.keys() - refs.keys()
    if missing:
        raise ValueError(f"Application lacks parameters: {sorted(missing)}")
    return [(refs[number], value) for number, value in values.items()]


def configuration(device: Device) -> dict[int, str]:
    """Read all current parameter values without creating any project overrides."""
    from xknxeditor.dali.profiles import is_gira_gateway

    if (
        device.app is None
        or not is_gira_gateway(device.app.id)
        or device.dynamic_ui is None
    ):
        raise ValueError("Device is not a supported Gira gateway")
    return parameter_values(device.dynamic_ui)


def _profile(dyn: DynamicUI) -> GiraGatewayProfile:
    application_id = next(iter(dyn.indexer.parameters), "").split("_P-", 1)[0]
    profile = gira_gateway_profile(application_id)
    if profile is None:
        raise ValueError("Unsupported Gira gateway application")
    return profile


def device_profile(device: Device) -> GiraGatewayProfile:
    if device.dynamic_ui is None:
        raise ValueError("Device has no parameter configuration")
    return _profile(device.dynamic_ui)


def save_configuration(
    project: ProjectService,
    device: Device,
    updates: Mapping[int, str],
    *,
    keep_ecg_names: bool = False,
) -> int:
    """Validate direct and calculated storage values and persist one undoable change."""
    from xknxeditor.app.plugins.project.messages import S

    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError("Device no longer exists")
    values = configuration(current)
    dyn = current.dynamic_ui
    assert dyn is not None
    merged = _effect_count_edits(values, updates, profile=device_profile(device))
    changed = {n for n, v in merged.items() if values.get(n) != v}
    values.update(merged)
    validate_parameters(values, set(merged), profile=device_profile(device))
    merged.update(
        calculated_parameters(
            values,
            changed,
            defaults=parameter_defaults(dyn),
            profile=device_profile(device),
        )
    )
    if keep_ecg_names:
        previous = parameter_values(dyn)
        merged.update(
            {
                n: v
                for n, v in previous.items()
                if n in merged
                and any(
                    base < n <= base + 64 for base in (ECG_NAME_BASE, ECG_LOCATION_BASE)
                )
            }
        )
    refs = parameter_refs(dyn)
    if any(
        dyn.get_parameter_ref(refs[n]) != v
        for n, v in merged.items()
        if n in refs and n not in PROJECT_METADATA
    ):
        merged.update(_project_stamp(refs, parameter_values(dyn)))
    edits = parameter_edits(
        dyn, {n: v for n, v in merged.items() if n in refs or n in updates}
    )
    edits = [
        (ref, value)
        for ref, value in edits
        if (dyn.get_parameter_ref(ref) or "") != value
    ]
    for ref, value in edits:
        constraint = dyn.indexer.type_of(ref)
        if constraint is None:
            raise ValueError(f"Parameter {ref} has no type")
        number = parameter_number(dyn.indexer.parameter_refs[ref].ref_id)
        if not individual_emergency_type(number, value):
            check_value(value, constraint, text_encoding=dyn.text_encoding)
    if edits:
        project.edit_params(current, edits, mode="raw", label=S.GIRA_DALI_EDIT_LABEL)
    return len(edits)


def export_xml(project: ProjectService, device: Device) -> bytes:
    """Export native parameter sections and object associations, with sender first."""
    values = configuration(device)
    assert device.app is not None
    objects: list[gira_xml.ObjectAssociation] = []
    for co in device.get_visible_com_objects():
        flags = sum(
            bit for name, bit in _OBJECT_FLAGS.items() if getattr(co.flags, name)
        )
        links = (
            project.get_links_for_com_object(co.db_id) if co.db_id is not None else []
        )
        addresses: list[str] = []
        for link in sorted(links, key=lambda link: not link.is_sending):
            ga = project.get_group_address(link.group_address_id)
            if ga is None:
                raise ValueError("Object association has no group address")
            addresses.append(ga.address)
        objects.append(
            gira_xml.ObjectAssociation(
                co.number,
                flags,
                tuple(addresses),
                co.dpt.major or None,
                co.dpt.minor if co.dpt.major and co.dpt.has_subtype else None,
            )
        )
    profile = device_profile(device)
    return gira_xml.serialize(
        gira_xml.GatewayXml(
            profile.application_number,
            profile.version,
            profile.manufacturer,
            gira_xml.parameter_sections(device.app, values),
            tuple(objects),
        )
    )


def export_report(
    project: ProjectService, device: Device, *, overview: bool = False
) -> str:
    """Produce a printable, self-contained configuration report with object links."""
    from xknxeditor.app.plugins.project.messages import S

    values = configuration(device)
    profile = device_profile(device)
    assert device.dynamic_ui is not None
    sections: list[str] = []
    idx = device.dynamic_ui.indexer
    refs = parameter_refs(device.dynamic_ui)

    def parameter_row(number: int) -> tuple[str, str] | None:
        ref_id = refs.get(number)
        if ref_id is None or number not in values:
            return None
        ref = idx.parameter_refs[ref_id]
        parameter = idx.parameters[ref.ref_id]
        widget = resolve_widget(idx.parameter_types[parameter.parameter_type])
        value = values[number]
        if isinstance(widget, EnumWidget):
            value = next(
                (c.label for c in widget.choices if str(c.value) == value), value
            )
        return ref.text or parameter.text or parameter.name, value

    def colour_fields(*fields: str) -> tuple[str, ...]:
        return fields if profile.tunable_white else ()

    def type_fields(device_type: int, fallback: str) -> tuple[str, ...]:
        if profile.classic:
            return ()
        return (S.GIRA_DALI_DEVICE_TYPES.get(device_type, fallback),)

    def document() -> str:
        title = escape(f"{device.display_name} ({device.individual_address})")
        return (
            '<!doctype html><html><head><meta charset="utf-8"><title>'
            + title
            + "</title><style>body{font:12pt sans-serif}table{border-collapse:collapse;width:100%}"
            "td{border:1px solid #999;padding:.3em}tr{break-inside:avoid}h2{break-after:avoid}</style>"
            "</head><body><h1>" + title + "</h1>" + "".join(sections) + "</body></html>"
        )

    def table(title: str, rows: Sequence[Sequence[str]]) -> None:
        sections.append(
            "<h2>"
            + escape(title)
            + "</h2><table>"
            + "".join(
                "<tr>"
                + "".join(
                    "<td>" + escape(" ".join(cell.split())) + "</td>" for cell in row
                )
                + "</tr>"
                for row in rows
            )
            + "</table>"
        )

    def page(nodes: Sequence[UiNode], path: str = "") -> None:
        rows: list[tuple[str, str]] = []
        parameters = {
            parameter_number(n.ref_id): n for n in nodes if isinstance(n, UiParameter)
        }
        for node in nodes:
            if isinstance(node, UiParameter):
                number = parameter_number(node.ref_id)
                if number == 767 and 766 in parameters:
                    continue
                if number == 766 and 767 in parameters:
                    format_label = parameter_row(881)
                    rows.append(
                        (
                            node.label
                            + " "
                            + (format_label[0] if format_label else "[mm:ss]"),
                            f"{int(node.value):02}:{int(parameters[767].value):02}",
                        )
                    )
                    continue
                value = node.value
                if isinstance(node.widget, EnumWidget):
                    value = next(
                        (c.label for c in node.widget.choices if str(c.value) == value),
                        value,
                    )
                rows.append(
                    (node.label, value + (" " + node.suffix if node.suffix else ""))
                )
            elif isinstance(node, (UiTab, UiParameterBlock)):
                page(
                    node.children,
                    " / ".join(p for p in (path, node.text or node.name) if p),
                )
        if rows:
            table(path, rows)

    ecgs = read_ecgs(values, profile=profile)
    for channel in range(1, profile.channel_count + 1):
        if values.get(channel_parameter(channel, CHANNEL_ENABLED)) != "1":
            continue
        title = S.DALI_COL_GROUP if channel <= 32 else S.DALI_GROUP_SINGLE
        number = channel if channel <= 32 else channel - 32
        name = values.get(channel_parameter(channel, CHANNEL_NAME), "")
        table(
            f"{title} {number}: {name}",
            [
                (
                    str(e.number),
                    e.name,
                    str(e.number),
                    *type_fields(e.device_type, str(e.device_type)),
                )
                for e in ecgs
                if channel in e.groups or channel == e.number + 32
            ],
        )
    if overview:
        return document()
    page(parameter_ui(device.dynamic_ui))
    table(
        S.E64_ECG,
        [
            (
                str(e.number),
                e.name,
                f"{e.long_address:06X}",
                *type_fields(e.device_type, S.GIRA_DALI_SINGLE_DEVICE_TYPES[254]),
                ", ".join(map(str, e.groups)),
            )
            for e in ecgs
        ],
    )
    for scene in range(1, 17):
        if values.get(scene * 1000 + SCENE_ENABLED) == "1":
            table(
                f"{S.DALI_SCENES} {scene}",
                [
                    (
                        str(v.channel),
                        str(v.brightness),
                        *colour_fields(
                            S.KEEP_COLOR
                            if v.kelvin == RETAIN_COLOUR
                            else f"{v.kelvin} K"
                        ),
                        str(v.save_brightness),
                        *colour_fields(str(v.save_colour)),
                    )
                    for v in read_scene(values, scene)
                ],
            )
    for effect in range(1, 17):
        if values.get(EFFECT_ENABLED_BASE + effect) == "1":
            title = (
                f"{S.E64_EFFECTS} {effect}: {values.get(EFFECT_NAME_BASE + effect, '')}"
            )
            table(
                title,
                [
                    row
                    for base in (
                        EFFECT_NUMBER_BASE,
                        EFFECT_REPEAT_BASE,
                        EFFECT_TRIGGER_BASE,
                    )
                    if (row := parameter_row(base + effect)) is not None
                ],
            )
            steps = read_effect(values, effect, profile=device_profile(device))
            for i, step in enumerate(steps, 1):
                slot = 16 if i == len(steps) else i
                parameters = (
                    effect_parameter(effect, slot, EFFECT_BEHAVIOUR_BASE),
                    EFFECT_COLOUR_DELAY_BASE + effect * 1000 + slot * 10,
                )
                table(
                    f"{title} / {S.GIRA_GATEWAY_STEP} {i}",
                    [row for n in parameters if (row := parameter_row(n)) is not None]
                    + [
                        (
                            S.E64_TIME,
                            f"{step.minutes:02}:{step.seconds:02}.{step.milliseconds}",
                        ),
                        (S.DALI_SCENES, ", ".join(map(str, step.scenes))),
                    ],
                )
                table(
                    S.DALI_CHANNEL,
                    [
                        (
                            S.DALI_CHANNEL,
                            S.E64_BRIGHTNESS,
                            *colour_fields(S.E64_COLOR_TEMPERATURE),
                        )
                    ]
                    + [
                        (
                            str(v.channel),
                            str(v.brightness),
                            *colour_fields(
                                S.KEEP_COLOR
                                if v.kelvin == RETAIN_COLOUR
                                else f"{v.kelvin} K"
                            ),
                        )
                        for v in step.values
                    ],
                )
    table(
        S.GIRA_GATEWAY_EXPORT_XML.removesuffix("…"),
        [
            (str(o.number), str(o.flags), ", ".join(o.addresses))
            for o in gira_xml.parse(export_xml(project, device)).objects
        ],
    )
    return document()


_OBJECT_FLAGS = {
    "communication": 4,
    "read": 8,
    "write": 16,
    "transmit": 64,
    "update": 128,
}


@dataclass(frozen=True)
class GiraGatewayImportResult:
    changed_parameters: int
    rejected_associations: tuple[str, ...] = ()
    message: str = ""


def _association_compatible(
    project: ProjectService, object_size: str, ga_id: int
) -> bool:
    expected = size_code(object_size)
    ga = project.get_group_address(ga_id)
    if ga is not None and (transcoder := transcoder_for(ga.datapoint_type)):
        # An object size never says "Bits", but it does say "Bytes".
        if transcoder.payload_type is DPTBinary:
            unit = "Bit"
        else:
            unit = "Byte" if transcoder.payload_length == 1 else "Bytes"
        if size_code(f"{transcoder.payload_length} {unit}") != expected:
            return False
    linked = {link.com_object_id for link in project.get_assignments_for_ga(ga_id)}
    return all(
        size_code(co.object_size) == expected
        for device in project.devices
        for co in device.com_objects
        if co.db_id in linked
    )


def import_xml(
    project: ProjectService,
    device: Device,
    data: bytes,
    *,
    remove_individual_emergency: bool = False,
    include_associations: bool = True,
) -> GiraGatewayImportResult:
    """Import parameters and replace listed object associations as one atomic edit."""
    from xknxeditor.app.plugins.project.messages import S

    values = configuration(device)
    assert device.app is not None and device.dynamic_ui is not None
    document = gira_xml.for_profile(
        gira_xml.parse(data),
        device_profile(device),
        remove_individual_emergency=remove_individual_emergency,
    )
    defaults = parameter_defaults(device.dynamic_ui)
    sections = gira_xml.parameter_sections(device.app, values)
    updates = {
        n: defaults[n]
        for section in sections.values()
        for n in section
        if n in defaults
    }
    for channel in range(1, 97):
        if values.get(channel_parameter(channel, CHANNEL_ENABLED)) == "1":
            updates.update(reset_channel(values, defaults, channel))
    for n in range(1, 65):
        for base in (
            ECG_NAME_BASE,
            ECG_LOCATION_BASE,
            ECG_ADDRESS_BASE,
            ECG_GROUPS_BASE,
            ECG_FOUND_TYPE_BASE,
            ECG_STORED_TYPE_BASE,
            ECG_ASSIGNED_BASE,
        ):
            if base + n in defaults:
                updates[base + n] = defaults[base + n]
        if n * 1000 + ECG_DEVICE_TYPE in defaults:
            updates[n * 1000 + ECG_DEVICE_TYPE] = defaults[n * 1000 + ECG_DEVICE_TYPE]
    updates.update(document.parameters)
    imported = values | updates
    if not any(
        imported.get(channel_parameter(n, CHANNEL_ENABLED)) == "1" for n in range(1, 97)
    ):
        first = 33 if imported.get(ADDRESSING_MODE) == "5" else 1
        updates[channel_parameter(first, CHANNEL_ENABLED)] = "1"
    rejected: list[str] = []
    with project.one_undo_step(S.GIRA_DALI_EDIT_LABEL, atomic=True):
        for co in device.com_objects:
            if co.db_id is not None:
                for link in project.get_links_for_com_object(co.db_id):
                    project.unlink_com_object_from_ga(link.id)
        changed = save_configuration(project, device, updates)
        live = project.find_device_by_node_id(device.node_id)
        if live is None:
            raise ValueError("Device no longer exists")
        objects = {co.number: co for co in live.get_visible_com_objects()}
        for entry in document.objects:
            co = objects.get(entry.number)
            if co is None or co.db_id is None:
                rejected.append(f"{entry.number}: {', '.join(entry.addresses)}")
                continue
            if entry.flags & ~sum(_OBJECT_FLAGS.values()):
                raise ValueError(f"Object {entry.number} has unsupported flags")
            for name, bit in _OBJECT_FLAGS.items():
                project.set_flag(live, co.id, name, bool(entry.flags & bit))
            dpt = (
                f"DPST-{entry.main_type}-{entry.sub_type}"
                if entry.sub_type is not None
                else f"DPT-{entry.main_type}"
                if entry.main_type is not None
                else None
            )
            project.set_com_object_datapoint_type(live, co.id, dpt)
            for link in project.get_links_for_com_object(co.db_id):
                project.unlink_com_object_from_ga(link.id)
            for index, address in enumerate(
                entry.addresses if include_associations else ()
            ):
                ga_id = project.create_group_address_value(GroupAddress(address).raw)
                if (
                    ga_id is None
                    or not _association_compatible(project, co.object_size, ga_id)
                    or project.link_com_object_to_ga(
                        co.db_id, ga_id, is_sending=index == 0
                    )
                    is None
                ):
                    rejected.append(f"{entry.number}: {address}")
    message = ""
    if rejected:
        message = "\n".join(
            (
                values.get(
                    MESSAGE_ASSOCIATION_CONFLICT,
                    "During import of the group addresses, a data format conflict was detected!",
                ),
                values.get(
                    MESSAGE_REJECTED_ADDRESSES,
                    "Could not import the following addresses:",
                ),
                *rejected,
            )
        )
    return GiraGatewayImportResult(changed, tuple(rejected), message)


def edit_configuration(
    project: ProjectService,
    device: Device,
    *,
    action: str,
    number: int = 1,
    target: int = 1,
    name: str | None = None,
    enabled: bool = True,
    groups: Sequence[int] | None = None,
    single: bool = False,
    device_type: int | None = None,
    long_address: int | None = None,
    found_type: int | None = None,
    brightness: int | None = None,
    kelvin: int | None = None,
    save_brightness: bool = False,
    save_colour: bool = False,
    steps: Sequence[GiraGatewayEffectStep] | None = None,
    parameters: Mapping[int, str] | None = None,
    delete_names: bool | None = None,
) -> int:
    """Apply one channel, ECG, scene, effect or parameter edit through the project service."""
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError("Device no longer exists")
    device = current
    values = configuration(device)
    if not device_profile(device).tunable_white:
        for option, supplied in (
            ("kelvin", kelvin is not None),
            ("save_colour", save_colour),
        ):
            if supplied:
                raise ValueError(
                    f"This gateway does not support colour temperature (option '{option}')"
                )
    if device_profile(device).classic:
        if action in ("effect", "renumber_ecg", "exchange"):
            raise ValueError(
                f"Action '{action}' is not available for the classic gateway"
            )
        for option, supplied in (
            ("single", single),
            ("device_type", device_type is not None),
            ("found_type", found_type is not None),
        ):
            if supplied:
                raise ValueError(
                    f"Option '{option}' is not available for the classic gateway"
                )
    updates: dict[int, str] = {}
    if action == "parameters":
        if parameters is None:
            raise ValueError("parameters are required")
        updates.update(parameters)
    elif action == "clear_names":
        assert device.dynamic_ui is not None
        updates.update(clear_ecg_names(values, parameter_defaults(device.dynamic_ui)))
    elif action == "channel":
        bounded(number, 1, device_profile(device).channel_count, "Channel")
        mode = int(
            values.get(ADDRESSING_MODE, "2" if device_profile(device).classic else "1")
        )
        maximum = (1, 16, 32, 16, 32, 0)[mode]
        if enabled and (
            (number <= 32 and number > maximum)
            or (number > 32 and mode not in (3, 4, 5))
        ):
            raise ValueError("Channel is unavailable in the addressing mode")
        if (
            enabled
            and number > 32
            and read_ecgs(values, profile=device_profile(device))[number - 33].groups
        ):
            raise ValueError("ECG belongs to groups")
        updates[channel_parameter(number, CHANNEL_ENABLED)] = str(int(enabled))
        if name is not None:
            updates[channel_parameter(number, CHANNEL_NAME)] = name
    elif action == "copy_channel":
        bounded(number, 1, device_profile(device).channel_count, "Source channel")
        bounded(target, 1, device_profile(device).channel_count, "Target channel")
        if (
            values.get(channel_parameter(number, CHANNEL_ENABLED)) != "1"
            or values.get(channel_parameter(target, CHANNEL_ENABLED)) != "1"
        ):
            raise ValueError("Create source and destination channels first")
        updates.update(copy_channel(values, number, target))
    elif action == "renumber_ecg":
        updates.update(
            renumber_ecg(values, number, target, profile=device_profile(device))
        )
    elif action == "ecg":
        bounded(number, 1, 64, "ECG")
        ecg = read_ecgs(values, profile=device_profile(device))[number - 1]
        ecg = replace(
            ecg,
            name=ecg.name if name is None else name,
            groups=ecg.groups if groups is None else tuple(groups),
            device_type=ecg.device_type if device_type is None else device_type,
            long_address=ecg.long_address if long_address is None else long_address,
            found_type=ecg.found_type if found_type is None else found_type,
            assigned=enabled,
        )
        updates.update(
            configure_ecg(values, ecg, single=single, profile=device_profile(device))
        )
        if not enabled and delete_names:
            assert device.dynamic_ui is not None
            defaults = parameter_defaults(device.dynamic_ui)
            updates.update(
                {
                    base + number: defaults.get(base + number, "")
                    for base in (ECG_NAME_BASE, ECG_LOCATION_BASE)
                    if base + number in values
                }
            )
    elif action == "exchange":
        updates.update(exchange_ecg(values, number, target))
    elif action == "scene":
        bounded(number, 1, 16, "Scene")
        updates[number * 1000 + SCENE_ENABLED] = str(int(enabled))
        if name is not None:
            updates[number * 1000 + SCENE_NAME] = name
    elif action == "scene_member":
        if values.get(number * 1000 + SCENE_ENABLED, "0") != "1":
            raise ValueError("Create the scene first")
        if (
            enabled
            and values.get(channel_parameter(target, CHANNEL_ENABLED), "0") != "1"
        ):
            raise ValueError("Create the channel first")
        updates.update(
            set_scene_member(
                values,
                number,
                target,
                included=enabled,
                brightness=brightness,
                kelvin=kelvin,
                save_brightness=save_brightness,
                save_colour=save_colour,
                profile=device_profile(device),
            )
        )
    elif action == "effect":
        bounded(number, 1, 16, "Effect")
        if enabled:
            entries = (
                steps
                if steps is not None
                else read_effect(values, number, profile=device_profile(device))
            )
            # One that is there already, such as from a paste of an earlier version, can stay:
            # otherwise several could not be taken out one after the other.
            saved = read_effect(values, number, profile=device_profile(device))
            saved_channels = Counter(v.channel for s in saved for v in s.values)
            saved_scenes = Counter(n for s in saved for n in s.scenes)
            _, missing = existing_members(values, entries)
            new_channels = Counter(v.channel for s in entries for v in s.values)
            new_scenes = Counter(n for s in entries for n in s.scenes)
            if any(new_channels[n] > saved_channels[n] for n in missing.channels):
                raise ValueError("Create effect channels first")
            if any(new_scenes[n] > saved_scenes[n] for n in missing.scenes):
                raise ValueError("Create effect scenes first")
            for step in entries:
                if not device_profile(device).tunable_white and any(
                    v.kelvin != 2700 for v in step.values
                ):
                    raise ValueError(
                        "This gateway does not support colour temperature "
                        "(option 'steps.values.kelvin')"
                    )
            updates.update(
                set_effect(values, number, entries, profile=device_profile(device))
            )
        else:
            assert device.dynamic_ui is not None
            updates.update(
                reset_effect(
                    values,
                    parameter_defaults(device.dynamic_ui),
                    number,
                    profile=device_profile(device),
                )
            )
        if name is not None:
            updates[EFFECT_NAME_BASE + number] = name
    else:
        raise ValueError(f"Unknown Gira action: {action}")
    keep_names = (
        action == "ecg"
        and not enabled
        and not (
            delete_names
            if delete_names is not None
            else name_decisions(project).get("removed", False)
        )
    )
    return save_configuration(project, device, updates, keep_ecg_names=keep_names)


def sync_inventory(
    project: ProjectService,
    device: Device,
    scan: GiraGatewayBusState,
    *,
    expected: Mapping[int, str] | None = None,
) -> int:
    """Store discovered addresses/types while keeping project names, groups and channel settings."""
    live = project.find_device_by_node_id(device.node_id)
    if live is None:
        raise ValueError("Device no longer exists")
    current = configuration(live)
    if expected is not None and current != expected:
        raise ValueError(
            "Project configuration changed after the bus inventory was read"
        )
    updates: dict[int, str] = {}
    for ecg in scan.ecgs:
        updates[ECG_ADDRESS_BASE + ecg.number] = str(ecg.long_address)
        updates[ECG_FOUND_TYPE_BASE + ecg.number] = str(ecg.found_type)
        updates[ECG_STORED_TYPE_BASE + ecg.number] = str(ecg.found_type)
    return save_configuration(
        project, live, {n: v for n, v in updates.items() if n in current}
    )


def finish_commissioning(
    project: ProjectService,
    device: Device,
    *,
    expected: Mapping[int, str],
    action: str = "program_groups",
    delete_names: bool = False,
) -> int:
    """Record a completed bus assignment only in the configuration it came from."""
    live = project.find_device_by_node_id(device.node_id)
    if live is None or configuration(live) != expected:
        raise ValueError("Project configuration changed during commissioning")
    updates: dict[int, str] = {}
    if action in ("clear_groups", "reset"):
        for n in range(1, 65):
            updates[ECG_ASSIGNED_BASE + n] = "0"
            if device_profile(device).classic:
                updates[ECG_GROUPS_BASE + n] = "0"
            if action == "reset":
                for base in (
                    ECG_ADDRESS_BASE,
                    ECG_FOUND_TYPE_BASE,
                    ECG_STORED_TYPE_BASE,
                ):
                    updates[base + n] = "0"
        if delete_names:
            assert live.dynamic_ui is not None
            updates.update(
                clear_ecg_names(expected, parameter_defaults(live.dynamic_ui))
            )
    updates[COMMISSIONING_COMPLETE] = "1"
    return save_configuration(
        project, live, {n: v for n, v in updates.items() if n in expected}
    )


def sync_scene(
    project: ProjectService,
    device: Device,
    scene: int,
    entries: Sequence[GiraGatewaySceneValue],
    *,
    expected: Mapping[int, str],
) -> int:
    """Apply a scene's learned levels only to the unchanged project configuration."""
    live = project.find_device_by_node_id(device.node_id)
    if live is None or configuration(live) != expected:
        raise ValueError("Project configuration changed after the scene was read")
    values = configuration(live)
    if tuple(e.channel for e in entries) != tuple(
        e.channel for e in read_scene(values, scene)
    ):
        raise ValueError("Scene membership differs from the readback")
    updates: dict[int, str] = {}
    for entry in entries:
        updates.update(
            set_scene_member(
                values | updates,
                scene,
                entry.channel,
                included=True,
                brightness=entry.brightness,
                kelvin=entry.kelvin,
                save_brightness=entry.save_brightness,
                save_colour=entry.save_colour,
                profile=device_profile(device),
            )
        )
    return save_configuration(project, live, updates)


def prepare_bus_operation(
    device: Device,
    *,
    action: str,
    number: int = 1,
    value: int = 0,
    kelvin: int = 2700,
    numbers: Sequence[int] | None = None,
    compatibility: bool | None = None,
    partial: bool | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> GiraGatewayOperation:
    """Validate a bus request before a management connection is opened."""
    values = configuration(device)
    if device_profile(device).classic:
        if action in (
            "program_addresses",
            "reset",
            "emergency_identify",
        ) or action.startswith("effect_"):
            raise ValueError(
                f"Bus action '{action}' is not available for the classic gateway"
            )
        if compatibility:
            raise ValueError(
                "Option 'compatibility' is not available for the classic gateway"
            )
    if compatibility is None:
        compatibility = values.get(COMPATIBILITY_MODE) == "1"
    if partial is None:
        partial = values.get(PARTIAL_COMMISSIONING) == "1"
    if not device_profile(device).tunable_white:
        if "colour" in action:
            raise ValueError(
                f"This gateway does not support colour temperature (bus action '{action}')"
            )
        if partial:
            raise ValueError(
                "This gateway does not support partial commissioning (option 'partial')"
            )
    if not device.individual_address:
        raise ValueError("Device has no individual address")
    ecgs = read_ecgs(values, profile=device_profile(device))
    chosen = tuple(numbers) if numbers is not None else (number,)
    if action in ("program_addresses", "program_groups"):
        chosen = (
            tuple(numbers)
            if numbers is not None
            else tuple(e.number for e in ecgs if e.assigned)
        )
        selected = [ecgs[bounded(n, 1, 64, "ECG") - 1] for n in chosen]
        if not selected or len(set(chosen)) != len(chosen):
            raise ValueError("Select distinct configured ECGs")
        if action == "program_addresses" and (
            any(not 0 < e.long_address < 0xFFFFFF for e in selected)
            or len({e.long_address for e in selected}) != len(selected)
        ):
            raise ValueError(
                "Address assignment needs distinct discovered long addresses"
            )
    elif action in ("identify", "emergency_identify"):
        for n in chosen:
            bounded(n, 1, 64, "ECG")
        bounded(value, 1, 60, "Identification duration")
    elif action in ("switch", "brightness", "colour", "status", "read_colour"):
        if action != "switch" or number != 255:
            bounded(number, 1, 64, "ECG")
        if action == "brightness":
            bounded(value, 0, 254, "Brightness")
        if action == "colour":
            bounded(kelvin, 1000, 10000, "Colour temperature")
    elif action in (
        "group_switch",
        "group_brightness",
        "group_colour",
        "group_read_brightness",
        "group_read_colour",
        "group_dim",
    ):
        bounded(number, 1, 32, "Group")
        if action == "group_brightness":
            bounded(value, 0, 254, "Brightness")
        if action == "group_colour":
            bounded(kelvin, 1000, 10000, "Colour temperature")
        if action == "group_dim" and value not in (0, 1, 8, 9):
            raise ValueError("Dimming value must be 0, 1, 8 or 9")
    elif action in (
        "effect_start",
        "effect_stop",
        "effect_step",
        "effect_speed",
        "effect_status",
    ):
        bounded(number, 1, 16, "Effect")
        if values.get(EFFECT_ENABLED_BASE + number) != "1":
            raise ValueError("Create the effect first")
        if action == "effect_step":
            bounded(
                value,
                1,
                len(read_effect(values, number, profile=device_profile(device))),
                "Step",
            )
        elif action == "effect_speed":
            bounded(value, 1, 10, "Acceleration")
    elif action in ("scene", "scene_write", "scene_read"):
        bounded(number, 1, 16, "Scene slot")
        if values.get(number * 1000 + SCENE_ENABLED, "0") != "1":
            raise ValueError("Create the scene first")
        if action != "scene" and not read_scene(values, number):
            raise ValueError("Select scene channels first")
    elif action not in ("scan", "search", "clear_groups", "reset"):
        raise ValueError(f"Unknown Gira bus action: {action}")
    if action in ("switch", "group_switch"):
        bounded(value, 0, 1, "Switch value")

    async def execute(gateway: GiraGateway) -> object:
        expected_id = None
        if action.startswith(("group_", "effect_")) or action in (
            "scene",
            "scene_read",
            "scene_write",
        ):
            expected_id = b"".join(
                int(values.get(n, "0")).to_bytes(2, "big")
                for n in (PROJECT_ID_RANDOM, PROJECT_ID_DAY_MONTH, PROJECT_ID_YEAR)
            )
        if expected_id is not None:
            await gateway.check_project(expected_id)
        match action:
            case "scan":
                return await gateway.scan()
            case "search":
                return await gateway.search(
                    compatibility=compatibility, partial=partial, progress=progress
                )
            case "program_addresses" | "program_groups":
                await gateway.program(
                    [ecgs[n - 1] for n in chosen],
                    addresses=action == "program_addresses",
                    compatibility=compatibility,
                    partial=partial,
                )
            case "identify" | "emergency_identify":
                await gateway.identify(
                    chosen, seconds=value, emergency=action == "emergency_identify"
                )
            case "switch":
                await gateway.switch(number, bool(value))
            case "brightness":
                await gateway.brightness(number, value)
            case "colour":
                await gateway.colour_temperature(number, kelvin)
            case "status":
                return await gateway.read_status(number)
            case "read_colour":
                return await gateway.read_colour_temperature(number)
            case "group_switch":
                await gateway.switch_group(number, bool(value))
            case "group_brightness":
                await gateway.group_brightness(number, value)
            case "group_read_brightness":
                return await gateway.group_brightness(number)
            case "group_colour":
                await gateway.group_colour_temperature(number, kelvin)
            case "group_read_colour":
                return await gateway.read_colour_temperature(number, group=True)
            case "group_dim":
                await gateway.relative_dim(
                    number, up=bool(value & 8), start=bool(value & 1)
                )
            case "effect_start" | "effect_stop":
                await gateway.effect(number, start=action == "effect_start")
            case "effect_step":
                step = (
                    16
                    if value
                    == len(read_effect(values, number, profile=device_profile(device)))
                    else value
                )
                await gateway.effect_step(number, step)
            case "effect_speed":
                await gateway.effect_speed(number, value)
            case "effect_status":
                return await gateway.effect_status(number)
            case "scene":
                await gateway.recall_scene(number)
            case "scene_write":
                await gateway.write_scene(number, read_scene(values, number))
            case "scene_read":
                return await gateway.read_scene(read_scene(values, number))
            case "clear_groups":
                await gateway.clear_groups()
            case "reset":
                await gateway.reset()
        return None

    return GiraGatewayOperation(
        execute,
        values,
        device_profile(device),
        requires_session=action == "effect_start"
        or (action == "group_dim" and bool(value & 1)),
        # It blinks for a time and is stopped then.
        identifies=Identifies(until_canceled=True)
        if action in ("identify", "emergency_identify")
        else None,
    )
