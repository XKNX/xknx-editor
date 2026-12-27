"""Product imports of the MCP tools: they run on the tool's own thread, beside the window."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, ProjectBusyError
from xknxeditor.app import running_tasks
from xknxeditor.app.plugins.project.messages import S as PROJECT_S

if TYPE_CHECKING:
    from xknxeditor.catalog import ProductSummary

# How long a finished import waits for the open project, which another task may be using, and how
# often it asks.
_REFRESH_SECONDS = 300.0
_ASK_AGAIN_SECONDS = 0.1


def import_products(
    ctx: McpContext, load: Callable[[], list[ProductSummary]]
) -> list[ProductSummary]:
    """Run the catalog import ``load`` on this thread, then let the open project's devices resolve
    through the new products (as an import in the GUI does), which is all the UI thread does. One
    import at a time, until its products are taken over."""
    catalog = ctx.api.catalog
    with (
        running_tasks.running(PROJECT_S.PLUGIN_PRODUCT_IMPORTING),
        ctx.product_import_lock,
    ):
        before = catalog.generation
        try:
            added = load()
        except Exception:
            # Some products may be stored already. The error of the import is the one to tell.
            if catalog.generation != before:
                with contextlib.suppress(Exception):
                    _refresh(ctx)
            raise
        _refresh(ctx)
        return added


@contextlib.contextmanager
def others_may_import(ctx: McpContext) -> Generator[None]:
    """Within :func:`import_products`, while it waits for the internet."""
    ctx.product_import_lock.release()
    try:
        yield
    finally:
        ctx.product_import_lock.acquire()


def _refresh(ctx: McpContext) -> None:
    """Have the open project look up its products anew, once it is not busy."""
    deadline = time.monotonic() + _REFRESH_SECONDS
    while True:
        try:
            ctx.run_locked(
                lambda: ctx.api.project.refresh_catalog_resolution(),
                timeout=_REFRESH_SECONDS,
            )
            return
        except (ProjectBusyError, TimeoutError) as exc:
            if isinstance(exc, ProjectBusyError) and time.monotonic() < deadline:
                time.sleep(_ASK_AGAIN_SECONDS)
                continue
            raise ToolError(
                "the import is done (catalog_list_products lists the products), but the open "
                f"project does not use them yet: {exc}. Repeat the import later, or open the "
                "project again"
            ) from exc
