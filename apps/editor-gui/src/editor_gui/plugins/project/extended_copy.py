"""Extended Copy of devices with their group addresses (Tools window): the options, how new
addresses and names are given out, and the plan of what one run creates.

The options are grouped in pages, as the dialog shows them:

* **Devices** (always created): how the copies get their device numbers in the target line and
  how their name and description are renamed.
* **Associations**: what the copies' group objects link. ``KEEP`` links the same group addresses
  as the source, ``LOSE`` nothing, ``CREATE`` new group addresses; with ``keep_central`` a
  central group address (time, date, a central off) stays shared: the copies link it too.
* **Main groups / middle groups** (three-level; main groups also two-level): only with
  Associations ``CREATE``. ``KEEP`` puts the new group addresses into the source's groups,
  ``CREATE`` makes a new group per copy (numbered by the page's address option, an existing one
  taken over with "reuse").
* **Group addresses**: how the new group addresses are numbered in their group and named.

Address options (:class:`AddressStrategy`): ``FILL_UP`` the lowest free number, later the next
free one after the last; ``APPEND`` after the highest used one; ``START_WITH`` the first free one
from the value on; ``FIXED`` the value itself (groups only); ``OFFSET`` the number the same source
got in the previous copy (the source's own for the first) plus the value. A number that is taken
or outside the group falls back to the first free one (``fallback`` in the plan); with no number
left the element is not created (``lost``) and the copies do not link it.

Names (:class:`Renamer`): text replaced (plainly or by a regular expression), then a prefix or
suffix (a text, or a counter that advances once per renamed element in address order and starts
over in every group), cut to 255 characters.

Each copy gets its own new group addresses whenever Associations is ``CREATE``, also when its
groups are kept.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, fields, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

from editor_gui.plugins.project.strings import S
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga
from xknxeditor.proj.models import Device, GroupAddress, GroupRange, Segment

if TYPE_CHECKING:
    from editor_gui.plugins.project.paste import Paster

# At most this many copies in one run.
MAX_COPIES = 999
# Names are cut to this length.
MAX_NAME = 255
_MAIN_SPAN = 0x800
_MIDDLE_SPAN = 0x100


class General(StrEnum):
    """What a page does with its elements."""

    KEEP = "keep"
    CREATE = "create"
    LOSE = "lose"


class AddressOption(StrEnum):
    """How a page numbers what it creates (see the module)."""

    FILL_UP = "fill_up"
    APPEND = "append"
    START_WITH = "start_with"
    FIXED = "fixed"
    OFFSET = "offset"


class Renaming(StrEnum):
    """How the text of a name is replaced."""

    NONE = "none"
    REPLACE = "replace"
    REGEX = "regex"


class Extension(StrEnum):
    """Where a text or counter is added to a name."""

    NONE = "none"
    PREFIX = "prefix"
    SUFFIX = "suffix"


class Numbering(StrEnum):
    """The counter added as prefix or suffix: A, B, C…; 1, 2, 3…; 1., 2., 3.…"""

    ALPHABETICAL = "alphabetical"
    NUMERIC = "numeric"
    NUMERIC_DOT = "numeric_dot"


class CopyOptionsError(ValueError):
    """Options that cannot be used; the message says why (``regex``: the pattern)."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def copy_options_error_text(error: Exception) -> str:
    """What ``error`` (a ``CopyOptionsError`` or the ``KeyError`` of something unknown)
    tells the user, in the language shown."""
    if isinstance(error, CopyOptionsError) and error.reason == "regex":
        return S.COPY_BAD_REGEX.format(error=error.detail)
    if isinstance(error, KeyError) and error.args:
        return str(error.args[0])
    return str(error)


@dataclass(frozen=True)
class RenameOptions:
    """How one page renames what it creates (see :class:`Renamer`)."""

    renaming: Renaming = Renaming.NONE
    find: str = ""
    replace: str = ""
    extension: Extension = Extension.NONE
    automatic: bool = False
    text: str = ""
    numbering: Numbering = Numbering.NUMERIC
    start_value: str = ""
    restart: bool = True


@dataclass(frozen=True)
class PageOptions:
    """The options of one page."""

    general: General = General.KEEP
    address: AddressOption = AddressOption.OFFSET
    value: int = 0
    reuse: bool = False
    rename: RenameOptions = RenameOptions()


@dataclass(frozen=True)
class ExtendedCopyOptions:
    """Everything one Extended Copy run is made with; the defaults are the dialog's."""

    count: int = 1
    # The segment the copies go to; None: each source's own.
    target_segment_id: int | None = None
    devices: PageOptions = PageOptions(general=General.CREATE)
    associations: General = General.KEEP
    keep_central: bool = True
    main_groups: PageOptions = PageOptions()
    middle_groups: PageOptions = PageOptions()
    group_addresses: PageOptions = PageOptions(general=General.CREATE)

    def to_dict(self) -> dict[str, Any]:
        """The options as plain JSON values (for the settings and MCP)."""
        return _to_dict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExtendedCopyOptions:
        """Options from :meth:`to_dict`'s form; what is missing keeps its default. Raises
        ``CopyOptionsError`` for a value that is not allowed."""
        try:
            options: ExtendedCopyOptions = _from_dict(data, cls())
        except (TypeError, ValueError) as exc:
            raise CopyOptionsError("value", str(exc)) from exc
        return options

    def remembered(self) -> dict[str, Any]:
        """What is remembered for the next run: the pages, not the count or the target."""
        data = self.to_dict()
        data.pop("count", None)
        data.pop("target_segment_id", None)
        return data

    def validated(self) -> ExtendedCopyOptions:
        """These options checked: raises ``CopyOptionsError`` for a count out of range, Fixed
        on a page that has no Fixed, a page option a page does not offer or a broken regular
        expression."""
        if not 1 <= self.count <= MAX_COPIES:
            raise CopyOptionsError("count", f"count must be 1 to {MAX_COPIES}")
        for page in (self.devices, self.group_addresses):
            if page.address is AddressOption.FIXED:
                raise CopyOptionsError("fixed", "Fixed is only offered for groups")
        for page in (self.main_groups, self.middle_groups):
            if page.general is General.LOSE:
                raise CopyOptionsError("general", "groups are kept or created")
        for page in (
            self.devices,
            self.main_groups,
            self.middle_groups,
            self.group_addresses,
        ):
            Renamer(page.rename)
        return self


def _to_dict(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {f.name: _to_dict(getattr(value, f.name)) for f in fields(value)}
    return value


def _from_dict(data: Any, default: Any) -> Any:
    """``default`` (a dataclass) with the values of ``data`` (its :func:`_to_dict` form)."""
    if not isinstance(data, dict):
        raise TypeError(f"{type(default).__name__} options must be an object")
    given: dict[str, Any] = data  # pyright: ignore[reportUnknownVariableType]
    values: dict[str, Any] = {}
    known = {f.name for f in fields(default)}
    unknown = sorted(set(given) - known)
    if unknown:
        raise ValueError(f"unknown option(s): {', '.join(unknown)}")
    for name, raw in given.items():
        current = getattr(default, name)
        if isinstance(current, StrEnum):
            values[name] = type(current)(raw)
        elif hasattr(current, "__dataclass_fields__"):
            values[name] = _from_dict(raw, current)
        elif isinstance(current, bool):
            if not isinstance(raw, bool):
                raise TypeError(f"{name} must be true or false")
            values[name] = raw
        elif name == "target_segment_id":
            if raw is not None and not isinstance(raw, int):
                raise TypeError(f"{name} must be an integer or null")
            values[name] = raw
        elif isinstance(current, int):
            if not isinstance(raw, int) or isinstance(raw, bool):
                raise TypeError(f"{name} must be an integer")
            values[name] = raw
        else:
            values[name] = str(raw)
    return replace(default, **values)


# -- names ------------------------------------------------------------------------------------


def _python_pattern(pattern: str) -> str:
    """``pattern`` in Python's syntax: named groups may also be written ``(?<name>…)``."""
    return re.sub(r"\(\?<(?=[A-Za-z_])", "(?P<", pattern)


def _replacement(template: str) -> Callable[[re.Match[str]], str]:
    """The replacement ``template`` with its substitutions: ``$1``/``${1}`` a group by
    number, ``${name}`` by name, ``$&``/``$0`` the whole match, ``$$`` a dollar sign; anything
    else (backslashes too) stays as written."""

    def expand(match: re.Match[str]) -> str:
        out: list[str] = []
        i = 0
        while i < len(template):
            char = template[i]
            following = template[i + 1] if i + 1 < len(template) else ""
            if char != "$" or not following:
                out.append(char)
                i += 1
                continue
            if following == "$":
                out.append("$")
                i += 2
                continue
            if following == "&":
                out.append(match.group(0))
                i += 2
                continue
            if following == "{":
                end = template.find("}", i + 2)
                name = template[i + 2 : end] if end > 0 else ""
                key: int | str = int(name) if name.isdigit() else name
                if name and (
                    (isinstance(key, int) and key <= match.re.groups)
                    or key in match.re.groupindex
                ):
                    out.append(match.group(key) or "")
                    i = end + 1
                    continue
            if following.isdigit():
                end = i + 1
                while end < len(template) and template[end].isdigit():
                    end += 1
                digits = template[i + 1 : end]
                # The longest group number there is.
                while digits and int(digits) > match.re.groups:
                    digits = digits[:-1]
                if digits:
                    out.append(match.group(int(digits)) or "")
                    i += 1 + len(digits)
                    continue
            out.append(char)
            i += 1
        return "".join(out)

    return expand


def counter_text(numbering: Numbering, start_value: str, index: int) -> str:
    """The ``index``-th (from 0) value of the counter starting at ``start_value``: numbers
    from the start (not a number: 1), with a dot for ``NUMERIC_DOT``; letters from the start
    letter (none: A) up to Z, then AA, BB… (lower case after a lower case start)."""
    if numbering is Numbering.ALPHABETICAL:
        first = start_value.strip()[:1]
        if not ("a" <= first.lower() <= "z"):
            first = "A"
        base = "a" if first.islower() else "A"
        position = ord(first) - ord(base) + index
        return chr(ord(base) + position % 26) * (position // 26 + 1)
    try:
        start = int(start_value.strip())
    except ValueError:
        start = 1
    number = start + index
    return f"{number}." if numbering is Numbering.NUMERIC_DOT else str(number)


class Renamer:
    """Renames as ``options`` say (see the module). Raises ``CopyOptionsError("regex")`` for a
    regular expression that does not compile."""

    def __init__(self, options: RenameOptions) -> None:
        self._options = options
        self._pattern: re.Pattern[str] | None = None
        if options.renaming is Renaming.REGEX and options.find:
            try:
                self._pattern = re.compile(_python_pattern(options.find))
            except re.error as exc:
                raise CopyOptionsError("regex", str(exc)) from exc

    @property
    def counts(self) -> bool:
        """Whether names get a counter."""
        return self._options.extension is not Extension.NONE and self._options.automatic

    @property
    def restart(self) -> bool:
        """Whether the counter starts over in every group."""
        return self._options.restart

    def replaced(self, name: str) -> str:
        """``name`` with the text replaced (step 1)."""
        options = self._options
        if options.renaming is Renaming.REPLACE and options.find:
            return name.replace(options.find, options.replace)
        if self._pattern is not None:
            return self._pattern.sub(_replacement(options.replace), name)
        return name

    def name(self, name: str, index: int = 0) -> str:
        """``name`` renamed, as the ``index``-th renamed element (from 0) of its counter."""
        options = self._options
        new = self.replaced(name)
        if options.extension is not Extension.NONE:
            extra = (
                counter_text(options.numbering, options.start_value, index)
                if options.automatic
                else options.text
            )
            new = extra + new if options.extension is Extension.PREFIX else new + extra
        return new[:MAX_NAME]


# -- address strategies --------------------------------------------------------------------------


@dataclass(frozen=True)
class Taken:
    """A number a strategy gave out: ``fallback`` when it is not the one asked for,
    ``reused`` when it is an existing group taken over."""

    number: int
    fallback: bool = False
    reused: bool = False


class AddressStrategy:
    """Gives out the numbers ``low`` to ``high`` of one group (addresses, or main or middle
    group numbers) as ``option`` says (see the module); ``existing`` are taken already. With
    ``reuse`` (groups) a taken number is not avoided but taken over: ``FIXED`` and ``OFFSET``
    reuse the group the number names, ``START_WITH`` counts as if nothing existed."""

    def __init__(
        self,
        option: AddressOption,
        value: int,
        low: int,
        high: int,
        existing: Iterable[int] = (),
        *,
        reuse: bool = False,
    ) -> None:
        self._option = option
        self._value = value
        self._low = low
        self._high = high
        self._existing = {n for n in existing if low <= n <= high}
        self._given: set[int] = set()
        self._reuse = reuse
        self._last: int | None = None
        self._previous: dict[object, int] = {}

    def _taken(self, number: int) -> bool:
        return number in self._existing or number in self._given

    def _in_range(self, number: int) -> bool:
        return self._low <= number <= self._high

    def _first_free(self, start: int) -> int | None:
        return next(
            (
                n
                for n in range(max(start, self._low), self._high + 1)
                if not self._taken(n)
            ),
            None,
        )

    def _next_free(self, after: int) -> tuple[int | None, bool]:
        """The first free number after ``after``; past the end the first free one (wrapped)."""
        found = self._first_free(after + 1)
        if found is not None:
            return found, False
        return self._first_free(self._low), True

    def room(self) -> int:
        """How many numbers are still free."""
        return sum(1 for n in range(self._low, self._high + 1) if not self._taken(n))

    def take(self, key: object, part: int) -> Taken | None:
        """The number for the element ``key`` whose source sits at ``part``; None when there is
        none left."""
        taken = self._choose(key, part)
        if taken is None:
            return None
        if not taken.reused:
            self._given.add(taken.number)
        self._last = taken.number
        self._previous[key] = taken.number
        return taken

    def _choose(self, key: object, part: int) -> Taken | None:
        option = self._option
        if option is AddressOption.OFFSET:
            wanted = self._previous.get(key, part) + self._value
            if self._in_range(wanted) and not self._taken(wanted):
                return Taken(wanted)
            if self._in_range(wanted) and self._reuse:
                return Taken(wanted, reused=True)
            return self._fallback()
        if option is AddressOption.FIXED:
            wanted = self._value
            if self._in_range(wanted) and not self._taken(wanted):
                return Taken(wanted)
            if self._in_range(wanted) and self._reuse:
                return Taken(wanted, reused=True)
            found = self._first_free(wanted) if self._in_range(wanted) else None
            if found is not None:
                return Taken(found, fallback=True)
            return self._fallback()
        if option is AddressOption.START_WITH and self._reuse:
            # Existing groups count as free: they are taken over.
            start = self._value if self._last is None else self._last + 1
            for number in (
                *range(max(start, self._low), self._high + 1),
                *range(self._low, self._high + 1),
            ):
                if number not in self._given:
                    return Taken(
                        number,
                        fallback=number < start,
                        reused=number in self._existing,
                    )
            return None
        if self._last is not None:
            number, wrapped = self._next_free(self._last)
            fallback = wrapped and option is not AddressOption.FILL_UP
            return None if number is None else Taken(number, fallback=fallback)
        if option is AddressOption.APPEND:
            start = max(self._existing, default=self._low - 1)
            number, wrapped = self._next_free(start)
            return None if number is None else Taken(number, fallback=wrapped)
        if option is AddressOption.START_WITH:
            number = self._first_free(self._value)
            if number is not None:
                return Taken(number)
            return self._fallback()
        number = self._first_free(self._low)
        return None if number is None else Taken(number)

    def _fallback(self) -> Taken | None:
        number = self._first_free(self._low)
        return None if number is None else Taken(number, fallback=True)


# -- the plan ----------------------------------------------------------------------------------

# A group new group addresses go to: an existing group range by id, or a planned one by its
# index in :attr:`ExtendedCopyPlan.ranges`.
GroupRef = tuple[Literal["existing", "planned"], int]


@dataclass
class PlannedDevice:
    """One device copy: ``copy`` from 1, in the segment (None: on no line) with the device
    number (None: none), its text ``address``; ``lost`` when its line has no number left (it
    is not created)."""

    copy: int
    source_id: int
    segment_id: int | None
    number: int | None
    address: str
    name: str
    description: str
    fallback: bool = False
    lost: bool = False


@dataclass
class PlannedRange:
    """A new main or middle group of copy ``copy``, numbered ``number`` in ``parent`` (a main
    group: None) with the first address ``base``. ``reused`` when an existing one (``target``)
    is taken over instead; ``lost`` when no number was left."""

    copy: int
    source_id: int
    level: Literal["main", "middle"]
    parent: GroupRef | None
    number: int | None
    base: int
    name: str
    fallback: bool = False
    reused: bool = False
    target: GroupRef | None = None
    lost: bool = False


@dataclass
class PlannedGroupAddress:
    """A new group address of copy ``copy`` in ``group`` at ``address``; ``lost`` (no
    address) when its group has none left or its group was lost."""

    copy: int
    source_id: int
    group: GroupRef | None
    address: int | None
    name: str
    fallback: bool = False
    lost: bool = False


@dataclass
class ExtendedCopyPlan:
    """What one run creates, in the order it is made, and what each copy links instead of
    each group address its source links (``links[(copy, source id)]``: an existing group
    address by id, a planned one by its index, None for nothing)."""

    style: GroupAddressStyle
    associations: General
    devices: list[PlannedDevice] = field(default_factory=list[PlannedDevice])
    ranges: list[PlannedRange] = field(default_factory=list[PlannedRange])
    group_addresses: list[PlannedGroupAddress] = field(
        default_factory=list[PlannedGroupAddress]
    )
    links: dict[tuple[int, int], GroupRef | None] = field(
        default_factory=dict[tuple[int, int], GroupRef | None]
    )
    # Group addresses the copies link as they are (kept central ones), by id.
    kept: list[int] = field(default_factory=list[int])

    @property
    def lost_group_addresses(self) -> int:
        return sum(1 for ga in self.group_addresses if ga.lost)

    @property
    def lost_devices(self) -> int:
        return sum(1 for device in self.devices if device.lost)

    def link(self, copy: int, source_ga_id: int) -> GroupRef | None:
        """What copy ``copy`` links instead of the group address ``source_ga_id``."""
        if self.associations is General.KEEP:
            return ("existing", source_ga_id)
        if self.associations is General.LOSE:
            return None
        return self.links.get((copy, source_ga_id), ("existing", source_ga_id))


def device_order(device: Device) -> tuple[bool, int, int, int, int]:
    """Devices by individual address (those without one last, by id)."""
    if device.address is None or device.segment is None:
        return (True, 0, 0, 0, device.id)
    line = device.segment.line
    return (False, line.area.address, line.address, device.address, device.id)


def _range_base(group: GroupRange, style: GroupAddressStyle) -> int:
    """The first address of the group as numbered (also when the stored range skips the
    reserved address 0); its own start in free style."""
    if style is GroupAddressStyle.FREE:
        return group.range_start
    if group.parent_id is None:
        return group.range_start & ~(_MAIN_SPAN - 1)
    return group.range_start & ~(_MIDDLE_SPAN - 1)


class _Planner:
    def __init__(
        self, paster: Paster, sources: Sequence[Device], options: ExtendedCopyOptions
    ) -> None:
        self._paster = paster
        self._style = paster.style
        self._sources = sources
        self._options = options
        self._plan = ExtendedCopyPlan(self._style, options.associations)
        self._used = paster.used_group_addresses()
        self._strategies: dict[tuple[str, int], AddressStrategy] = {}
        # The groups numbered in a group so far (existing and planned), by number.
        self._numbered: dict[GroupRef | None, dict[int, GroupRef]] = {}

    def plan(self) -> ExtendedCopyPlan:
        self._plan_devices()
        if self._options.associations is General.CREATE:
            self._plan_group_addresses()
        return self._plan

    # -- devices ---------------------------------------------------------------------------

    def _plan_devices(self) -> None:
        page = self._options.devices
        renamer = Renamer(page.rename)
        strategies: dict[int, AddressStrategy] = {}
        target = self._options.target_segment_id
        for copy in range(1, self._options.count + 1):
            for source in self._sources:
                segment_id = target if target is not None else source.segment_id
                planned = PlannedDevice(
                    copy,
                    source.id,
                    segment_id,
                    None,
                    "",
                    source.name,
                    source.description,
                )
                if segment_id is not None:
                    segment = self._paster.row(Segment, segment_id)
                    line = segment.line
                    strategy = strategies.get(line.id)
                    if strategy is None:
                        strategy = AddressStrategy(
                            page.address,
                            page.value,
                            1,
                            255,
                            self._paster.line_numbers_in_use(line.id),
                        )
                        strategies[line.id] = strategy
                    taken = strategy.take(source.id, source.address or 0)
                    if taken is None:
                        planned.lost = True
                    else:
                        planned.number = taken.number
                        planned.fallback = taken.fallback
                        planned.address = (
                            f"{line.area.address}.{line.address}.{taken.number}"
                        )
                self._plan.devices.append(planned)
        # Renamed in the order of their new addresses, the counter starting over per line.
        renamed = [d for d in self._plan.devices if not d.lost]

        def line_of(device: PlannedDevice) -> tuple[int, ...]:
            if device.number is None or device.segment_id is None:
                return (1 << 20,)
            line = self._paster.row(Segment, device.segment_id).line
            return (line.area.address, line.address)

        self._rename(
            renamed,
            key=lambda d: (*line_of(d), d.number or 0, d.copy),
            group=line_of,
            renamer=renamer,
            apply=self._rename_device(renamer),
        )

    @staticmethod
    def _rename_device(
        renamer: Renamer,
    ) -> Callable[[PlannedDevice, int], None]:
        def apply(device: PlannedDevice, index: int) -> None:
            device.name = renamer.name(device.name, index)
            if device.description:
                device.description = renamer.name(device.description, index)

        return apply

    @staticmethod
    def _rename[T](
        items: Sequence[T],
        *,
        key: Callable[[T], Any],
        group: Callable[[T], Any],
        renamer: Renamer,
        apply: Callable[[T, int], None],
    ) -> None:
        """Rename ``items`` in the order of ``key``; the counter starts over in every
        ``group`` when the renamer restarts."""
        index = 0
        current: Any = object()
        for item in sorted(items, key=key):
            if renamer.restart and group(item) != current:
                current = group(item)
                index = 0
            apply(item, index)
            index += 1

    # -- group addresses -------------------------------------------------------------------

    def _plan_group_addresses(self) -> None:
        options = self._options
        style = self._style
        involved: dict[int, GroupAddress] = {}
        for device in self._sources:
            for co in device.com_objects:
                for link in co.links:
                    involved.setdefault(
                        link.group_address_id,
                        self._paster.row(GroupAddress, link.group_address_id),
                    )
        created: list[GroupAddress] = []
        for ga in sorted(involved.values(), key=lambda ga: ga.address):
            if ga.central and options.keep_central:
                self._plan.kept.append(ga.id)
            else:
                created.append(ga)
        three = style is GroupAddressStyle.THREE_LEVEL
        levels = style is not GroupAddressStyle.FREE

        def main_of(ga: GroupAddress) -> GroupRange | None:
            if not levels:
                return None
            group = ga.group_range
            while group.parent is not None:
                group = group.parent
            return group

        def middle_of(ga: GroupAddress) -> GroupRange | None:
            group = ga.group_range
            return group if three and group.parent_id is not None else None

        create_middle: dict[int, GroupRange] = {}
        if three and options.middle_groups.general is General.CREATE:
            for ga in created:
                middle = middle_of(ga)
                if middle is not None:
                    create_middle[middle.id] = middle
        create_main: dict[int, GroupRange] = {}
        if levels and options.main_groups.general is General.CREATE:
            for ga in created:
                main = main_of(ga)
                middle = middle_of(ga)
                assert main is not None
                # In three-level style a main group is made anew only with its middle groups.
                if not three or middle is None or middle.id in create_middle:
                    create_main[main.id] = main
        main_strategy = AddressStrategy(
            options.main_groups.address,
            options.main_groups.value,
            0,
            31,
            (r.range_start >> 11 for r in self._paster.root_group_ranges()),
            reuse=options.main_groups.reuse,
        )
        # Each copy gets its own new group addresses, also when central ones are kept and
        # its main and middle groups are the source's.
        for copy in range(1, options.count + 1):
            mains: dict[int, GroupRef | None] = {}
            for main in sorted(create_main.values(), key=lambda r: r.range_start):
                mains[main.id] = self._plan_main(copy, main, main_strategy)
            middles: dict[int, GroupRef | None] = {}
            for middle in sorted(create_middle.values(), key=lambda r: r.range_start):
                assert middle.parent is not None
                parent: GroupRef | None = mains.get(
                    middle.parent.id, ("existing", middle.parent.id)
                )
                middles[middle.id] = self._plan_middle(copy, middle, parent)
            for ga in created:
                middle = middle_of(ga)
                main = main_of(ga)
                group: GroupRef | None = ("existing", ga.group_range_id)
                if middle is not None and middle.id in middles:
                    group = middles[middle.id]
                elif middle is None and main is not None and main.id in mains:
                    group = mains[main.id]
                self._plan_group_address(copy, ga, group)
        self._name_groups()

    def _strategy(
        self,
        kind: str,
        group: GroupRef,
        page: PageOptions,
        low: int,
        high: int,
        existing: Callable[[], Iterable[int]],
        value: int | None = None,
    ) -> AddressStrategy:
        key = (f"{kind}:{group[0]}", group[1])
        strategy = self._strategies.get(key)
        if strategy is None:
            strategy = AddressStrategy(
                page.address,
                page.value if value is None else value,
                low,
                high,
                existing(),
                reuse=page.reuse,
            )
            self._strategies[key] = strategy
        return strategy

    def _numbers_in(self, parent: GroupRef | None) -> dict[int, GroupRef]:
        """The groups in ``parent`` (None: the main groups) by number, existing and planned."""
        numbered = self._numbered.get(parent)
        if numbered is None:
            numbered = {}
            if parent is None:
                for group in self._paster.root_group_ranges():
                    numbered[group.range_start >> 11] = ("existing", group.id)
            elif parent[0] == "existing":
                for group in self._paster.row(GroupRange, parent[1]).children:
                    numbered[(group.range_start >> 8) & 0x7] = ("existing", group.id)
            self._numbered[parent] = numbered
        return numbered

    def _plan_main(
        self, copy: int, source: GroupRange, strategy: AddressStrategy
    ) -> GroupRef | None:
        numbered = self._numbers_in(None)
        taken = strategy.take(source.id, source.range_start >> 11)
        planned = PlannedRange(
            copy, source.id, "main", None, None, 0, source.name, lost=taken is None
        )
        self._plan.ranges.append(planned)
        if taken is None:
            return None
        planned.number = taken.number
        planned.base = taken.number << 11
        planned.fallback = taken.fallback
        if taken.reused and taken.number in numbered:
            planned.reused = True
            planned.target = numbered[taken.number]
            planned.name = self._group_name(planned.target)
            return planned.target
        ref: GroupRef = ("planned", len(self._plan.ranges) - 1)
        numbered[taken.number] = ref
        planned.target = ref
        return ref

    def _plan_middle(
        self, copy: int, source: GroupRange, parent: GroupRef | None
    ) -> GroupRef | None:
        planned = PlannedRange(
            copy, source.id, "middle", parent, None, 0, source.name, lost=True
        )
        self._plan.ranges.append(planned)
        if parent is None:
            return None
        numbered = self._numbers_in(parent)
        strategy = self._strategy(
            "middle",
            parent,
            self._options.middle_groups,
            0,
            7,
            lambda: list(numbered),
        )
        taken = strategy.take(source.id, (source.range_start >> 8) & 0x7)
        if taken is None:
            return None
        planned.lost = False
        planned.number = taken.number
        planned.base = self._group_base(parent) + (taken.number << 8)
        planned.fallback = taken.fallback
        if taken.reused and taken.number in numbered:
            planned.reused = True
            planned.target = numbered[taken.number]
            planned.name = self._group_name(planned.target)
            return planned.target
        ref: GroupRef = ("planned", len(self._plan.ranges) - 1)
        numbered[taken.number] = ref
        planned.target = ref
        return ref

    def _group_base(self, group: GroupRef) -> int:
        if group[0] == "planned":
            return self._plan.ranges[group[1]].base
        return _range_base(self._paster.row(GroupRange, group[1]), self._style)

    def _group_name(self, group: GroupRef) -> str:
        if group[0] == "planned":
            return self._plan.ranges[group[1]].name
        return self._paster.row(GroupRange, group[1]).name

    def _bounds(self, group: GroupRef) -> tuple[int, int, int]:
        """The base of ``group`` and the lowest and highest place in it."""
        if group[0] == "existing":
            row = self._paster.row(GroupRange, group[1])
            base = _range_base(row, self._style)
            return base, row.range_start - base, row.range_end - base
        planned = self._plan.ranges[group[1]]
        span = _MAIN_SPAN if planned.level == "main" else _MIDDLE_SPAN
        return planned.base, (1 if planned.base == 0 else 0), span - 1

    def _existing_places(self, group: GroupRef, base: int) -> list[int]:
        if group[0] == "planned":
            return []
        row = self._paster.row(GroupRange, group[1])
        places = [a - base for a in self._used if row.range_start <= a <= row.range_end]
        if self._style is GroupAddressStyle.FREE:
            # Not into the ranges inside it.
            for child in row.children:
                places.extend(
                    range(child.range_start - base, child.range_end - base + 1)
                )
        return places

    def _plan_group_address(
        self, copy: int, source: GroupAddress, group: GroupRef | None
    ) -> None:
        planned = PlannedGroupAddress(copy, source.id, group, None, source.name)
        index = len(self._plan.group_addresses)
        self._plan.group_addresses.append(planned)
        self._plan.links[(copy, source.id)] = None
        if group is None:
            planned.lost = True
            return
        base, low, high = self._bounds(group)
        page = self._options.group_addresses
        strategy = self._strategy(
            "address",
            group,
            page,
            low,
            high,
            lambda: self._existing_places(group, base),
            # Free style ranges are filled from their start.
            value=0 if self._style is GroupAddressStyle.FREE else None,
        )
        source_base = _range_base(source.group_range, self._style)
        taken = strategy.take(source.id, source.address - source_base)
        if taken is None:
            planned.lost = True
            return
        planned.address = base + taken.number
        planned.fallback = taken.fallback
        self._plan.links[(copy, source.id)] = ("planned", index)

    def _name_groups(self) -> None:
        """Rename the new groups and group addresses, each page with its own options."""
        plan = self._plan
        for level, page in (
            ("main", self._options.main_groups),
            ("middle", self._options.middle_groups),
        ):
            new = [
                r
                for r in plan.ranges
                if r.level == level and not r.lost and not r.reused
            ]
            self._rename(
                new,
                key=lambda r: r.base,
                # Middle groups start over in every main group; main groups count on.
                group=lambda r, level=level: r.base >> 11 if level == "middle" else 0,
                renamer=Renamer(page.rename),
                apply=_rename_range(Renamer(page.rename)),
            )
        renamer = Renamer(self._options.group_addresses.rename)
        self._rename(
            [ga for ga in plan.group_addresses if not ga.lost],
            key=lambda ga: ga.address or 0,
            group=lambda ga: ga.group,
            renamer=renamer,
            apply=_rename_group_address(renamer),
        )


def _rename_range(renamer: Renamer) -> Callable[[PlannedRange, int], None]:
    def apply(planned: PlannedRange, index: int) -> None:
        planned.name = renamer.name(planned.name, index)

    return apply


def _rename_group_address(
    renamer: Renamer,
) -> Callable[[PlannedGroupAddress, int], None]:
    def apply(planned: PlannedGroupAddress, index: int) -> None:
        planned.name = renamer.name(planned.name, index)

    return apply


def plan_extended_copy(
    paster: Paster, device_ids: Sequence[int], options: ExtendedCopyOptions
) -> ExtendedCopyPlan:
    """What copying the devices ``device_ids`` with ``options`` creates (nothing is changed).
    Raises ``CopyOptionsError`` for options that cannot be used, ``KeyError`` for an unknown
    device or segment."""
    options = options.validated()
    sources = sorted(
        (paster.row(Device, ident) for ident in dict.fromkeys(device_ids)),
        key=device_order,
    )
    if options.target_segment_id is not None:
        paster.row(Segment, options.target_segment_id)
    return _Planner(paster, sources, options).plan()


def plan_summary(plan: ExtendedCopyPlan, paster: Paster) -> dict[str, Any]:
    """The plan as plain values (the preview of MCP): ``devices``, ``group_ranges`` and
    ``group_addresses`` to be created, each with its copy number, source, new address and
    name, ``fallback`` (the address asked for was not free) and ``created`` (False: dropped,
    no address left); ``kept_group_addresses`` the copies link as they are."""
    style = plan.style

    def ga_text(address: int) -> str:
        return format_ga(address, style)

    def range_text(planned: PlannedRange) -> str | None:
        if planned.number is None:
            return None
        if planned.level == "main":
            return str(planned.number)
        return f"{planned.base >> 11}/{planned.number}"

    return {
        "devices": [
            {
                "copy": d.copy,
                "source_node_id": d.source_id,
                "individual_address": d.address or None,
                "name": d.name,
                "description": d.description,
                "fallback": d.fallback,
                "created": not d.lost,
            }
            for d in plan.devices
        ],
        "group_ranges": [
            {
                "copy": r.copy,
                "level": r.level,
                "source": paster.row(GroupRange, r.source_id).name,
                "address": range_text(r),
                "name": r.name,
                "fallback": r.fallback,
                "reused": r.reused,
                "created": not r.lost and not r.reused,
            }
            for r in plan.ranges
        ],
        "group_addresses": [
            {
                "copy": ga.copy,
                "source_group_address": ga_text(
                    paster.row(GroupAddress, ga.source_id).address
                ),
                "address": None if ga.address is None else ga_text(ga.address),
                "name": ga.name,
                "fallback": ga.fallback,
                "created": not ga.lost,
            }
            for ga in plan.group_addresses
        ],
        "kept_group_addresses": [
            ga_text(paster.row(GroupAddress, ident).address) for ident in plan.kept
        ],
    }
