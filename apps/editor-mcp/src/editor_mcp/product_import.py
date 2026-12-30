"""Product imports of the MCP tools: they run on the tool's own thread, beside the window."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, ProjectBusyError
from xknxeditor.app import running_tasks
from xknxeditor.app.plugins.project.messages import S as PROJECT_S

if TYPE_CHECKING:
    from xknxeditor.catalog import DifferingProgram, ProductSummary
    from xknxeditor.prod.vd import LeftOut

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


def import_product_files(
    ctx: McpContext,
    source: Path | bytes,
    name: str,
    differing: Callable[[DifferingProgram], None],
) -> tuple[list[ProductSummary], list[LeftOut], list[dict[str, Any]]]:
    """Import ``source`` (known as ``name``), or each product file inside when it is a ZIP: the new
    product versions, what a product database lacks, and the files inside the ZIP that were not
    imported, each {name, reason}. ``differing`` as in ``CatalogService.import_knxprod_data``. An
    error when nothing could be imported."""
    from xknxeditor.app.plugins.catalog.product_files import product_files

    catalog = ctx.api.catalog
    left_out: list[LeftOut] = []
    files = product_files(source, name)
    if not files[0].in_zip:
        # Converted before it is this import's turn: that takes minutes for a big database.
        data = catalog.knxprod_bytes(files[0].read_bytes(), left_out=left_out.append)
        added = import_products(
            ctx, lambda: catalog.import_knxprod_data(data, differing=differing)
        )
        return added, left_out, []

    skipped: list[dict[str, Any]] = []

    def load() -> list[ProductSummary]:
        added: list[ProductSummary] = []
        for file in files:
            try:
                with others_may_import(ctx):
                    data = catalog.knxprod_bytes(
                        file.read_bytes(), left_out=left_out.append
                    )
                added += catalog.import_knxprod_data(data, differing=differing)
            except Exception as exc:
                inside = file.name.removeprefix(f"{name}: ")
                reason = str(exc) or type(exc).__name__
                skipped.append({"name": inside, "reason": reason})
        if len(skipped) == len(files):
            reasons = "; ".join(f"{s['name']}: {s['reason']}" for s in skipped)
            raise ToolError(f"nothing in {name} could be imported: {reasons}")
        return added

    return import_products(ctx, load), left_out, skipped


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
