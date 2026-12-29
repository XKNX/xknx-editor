"""What of the command line the editor does not understand, and what it makes of it.

The options it knows are those of the help (``editor_gui.cli``). :func:`check` returns the arguments
the other modules read, and a line for the terminal and the log about each that is not understood.
The value of an option is never in such a line, as it can be a secret.
"""

from __future__ import annotations

import difflib
import os
import re
import sys
from collections.abc import Callable

from editor_gui import cli
from xknxeditor.app import interfaces
from xknxeditor.app.interfaces import Start

# The options that keep the editor from doing something. When in doubt they are on, so whatever
# comes close to one counts as it. With what is told then.
_PROTECTIONS = {
    "--no-bus-writes": "nothing is written to the bus until the editor ends",
    "--no-connect": "the editor connects to no KNX interface at start",
}
# How alike two names have to be for one to be a typing error of the other (0 to 1).
_ALIKE = 0.8
# The same for a protection: a little less will do.
_ALIKE_PROTECTION = 0.75
# The shortest beginning of a name (its letters) that stands for the whole name.
_SHORTEST = 4
_PROJECT_ENDINGS = (".xknx", ".knxproj")
# "-" as word processors and web pages write it.
_OTHER_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
# "[host:]port" given to --web after a space.
_ADDRESS = re.compile(r"(?:[\w.\-\[\]:]*:)?\d+")
# Several options in one argument, e.g. in the same quotation marks. Not after a "=", as a value
# can hold spaces.
_SEVERAL = re.compile(r"[^=\s]+\s+-")
_AND_NEXT = " (what follows it is ignored too)"


def interface(
    start: Start, saved: object, classic: interfaces.Interface
) -> interfaces.Interface:
    """The command line wins for this start. Never log the option's value."""
    name = next(
        (
            arg.partition("=")[2]
            for arg in start.argv[1:]
            if arg.startswith("--interface=")
        ),
        saved,
    )
    choices = {classic.name: classic, **interfaces.installed()}
    if not isinstance(name, str) or name not in choices:
        start.messages.append(
            "Requested user interface is unavailable. Starting classic."
        )
        name = classic.name
    return choices[name]


def _letters(name: str) -> str:
    """``name`` without what is easily mistyped: capitals, dashes, underscores, spaces."""
    return re.sub(r"[\W_]", "", name).lower()


def _name(arg: str) -> str:
    """The name in ``arg``, without anything that can be a value."""
    found = re.match(rf"[-{_OTHER_DASHES}/]*[\w-]*", arg)
    return found.group() if found else ""


def _closest(name: str, options: list[str], alike: float = _ALIKE) -> str | None:
    """The one of ``options`` probably meant by ``name``."""
    given = _letters(name)
    by_letters = {_letters(option): option for option in options}
    if len(given) >= _SHORTEST:
        longer = [known for known in by_letters if known.startswith(given)]
        if len(longer) == 1:
            return by_letters[longer[0]]
    match = difflib.get_close_matches(given, by_letters, 1, alike)
    return by_letters[match[0]] if match else None


def _protections(arg: str) -> list[str]:
    """The protections ``arg``, which is no known option, was probably meant to turn on: also two
    in one argument, e.g. with a comma between them."""
    given = _letters(arg.partition("=")[0])
    within = [option for option in _PROTECTIONS if _letters(option) in given]
    if within:
        return within
    # When in doubt, on: also when it is nearer to another option.
    closest = _closest(_name(arg), list(_PROTECTIONS), _ALIKE_PROTECTION)
    return [closest] if closest else []


def _is_project(arg: str) -> bool:
    return arg.lower().endswith(_PROJECT_ENDINGS)


def _is_option(arg: str, exists: Callable[[str], bool]) -> bool:
    if arg.startswith("-"):
        return True
    if not arg or _is_project(arg) or exists(arg):
        return False
    if arg[0] in _OTHER_DASHES:
        return bool(_protections(arg) or _closest(_name(arg), list(cli.options())))
    # A protection without its dashes, or with "/" as on Windows.
    return _letters(arg) in map(_letters, _PROTECTIONS)


def _shown(arg: str, *, understood: bool) -> str:
    """The option ``arg`` for a message."""
    name = _name(arg)
    if not understood and re.match(r"-\w\w", name):
        # "-pSECRET": the value can follow the letter.
        return name[:2] + "…"
    return name


def check(argv: list[str], exists: Callable[[str], bool] = os.path.exists) -> Start:
    """Sort out ``argv``: what is not understood is left out and told, and a mistyped protection
    is put right."""
    known = cli.options()
    taken = argv[:1]
    messages: list[str] = []
    left_out: list[str] = []
    rest = argv[1:]

    def tell(message: str) -> None:
        if message not in messages:
            messages.append(message)

    def leave_out_next(*, project_too: bool = False) -> bool:
        """Leave out the argument that follows, unless it is an option or (without
        ``project_too``) a project; whether it was left out."""
        if (
            not rest
            or _is_option(rest[0], exists)
            or (_is_project(rest[0]) and not project_too)
        ):
            return False
        left_out.append(rest.pop(0))
        return True

    while rest:
        arg = rest.pop(0)
        if not _is_option(arg, exists):
            taken.append(arg)
            continue
        if not arg.strip("-"):
            continue
        if _SEVERAL.match(arg):
            rest[:0] = arg.split(maxsplit=1)
            continue
        if arg.startswith("-psn_"):
            # From macOS: the process number, on a start from the Finder (older versions).
            continue
        if sys.platform == "darwin" and re.match(r"-(?:NS|Apple)\w", arg):
            # A setting of macOS for this start, whose value is an argument of its own.
            leave_out_next()
            continue
        name, equals, _ = arg.partition("=")
        option = known.get(name)
        if option is not None and (not equals or option.value != "none"):
            # Without its value too: --web-password-file then refuses the start.
            taken.append(arg)
            if equals or option.value == "none":
                continue
            if option.value == "needed":
                followed = leave_out_next(project_too=True)
                tell(
                    f'{name} needs its value after a "=": write {option.form}'
                    + (_AND_NEXT if followed else "")
                )
            elif rest and _ADDRESS.fullmatch(rest[0]) and leave_out_next():
                tell(
                    f'{name} takes its value after a "=": write {option.form}{_AND_NEXT}'
                )
            continue
        protections = _protections(arg)
        if protections:
            taken.extend(protections)
            followed = leave_out_next()
            shown = _shown(arg, understood=True)
            for protection in protections:
                tell(
                    (
                        f"{protection} takes no value and is on"
                        if shown == protection
                        else f"unknown option {shown} is taken as {protection}"
                    )
                    + f": {_PROTECTIONS[protection]}"
                    + (_AND_NEXT if followed else "")
                )
            continue
        if option is not None:
            tell(f"{name} takes no value and is ignored: write {option.form}")
            continue
        closest = _closest(_name(arg), list(known))
        meant = known[closest] if closest is not None else None
        # What follows can be the value, and then a secret or at least no project.
        followed = not equals and leave_out_next(
            project_too=meant is not None and meant.value == "needed"
        )
        shown = _shown(arg, understood=meant is not None)
        tell(
            f"unknown option {shown} is ignored"
            + (f", did you mean {meant.form}?" if meant is not None else "")
            + (_AND_NEXT if followed else "")
        )
    return Start(taken, messages, left_out)
