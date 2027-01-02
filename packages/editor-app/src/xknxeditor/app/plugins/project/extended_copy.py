"""Extended Copy (Tools window): the options, how new addresses and names are given out, and
the plan of what one run creates.

What is copied (:class:`SourceKind`): devices; building parts with the building parts below them,
their functions and the devices in them; trades with the trades below them and their devices;
areas, lines or segments with everything in them; main groups, middle groups or free-style group
ranges with their group addresses; group addresses. A building part copy goes below the target
building part (or to the top), a trade copy below the target trade (or to the top), an area copy
into the installation, a line copy into the target area, a segment copy into the target line, a
middle group copy into the target main group, a free-style range copy into the target range (or
to the top), a group address copy into the target group; without a target, each source's own.

The options are grouped in pages, as the dialog shows them; which pages a copy has and what each
offers depends on what is copied (:func:`pages`, :func:`offered`):

* **Areas / Lines / Segments**: where the devices of a copy go. ``KEEP`` the source's own area,
  line or segment; ``CREATE`` a new one per copy (numbered by the page's address option; a new
  area also makes its lines and segments new, a new line its segments).
* **Devices** (always created): how the copies get their device numbers in their line and how
  their name and description are renamed.
* **Associations**: what the copies' group objects link. ``KEEP`` links the same group addresses
  as the source, ``LOSE`` nothing, ``CREATE`` new group addresses; with ``keep_central`` a
  central group address (time, date, a central off) stays shared: the copies link it too.
* **Main groups / middle groups** (three-level; main groups also two-level): only with
  Associations ``CREATE`` (always when groups are copied). ``KEEP`` puts the new group addresses
  into the source's groups, ``CREATE`` makes a new group per copy (numbered by the page's
  address option, an existing one taken over with "reuse").
* **Group addresses**: how the new group addresses are numbered in their group and named.
* **Group ranges** (free style): where copied ranges go and how they are named.
* **Building parts**: ``KEEP`` a device copy goes into its source's building part, ``CREATE``
  into a new copy of that building part (with the building parts above it) per copy, ``LOSE``
  into none. Copied building parts are always created and renamed by this page.
* **Functions** (building parts): ``CREATE`` copies the functions, ``LOSE`` leaves them out.
  **Function group addresses**: what the copied functions link: with Associations ``CREATE``
  the new group addresses of the copy, with ``KEEP`` (and devices) the source's, else new ones
  of their own in the source's group (central ones kept with ``function_keep_central``);
  ``LOSE`` nothing.
* **Trades**: ``KEEP`` a device copy goes into its source's trade, ``LOSE`` into none. Copied
  trades are always created with their names.

Address options (:class:`AddressStrategy`): ``FILL_UP`` the lowest free number, later the next
free one after the last; ``APPEND`` after the highest used one; ``START_WITH`` the first free one
from the value on; ``FIXED`` the value itself (areas, lines and groups only); ``OFFSET`` the
number the same source got in the previous copy (the source's own for the first) plus the value.
A number that is taken or outside the group falls back to the first free one (``fallback`` in
the plan); with no number left the element is not created (``lost``), nor what is in it, and the
copies do not link it. A new group does not get the number 0 when a group address copied into it
would become the reserved 0/0/0, as when it is moved. A device copy whose line has no number left
is created without an individual address, one whose line or segment has a medium it does not support, or takes no such
coupler, on no line; a line whose medium its new area does not allow refuses the whole copy; a
device whose product data is missing is not copied; a coupler (device number 0) keeps 0 on the
main segment of a line that has no other one. Fixed on areas and lines gives each copy the value, or the first free number from
it: copies are never put together into one area or line (their devices' numbers would clash).

Names (:class:`Renamer`): text replaced (plainly or by a regular expression), then a prefix or
suffix (a text, or a counter that advances once per renamed element in address order and starts
over in every group). A name is cut to 255 characters, a description is not.

Names of the copies (``copy_names``, one per copy): before all that, each takes the place of the
text ``copy_names_find`` in every name its copy gets, also in the device descriptions and in the
names the pages leave as they are. A main or middle group that several copies share keeps its
name. A name that gets too long refuses the copy; a description can have any length.

Each copy gets its own new group addresses whenever new ones are made, also when its groups are
kept, when central ones are kept and when they are made for the copied functions alone: no new
group address is shared by several copies.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal, cast

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.space_text import space_type_name
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    format_ga,
    holds_group_addresses,
)
from xknxeditor.proj.core.coupler_rules import CouplerDevice, check_coupler
from xknxeditor.proj.core.medium import (
    MAX_SEGMENTS,
    MEDIUM_PL,
    MEDIUM_TP,
    LineView,
    MediumError,
    SegmentView,
    check_medium_change,
    check_new_sub_segment,
)
from xknxeditor.proj.core.paste import Allocation, place_range
from xknxeditor.proj.core.service import line_views
from xknxeditor.proj.core.space_rules import (
    SpaceRuleError,
    check_child,
    parent_types,
)
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.proj.models import (
    Area,
    Base,
    Device,
    Function,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    Segment,
    Space,
    Trade,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.paste import Paster

# At most this many copies in one run.
MAX_COPIES = 999
_MAIN_SPAN = 0x800
_MIDDLE_SPAN = 0x100
# The highest group address Powerline carries.
_POWERLINE_HIGHEST = 0x7FFF
# The numbers of areas and of the lines of an area.
_TOPOLOGY_NUMBERS = 15


class SourceKind(StrEnum):
    """What is copied (see the module)."""

    DEVICES = "devices"
    BUILDING_PARTS = "building_parts"
    TRADES = "trades"
    AREAS = "areas"
    LINES = "lines"
    SEGMENTS = "segments"
    GROUP_RANGES = "group_ranges"
    GROUP_ADDRESSES = "group_addresses"


class General(StrEnum):
    """What a page does with its elements."""

    KEEP = "keep"
    CREATE = "create"
    LOSE = "lose"


_K, _C, _L = General.KEEP, General.CREATE, General.LOSE
# What each page offers per source kind (the first offered is taken when the chosen one is
# not offered); pages missing for a kind are not shown for it.
_DEVICE_PAGES: dict[str, tuple[General, ...]] = {
    "devices": (_C,),
    "associations": (_K, _C, _L),
    "main_groups": (_K, _C),
    "middle_groups": (_K, _C),
    "group_addresses": (_C,),
}
_PLACE_PAGES: dict[str, tuple[General, ...]] = {
    "areas": (_K, _C),
    "lines": (_K, _C),
    "segments": (_K, _C),
}
_OFFERED: dict[SourceKind, dict[str, tuple[General, ...]]] = {
    SourceKind.DEVICES: {
        **_PLACE_PAGES,
        **_DEVICE_PAGES,
        "building_parts": (_K, _C, _L),
        "trades": (_K, _L),
    },
    SourceKind.BUILDING_PARTS: {
        **_PLACE_PAGES,
        **_DEVICE_PAGES,
        "building_parts": (_C,),
        "functions": (_C, _L),
        "function_group_addresses": (_C, _L),
        "trades": (_K, _L),
    },
    SourceKind.TRADES: {
        **_PLACE_PAGES,
        **_DEVICE_PAGES,
        "building_parts": (_K, _C, _L),
    },
    SourceKind.AREAS: {
        "areas": (_C,),
        "lines": (_C,),
        "segments": (_C,),
        **_DEVICE_PAGES,
        "building_parts": (_K, _C, _L),
        "trades": (_K, _L),
    },
    SourceKind.LINES: {
        "lines": (_C,),
        "segments": (_C,),
        **_DEVICE_PAGES,
        "building_parts": (_K, _C, _L),
        "trades": (_K, _L),
    },
    SourceKind.SEGMENTS: {
        "segments": (_C,),
        **_DEVICE_PAGES,
        "building_parts": (_K, _C, _L),
        "trades": (_K, _L),
    },
    SourceKind.GROUP_RANGES: {
        "main_groups": (_C,),
        "middle_groups": (_C,),
        "group_addresses": (_C,),
        "group_ranges": (_C,),
    },
    SourceKind.GROUP_ADDRESSES: {"group_addresses": (_C,)},
}
# Pages that offer Fixed among their address options.
_FIXED_PAGES = ("areas", "lines", "main_groups", "middle_groups")
# The group pages, shown only for new group addresses.
_GROUP_PAGES = ("main_groups", "middle_groups", "group_addresses")


def range_level(group: GroupRange, style: GroupAddressStyle) -> str:
    """ "main", "middle" or (free style) "free"."""
    if style is GroupAddressStyle.FREE:
        return "free"
    return "main" if group.parent_id is None else "middle"


def offered(kind: SourceKind, page: str) -> tuple[General, ...]:
    """What ``page`` offers when ``kind`` is copied; empty when the page is not there."""
    return _OFFERED[kind].get(page, ())


def pages(
    kind: SourceKind,
    style: GroupAddressStyle,
    *,
    level: str | None = None,
    has_target: bool = False,
    associations: General = General.KEEP,
    functions: General = General.CREATE,
) -> list[str]:
    """The pages, in order, of copying ``kind`` in ``style`` (``level`` the group ranges'
    level, ``has_target`` whether devices go to a chosen line). The group pages show only when
    new group addresses are made, the function group addresses only while functions are
    copied."""
    names = [p for p in _ORDER if p in _OFFERED[kind]]
    if kind is SourceKind.DEVICES and has_target:
        names = [p for p in names if p not in _PLACE_PAGES]
    if kind is SourceKind.GROUP_RANGES:
        names = [
            p
            for p in names
            if (p == "group_ranges") == (level == "free")
            and not (p == "main_groups" and level == "middle")
            and not (p == "middle_groups" and style is GroupAddressStyle.TWO_LEVEL)
        ]
    elif "associations" in names and associations is not General.CREATE:
        names = [p for p in names if p not in _GROUP_PAGES]
    if style is GroupAddressStyle.FREE:
        names = [p for p in names if p not in ("main_groups", "middle_groups")]
    elif style is GroupAddressStyle.TWO_LEVEL:
        names = [p for p in names if p != "middle_groups"]
    if functions is not General.CREATE:
        names = [p for p in names if p != "function_group_addresses"]
    return names


_ORDER = (
    "areas",
    "lines",
    "segments",
    "devices",
    "associations",
    "main_groups",
    "middle_groups",
    "group_addresses",
    "group_ranges",
    "building_parts",
    "functions",
    "function_group_addresses",
    "trades",
)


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
    """Options that cannot be used; the message says why (``regex``: the pattern), ``values``
    what its translated text names."""

    def __init__(
        self, reason: str, detail: str = "", values: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail
        self.values = values or {}


def copy_options_error_text(error: Exception) -> str:
    """What ``error`` (a ``CopyOptionsError`` or the ``KeyError`` of something unknown)
    tells the user, in the language shown."""
    if isinstance(error, CopyOptionsError) and error.reason == "regex":
        return S.COPY_BAD_REGEX.format(error=error.detail)
    if isinstance(error, CopyOptionsError) and error.reason == "target":
        return S.COPY_BAD_TARGET
    if isinstance(error, CopyOptionsError) and error.values:
        return _values_text(error.reason, error.values)
    if isinstance(error, CopyOptionsError) and error.reason == "names_find":
        return S.COPY_NAMES_FIND_MISSING
    if isinstance(error, CopyOptionsError) and error.reason == "names_missing":
        return S.COPY_NAMES_MISSING
    if isinstance(error, KeyError) and error.args:
        return str(error.args[0])
    return str(error)


def _values_text(reason: str, values: Mapping[str, Any]) -> str:
    """The text of a ``CopyOptionsError`` with ``values``."""
    if reason == "names_count":
        names, copies = values["names"], values["copies"]
        return S.COPY_NAMES_COUNT.format(
            names=S.COPY_NAMES_GIVEN(names).format(count=names),
            copies=S.COPY_COPIES_GIVEN(copies).format(count=copies),
        )
    if reason == "name_too_long":
        return S.COPY_NAME_TOO_LONG.format(name=values["name"])
    places = ", ".join(space_type_name(place) for place in values["places"])
    return S.COPY_BAD_TARGET_TYPE.format(name=values["name"], places=places)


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
    source: SourceKind = SourceKind.DEVICES
    # Where the copies go (see the module): devices a segment, building parts a building part,
    # trades a trade, lines an area, segments a line, middle groups a main group, free-style
    # ranges a range, group addresses a group; None: each source's own (the top for building
    # parts, trades and free-style ranges).
    target_id: int | None = None
    # A name for each copy, in every name in place of the text to find (see the module);
    # empty: the pages alone rename.
    copy_names_find: str = ""
    copy_names: tuple[str, ...] = ()
    areas: PageOptions = PageOptions()
    lines: PageOptions = PageOptions()
    segments: PageOptions = PageOptions()
    devices: PageOptions = PageOptions(general=General.CREATE)
    associations: General = General.KEEP
    keep_central: bool = True
    main_groups: PageOptions = PageOptions()
    middle_groups: PageOptions = PageOptions()
    group_addresses: PageOptions = PageOptions(general=General.CREATE)
    group_ranges: PageOptions = PageOptions(general=General.CREATE)
    building_parts: PageOptions = PageOptions()
    functions: PageOptions = PageOptions(general=General.CREATE)
    function_group_addresses: PageOptions = PageOptions(general=General.CREATE)
    function_keep_central: bool = True
    trades: General = General.KEEP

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
        """What is remembered for the next run: the pages, not the count, the kind, the
        target or the names of the copies."""
        data = self.to_dict()
        for name in (
            "count",
            "source",
            "target_id",
            "copy_names_find",
            "copy_names",
        ):
            data.pop(name, None)
        return data

    def validated(self) -> ExtendedCopyOptions:
        """These options checked: raises ``CopyOptionsError`` for a count out of range, names
        of the copies that are not one for each copy or lack the text they replace, Fixed on a
        page that has no Fixed, a page option no page of that name offers or a broken regular
        expression."""
        if not 1 <= self.count <= MAX_COPIES:
            raise CopyOptionsError("count", f"count must be 1 to {MAX_COPIES}")
        self._check_copy_names()
        for name in _PAGE_NAMES:
            page: PageOptions = getattr(self, name)
            if page.address is AddressOption.FIXED and name not in _FIXED_PAGES:
                raise CopyOptionsError("fixed", f"Fixed is not offered for {name}")
            allowed = {g for kind in SourceKind for g in offered(kind, name)}
            if page.general not in allowed:
                raise CopyOptionsError(
                    "general", f"{name} cannot be {page.general.value}"
                )
            Renamer(page.rename)
        if self.trades is General.CREATE:
            raise CopyOptionsError("general", "trades are kept or lost")
        return self

    def _check_copy_names(self) -> None:
        names = self.copy_names
        if not names and not self.copy_names_find:
            return
        if not names or not all(name.strip() for name in names):
            raise CopyOptionsError("names_missing", "each copy needs a name")
        if not self.copy_names_find:
            raise CopyOptionsError(
                "names_find", "the text the names of the copies replace is missing"
            )
        if len(names) != self.count:
            raise CopyOptionsError(
                "names_count",
                f"{len(names)} name(s) for {self.count} copies",
                {"names": len(names), "copies": self.count},
            )

    def effective(self) -> ExtendedCopyOptions:
        """These options as a copy of their kind uses them: a page set to what it does not
        offer for the kind takes the first it offers; new areas make new lines, new lines new
        segments."""
        values: dict[str, Any] = {}
        for name in (*_PAGE_NAMES, "associations", "trades"):
            choices = offered(self.source, name)
            current = getattr(self, name)
            general = current if isinstance(current, General) else current.general
            if not choices or general in choices:
                continue
            first = min(choices, key=_ORDER_OF_GENERAL.index)
            values[name] = (
                first
                if isinstance(current, General)
                else replace(current, general=first)
            )
        options = replace(self, **values)
        if options.areas.general is General.CREATE:
            options = replace(
                options, lines=replace(options.lines, general=General.CREATE)
            )
        if options.lines.general is General.CREATE:
            options = replace(
                options, segments=replace(options.segments, general=General.CREATE)
            )
        return options


# The pages with :class:`PageOptions`.
_PAGE_NAMES = (
    "areas",
    "lines",
    "segments",
    "devices",
    "main_groups",
    "middle_groups",
    "group_addresses",
    "group_ranges",
    "building_parts",
    "functions",
    "function_group_addresses",
)
_ORDER_OF_GENERAL = (General.KEEP, General.CREATE, General.LOSE)


def _to_dict(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {f.name: _to_dict(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, tuple):
        return list(value)  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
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
        elif isinstance(current, tuple):
            values[name] = _texts(name, raw)
        elif isinstance(current, bool):
            if not isinstance(raw, bool):
                raise TypeError(f"{name} must be true or false")
            values[name] = raw
        elif name == "target_id":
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


def _texts(name: str, raw: Any) -> tuple[str, ...]:
    """``raw``, the value of the option ``name``, as a list of texts."""
    if not isinstance(raw, list | tuple):
        raise TypeError(f"{name} must be a list of texts")
    texts = cast(Sequence[Any], raw)
    if not all(isinstance(text, str) for text in texts):
        raise TypeError(f"{name} must be a list of texts")
    return tuple(texts)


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
        return self.description(name, index)[:MAX_NAME]

    def description(self, description: str, index: int = 0) -> str:
        """As :meth:`name`, for a text that may be longer than a name."""
        options = self._options
        new = self.replaced(description)
        if options.extension is not Extension.NONE:
            extra = (
                counter_text(options.numbering, options.start_value, index)
                if options.automatic
                else options.text
            )
            new = extra + new if options.extension is Extension.PREFIX else new + extra
        return new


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
    reuse the group the number names, ``START_WITH`` counts as if nothing existed. ``in_use``
    is asked for every number: whether something outside the group has it by now."""

    def __init__(
        self,
        option: AddressOption,
        value: int,
        low: int,
        high: int,
        existing: Iterable[int] = (),
        *,
        reuse: bool = False,
        in_use: Callable[[int], bool] | None = None,
    ) -> None:
        self._in_use = in_use
        self._option = option
        self._value = value
        self._low = low
        self._high = high
        self._existing = {n for n in existing if low <= n <= high}
        self._given: set[int] = set()
        self._reuse = reuse
        # Whether the element asked for now can have the number 0 (see :meth:`take`).
        self._zero = True
        self._last: int | None = None
        self._previous: dict[object, int] = {}

    def _taken(self, number: int) -> bool:
        return (
            number in self._existing
            or number in self._given
            or (self._in_use is not None and self._in_use(number))
        )

    def _in_range(self, number: int) -> bool:
        if number == 0 and not self._zero and number not in self._existing:
            return False
        return self._low <= number <= self._high

    def _first_free(self, start: int) -> int | None:
        return next(
            (
                n
                for n in range(max(start, self._low), self._high + 1)
                if self._in_range(n) and not self._taken(n)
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

    def take(self, key: object, part: int, *, zero: bool = True) -> Taken | None:
        """The number for the element ``key`` whose source sits at ``part``; None when there is
        none left. An element that cannot have 0 (``zero`` False) does not get it, except to take
        over the existing group 0 with ``reuse``."""
        self._zero = zero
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
                if self._in_range(number) and number not in self._given:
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

# An element the copies use: an existing one by id, or a planned one by its index in its list of
# :class:`ExtendedCopyPlan` (a group: in :attr:`ExtendedCopyPlan.ranges`).
Ref = tuple[Literal["existing", "planned"], int]
GroupRef = Ref


@dataclass
class PlannedArea:
    """A new area of copy ``copy`` numbered ``number``; ``lost`` when no number was left (it is
    not created, nor what is in it)."""

    copy: int
    source_id: int
    number: int | None
    name: str
    fallback: bool = False
    lost: bool = False


@dataclass
class PlannedLine:
    """A new line of copy ``copy`` in ``area`` numbered ``number`` (``address`` "area.line");
    ``lost`` when no number was left or its area is lost."""

    copy: int
    source_id: int
    area: Ref | None
    number: int | None
    address: str
    name: str
    fallback: bool = False
    lost: bool = False


@dataclass
class PlannedSegment:
    """A new segment of copy ``copy`` in ``line``: its ``main`` segment (made with a new line)
    or a further one; ``lost`` when the line has room for no further segment or is lost."""

    copy: int
    source_id: int
    line: Ref | None
    main: bool
    name: str
    lost: bool = False


@dataclass
class PlannedSpace:
    """A new building part of copy ``copy`` below ``parent`` (None: at the top)."""

    copy: int
    source_id: int
    parent: Ref | None
    name: str


@dataclass
class PlannedTrade:
    """A new trade of copy ``copy`` below ``parent`` (None: at the top)."""

    copy: int
    source_id: int
    parent: Ref | None
    name: str


@dataclass
class PlannedFunction:
    """A function of copy ``copy`` in the building part ``space``; ``links`` the group address
    references of its source it takes over (the reference's id and its new name)."""

    copy: int
    source_id: int
    space: Ref
    name: str
    links: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])


@dataclass
class PlannedDevice:
    """One device copy: ``copy`` from 1, in the segment (None: on no line) of the line with
    the device number (None: none), its text ``address``, in the building part ``space`` and
    the trade ``trade``; ``lost`` when it is not created and why."""

    copy: int
    source_id: int
    segment: Ref | None
    number: int | None
    address: str
    name: str
    description: str
    fallback: bool = False
    # Why it is not created: "place" (its area, line or segment is not), "group_addresses"
    # (on Powerline, a group address it links has an address Powerline cannot carry),
    # "product_data" (that of its source is missing).
    lost: Literal["place", "group_addresses", "product_data"] | None = None
    # Without an individual address: no number was left on its line, or it is on no line, as it
    # does not support the medium there (``segment`` None).
    no_address: bool = False
    line: Ref | None = None
    space: Ref | None = None
    trade: Ref | None = None


@dataclass
class PlannedRange:
    """A new main or middle group of copy ``copy``, numbered ``number`` in ``parent`` (a main
    group: None) with the first address ``base``; a free-style range from ``base`` to ``end``
    in ``parent`` (None: at the top). ``reused`` when an existing one (``target``) is taken
    over instead; ``lost`` when no number or place was left."""

    copy: int
    source_id: int
    level: Literal["main", "middle", "free"]
    parent: GroupRef | None
    number: int | None
    base: int
    name: str
    fallback: bool = False
    reused: bool = False
    target: GroupRef | None = None
    lost: bool = False
    end: int = 0
    # A range inside a copied free-style range (keeps its place in it, the page does not
    # rename it).
    inner: bool = False


@dataclass
class PlannedGroupAddress:
    """A new group address of copy ``copy`` in ``group`` at ``address``; ``lost`` (no
    address) when its group has none left or its group was lost. ``own_name``: not renamed by
    the page (made for the copied functions alone, or inside a copied free-style range)."""

    copy: int
    source_id: int
    group: GroupRef | None
    address: int | None
    name: str
    fallback: bool = False
    lost: bool = False
    own_name: bool = False


@dataclass
class ExtendedCopyPlan:
    """What one run creates, in the order it is made, and what each copy links instead of
    each group address its source links (``links[(copy, source id)]``: an existing group
    address by id, a planned one by its index, None for nothing); ``function_links`` the same
    for the copied functions when they get group addresses of their own
    (``function_mode`` "own"; "plan": as the devices, "keep": the source's, "lose": none)."""

    style: GroupAddressStyle
    associations: General
    source: SourceKind = SourceKind.DEVICES
    areas: list[PlannedArea] = field(default_factory=list[PlannedArea])
    lines: list[PlannedLine] = field(default_factory=list[PlannedLine])
    segments: list[PlannedSegment] = field(default_factory=list[PlannedSegment])
    spaces: list[PlannedSpace] = field(default_factory=list[PlannedSpace])
    trades: list[PlannedTrade] = field(default_factory=list[PlannedTrade])
    devices: list[PlannedDevice] = field(default_factory=list[PlannedDevice])
    functions: list[PlannedFunction] = field(default_factory=list[PlannedFunction])
    ranges: list[PlannedRange] = field(default_factory=list[PlannedRange])
    group_addresses: list[PlannedGroupAddress] = field(
        default_factory=list[PlannedGroupAddress]
    )
    links: dict[tuple[int, int], GroupRef | None] = field(
        default_factory=dict[tuple[int, int], GroupRef | None]
    )
    function_links: dict[tuple[int, int], GroupRef | None] = field(
        default_factory=dict[tuple[int, int], GroupRef | None]
    )
    function_mode: Literal["plan", "keep", "own", "lose"] = "lose"
    # The group addresses the copied devices and functions share with their sources, by id, in
    # the order of their addresses.
    kept: list[int] = field(default_factory=list[int])
    # The elements copied (not those inside them), by id.
    source_ids: set[int] = field(default_factory=set[int])
    # The building parts copied whose name lacks the text the names of the copies replace.
    without_text: list[int] = field(default_factory=list[int])

    @property
    def lost_group_addresses(self) -> int:
        return sum(1 for ga in self.group_addresses if ga.lost)

    @property
    def lost_devices(self) -> int:
        """Devices not created because of their group addresses (those of an area, line or
        segment not created count there)."""
        return sum(1 for device in self.devices if device.lost == "group_addresses")

    @property
    def lost_product_data(self) -> int:
        """Devices not created because the product data of their source is missing."""
        return sum(1 for device in self.devices if device.lost == "product_data")

    @property
    def lost_group_ranges(self) -> int:
        return sum(1 for group in self.ranges if group.lost)

    @property
    def lost_areas(self) -> int:
        return sum(1 for area in self.areas if area.lost)

    @property
    def lost_lines(self) -> int:
        return sum(1 for line in self.lines if line.lost)

    @property
    def lost_segments(self) -> int:
        return sum(1 for segment in self.segments if segment.lost)

    def link(self, copy: int, source_ga_id: int) -> GroupRef | None:
        """What copy ``copy`` links instead of the group address ``source_ga_id``."""
        if self.associations is General.KEEP:
            return ("existing", source_ga_id)
        if self.associations is General.LOSE:
            return None
        return self.links.get((copy, source_ga_id), ("existing", source_ga_id))

    def function_link(self, copy: int, source_ga_id: int) -> GroupRef | None:
        """What the functions of copy ``copy`` link instead of ``source_ga_id``."""
        if self.function_mode == "plan":
            return self.link(copy, source_ga_id)
        if self.function_mode == "keep":
            return ("existing", source_ga_id)
        if self.function_mode == "own":
            return self.function_links.get(
                (copy, source_ga_id), ("existing", source_ga_id)
            )
        return None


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


def _segments(line: Line) -> list[Segment]:
    """The segments of the line, its main segment first."""
    return sorted(line.segments, key=lambda s: (s.number, s.id))


def _space_devices(space: Space) -> list[Device]:
    """The devices of the building part and of all below it."""
    return list(space.devices) + [
        device for child in space.children for device in _space_devices(child)
    ]


def _space_functions(space: Space) -> list[Function]:
    """The functions of the building part and of all below it."""
    return list(space.functions) + [
        fn for child in space.children for fn in _space_functions(child)
    ]


def _trade_devices(trade: Trade) -> list[Device]:
    """The devices of the trade and of all trades below it."""
    return [link.device for link in trade.devices] + [
        device for child in trade.children for device in _trade_devices(child)
    ]


def _outermost[T: Space | Trade | GroupRange](rows: Sequence[T]) -> list[T]:
    """``rows`` without those below another of them (copied with it)."""
    ids = {row.id for row in rows}
    out: list[T] = []
    for row in rows:
        node = row.parent
        while node is not None and node.id not in ids:
            node = node.parent
        if node is None:
            out.append(row)
    return out


def _free_place(
    page: PageOptions,
    origin: int,
    last: int | None,
    low: int,
    high: int,
    taken: Sequence[tuple[int, int]],
    size: int,
) -> tuple[int | None, bool]:
    """Where a free-style range of ``size`` goes between ``low`` and ``high`` beside ``taken``
    as ``page`` says (``origin`` where its source, or its copy before, starts; ``last`` the end
    of the range placed before); whether it fell back to the lowest place it fits."""

    def fits(start: int) -> bool:
        end = start + size - 1
        return (
            low <= start and end <= high and all(end < s or start > e for s, e in taken)
        )

    option = page.address
    if option is AddressOption.OFFSET:
        wanted = origin + page.value
        if fits(wanted):
            return wanted, False
    elif option is AddressOption.START_WITH:
        begin = page.value if last is None else last + 1
        found = place_range(low, high, taken, size, Allocation.START_WITH, begin)
        if found is not None and found >= begin:
            return found, False
    elif option is AddressOption.APPEND:
        after = max((end for _start, end in taken), default=low - 1) + 1
        found = place_range(low, high, taken, size, Allocation.APPEND)
        if found is not None and found >= after:
            return found, False
    else:
        return place_range(low, high, taken, size, Allocation.FILL_UP), False
    found = place_range(low, high, taken, size, Allocation.FILL_UP)
    return found, found is not None


# Group addresses copied with a free-style range keep their place in it.
_KEEP_PLACE = PageOptions(General.CREATE, AddressOption.OFFSET, 0)


class _PlannedTopology:
    """The topology as it is while the devices of ``plan`` are made: the project's with the
    plan's new areas, lines and segments, and the copies placed so far. Tells beforehand where
    the coupler rules let a copy go. What is new has negative ids."""

    def __init__(self, paster: Paster, plan: ExtendedCopyPlan) -> None:
        self._plan = plan
        self._lines: list[LineView] = []
        # Where each segment is in ``_lines``.
        self._line_of: dict[int, int] = {}
        self._ip_routers = paster.ip_routers()
        added: dict[Ref, list[SegmentView]] = {}
        for index, segment in enumerate(plan.segments):
            if segment.lost or segment.line is None:
                continue
            medium = paster.row(Segment, segment.source_id).medium_type
            added.setdefault(segment.line, []).append(
                SegmentView(_new_id(index), 0, medium)
            )
        for line in line_views(paster.installation()):
            self._add_line(line, added.get(("existing", line.id), []))
        for index, planned in enumerate(plan.lines):
            if planned.lost or planned.area is None or planned.number is None:
                continue
            self._add_line(
                LineView(
                    _new_id(index),
                    _area_number(paster, plan, planned.area),
                    planned.number,
                    "",
                    (),
                ),
                added.get(("planned", index), []),
            )

    def _add_line(self, line: LineView, added: Sequence[SegmentView]) -> None:
        first = line.segments[-1].number + 1 if line.segments else 0
        new = (replace(s, number=n) for n, s in enumerate(added, first))
        line = replace(line, segments=(*line.segments, *new))
        for segment in line.segments:
            self._line_of[segment.id] = len(self._lines)
        self._lines.append(line)

    def takes(self, coupler: CouplerDevice, segment: Ref) -> bool:
        """Whether the copy of a ``coupler`` can go to the segment."""
        try:
            check_coupler(
                self._lines,
                self._segment_id(segment),
                coupler,
                "",
                ip_routers=self._ip_routers,
            )
        except MediumError:
            return False
        return True

    def add(self, source: Device, segment: Ref, number: int | None, index: int) -> None:
        """The copy ``index`` (from 1) of a device, of ``source``, is on the segment."""
        segment_id = self._segment_id(segment)
        at = self._line_of[segment_id]
        line = self._lines[at]
        self._lines[at] = replace(
            line,
            segments=tuple(
                replace(s, devices=(*s.devices, (-index, number)))
                if s.id == segment_id
                else s
                for s in line.segments
            ),
        )
        if source.id in self._ip_routers:
            self._ip_routers.add(-index)

    @staticmethod
    def _segment_id(segment: Ref) -> int:
        return segment[1] if segment[0] == "existing" else _new_id(segment[1])


def _area_number(paster: Paster, plan: ExtendedCopyPlan, area: Ref) -> int:
    if area[0] == "planned":
        return plan.areas[area[1]].number or 0
    return paster.row(Area, area[1]).address


def _check_new_lines(paster: Paster, plan: ExtendedCopyPlan) -> None:
    """Raise the ``MediumError`` that refuses one of the plan's new lines, made one after the
    other as ``create_line`` of the project service does."""
    lines = line_views(paster.installation())
    for index, planned in enumerate(plan.lines):
        if planned.lost or planned.area is None or planned.number is None:
            continue
        area = _area_number(paster, plan, planned.area)
        medium = _segments(paster.row(Line, planned.source_id))[0].medium_type
        segment = SegmentView(_new_id(index), 0, MEDIUM_TP)
        line = LineView(_new_id(index), area, planned.number, planned.name, (segment,))
        check_medium_change([*lines, line], segment.id, medium)
        lines.append(replace(line, segments=(replace(segment, medium=medium),)))


def _new_id(index: int) -> int:
    """The id of the planned element ``index`` in a :class:`_PlannedTopology`."""
    return -index - 1


class _Planner:
    def __init__(
        self, paster: Paster, ids: Sequence[int], options: ExtendedCopyOptions
    ) -> None:
        self._paster = paster
        self._style = paster.style
        self._ids = list(dict.fromkeys(ids))
        self._options = options
        self._kind = options.source
        self._plan = ExtendedCopyPlan(self._style, options.associations, options.source)
        self._plan.source_ids = set(self._ids)
        # The group addresses in use, and those planned so far.
        self._used = set(paster.used_group_addresses())
        self._strategies: dict[tuple[str, int], AddressStrategy] = {}
        # The groups numbered in a group so far (existing and planned), by number.
        self._numbered: dict[GroupRef | None, dict[int, GroupRef]] = {}
        # The copy of each area, line, segment, building part and trade per copy number.
        self._areas: dict[tuple[int, int], Ref | None] = {}
        self._lines: dict[tuple[int, int], Ref | None] = {}
        self._segment_copies: dict[tuple[int, int], Ref | None] = {}
        self._spaces: dict[tuple[int, int], Ref] = {}
        self._trades: dict[tuple[int, int], Ref] = {}
        self._area_strategy: AddressStrategy | None = None
        # The devices and functions copied.
        self._devices: list[Device] = []
        self._functions: list[Function] = []

    def plan(self) -> ExtendedCopyPlan:
        if self._kind is SourceKind.GROUP_RANGES:
            self._plan_group_range_copies()
        elif self._kind is SourceKind.GROUP_ADDRESSES:
            self._plan_group_address_copies()
        else:
            self._plan_containers()
            self._plan_devices()
            if self._options.associations is General.CREATE:
                self._plan_group_addresses()
                self._lose_powerline_devices()
            self._plan_function_links()
            self._name_containers()
            _check_new_lines(self._paster, self._plan)
            self._plan.kept = self._shared_group_addresses()
        return self._plan

    def _shared_group_addresses(self) -> list[int]:
        """What the copies made link as their sources do. A group address that one copy shares
        with its source all of them share, so one copy of each source tells it."""
        plan = self._plan
        copies = {d.source_id: d.copy for d in plan.devices if not d.lost}
        shared = {
            ident
            for device, linked in self._paster.group_addresses_of_devices(
                copies
            ).items()
            for ident in linked
            if plan.link(copies[device], ident) == ("existing", ident)
        }
        shared |= {
            ident
            for ident in self._function_group_addresses()
            if plan.function_link(1, ident) == ("existing", ident)
        }
        return sorted(
            shared, key=lambda ident: self._paster.row(GroupAddress, ident).address
        )

    def keeps_links(self) -> bool:
        """Whether the first copy shares a group address with its source because of
        Associations "Keep": told from what is copied and its place, without the numbers, names
        and links of a plan."""
        if self._options.associations is not General.KEEP or self._kind in (
            SourceKind.GROUP_RANGES,
            SourceKind.GROUP_ADDRESSES,
        ):
            return False
        self._plan_containers()
        if self._function_mode() == "keep" and self._function_group_addresses():
            return True
        linked = self._paster.group_addresses_of_devices(d.id for d in self._devices)
        return any(
            device.id in linked
            and self._paster.has_product_data(device)
            # Without its area, line or segment the device is not created.
            and (device.segment is None or self._device_segment(1, device) is not None)
            for device in self._devices
        )

    def _named(self, copy: int, name: str) -> str:
        """``name`` with the name of copy ``copy`` in place of the text to find."""
        new = self._described(copy, name)
        if len(new) > max(MAX_NAME, len(name)):
            raise CopyOptionsError("name_too_long", new, {"name": new})
        return new

    def _described(self, copy: int, description: str) -> str:
        """As :meth:`_named`, for a text that may be longer than a name."""
        options = self._options
        if not options.copy_names:
            return description
        return description.replace(
            options.copy_names_find, options.copy_names[copy - 1]
        )

    # -- what is copied --------------------------------------------------------------------

    def _plan_containers(self) -> None:
        """The building parts, trades, areas, lines and segments copied, and the devices in
        them (or the devices copied)."""
        paster = self._paster
        options = self._options
        copies = range(1, options.count + 1)
        devices: list[Device] = []
        if self._kind is SourceKind.DEVICES:
            devices = [paster.row(Device, ident) for ident in self._ids]
            if options.target_id is not None:
                paster.row(Segment, options.target_id)
        elif self._kind is SourceKind.BUILDING_PARTS:
            spaces = _outermost([paster.row(Space, ident) for ident in self._ids])
            parent = self._container_target(Space, spaces)
            if options.copy_names:
                self._plan.without_text = [
                    ident
                    for ident in self._ids
                    if options.copy_names_find not in paster.row(Space, ident).name
                ]
            for copy in copies:
                for space in spaces:
                    self._space_tree(copy, space, parent)
            devices = [d for space in spaces for d in _space_devices(space)]
            self._functions = [f for space in spaces for f in _space_functions(space)]
        elif self._kind is SourceKind.TRADES:
            trades = _outermost([paster.row(Trade, ident) for ident in self._ids])
            parent = self._container_target(Trade, trades)
            for copy in copies:
                for trade in trades:
                    self._trade_tree(copy, trade, parent)
            devices = [d for trade in trades for d in _trade_devices(trade)]
        elif self._kind is SourceKind.AREAS:
            areas = sorted(
                (paster.row(Area, ident) for ident in self._ids),
                key=lambda a: (a.address, a.id),
            )
            for copy in copies:
                for area in areas:
                    area_ref = self._area_copy(copy, area)
                    for line in sorted(area.lines, key=lambda ln: (ln.address, ln.id)):
                        self._whole_line(copy, line, area_ref)
            devices = [
                d
                for area in areas
                for line in area.lines
                for segment in line.segments
                for d in segment.devices
            ]
        elif self._kind is SourceKind.LINES:
            lines = sorted(
                (paster.row(Line, ident) for ident in self._ids),
                key=lambda ln: (ln.area.address, ln.address, ln.id),
            )
            if options.target_id is not None:
                paster.row(Area, options.target_id)
            for copy in copies:
                for line in lines:
                    area_id = (
                        line.area_id if options.target_id is None else options.target_id
                    )
                    self._whole_line(copy, line, ("existing", area_id))
            devices = [d for line in lines for s in line.segments for d in s.devices]
        else:
            segments = sorted(
                (paster.row(Segment, ident) for ident in self._ids),
                key=lambda s: (s.line.area.address, s.line.address, s.number, s.id),
            )
            if options.target_id is not None:
                paster.row(Line, options.target_id)
            for copy in copies:
                for segment in segments:
                    line_id = (
                        segment.line_id
                        if options.target_id is None
                        else options.target_id
                    )
                    self._segment_copy(copy, segment, ("existing", line_id), False)
            devices = [d for segment in segments for d in segment.devices]
        self._devices = sorted({d.id: d for d in devices}.values(), key=device_order)

    def _container_target[T: Space | Trade](
        self, model: type[T], sources: Sequence[T]
    ) -> Ref | None:
        """The building part or trade copies go below (None: the top); not one of the sources
        or below them."""
        target_id = self._options.target_id
        target = None if target_id is None else self._paster.row(model, target_id)
        node: Space | Trade | None = target
        ids = {source.id for source in sources}
        while node is not None:
            if node.id in ids:
                raise CopyOptionsError("target", "the target is copied itself")
            node = node.parent
        for source in sources:
            if isinstance(source, Space):
                parent_type = target.space_type if isinstance(target, Space) else None
                try:
                    check_child(parent_type, source.space_type)
                except SpaceRuleError as exc:
                    if not parent_types(source.space_type):
                        # A building: no building part holds it.
                        raise CopyOptionsError("target", str(exc)) from exc
                    raise CopyOptionsError(
                        "target_type",
                        str(exc),
                        {
                            "name": source.name or space_type_name(source.space_type),
                            "places": parent_types(source.space_type),
                        },
                    ) from exc
        if target is None:
            return None
        return ("existing", target.id)

    def _space_tree(self, copy: int, space: Space, parent: Ref | None) -> None:
        """A copy of ``space`` with the building parts below it and their functions."""
        self._plan.spaces.append(
            PlannedSpace(copy, space.id, parent, self._named(copy, space.name))
        )
        ref: Ref = ("planned", len(self._plan.spaces) - 1)
        self._spaces[(copy, space.id)] = ref
        if self._options.functions.general is General.CREATE:
            with_links = (
                self._options.function_group_addresses.general is General.CREATE
            )
            for function in sorted(space.functions, key=lambda f: (f.order, f.id)):
                links = (
                    [
                        (r.id, self._named(copy, r.name))
                        for r in function.group_addresses
                    ]
                    if with_links
                    else []
                )
                self._plan.functions.append(
                    PlannedFunction(
                        copy,
                        function.id,
                        ref,
                        self._named(copy, function.name),
                        links,
                    )
                )
        for child in sorted(space.children, key=lambda s: (s.order, s.id)):
            self._space_tree(copy, child, ref)

    def _space_chain(self, copy: int, space: Space) -> Ref:
        """The new copy of ``space`` (with the building parts above it) of copy ``copy``."""
        ref = self._spaces.get((copy, space.id))
        if ref is None:
            parent = (
                None if space.parent is None else self._space_chain(copy, space.parent)
            )
            self._plan.spaces.append(
                PlannedSpace(copy, space.id, parent, self._named(copy, space.name))
            )
            ref = ("planned", len(self._plan.spaces) - 1)
            self._spaces[(copy, space.id)] = ref
        return ref

    def _trade_tree(self, copy: int, trade: Trade, parent: Ref | None) -> None:
        """A copy of ``trade`` with the trades below it."""
        self._plan.trades.append(
            PlannedTrade(copy, trade.id, parent, self._named(copy, trade.name))
        )
        ref: Ref = ("planned", len(self._plan.trades) - 1)
        self._trades[(copy, trade.id)] = ref
        for child in sorted(trade.children, key=lambda t: (t.order, t.id)):
            self._trade_tree(copy, child, ref)

    # -- areas, lines and segments ---------------------------------------------------------

    def _area_copy(self, copy: int, area: Area) -> Ref | None:
        """The new area of copy ``copy`` for ``area``; None when it is lost. Every copy is an
        area of its own, also with Fixed (a taken number falls back to the next free one)."""
        key = (copy, area.id)
        if key in self._areas:
            return self._areas[key]
        page = self._options.areas
        if self._area_strategy is None:
            self._area_strategy = AddressStrategy(
                page.address,
                page.value,
                0,
                _TOPOLOGY_NUMBERS,
                (a.address for a in self._paster.installation().areas),
            )
        planned = PlannedArea(
            copy, area.id, None, self._named(copy, area.name), lost=True
        )
        self._plan.areas.append(planned)
        taken = self._area_strategy.take(area.id, area.address)
        ref: Ref | None = None
        if taken is not None:
            planned.lost = False
            planned.number = taken.number
            planned.fallback = taken.fallback
            ref = ("planned", len(self._plan.areas) - 1)
        self._areas[key] = ref
        return ref

    def _area_number(self, area: Ref) -> int:
        return _area_number(self._paster, self._plan, area)

    def _line_copy(self, copy: int, line: Line, area: Ref | None) -> Ref | None:
        """The new line of copy ``copy`` for ``line`` in ``area``; None when it is lost. The
        lines of an area share their numbers: an existing area's are taken, a new one starts
        with none. Every copy is a line of its own, also with Fixed."""
        key = (copy, line.id)
        if key in self._lines:
            return self._lines[key]
        planned = PlannedLine(
            copy, line.id, area, None, "", self._named(copy, line.name), lost=True
        )
        self._plan.lines.append(planned)
        ref: Ref | None = None
        if area is not None:

            def existing() -> list[int]:
                if area[0] == "planned":
                    return []
                return [ln.address for ln in self._paster.row(Area, area[1]).lines]

            strategy = self._strategy(
                "lines", area, self._options.lines, 0, _TOPOLOGY_NUMBERS, existing
            )
            taken = strategy.take(line.id, line.address)
            if taken is not None:
                planned.lost = False
                planned.number = taken.number
                planned.fallback = taken.fallback
                planned.address = f"{self._area_number(area)}.{taken.number}"
                ref = ("planned", len(self._plan.lines) - 1)
        self._lines[key] = ref
        return ref

    def _whole_line(self, copy: int, line: Line, area: Ref | None) -> None:
        """A copy of ``line`` with all its segments in ``area``."""
        line_ref = self._line_copy(copy, line, area)
        for segment in _segments(line):
            self._segment_copy(copy, segment, line_ref, True)

    def _segment_copy(
        self, copy: int, segment: Segment, line: Ref | None, new_line: bool
    ) -> Ref | None:
        """The new segment of copy ``copy`` for ``segment`` in ``line`` (``new_line``: one made
        by the copy, whose main segment the source's main segment becomes); None when lost."""
        key = (copy, segment.id)
        if key in self._segment_copies:
            return self._segment_copies[key]
        first = _segments(segment.line)[0]
        main = new_line and first.id == segment.id
        if new_line and not main:
            # A new line has a main segment, also when nothing copied is on it.
            self._segment_copy(copy, first, line, True)
        planned = PlannedSegment(
            copy, segment.id, line, main, self._named(copy, segment.name), lost=True
        )
        ref: Ref | None = None
        if line is not None and (
            main or self._takes_segment(line, segment.medium_type)
        ):
            planned.lost = False
            ref = ("planned", len(self._plan.segments))
        self._plan.segments.append(planned)
        self._segment_copies[key] = ref
        return ref

    def _takes_segment(self, line: Ref, medium: str) -> bool:
        """Whether ``line`` can take one more segment, of ``medium``."""
        existing = line[0] == "existing"
        # A new line has the medium of its source.
        row = self._paster.row(
            Line, line[1] if existing else self._plan.lines[line[1]].source_id
        )
        try:
            check_new_sub_segment(_segments(row)[0].medium_type, medium)
        except MediumError:
            return False
        count = len(row.segments) if existing else 1
        count += sum(
            1
            for s in self._plan.segments
            if s.line == line and not s.lost and not s.main
        )
        return count < MAX_SEGMENTS

    def _segment_line(self, segment: Ref) -> Ref | None:
        if segment[0] == "planned":
            return self._plan.segments[segment[1]].line
        return ("existing", self._paster.row(Segment, segment[1]).line_id)

    def _is_main_segment(self, segment: Ref) -> bool:
        """Whether the segment is the main one of its line, where a coupler has the number 0."""
        if segment[0] == "planned":
            return self._plan.segments[segment[1]].main
        row = self._paster.row(Segment, segment[1])
        return row.number == min(s.number for s in row.line.segments)

    def _line_text(self, line: Ref) -> str:
        if line[0] == "planned":
            return self._plan.lines[line[1]].address
        row = self._paster.row(Line, line[1])
        return f"{row.area.address}.{row.address}"

    # -- devices ---------------------------------------------------------------------------

    def _device_segment(self, copy: int, device: Device) -> Ref | None:
        """The segment the copy ``copy`` of ``device`` goes to (None: none, or lost)."""
        options = self._options
        if self._kind is SourceKind.DEVICES and options.target_id is not None:
            return ("existing", options.target_id)
        segment = device.segment
        if segment is None:
            return None
        if self._kind in (SourceKind.AREAS, SourceKind.LINES, SourceKind.SEGMENTS):
            return self._segment_copies.get((copy, segment.id))
        line = segment.line
        if options.areas.general is General.CREATE:
            area = self._area_copy(copy, line.area)
            new_line = self._line_copy(copy, line, area)
            return self._segment_copy(copy, segment, new_line, True)
        if options.lines.general is General.CREATE:
            new_line = self._line_copy(copy, line, ("existing", line.area_id))
            return self._segment_copy(copy, segment, new_line, True)
        if options.segments.general is General.CREATE:
            return self._segment_copy(copy, segment, ("existing", line.id), False)
        return ("existing", segment.id)

    def _device_space(self, copy: int, device: Device) -> Ref | None:
        if device.space is None:
            return None
        if self._kind is SourceKind.BUILDING_PARTS:
            return self._spaces.get((copy, device.space.id))
        general = self._options.building_parts.general
        if general is General.KEEP:
            return ("existing", device.space.id)
        if general is General.CREATE:
            return self._space_chain(copy, device.space)
        return None

    def _device_trade(self, copy: int, device: Device) -> Ref | None:
        trade_id = next((link.trade_id for link in device.trade_links), None)
        if trade_id is None:
            return None
        if self._kind is SourceKind.TRADES:
            return self._trades.get((copy, trade_id))
        return ("existing", trade_id) if self._options.trades is General.KEEP else None

    def _plan_devices(self) -> None:
        page = self._options.devices
        renamer = Renamer(page.rename)
        strategies: dict[Ref, AddressStrategy] = {}
        used: dict[Ref, set[int]] = {}
        placed: list[tuple[PlannedDevice, Device]] = []
        for copy in range(1, self._options.count + 1):
            for source in self._devices:
                if not self._paster.has_product_data(source):
                    self._plan.devices.append(
                        PlannedDevice(
                            copy,
                            source.id,
                            None,
                            None,
                            "",
                            self._named(copy, source.name),
                            self._described(copy, source.description),
                            lost="product_data",
                        )
                    )
                    continue
                segment = self._device_segment(copy, source)
                planned = PlannedDevice(
                    copy,
                    source.id,
                    segment,
                    None,
                    "",
                    self._named(copy, source.name),
                    self._described(copy, source.description),
                    space=self._device_space(copy, source),
                    trade=self._device_trade(copy, source),
                )
                self._plan.devices.append(planned)
                placed.append((planned, source))
        rules = {
            program: self._paster.placement_rules(program)
            for program in {source.hardware2program_ref_id for _, source in placed}
        }
        # The lines around a coupler count too. All areas, lines and segments are planned here,
        # as they are made before the first device.
        topology = (
            _PlannedTopology(self._paster, self._plan)
            if any(rule.coupler is not None for rule in rules.values())
            else None
        )
        for index, (planned, source) in enumerate(placed, 1):
            segment = planned.segment
            if segment is None:
                # Its area, line or segment is not created: nor is the device.
                if source.segment is not None:
                    planned.lost = "place"
                continue
            line = self._segment_line(segment)
            if line is None:
                planned.lost = "place"
                continue
            rule = rules[source.hardware2program_ref_id]
            if not rule.fits(self._segment_medium(segment)) or (
                topology is not None
                and rule.coupler is not None
                and not topology.takes(rule.coupler, segment)
            ):
                planned.segment = None
                planned.no_address = True
                continue
            planned.line = line
            strategy = strategies.get(line)
            if strategy is None:
                # A new line starts with no numbers taken.
                used[line] = (
                    self._paster.line_numbers_in_use(line[1])
                    if line[0] == "existing"
                    else set()
                )
                strategy = AddressStrategy(page.address, page.value, 1, 255, used[line])
                strategies[line] = strategy
            if (
                source.address == 0
                and 0 not in used[line]
                and self._is_main_segment(segment)
            ):
                # A coupler keeps the number 0 in its line while no other has it.
                used[line].add(0)
                taken = Taken(0)
            else:
                taken = strategy.take(source.id, source.address or 0)
            if taken is None:
                # No number left in the line: the copy has no individual address.
                planned.no_address = True
            else:
                planned.number = taken.number
                planned.fallback = taken.fallback
                planned.address = f"{self._line_text(line)}.{taken.number}"
            if topology is not None:
                topology.add(source, segment, planned.number, index)
        # Renamed in the order of their new addresses, the counter starting over per line.
        renamed = [d for d in self._plan.devices if not d.lost]

        def line_of(device: PlannedDevice) -> tuple[int, ...]:
            if device.number is None or device.line is None:
                return (1 << 20,)
            area, line = self._line_text(device.line).split(".")
            return (int(area), int(line))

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
                device.description = renamer.description(device.description, index)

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

    def _name_containers(self) -> None:
        """Rename the new areas, lines, segments, building parts and functions, each kind with
        its page's options, in the order of their numbers (building parts and functions by
        name, level by level), the counter starting over in every area, line, building part."""
        options = self._options
        plan = self._plan

        def set_name(item: Any, name: str) -> None:
            item.name = name

        def by(renamer: Renamer) -> Callable[[Any, int], None]:
            return lambda item, index: set_name(item, renamer.name(item.name, index))

        renamer = Renamer(options.areas.rename)
        self._rename(
            [a for a in plan.areas if not a.lost],
            key=lambda a: a.number or 0,
            group=lambda _a: 0,
            renamer=renamer,
            apply=by(renamer),
        )
        renamer = Renamer(options.lines.rename)
        self._rename(
            [ln for ln in plan.lines if not ln.lost],
            key=lambda ln: (ln.area or ("", 0), ln.number or 0),
            group=lambda ln: ln.area,
            renamer=renamer,
            apply=by(renamer),
        )
        renamer = Renamer(options.segments.rename)
        self._rename(
            [s for s in plan.segments if not s.lost],
            key=lambda s: (s.line or ("", 0), not s.main, s.source_id, s.copy),
            group=lambda s: s.line,
            renamer=renamer,
            apply=by(renamer),
        )
        if self._kind is SourceKind.BUILDING_PARTS or (
            options.building_parts.general is General.CREATE
        ):

            def depth(space: PlannedSpace) -> int:
                level = 0
                parent = space.parent
                while parent is not None and parent[0] == "planned":
                    level += 1
                    parent = plan.spaces[parent[1]].parent
                return level

            renamer = Renamer(options.building_parts.rename)
            self._rename(
                plan.spaces,
                key=lambda s: (depth(s), s.parent or ("", 0), s.name, s.copy),
                group=lambda s: s.parent,
                renamer=renamer,
                apply=by(renamer),
            )
        renamer = Renamer(options.functions.rename)
        self._rename(
            plan.functions,
            key=lambda f: (f.space, f.name),
            group=lambda f: f.space,
            renamer=renamer,
            apply=by(renamer),
        )

    # -- group addresses -------------------------------------------------------------------

    def _copied_functions(self) -> bool:
        return (
            self._kind is SourceKind.BUILDING_PARTS
            and self._options.functions.general is General.CREATE
            and self._options.function_group_addresses.general is General.CREATE
        )

    def _function_group_addresses(self) -> dict[int, GroupAddress]:
        return {
            ref.group_address_id: ref.group_address
            for function in self._functions
            for ref in function.group_addresses
        }

    def _plan_group_addresses(self) -> None:
        options = self._options
        style = self._style
        involved: dict[int, GroupAddress] = {}
        for device in self._devices:
            if not self._paster.has_product_data(device):
                continue
            for co in device.com_objects:
                for link in co.links:
                    involved.setdefault(
                        link.group_address_id,
                        self._paster.row(GroupAddress, link.group_address_id),
                    )
        if self._copied_functions():
            # Functions link the same new group addresses as the devices of their copy.
            for ident, ga in self._function_group_addresses().items():
                involved.setdefault(ident, ga)
        created: list[GroupAddress] = []
        for ga in sorted(involved.values(), key=lambda ga: ga.address):
            if not (ga.central and options.keep_central):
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
        middle_groups = sorted(create_middle.values(), key=lambda r: r.range_start)
        main_strategy = self._main_strategy()
        # Each copy gets its own new group addresses, also when central ones are kept and
        # its main and middle groups are the source's.
        for copy in range(1, options.count + 1):
            mains: dict[int, GroupRef | None] = {}
            for main in sorted(create_main.values(), key=lambda r: r.range_start):
                mains[main.id] = self._plan_main(
                    copy,
                    main,
                    main_strategy,
                    [m for m in middle_groups if m.parent_id == main.id],
                    created,
                )
            middles: dict[int, GroupRef | None] = {}
            for middle in middle_groups:
                assert middle.parent is not None
                parent: GroupRef | None = mains.get(
                    middle.parent.id, ("existing", middle.parent.id)
                )
                middles[middle.id] = self._plan_middle(copy, middle, parent, created)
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

    def _segment_medium(self, segment: Ref) -> str:
        if segment[0] == "planned":
            segment = ("existing", self._plan.segments[segment[1]].source_id)
        return self._paster.row(Segment, segment[1]).medium_type

    def _lose_powerline_devices(self) -> None:
        """A device copy on Powerline whose group objects would link a new group address
        Powerline cannot carry (above 32767) is not created."""
        plan = self._plan
        for device in plan.devices:
            if (
                device.lost
                or device.segment is None
                or self._segment_medium(device.segment) != MEDIUM_PL
            ):
                continue
            source = self._paster.row(Device, device.source_id)
            for link in (link for co in source.com_objects for link in co.links):
                ref = plan.link(device.copy, link.group_address_id)
                if ref is None or ref[0] != "planned":
                    continue
                address = plan.group_addresses[ref[1]].address
                if address is not None and address > _POWERLINE_HIGHEST:
                    device.lost = "group_addresses"
                    break

    def _main_strategy(self) -> AddressStrategy:
        page = self._options.main_groups
        return AddressStrategy(
            page.address,
            page.value,
            0,
            31,
            (r.range_start >> 11 for r in self._paster.root_group_ranges()),
            reuse=page.reuse,
        )

    def _function_mode(self) -> Literal["plan", "keep", "own", "lose"]:
        """What the copied functions link: the new group addresses of their copy (Associations
        Create), the source's (Associations Keep with devices copied), or new ones of their
        own in the source's group, central ones kept as the function page says."""
        if not self._copied_functions():
            return "lose"
        if self._options.associations is General.CREATE:
            return "plan"
        if self._options.associations is General.KEEP and self._devices:
            return "keep"
        return "own"

    def _plan_function_links(self) -> None:
        """The links of the copied functions (see :meth:`_function_mode`) and their names."""
        options = self._options
        plan = self._plan
        plan.function_mode = self._function_mode()
        if plan.function_mode == "lose":
            return
        page = options.function_group_addresses
        if plan.function_mode == "own":
            # New ones per copy, like those of devices: never one shared by all copies.
            sources = sorted(
                self._function_group_addresses().values(), key=lambda ga: ga.address
            )
            for copy in range(1, options.count + 1):
                for ga in sources:
                    if ga.central and options.function_keep_central:
                        plan.function_links[(copy, ga.id)] = ("existing", ga.id)
                        continue
                    self._plan_group_address(
                        copy,
                        ga,
                        ("existing", ga.group_range_id),
                        page=page,
                        kind="function",
                        links=plan.function_links,
                        own_name=True,
                    )
        # The functions' group address references are renamed by name (the functions of a
        # building part by name), the counter starting over in every function.
        renamer = Renamer(page.rename)
        index = 0
        for function in sorted(plan.functions, key=lambda f: (f.space, f.name)):
            if renamer.restart:
                index = 0
            renamed: dict[int, str] = {}
            for ident, name in sorted(function.links, key=lambda link: link[1]):
                renamed[ident] = renamer.name(name, index)
                index += 1
            function.links = [
                (ident, renamed[ident]) for ident, _name in function.links
            ]

    def _plan_group_range_copies(self) -> None:
        """Copies of main groups (with their middle groups and group addresses), of middle
        groups (with their group addresses) or of free-style ranges (with what is in them).
        Main groups go to the installation; a middle group copied with main groups goes there
        too, in a new copy of its main group that holds the middle groups copied of it."""
        paster = self._paster
        style = self._style
        options = self._options
        sources = sorted(
            _outermost([paster.row(GroupRange, ident) for ident in self._ids]),
            key=lambda r: (r.range_start, r.id),
        )
        if not sources:
            return
        levels = {range_level(source, style) for source in sources}
        if "free" in levels:
            self._plan_free_ranges(sources)
            self._name_groups()
            return
        if "main" in levels:
            mains = {s.id: s for s in sources if s.parent_id is None}
            # Middle groups without their main group: in a copy of it.
            partial: dict[int, list[GroupRange]] = {}
            for source in sources:
                if source.parent is not None:
                    partial.setdefault(source.parent.id, []).append(source)
                    mains.setdefault(source.parent.id, source.parent)
            strategy = self._main_strategy()
            for copy in range(1, options.count + 1):
                for main in sorted(mains.values(), key=lambda r: r.range_start):
                    middles = partial.get(main.id) or sorted(
                        main.children, key=lambda r: r.range_start
                    )
                    addresses = [ga for m in middles for ga in m.group_addresses]
                    if main.id not in partial:
                        addresses.extend(main.group_addresses)
                    ref = self._plan_main(copy, main, strategy, middles, addresses)
                    if main.id not in partial:
                        self._group_contents(copy, main, ref)
                        continue
                    for middle in partial[main.id]:
                        middle_ref = self._plan_middle(
                            copy, middle, ref, middle.group_addresses
                        )
                        self._group_contents(copy, middle, middle_ref)
        else:
            targets: dict[int, int] = {}
            for source in sources:
                target_id = (
                    options.target_id
                    if options.target_id is not None
                    else source.parent_id
                )
                assert target_id is not None
                if paster.row(GroupRange, target_id).parent_id is not None:
                    raise CopyOptionsError("target", "middle groups go to a main group")
                targets[source.id] = target_id
            for copy in range(1, options.count + 1):
                for source in sources:
                    ref = self._plan_middle(
                        copy,
                        source,
                        ("existing", targets[source.id]),
                        source.group_addresses,
                    )
                    self._group_contents(copy, source, ref)
        self._name_groups()

    def _group_contents(
        self, copy: int, source: GroupRange, ref: GroupRef | None
    ) -> None:
        """The middle groups and group addresses of ``source`` in its copy ``ref``."""
        for middle in sorted(source.children, key=lambda r: r.range_start):
            middle_ref = self._plan_middle(copy, middle, ref, middle.group_addresses)
            self._group_contents(copy, middle, middle_ref)
        for ga in sorted(source.group_addresses, key=lambda ga: ga.address):
            self._plan_group_address(copy, ga, ref)

    def _plan_free_ranges(self, sources: Sequence[GroupRange]) -> None:
        """Copies of free-style ranges in the target range (or at the top), each as large as
        its source, placed as the Group Ranges page says."""
        paster = self._paster
        options = self._options
        page = options.group_ranges
        parent: GroupRef | None = None
        if options.target_id is not None:
            target = paster.row(GroupRange, options.target_id)
            node: GroupRange | None = target
            while node is not None:
                if node.id in {source.id for source in sources}:
                    raise CopyOptionsError("target", "the target is copied itself")
                node = node.parent
            # A range can start at 0, but no group address is there.
            low, high = max(1, target.range_start), target.range_end
            siblings = list(target.children)
            parent = ("existing", target.id)
        else:
            low, high = 1, 0xFFFF
            siblings = paster.root_group_ranges()
        taken = [(r.range_start, r.range_end) for r in siblings]
        previous: dict[int, int] = {}
        last: int | None = None
        for copy in range(1, options.count + 1):
            for source in sources:
                size = source.range_end - source.range_start + 1
                start, fallback = _free_place(
                    page,
                    previous.get(source.id, source.range_start),
                    last,
                    low,
                    high,
                    taken,
                    size,
                )
                planned = PlannedRange(
                    copy,
                    source.id,
                    "free",
                    parent,
                    None,
                    start or 0,
                    self._named(copy, source.name),
                    fallback=fallback,
                    lost=start is None,
                )
                self._plan.ranges.append(planned)
                if start is None:
                    # Not created, nor what is in it.
                    self._free_contents(copy, source, None, 0)
                    continue
                planned.end = start + size - 1
                ref: GroupRef = ("planned", len(self._plan.ranges) - 1)
                planned.target = ref
                taken.append((start, planned.end))
                previous[source.id] = start
                last = planned.end
                self._free_contents(copy, source, ref, start - source.range_start)

    def _free_contents(
        self, copy: int, source: GroupRange, ref: GroupRef | None, shift: int
    ) -> None:
        """The ranges and group addresses of the free-style range ``source`` in its copy
        ``ref`` (None: not created, nor are they), each at its place moved by ``shift``, not
        renamed by the page."""
        for child in sorted(source.children, key=lambda r: r.range_start):
            planned = PlannedRange(
                copy,
                child.id,
                "free",
                ref,
                None,
                child.range_start + shift,
                self._named(copy, child.name),
                end=child.range_end + shift,
                lost=ref is None,
                inner=True,
            )
            self._plan.ranges.append(planned)
            child_ref: GroupRef | None = None
            if ref is not None:
                child_ref = ("planned", len(self._plan.ranges) - 1)
                planned.target = child_ref
            self._free_contents(copy, child, child_ref, shift)
        for ga in sorted(source.group_addresses, key=lambda ga: ga.address):
            self._plan_group_address(
                copy, ga, ref, page=_KEEP_PLACE, kind="free", own_name=True
            )

    def _plan_group_address_copies(self) -> None:
        """Copies of group addresses in the target group (or each in its own)."""
        paster = self._paster
        options = self._options
        sources = sorted(
            (paster.row(GroupAddress, ident) for ident in self._ids),
            key=lambda ga: ga.address,
        )
        groups: dict[int, int] = {}
        for ga in sources:
            target_id = (
                options.target_id
                if options.target_id is not None
                else ga.group_range_id
            )
            target = paster.row(GroupRange, target_id)
            main = target.parent_id is None
            if not holds_group_addresses(self._style, main=main):
                level = "middle" if main else "main"
                raise CopyOptionsError(
                    "target", f"group addresses go to a {level} group"
                )
            groups[ga.id] = target_id
        for copy in range(1, options.count + 1):
            for ga in sources:
                self._plan_group_address(copy, ga, ("existing", groups[ga.id]))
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
        in_use: Callable[[int], bool] | None = None,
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
                in_use=in_use,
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

    def _asks_for_first(
        self, group: GroupRange, addresses: Iterable[GroupAddress]
    ) -> bool:
        """Whether one of the ``addresses`` in ``group`` is to be the first address of a new copy
        of it: in group 0 that is the reserved 0/0/0. Only an offset asks for a place, the other
        options give the next free one."""
        page = self._options.group_addresses
        if page.address is not AddressOption.OFFSET:
            return False
        first = _range_base(group, self._style) - page.value
        return any(
            ga.group_range_id == group.id and ga.address == first for ga in addresses
        )

    def _main_asks_for_first(
        self,
        source: GroupRange,
        middles: Iterable[GroupRange],
        addresses: Sequence[GroupAddress],
    ) -> bool:
        """The same for a new main group with copies of ``middles`` in it: whether the one that
        gets the number 0 there asks for its first address."""
        if self._asks_for_first(source, addresses):
            return True
        page = self._options.middle_groups
        numbers = AddressStrategy(page.address, page.value, 0, 7, reuse=page.reuse)
        for middle in middles:
            taken = numbers.take(middle.id, (middle.range_start >> 8) & 0x7)
            if (
                taken is not None
                and taken.number == 0
                and self._asks_for_first(middle, addresses)
            ):
                return True
        return False

    def _plan_main(
        self,
        copy: int,
        source: GroupRange,
        strategy: AddressStrategy,
        middles: Iterable[GroupRange],
        addresses: Sequence[GroupAddress],
    ) -> GroupRef | None:
        """The copy of the main group ``source``, which gets copies of ``middles`` and of
        ``addresses`` (those in it and in them)."""
        numbered = self._numbers_in(None)
        taken = strategy.take(
            source.id,
            source.range_start >> 11,
            zero=not self._main_asks_for_first(source, middles, addresses),
        )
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
        self,
        copy: int,
        source: GroupRange,
        parent: GroupRef | None,
        addresses: Iterable[GroupAddress],
    ) -> GroupRef | None:
        """The copy of the middle group ``source`` in ``parent``; those of ``addresses`` that are
        in it are copied too."""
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
        taken = strategy.take(
            source.id,
            (source.range_start >> 8) & 0x7,
            zero=self._group_base(parent) != 0
            or not self._asks_for_first(source, addresses),
        )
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
            # A range can start at 0, but no group address is there.
            return base, max(1, row.range_start) - base, row.range_end - base
        planned = self._plan.ranges[group[1]]
        if planned.level == "free":
            return planned.base, 0, planned.end - planned.base
        span = _MAIN_SPAN if planned.level == "main" else _MIDDLE_SPAN
        return planned.base, (1 if planned.base == 0 else 0), span - 1

    def _existing_places(self, group: GroupRef, base: int) -> list[int]:
        """The places in ``group`` (from its ``base``) of its group addresses, and in the free
        style of the ranges inside it, where none of its own go."""
        if group[0] == "planned":
            if self._style is not GroupAddressStyle.FREE:
                return []
            return [
                place
                for planned in self._plan.ranges
                if planned.parent == group
                for place in range(planned.base - base, planned.end - base + 1)
            ]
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
        self,
        copy: int,
        source: GroupAddress,
        group: GroupRef | None,
        *,
        page: PageOptions | None = None,
        kind: str = "address",
        links: dict[tuple[int, int], GroupRef | None] | None = None,
        own_name: bool = False,
    ) -> None:
        planned = PlannedGroupAddress(
            copy,
            source.id,
            group,
            None,
            self._named(copy, source.name),
            own_name=own_name,
        )
        index = len(self._plan.group_addresses)
        self._plan.group_addresses.append(planned)
        links = self._plan.links if links is None else links
        links[(copy, source.id)] = None
        if group is None:
            planned.lost = True
            return
        base, low, high = self._bounds(group)
        page = self._options.group_addresses if page is None else page
        strategy = self._strategy(
            kind,
            group,
            page,
            low,
            high,
            lambda: self._existing_places(group, base),
            # Free style ranges are filled from their start.
            value=0 if self._style is GroupAddressStyle.FREE else None,
            # Groups can overlap: a free-style range can lie where the one around it has group
            # addresses, and a main group can have some of its own.
            in_use=lambda place: base + place in self._used,
        )
        source_base = _range_base(source.group_range, self._style)
        taken = strategy.take(source.id, source.address - source_base)
        if taken is None:
            planned.lost = True
            return
        planned.address = base + taken.number
        self._used.add(planned.address)
        planned.fallback = taken.fallback
        links[(copy, source.id)] = ("planned", index)

    def _name_group_levels(self) -> None:
        """Give the new main and middle groups the name of their copy, but not those that
        another copy takes over: they belong to no copy alone."""
        ranges = self._plan.ranges
        shared = {
            r.target[1]
            for r in ranges
            if r.reused
            and r.target is not None
            and r.target[0] == "planned"
            and ranges[r.target[1]].copy != r.copy
        }
        for index, planned in enumerate(ranges):
            if (
                planned.level != "free"
                and not planned.reused
                and not planned.lost
                and index not in shared
            ):
                planned.name = self._named(planned.copy, planned.name)

    def _name_groups(self) -> None:
        """Rename the new groups and group addresses, each page with its own options."""
        plan = self._plan
        self._name_group_levels()
        for level, page in (
            ("main", self._options.main_groups),
            ("middle", self._options.middle_groups),
            ("free", self._options.group_ranges),
        ):
            new = [
                r
                for r in plan.ranges
                if r.level == level and not r.lost and not r.reused and not r.inner
            ]
            self._rename(
                new,
                key=lambda r: r.base,
                # Middle groups start over in every main group, free-style ranges in every
                # range; main groups count on.
                group=lambda r, level=level: (
                    r.base >> 11
                    if level == "middle"
                    else r.parent
                    if level == "free"
                    else 0
                ),
                renamer=Renamer(page.rename),
                apply=_rename_range(Renamer(page.rename)),
            )
        renamer = Renamer(self._options.group_addresses.rename)
        self._rename(
            [ga for ga in plan.group_addresses if not ga.lost and not ga.own_name],
            key=lambda ga: ga.address or 0,
            group=lambda ga: ga.group,
            renamer=renamer,
            apply=_rename_group_address(renamer),
        )
        if self._options.copy_names:
            # A new group taken over shows the name it gets.
            for planned in plan.ranges:
                if planned.reused and planned.target is not None:
                    planned.name = self._group_name(planned.target)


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
    paster: Paster, ids: Sequence[int], options: ExtendedCopyOptions
) -> ExtendedCopyPlan:
    """What copying the elements ``ids`` of ``options.source`` with ``options`` creates
    (nothing is changed). Raises ``CopyOptionsError`` for options that cannot be used,
    ``KeyError`` for an unknown element or target, ``MediumError`` when an area does not allow
    the medium of a new line."""
    return _Planner(paster, ids, options.validated().effective()).plan()


def sharing_options(options: ExtendedCopyOptions) -> ExtendedCopyOptions:
    """What of ``options`` :func:`keeps_group_addresses` depends on: not the number and names of
    the copies, for example."""
    options = options.effective()

    def place(page: PageOptions) -> PageOptions:
        return replace(page, rename=RenameOptions())

    return ExtendedCopyOptions(
        source=options.source,
        target_id=options.target_id,
        areas=place(options.areas),
        lines=place(options.lines),
        segments=place(options.segments),
        associations=options.associations,
        functions=PageOptions(options.functions.general),
        function_group_addresses=PageOptions(options.function_group_addresses.general),
    )


def keeps_group_addresses(
    paster: Paster, ids: Sequence[int], options: ExtendedCopyOptions
) -> bool:
    """Whether copies of the elements ``ids`` share group addresses with them because of
    Associations "Keep", told much faster than by :func:`plan_extended_copy`, whose errors it
    raises for an unknown element or a target that cannot be used."""
    return _Planner(paster, ids, sharing_options(options)).keeps_links()


def shared_addresses(plan: ExtendedCopyPlan, paster: Paster) -> list[str]:
    """The group addresses the copies of ``plan`` share with their sources, as printed."""
    return [
        format_ga(paster.row(GroupAddress, ident).address, plan.style)
        for ident in plan.kept
    ]


def empty_summary() -> dict[str, Any]:
    """:func:`plan_summary` of a plan that creates nothing."""
    return {
        name: []
        for name in (
            "areas",
            "lines",
            "segments",
            "building_parts",
            "trades",
            "functions",
            "devices",
            "group_ranges",
            "group_addresses",
            "kept_group_addresses",
        )
    }


def plan_summary(plan: ExtendedCopyPlan, paster: Paster) -> dict[str, Any]:
    """The plan as plain values (the preview of MCP): the ``areas``, ``lines``, ``segments``,
    ``building_parts``, ``trades``, ``functions``, ``devices``, ``group_ranges`` and
    ``group_addresses`` to be created, each with its copy number, source, new address and
    name, ``fallback`` (the address asked for was not free) and ``created`` (False: dropped,
    no address left); ``kept_group_addresses``, those the copied devices and functions share
    with their sources. Only when there are any: ``building_parts_without_text``, the names of
    the building parts chosen that lack the text the names of the copies replace."""
    style = plan.style

    def ga_text(address: int) -> str:
        return format_ga(address, style)

    def range_text(planned: PlannedRange) -> str | None:
        if planned.lost:
            return None
        if planned.level == "free":
            return f"{ga_text(planned.base)}-{ga_text(planned.end)}"
        if planned.number is None:
            return None
        if planned.level == "main":
            return str(planned.number)
        return f"{planned.base >> 11}/{planned.number}"

    def name_of(model: type[Base], ident: int) -> str:
        return paster.name(paster.row(model, ident))

    def plain(copy: int, model: type[Base], ident: int, name: str) -> dict[str, Any]:
        return {"copy": copy, "source": name_of(model, ident), "name": name}

    summary: dict[str, Any] = {
        "areas": [
            {
                **plain(a.copy, Area, a.source_id, a.name),
                "address": None if a.number is None else str(a.number),
                "fallback": a.fallback,
                "created": not a.lost,
            }
            for a in plan.areas
        ],
        "lines": [
            {
                **plain(ln.copy, Line, ln.source_id, ln.name),
                "address": ln.address or None,
                "fallback": ln.fallback,
                "created": not ln.lost,
            }
            for ln in plan.lines
        ],
        "segments": [
            {
                **plain(s.copy, Segment, s.source_id, s.name),
                "main": s.main,
                "created": not s.lost,
            }
            for s in plan.segments
        ],
        "building_parts": [
            plain(s.copy, Space, s.source_id, s.name) for s in plan.spaces
        ],
        "trades": [plain(t.copy, Trade, t.source_id, t.name) for t in plan.trades],
        "functions": [
            plain(f.copy, Function, f.source_id, f.name) for f in plan.functions
        ],
        "devices": [
            {
                "copy": d.copy,
                "source_node_id": d.source_id,
                "individual_address": d.address or None,
                "name": d.name,
                "description": d.description,
                "fallback": d.fallback,
                "created": not d.lost,
                # Why not: "place" (its area, line or segment is not created),
                # "group_addresses" (on Powerline, a group address it would link is too high)
                # or "product_data" (that of its source is missing).
                "lost": d.lost,
                # Created without an individual address (no number left on its line, or on no
                # line, as it does not support the medium there).
                "no_address": d.no_address,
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
        "kept_group_addresses": shared_addresses(plan, paster),
    }
    if plan.without_text:
        summary["building_parts_without_text"] = [
            name_of(Space, ident) for ident in plan.without_text
        ]
    return summary


# -- what can be copied, and where --------------------------------------------------------------


def _space_rows(spaces: Iterable[Space], depth: int = 0) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for space in sorted(spaces, key=lambda s: (s.order, s.id)):
        out.append((space.id, "  " * depth + (space.name or space.space_type)))
        out += _space_rows(space.children, depth + 1)
    return out


def _trade_rows(trades: Iterable[Trade], depth: int = 0) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for trade in sorted(trades, key=lambda t: (t.order, t.id)):
        out.append((trade.id, "  " * depth + trade.name))
        out += _trade_rows(trade.children, depth + 1)
    return out


def _range_rows(
    ranges: Iterable[GroupRange],
    style: GroupAddressStyle,
    keep: Callable[[GroupRange], bool],
    depth: int = 0,
) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for group in sorted(ranges, key=lambda r: (r.range_start, r.id)):
        if keep(group):
            if style is GroupAddressStyle.FREE:
                address = f"{group.range_start}-{group.range_end}"
            elif group.parent_id is None:
                address = str(group.range_start >> 11)
            else:
                address = f"{group.range_start >> 11}/{(group.range_start >> 8) & 0x7}"
            out.append((group.id, f"{'  ' * depth}{address} {group.name}".rstrip()))
        out += _range_rows(group.children, style, keep, depth + 1)
    return out


def copy_sources(
    installation: Installation, kind: SourceKind, style: GroupAddressStyle
) -> list[tuple[int, str]]:
    """What can be copied as ``kind`` (not devices, which the window lists itself): the id
    and text of each, in tree order (building parts, trades, free-style ranges indented)."""
    areas = sorted(installation.areas, key=lambda a: (a.address, a.id))
    lines = [
        line for area in areas for line in sorted(area.lines, key=lambda ln: ln.address)
    ]
    roots = [r for r in installation.group_ranges if r.parent_id is None]
    if kind is SourceKind.BUILDING_PARTS:
        return _space_rows(s for s in installation.spaces if s.parent_id is None)
    if kind is SourceKind.TRADES:
        return _trade_rows(t for t in installation.trades if t.parent_id is None)
    if kind is SourceKind.AREAS:
        return [(a.id, f"{a.address} {a.name}".rstrip()) for a in areas]
    if kind is SourceKind.LINES:
        return [
            (ln.id, f"{ln.area.address}.{ln.address} {ln.name}".rstrip())
            for ln in lines
        ]
    if kind is SourceKind.SEGMENTS:
        return [
            (
                s.id,
                f"{s.line.area.address}.{s.line.address} {s.name or s.medium_type}",
            )
            for line in lines
            for s in _segments(line)
        ]
    if kind is SourceKind.GROUP_RANGES:
        return _range_rows(roots, style, lambda _r: True)
    if kind is SourceKind.GROUP_ADDRESSES:
        gas = [
            ga for group in installation.group_ranges for ga in group.group_addresses
        ]
        return [
            (ga.id, f"{format_ga(ga.address, style)} {ga.name}".rstrip())
            for ga in sorted(gas, key=lambda ga: (ga.address, ga.id))
        ]
    return []


def copy_targets(
    installation: Installation,
    kind: SourceKind,
    style: GroupAddressStyle,
    level: str | None = None,
) -> list[tuple[int, str]]:
    """Where copies of ``kind`` can go (besides each source's own place or the top): building
    parts, trades, areas (for lines), lines (for segments), main groups (for middle groups),
    free-style ranges (for them) or groups that hold group addresses; empty when copies
    have one place only (areas, main groups) or for devices (their lines are listed apart)."""
    roots = [r for r in installation.group_ranges if r.parent_id is None]
    if kind is SourceKind.BUILDING_PARTS or kind is SourceKind.TRADES:
        return copy_sources(installation, kind, style)
    if kind is SourceKind.LINES:
        return copy_sources(installation, SourceKind.AREAS, style)
    if kind is SourceKind.SEGMENTS:
        return copy_sources(installation, SourceKind.LINES, style)
    if kind is SourceKind.GROUP_RANGES and level == "middle":
        return _range_rows(roots, style, lambda r: r.parent_id is None)
    if kind is SourceKind.GROUP_RANGES and level == "free":
        return _range_rows(roots, style, lambda _r: True)
    if kind is SourceKind.GROUP_ADDRESSES:
        if style is GroupAddressStyle.THREE_LEVEL:
            return _range_rows(roots, style, lambda r: r.parent_id is not None)
        if style is GroupAddressStyle.TWO_LEVEL:
            return _range_rows(roots, style, lambda r: r.parent_id is None)
        return _range_rows(roots, style, lambda _r: True)
    return []
