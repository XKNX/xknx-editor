"""Project views of retained panel memory and its qualified inverse mappings."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from xknxeditor.download.tables import object_size_name
from xknxeditor.recover.native import NativeReadResult
from xknxeditor.recover.read_config import RawGroupCommunication
from xknxeditor.recover.tables_decode import (
    DecodedGroupObject,
    DecodedLink,
    decode_flag_byte,
)
from xknxeditor.vendor.rcp.model import (
    Channel,
    CommunicationObject,
    Function,
    Link,
    ObjectFlags,
    Panel,
    Setting,
)
from xknxeditor.vendor.rcp.recovery import MemoryReader, read_device_image, recover
from xknxeditor.vendor.rcp.recovery_snapshot import Snapshot
from xknxeditor.vendor.rcp.tables import recover_tables

if TYPE_CHECKING:
    from xknxeditor.vendor.rcp.pdb.model import Database


async def read(programmer: MemoryReader, application_id: str) -> NativeReadResult:
    image = await read_device_image(programmer)
    tables = recover_tables(image.tables)
    communication = RawGroupCommunication(
        None,
        [a.number for a in tables.addresses],
        [
            DecodedLink(a.address, a.object_index, a.first_for_object)
            for a in tables.associations
            if not a.internal
        ],
        {
            i: DecodedGroupObject(
                i, *decode_flag_byte(obj.flags), obj.type, object_size_name(obj.type)
            )
            for i, obj in enumerate(tables.objects)
        },
    )
    from xknxeditor.app.plugins.project.messages import S

    return NativeReadResult(
        Snapshot(application_id, image),
        communication,
        (S.RCP_RECOVERY_READ_ONLY,),
        Snapshot(application_id, image).write(),
    )


def panel(
    snapshot: Snapshot, database: Database | None = None, encoding: str | None = None
) -> Panel:
    from xknxeditor.app.plugins.project.messages import S

    tables = recover_tables(snapshot.image.tables)
    objects = tuple(
        CommunicationObject(
            i + 1,
            f"slot:{i}",
            str(i + 1),
            0,
            ObjectFlags(*decode_flag_byte(obj.flags)[1:]),
            tuple(
                Link(a.address, "", a.first_for_object, a.internal)
                for a in tables.associations
                if a.object_index == i
            ),
            object_size_name(obj.type),
        )
        for i, obj in enumerate(tables.objects)
    )
    channels = (
        Channel(
            "observed-objects",
            S.EDITOR_TAB_GROUP_OBJECTS,
            "",
            "",
            "",
            True,
            objects=objects,
        ),
    )
    if database is not None:
        recovered = recover(snapshot.image, database, encoding=encoding)
        channels += tuple(
            Channel(
                f"function:{item.function.index}",
                f"{item.function.index + 1}: {item.function.code}",
                "",
                item.candidates[0] if len(item.candidates) == 1 else "",
                "",
                True,
                settings=tuple(
                    Setting(
                        p.key,
                        p.key.rsplit("+", 1)[-1],
                        str(p.value.value),
                        p.value.value,
                    )
                    for p in item.parameters
                ),
            )
            for item in recovered.functions
        )
    return Panel(
        (Function("observed", S.OPERATION_RECOVER, channels),),
        {a.number: "" for a in tables.addresses},
    )


def report(
    snapshot: Snapshot, database: Database, encoding: str | None = None
) -> dict[str, Any]:
    """Return stored evidence and inverse limitations without editable project defaults;
    ``encoding`` is the code page of the panel's texts, None for UTF-8."""
    result = asdict(recover(snapshot.image, database, encoding=encoding))
    for function in result["functions"]:
        function["function"]["data"] = function["function"]["data"].hex()
        for parameter in function["parameters"]:
            parameter["value"]["stored"] = parameter["value"]["stored"].hex()
    return {"application_id": snapshot.application_id, **result}
