"""Find corresponding parameters in repeated channels of a dynamic UI tree."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from xknxeditor.namespaces.intermediate import (
    ApplicationProgramChannel,
    ChannelChoose,
    ComObjectParameterBlock,
    ComObjectParameterChoose,
    DependentChannelChoose,
    Module,
    ParameterRefRef,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui import (
    EnumWidget,
    UiNode,
    UiParameter,
    UiParameterBlock,
    UiTab,
    Widget,
    resolve_widget,
)

if TYPE_CHECKING:
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI


def flatten_parameters(nodes: list[UiNode] | tuple[UiNode, ...]) -> list[UiParameter]:
    """Return all parameters in tree order."""
    params: list[UiParameter] = []
    for node in nodes:
        if isinstance(node, UiParameter):
            params.append(node)
        elif isinstance(node, (UiTab, UiParameterBlock)):
            params.extend(flatten_parameters(node.children))
    return params


def _all_blocks(nodes: list[UiNode] | tuple[UiNode, ...]) -> list[UiParameterBlock]:
    out: list[UiParameterBlock] = []
    for node in nodes:
        if isinstance(node, UiParameterBlock):
            out.append(node)
            out.extend(_all_blocks(node.children))
        elif isinstance(node, UiTab):
            out.extend(_all_blocks(node.children))
    return out


def _ancestor_blocks(
    nodes: list[UiNode] | tuple[UiNode, ...],
    ref_id: str,
    stack: tuple[UiParameterBlock, ...] = (),
) -> tuple[UiParameterBlock, ...] | None:
    """The chain of ``UiParameterBlock`` ancestors (outermost first) of the parameter ``ref_id``."""
    for node in nodes:
        if isinstance(node, UiParameter):
            if node.ref_id == ref_id:
                return stack
        elif isinstance(node, UiTab):
            found = _ancestor_blocks(node.children, ref_id, stack)
            if found is not None:
                return found
        elif isinstance(node, UiParameterBlock):
            found = _ancestor_blocks(node.children, ref_id, (*stack, node))
            if found is not None:
                return found
    return None


def _type_key(widget: Widget) -> object:
    """What a parameter type lets the user enter: two parameters with the same key take the same
    values with the same meaning. The ids of the choices are left out, as each channel may have a
    parameter type of its own."""
    if isinstance(widget, EnumWidget):
        return widget.base, tuple(
            (c.value, c.label.strip(), c.binary_value) for c in widget.choices
        )
    return widget


def _block_signature(block: UiParameterBlock) -> tuple[tuple[str, object], ...]:
    """Structural fingerprint of a block: (label, type) of each parameter it contains. Two
    repeated channels of the same type share this signature regardless of the channel's own name,
    and of spaces before or after a label (some applications indent a label in one channel only)."""
    return tuple(
        (p.label.strip(), _type_key(p.widget))
        for p in flatten_parameters(block.children)
    )


def channel_apply_targets(nodes: list[UiNode], ref_id: str) -> list[str]:
    """ref_ids of the parameter in every other channel that looks like this one.

    A device like an OpenKNX PresenceModule expands its channels (PM 1, PM 2, …) into structurally
    identical parameter blocks (no module link). Given a parameter the user just edited, this
    finds its channel block (the outermost ancestor block whose structure repeats elsewhere in the
    tree) and returns the ref_id of the positionally-corresponding parameter in each twin block. The
    labels, types and choices must also match, so a channel currently showing a different
    (conditionally visible) structure is skipped rather than mis-mapped. Empty when the parameter is
    not inside a repeated channel. This only sees what is shown: :func:`find_channel_targets` also
    reaches channels set to something else."""
    chain = _ancestor_blocks(nodes, ref_id)
    if not chain:
        return []
    blocks = _all_blocks(nodes)
    counts: dict[tuple[tuple[str, object], ...], int] = {}
    sig_by_block: dict[int, tuple[tuple[str, object], ...]] = {}
    for block in blocks:
        sig = _block_signature(block)
        sig_by_block[id(block)] = sig
        counts[sig] = counts.get(sig, 0) + 1
    # Channel unit = the outermost ancestor block whose structure occurs more than once.
    channel_block = next(
        (b for b in chain if counts.get(sig_by_block[id(b)], 0) >= 2), None
    )
    if channel_block is None:
        return []
    sig = sig_by_block[id(channel_block)]
    params = flatten_parameters(channel_block.children)
    idx = next((i for i, p in enumerate(params) if p.ref_id == ref_id), None)
    if idx is None:
        return []
    label = params[idx].label.strip()
    targets: list[str] = []
    for block in blocks:
        if block is channel_block or sig_by_block[id(block)] != sig:
            continue
        twin = flatten_parameters(block.children)
        if idx < len(twin) and twin[idx].label.strip() == label:
            targets.append(twin[idx].ref_id)
    return targets


@dataclass(frozen=True, slots=True)
class ChannelTargets:
    """The same parameter in the other channels of a device."""

    # Its ref ids, where it is shown and editable, in tree order, with the names of the channels.
    targets: dict[str, str]
    # The names of the other channels that do not show it or only read it.
    skipped: list[str]


type _Containers = tuple[UiTab | UiParameterBlock, ...]


def _placed_parameters(
    nodes: list[UiNode] | tuple[UiNode, ...], containers: _Containers = ()
) -> Iterator[tuple[UiParameter, _Containers]]:
    """Every parameter with the tabs and blocks it is in (outermost first), in tree order."""
    for node in nodes:
        if isinstance(node, UiParameter):
            yield node, containers
        elif isinstance(node, (UiTab, UiParameterBlock)):
            yield from _placed_parameters(node.children, (*containers, node))


def _channel_name(containers: _Containers, source: _Containers) -> str:
    """The title of the outermost tab or page that is not the edited parameter's too."""
    shared = {id(node) for node in source}
    for node in containers:
        title = " ".join((node.text or node.name or "").split())
        if title and id(node) not in shared:
            return title
    return ""


@dataclass(frozen=True, slots=True)
class _Instance:
    """One module instance in a ref id: ``MD-1_M-100_MI-2`` (or ``SM-1_M-1_MI-1-1-2``)."""

    definition: str
    placement: str
    # The last counter: the ones before it are those of the enclosing instances.
    count: str


_INSTANCE = re.compile(r"_((?:MD|SM)-[^_]+)_(M-[^_]+)_MI-(?:[^_]*-)?([^_-]+)(?=_)")


# The module instances of a ref id and what follows them.
type _ScopedRef = tuple[tuple[_Instance, ...], str]


def _split_ref(ref_id: str) -> _ScopedRef:
    """Split a ref id at the module instances it names (outermost first)."""
    instances: list[_Instance] = []
    end = 0
    for match in _INSTANCE.finditer(ref_id):
        instances.append(_Instance(*match.groups()))
        end = match.end()
    return tuple(instances), ref_id[end:]


def _definition_id(application: str, instances: tuple[_Instance, ...]) -> str:
    """The definition of the innermost instance: ``MD-1``, of a submodule ``MD-1_SM-1``."""
    ends = [i.definition for i in (*instances[:1], *instances[-1:])]
    return "_".join((application, *dict.fromkeys(ends)))


@dataclass(frozen=True, slots=True)
class _Section:
    """A channel or page of the product, with all it can show."""

    shape: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _Twin:
    """The counterpart of a parameter or module on the same page of another channel, or on the
    page the same channel shows in another mode."""

    ref_id: str
    content: set[str]  # everything its page can show
    # Its content and the parameters that decide whether it is shown, but for those that
    # do so for all counterparts: only pages of one channel share any of these.
    own: set[str]


class ChannelLayout:
    """The channels and pages of an application (or module definition) as the product declares
    them: every parameter they can show, whatever the device is set to.

    Pages with the same shape (types, labels, conditions, in the same order) are the same page of
    different channels, so the parameters at the same place in them are the same parameter."""

    def __init__(self, dynamic: object, idx: ApplicationIndexer) -> None:
        # Not the indexer itself, which keeps this layout.
        self._refs = idx.parameter_refs
        self._parameters = idx.parameters
        self._parameter_types = idx.parameter_types
        self._shapes: dict[object, int] = {}
        self._types: dict[str, object] = {}
        # Every parameter, condition and module, in the same order in every channel: its id,
        # whether it is placed there (not only tested) and the parameters tested around it.
        self._leaves: list[tuple[str, bool, tuple[str, ...]]] = []
        self._sections: list[_Section] = []
        self._shapes_of(dynamic, ())
        self._repeated = Counter(section.shape for section in self._sections)

    def _parameter(self, ref_id: str) -> tuple[tuple[str, object], bool]:
        """The label and type of a parameter, and whether it is ever shown."""
        ref = self._refs.get(ref_id)
        param = self._parameters.get(ref.ref_id) if ref else None
        if ref is None or param is None:
            return ("", ref_id), False
        type_id = param.parameter_type
        if (key := self._types.get(type_id)) is None:
            declared = self._parameter_types.get(type_id)
            key = (_type_key(resolve_widget(declared)) if declared else None) or type_id
            self._types[type_id] = key
        access = ref.access if ref.access is not None else param.access
        label = (ref.text or param.text or "").strip()
        return (label, key), access is not Access.NONE

    def _shapes_of(self, elem: object, tested: tuple[str, ...]) -> tuple[int, ...]:
        """The shapes of what an element holds."""
        children = cast(list[object], getattr(elem, "choice", None) or [])
        shapes = [self._shape(child, tested) for child in children]
        return tuple(shape for shape in shapes if shape is not None)

    def _shape(self, elem: object, tested: tuple[str, ...]) -> int | None:
        """A number for the structure of ``elem``; None when it never shows a parameter."""
        start = len(self._leaves)
        key: tuple[object, ...]
        if isinstance(elem, ParameterRefRef):
            kind, shown = self._parameter(elem.ref_id)
            if not shown:
                return None
            self._leaves.append((elem.ref_id, True, tested))
            key = ("parameter", kind)
        elif isinstance(elem, Module):
            self._leaves.append((elem.id, True, tested))
            key = ("module", elem.ref_id)
        elif isinstance(
            elem, (ChannelChoose, ComObjectParameterChoose, DependentChannelChoose)
        ):
            self._leaves.append((elem.param_ref_id, False, tested))
            inner = (*tested, elem.param_ref_id)
            # The branches have no order: some products list them differently in one channel.
            ordered = sorted(elem.when, key=lambda when: when.test or "")
            whens = [(w.test, w.default, self._shapes_of(w, inner)) for w in ordered]
            whens = [when for when in whens if when[2]]
            if not whens:
                del self._leaves[start:]
                return None
            # Without the label: it can be the title of the page ("A: General").
            key = ("choose", self._parameter(elem.param_ref_id)[0][1], *whens)
        else:
            content = self._shapes_of(elem, tested)
            if not content:
                return None
            key = (type(elem), *content)
        shape = self._shapes.setdefault(key, len(self._shapes))
        if isinstance(elem, (ApplicationProgramChannel, ComObjectParameterBlock)):
            self._sections.append(_Section(shape, start, len(self._leaves)))
        return shape

    def _outermost(self, at: int, sections: list[_Section]) -> _Section | None:
        """The largest of ``sections`` around a place."""
        around = [s for s in sections if s.start <= at < s.end]
        return max(around, key=lambda s: s.end - s.start, default=None)

    def _places(self, ref_id: str) -> list[int]:
        return [i for i, leaf in enumerate(self._leaves) if leaf[:2] == (ref_id, True)]

    def _unclear(self, places: list[int]) -> bool:
        """Whether several pages have more than one of these places, so that nothing tells which
        ones belong together (the scenes of two channels whose pages differ)."""
        apart = [
            s for s in self._sections if not all(s.start <= at < s.end for at in places)
        ]
        pages = Counter(self._outermost(at, apart) for at in places)
        return len(pages) > 1 and max(pages.values()) > 1

    def unclear(self, ref_ids: list[str]) -> bool:
        """:meth:`_unclear` for parameters or modules."""
        return self._unclear([at for ref in ref_ids for at in self._places(ref)[:1]])

    def _related(self, section: _Section) -> set[str]:
        """What a section holds and what decides whether it is shown."""
        leaves = self._leaves[section.start : section.end]
        return {ref for ref, _, tested in leaves for ref in (ref, *tested)}

    def twins(self, ref_id: str) -> tuple[list[_Twin], set[str]]:
        """The counterparts of a parameter or module, and the ``own`` of its page."""
        found: list[dict[str, _Twin]] = []
        source_own: set[str] = set()
        repeated = [s for s in self._sections if self._repeated[s.shape] > 1]
        for at in self._places(ref_id):
            source = self._outermost(at, repeated)
            if source is None:
                continue
            alike = [s for s in repeated if s.shape == source.shape and s != source]
            offset = at - source.start
            if self._unclear([at, *(s.start + offset for s in alike)]):
                return [], set()
            related = self._related(source)
            shared = related.intersection(*(self._related(s) for s in alike))
            source_own |= related - shared
            twins: dict[str, _Twin] = {}
            for section in alike:
                twin = self._leaves[section.start + offset][0]
                leaves = self._leaves[section.start : section.end]
                content = {leaf[0] for leaf in leaves}
                twins[twin] = _Twin(twin, content, self._related(section) - shared)
            twins.pop(ref_id, None)
            found.append(twins)
        # A parameter placed several times has the same counterparts everywhere.
        first = found[0] if found else {}
        result = [t for ref, t in first.items() if all(ref in twins for twins in found)]
        return result, source_own

    def tested_around(self, ref_id: str) -> set[str]:
        """The parameter and those that decide whether it is shown."""
        return {ref_id}.union(*(self._leaves[at][2] for at in self._places(ref_id)))

    def same_parameter(self, ref_id: str, others: Iterable[str]) -> list[str]:
        """Those of ``others`` that show the parameter of ``ref_id`` with the same label: products
        have several refs of a parameter, one for each setting it is shown in."""
        refs = self._refs
        return [
            other
            for other in others
            if other in refs
            and ref_id in refs
            and refs[other].ref_id == refs[ref_id].ref_id
            and self._parameter(other)[0] == self._parameter(ref_id)[0]
        ]


def _layout(ui: DynamicUI, definition: str = "") -> ChannelLayout:
    """The layout of a module definition ("": of the application), kept with the product's
    indexes: it is the same for every device and setting."""
    kept = ui.indexer.channel_layouts
    if (layout := kept.get(definition)) is None:
        dynamic: object = ui.program.dynamic
        if definition:
            module = ui.indexer.module_defs.get(definition)
            dynamic = module.dynamic if module is not None else None
        layout = kept[definition] = ChannelLayout(dynamic, ui.indexer)
    return layout


# The counterpart of a parameter in another channel (None: there is none) and what is shown of
# that channel.
type _Channel = tuple[_ScopedRef | None, list[_ScopedRef]]


def _module_channels(
    ui: DynamicUI,
    ref: _ScopedRef,
    shown: Collection[_ScopedRef],
    alike: Collection[_ScopedRef],
) -> list[_Channel] | None:
    """The other channels when the channel of a parameter is a module instance: the parameter has
    the same id there but for the instance. ``None`` when no instance around it is repeated."""
    instances, tail = ref
    outer = ""
    for depth, instance in enumerate(instances):
        definition = _definition_id(ui.program.id, instances[: depth + 1])
        beside = dict.fromkeys(
            path[depth]
            for path, _ in shown
            if len(path) > depth
            and path[:depth] == instances[:depth]
            and path[depth].definition == instance.definition
            and path[depth] != instance
        )
        layout = _layout(ui, outer)
        placement = f"{definition}_{instance.placement}"
        twins = {twin.ref_id for twin in layout.twins(placement)[0]}
        if twins or beside:
            if not twins and layout.unclear(
                [placement, *(f"{definition}_{i.placement}" for i in beside)]
            ):
                # Only those that look the same, if there is one in each page.
                beside = {
                    other: None
                    for other in beside
                    if ((*instances[:depth], other, *instances[depth + 1 :]), tail)
                    in alike
                }
                if layout.unclear(
                    [placement, *(f"{definition}_{i.placement}" for i in beside)]
                ):
                    return []
            channels: list[_Channel] = []
            for other in beside:
                if twins and (
                    f"{definition}_{other.placement}" not in twins
                    or other.count != instance.count
                ):
                    continue
                path = (*instances[:depth], other)
                target = (*path, *instances[depth + 1 :]), tail
                parts = [part for part in shown if part[0][: depth + 1] == path]
                channels.append((target, parts))
            return channels
        outer = definition
    return None


def _layout_channels(
    ui: DynamicUI,
    ref: _ScopedRef,
    shown: Collection[_ScopedRef],
    alike: Collection[_ScopedRef],
) -> list[_Channel]:
    """The other channels when each has parameters of its own: the counterpart by the product's
    layout, else the one that looks the same in a channel set to something else."""
    instances, tail = ref
    # Without a module instance in it, what follows them is the whole id.
    definition = _definition_id(ui.program.id, instances) if instances else ""
    layout = _layout(ui, definition)
    twins, own = layout.twins(definition + tail)
    local = {definition + part[1]: part for part in shown if part[0] == instances}
    targets = {twin.ref_id: twin.own for twin in twins if twin.ref_id in local}
    # What the channel of a parameter in ``targets`` or of the edited one holds is settled.
    hidden = [t for t in twins if t.ref_id not in local and not t.own & own]
    for twin in hidden:
        if any(twin.own & held for held in targets.values()):
            continue
        if len(same := layout.same_parameter(twin.ref_id, local)) == 1:
            targets[same[0]] = twin.own
    looks_same = [definition + part[1] for part in alike if part[0] == instances]
    if not layout.unclear([definition + tail, *looks_same]):
        taken = own.union(*targets.values(), *(twin.content for twin in twins))
        for ref_id in looks_same:
            around = layout.tested_around(ref_id)
            if not around & taken:
                targets[ref_id] = around
    channels: list[_Channel] = [(local[ref_id], []) for ref_id in targets]
    settled = set[str]().union(*targets.values())
    for twin in hidden:
        if not twin.own & settled:
            settled |= twin.own  # not again for the page of another mode
            parts = [part for ref_id, part in local.items() if ref_id in twin.own]
            channels.append((None, parts))
    return channels


def _other_channels(
    ui: DynamicUI,
    ref: _ScopedRef,
    shown: Collection[_ScopedRef],
    alike: Collection[_ScopedRef],
) -> list[_Channel]:
    channels = _module_channels(ui, ref, shown, alike)
    if channels is None:
        channels = _layout_channels(ui, ref, shown, alike)
    return channels


def find_shown_counterparts(
    nodes: list[UiNode], ref_id: str, ui: DynamicUI
) -> list[str]:
    """The ref ids of a parameter the device does not show itself in the channels where it is shown
    and editable, in tree order: :func:`find_channel_targets` for a channel set to something else.
    Only the product tells which parameter is the same one, as there is nothing to compare."""
    shown = {_split_ref(p.ref_id): p for p in flatten_parameters(nodes)}
    channels = _other_channels(ui, _split_ref(ref_id), shown, [])
    targets = {target for target, _ in channels}
    return [
        p.ref_id
        for ref, p in shown.items()
        if ref in targets and p.access is Access.READ_WRITE
    ]


def find_channel_targets(
    nodes: list[UiNode], ref_id: str, ui: DynamicUI
) -> ChannelTargets:
    """The same parameter in every other channel of the device — for "apply to all channels".

    ``nodes`` is what the device shows. Channels that are instances of a module have the same
    parameter under the same id but for the instance. Channels with parameters of their own are
    matched by the product's layout (:class:`ChannelLayout`), and where it differs by what they show
    (:func:`channel_apply_targets`). So a channel set to another function is reached when it shows
    the same parameter, and never gets the value in another one that only has the same label.
    When it is not clear which parameter is the same one, there is no target."""
    placed = list(_placed_parameters(nodes))
    source = next((c for p, c in placed if p.ref_id == ref_id), None)
    if source is None:
        return ChannelTargets({}, [])
    shown = {_split_ref(p.ref_id): (p, c) for p, c in placed}
    ref = _split_ref(ref_id)
    alike = [_split_ref(target) for target in channel_apply_targets(nodes, ref_id)]
    channels = _other_channels(ui, ref, shown, alike)
    names: dict[str, str] = {}
    skipped: list[str] = []
    for target, parts in channels:
        found = shown.get(target) if target is not None else None
        if found is not None and found[0].access is Access.READ_WRITE:
            names[found[0].ref_id] = _channel_name(found[1], source)
        elif found is not None or parts:  # else the channel is not shown at all
            containers = found[1] if found is not None else shown[parts[0]][1]
            skipped.append(_channel_name(containers, source))
    return ChannelTargets(
        {p.ref_id: names[p.ref_id] for p, _ in placed if p.ref_id in names}, skipped
    )
