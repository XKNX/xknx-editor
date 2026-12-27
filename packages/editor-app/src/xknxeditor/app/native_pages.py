"""Parameter-backed manufacturer pages selected by application identity."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol

from xknxeditor.dali.profiles import is_gira_gateway
from xknxeditor.prod.parser_v2.calculation import ChangeSet
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder, DynamicUI
from xknxeditor.prod.parser_v2.ui import UiNode

_confirmed = ContextVar("native_changes_confirmed", default=False)


class NativeConfirmationRequired(ValueError):
    """A parameter edit needs approval before removing object associations."""


@contextmanager
def confirmed_native_changes(confirmed: bool = True) -> Generator[None]:
    if type(confirmed) is not bool:
        raise ValueError("confirm must be true or false")
    token = _confirmed.set(confirmed or _confirmed.get())
    try:
        yield
    finally:
        _confirmed.reset(token)


@contextmanager
def unconfirmed_native_changes() -> Generator[None]:
    """Ask again inside a confirmed edit: its approval is not for the edits made here."""
    token = _confirmed.set(False)
    try:
        yield
    finally:
        _confirmed.reset(token)


def native_changes_confirmed() -> bool:
    return _confirmed.get()


class NativePages(Protocol):
    def initialize_parameters(self, dyn: DynamicUI) -> None: ...

    def change_confirmation(
        self, dyn: DynamicUI, changes: ChangeSet, lost_links: bool
    ) -> str: ...

    def parameter_tree(self, builder: DynamicTreeBuilder) -> DynamicTreeBuilder: ...

    def parameter_ui(self, dyn: DynamicUI) -> list[UiNode]: ...

    def edit_parameters(
        self,
        dyn: DynamicUI,
        edits: Sequence[tuple[str, str]],
        *,
        validate: bool,
        skip_invalid: bool = False,
        recalculate: bool = False,
    ) -> ChangeSet: ...


def native_pages(application_id: str | None) -> NativePages | None:
    """Return the native pages for a qualified application, if implemented."""
    if is_gira_gateway(application_id):
        from xknxeditor.app import gira_gateway

        return gira_gateway
    return None
