"""Which products from projects have other product data than an imported file, as text."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from typing import TYPE_CHECKING

from xknxeditor.app.messages import S

if TYPE_CHECKING:
    from xknxeditor.catalog import DifferingProgram, ProductSummary


def kept_and_shared(
    programs: Iterable[DifferingProgram],
) -> tuple[list[str], list[str]]:
    """The ids of the hardware ``programs`` one or several files differ from, each once: those
    whose data from the project the catalog goes on with, and those that only have an application
    program with other content than a file (see ``DifferingProgram.kept``)."""
    kept: dict[str, bool] = {}
    for program in programs:
        # Once another file has the application program too, either version can be in use.
        kept[program.program_id] = program.kept and kept.get(program.program_id, True)
    return [p for p in kept if kept[p]], [p for p in kept if not kept[p]]


def kept_products_text(
    products: Sequence[ProductSummary], programs: Iterable[DifferingProgram]
) -> str | None:
    """Tells which products of the hardware ``programs`` from a project have other product data
    than the file, one per line; None without any. How to use the file's data is only told for
    those the file has. ``products`` gives their names, a program none of them has is named by its
    id."""
    kept, shared = kept_and_shared(programs)
    return (
        "\n\n".join(
            "\n".join([text, *_names(products, ids)])
            for text, ids in (
                (S.KNXPROD_IMPORT_DIFFERS, kept),
                (S.KNXPROD_IMPORT_APPLICATION_DIFFERS, shared),
            )
            if ids
        )
        or None
    )


def _names(products: Sequence[ProductSummary], programs: Collection[str]) -> list[str]:
    named = [p for p in products if p.hardware2program_ref_id in programs]
    names = {
        " ".join(filter(None, (p.order_number, p.name))) or p.product_ref_id
        for p in named
    }
    unnamed = set(programs) - {p.hardware2program_ref_id for p in named}
    return [*sorted(names), *sorted(unnamed)]
