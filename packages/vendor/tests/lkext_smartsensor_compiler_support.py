from collections.abc import Mapping
from pathlib import Path

from xknxeditor.vendor.lkext import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler import Context, Step

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
ORACLE = ORIGINALS / "Log" / "CompilerOutput.x19"
DEVICE = "P-044D/BinaryData/P-044D-0_DI-9_244.5FInfo.dat"

T = RecordType
UPC = "UserSoftwareUPC"


def rec(
    handle: int,
    record_type: int,
    parent: int = 0,
    *,
    next: int = 0,
    params: Mapping[int, int] | None = None,
    bools: tuple[int, ...] = (),
) -> Record:
    """A record; ``params`` by column number (4 is Param4), ``bools`` the true columns."""
    values = [0] * 19
    for column, value in (params or {}).items():
        values[column - 1] = value
    flags = tuple(column in bools for column in range(1, 11))
    return Record(handle, "", int(record_type), parent, 1, next, tuple(values), flags)


def obj(handle: int, number: int, parent: int = 0, **params: int) -> Record:
    """A communication object of size 1; ``params`` as ``p15=...``."""
    columns = {4: number, 8: 1} | {int(k[1:]): v for k, v in params.items()}
    return rec(handle, T.COM_OBJECT, parent, params=columns)


class Probe:
    """A part that keeps the context and provides ``steps``."""

    def __init__(self, **steps: Step) -> None:
        self.steps = steps
        self.ctx: Context | None = None

    def __call__(self, ctx: Context) -> Mapping[str, Step]:
        self.ctx = ctx
        return self.steps
