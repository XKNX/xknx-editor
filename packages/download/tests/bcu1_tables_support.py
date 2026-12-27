from __future__ import annotations

from types import SimpleNamespace

from xknxeditor.namespaces.intermediate.com_object_priority_t import ComObjectPriority
from xknxeditor.namespaces.intermediate.enable_t import Enable
from xknxeditor.prod.parser_v2.ui.com_object import UiComObject

_SEGMENT = "AS-0100"
_BASE = 0x0100


def _com_object(
    number: int,
    *,
    read: bool,
    write: bool,
    transmit: bool,
    update: bool,
    read_on_init: bool = False,
) -> UiComObject:
    return UiComObject(
        ref_id=f"O-{number}_R",
        name=str(number),
        function_text="",
        number=number,
        dpt_codes=(),
        object_size="1 Bit",
        priority="Low",
        communication=True,
        read=read,
        write=write,
        transmit=transmit,
        update=update,
        read_on_init=read_on_init,
        read_locked=False,
        write_locked=False,
        transmit_locked=False,
        update_locked=False,
        read_on_init_locked=False,
    )


class _UI:
    def __init__(self, nodes: list[UiComObject]) -> None:
        self._nodes = nodes

    def ui(self) -> list[UiComObject]:
        return self._nodes

    def instantiated_com_object_ref_ids(self) -> set[str]:
        return {node.ref_id for node in self._nodes}


def _static_object(
    number: int,
    *,
    communication: bool = False,
    read: bool = False,
    write: bool = False,
    priority: ComObjectPriority = ComObjectPriority.LOW,
) -> SimpleNamespace:
    """A group object of the application's static table, with its own flags."""

    def flag(enabled: bool) -> Enable:
        return Enable.ENABLED if enabled else Enable.DISABLED

    return SimpleNamespace(
        id=f"O-{number}",
        number=number,
        priority=priority,
        communication_flag=flag(communication),
        read_flag=flag(read),
        write_flag=flag(write),
        transmit_flag=Enable.DISABLED,
        update_flag=Enable.DISABLED,
        read_on_init_flag=Enable.DISABLED,
    )


def _application(
    mask: str,
    *,
    dynamic: bool = False,
    association_offset: int = 59,
    application_id: str = "M-00FA_A-0001-01-0000",
    easy: bool = False,
    controls: list[object] | None = None,
) -> SimpleNamespace:
    objects = [_static_object(number) for number in range(3)]
    refs = [
        SimpleNamespace(id=f"O-{number}_R", ref_id=f"O-{number}") for number in range(3)
    ]

    def table(offset: int, max_entries: int = 17) -> SimpleNamespace:
        return SimpleNamespace(
            code_segment=_SEGMENT, offset=offset, max_entries=max_entries
        )

    return SimpleNamespace(
        load_procedures=SimpleNamespace(
            load_procedure=[SimpleNamespace(choice=controls or [])]
        ),
        program=SimpleNamespace(
            id=application_id,
            mask_version=mask,
            dynamic_table_management=dynamic,
            module_defs=None,
            static=SimpleNamespace(
                script=None,
                extension=None,
                options=SimpleNamespace(
                    easy_ctrl_mode_mode_style_empty_group_com_tables=easy
                ),
                code=SimpleNamespace(
                    absolute_segment=[
                        SimpleNamespace(
                            id=_SEGMENT,
                            address=_BASE,
                            size=256,
                            data=_seed(),
                            mask=None,
                            user_memory=False,
                        )
                    ],
                    relative_segment=[],
                ),
                parameter_types=None,
                parameters=None,
                parameter_refs=None,
                messages=None,
                com_object_table=SimpleNamespace(
                    com_object=objects, code_segment=_SEGMENT, offset=94
                ),
                com_object_refs=SimpleNamespace(com_object_ref=refs),
                parameter_calculations=None,
                parameter_validations=None,
                allocators=None,
                address_table=table(22, 0 if dynamic else 17),
                association_table=table(association_offset),
            ),
        ),
    )


def _seed() -> bytes:
    seed = bytearray(b"\xa5" * 256)
    # Application id and table pointers, as the manufacturer image carries them.
    seed[4:13] = bytes.fromhex("01540b01fe13000000")
    seed[0x0D] = 0xFF
    seed[0x0E:0x16] = bytes.fromhex("e063e83b5ea0c388")
    seed[94:104] = bytes.fromhex("09ced89700d49700d98f")
    return bytes(seed)
