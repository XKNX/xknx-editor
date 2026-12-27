from collections.abc import Sequence

from lkext_smartsensor_compiler_support import Probe

from xknxeditor.vendor.lkext import Record
from xknxeditor.vendor.lkext.smartsensor.compiler import (
    Context,
    Part,
    communication,
    compile_device,
    system,
)


def compile_parts(records: Sequence[Record], *parts: Part) -> Context:
    """The context after compiling ``records`` with parts 7, 8 and ``parts``."""
    probe = Probe()
    compile_device(
        records, physical_address=0, parts=(communication, system, *parts, probe)
    )
    assert probe.ctx is not None
    return probe.ctx


def claim(ctx: Context, number: int) -> str:
    """Bytes 2 to 5 of the descriptor of object ``number``: module index and value."""
    data = ctx.blocks["UserObjectTabelle"].data
    return bytes(data[4 + 8 * number : 8 + 8 * number]).hex()


def timer_module(ctx: Context, index: int) -> int:
    data = ctx.blocks["UserTimerTabelle"].data
    return int.from_bytes(data[4 + 6 * index : 6 + 6 * index], "little")
