"""Refusing names a tool does not know, instead of ignoring them and doing something else."""

from __future__ import annotations

from collections.abc import Iterable


def unknown_names(
    what: str, given: Iterable[str], allowed: Iterable[str]
) -> str | None:
    """The names in ``given`` (``what`` they are, e.g. "params") that are not ``allowed``, as the
    text of an error that also tells the allowed ones; None when all are."""
    known = tuple(allowed)
    unknown = [name for name in given if name not in known]
    if not unknown:
        return None
    return f"unknown {what}: {', '.join(unknown)}; allowed: {', '.join(known)}"
