"""What the windows of manufacturer plug-ins share around a change: the question before group
address links are lost, and the text of a failure."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.flow import button_width, same_line_if_fits
from xknxeditor.app.plugins.project.messages import S as M

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import RemovesLinks

_log = structlog.get_logger(__name__)
# The links named in the question, at most.
_LINKS_SHOWN = 12


def failure(exc: Exception) -> str:
    """The text of a change or a file refused (``ValueError``, ``OSError``), or of a plug-in
    that failed: that is logged with its traceback."""
    if isinstance(exc, (ValueError, OSError)):
        return str(exc)
    _log.error("plug-in failed", exc_info=exc)
    return S.SMARTTOUCH_FAILED.format(error=f"{type(exc).__name__}: {exc}")


@dataclass(frozen=True)
class _Pending:
    stamp: tuple[int, int]
    links: list[str]
    call: Callable[[], object]


class LinksQuestion:
    """Asks before a change that removes group address links, per device (node id). ``stamp`` is
    the project's generation and revision: a change since then may have replaced what the
    question is about, which ends it with a message."""

    def __init__(self) -> None:
        self._pending: dict[int, _Pending] = {}
        # The devices whose question ended so, with the project's generation.
        self._outdated: dict[int, int] = {}

    def ask(
        self,
        node_id: int,
        stamp: tuple[int, int],
        refused: RemovesLinks,
        call: Callable[[], object],
    ) -> None:
        """``call`` makes the change that was ``refused``, once confirmed."""
        links = [f"{link.group_object}: {link.group_address}" for link in refused.links]
        if (more := len(links) - _LINKS_SHOWN) > 0:
            links = links[:_LINKS_SHOWN]
            links.append(M.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        self.drop(node_id)
        self._pending[node_id] = _Pending(stamp, links, call)

    def drop(self, node_id: int) -> None:
        self._pending.pop(node_id, None)
        self._outdated.pop(node_id, None)

    def outdate(self, node_id: int, generation: int) -> None:
        """End a question about the device and say why where it was, until the next change."""
        self.drop(node_id)
        self._outdated[node_id] = generation

    def render(
        self, node_id: int, stamp: tuple[int, int]
    ) -> Callable[[], object] | None:
        """Show the device's question; the change to make when it is confirmed now."""
        pending = self._pending.get(node_id)
        if pending is not None and pending.stamp != stamp:
            self.drop(node_id)
            if pending.stamp[0] == stamp[0]:
                self.outdate(node_id, stamp[0])
            pending = None
        if pending is None:
            if self._outdated.get(node_id) == stamp[0]:
                imgui.text_wrapped(S.PROJECT_CHANGED_MEANWHILE)
            return None
        imgui.push_id("removed_links")
        imgui.text_wrapped(S.SMARTTOUCH_REMOVES_LINKS)
        for link in pending.links:
            imgui.text_wrapped(link)
        confirmed = imgui.button(S.DALI_CONTINUE)
        same_line_if_fits(button_width(S.BTN_CANCEL))
        cancelled = imgui.button(S.BTN_CANCEL)
        imgui.pop_id()
        if confirmed or cancelled:
            self.drop(node_id)
        return pending.call if confirmed else None
