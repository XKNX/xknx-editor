from __future__ import annotations

from types import SimpleNamespace

_ADDR = "AS-4000"


def _application(
    mask: str, *, dynamic: bool = True, association_address: int = 0x41FF
) -> SimpleNamespace:
    association_id = "AS-41FF" if association_address == 0x41FF else "AS-4200"
    return SimpleNamespace(
        manufacturer_id="M-000C",
        load_procedures=None,
        program=SimpleNamespace(
            mask_version=mask,
            dynamic_table_management=dynamic,
            pei_type=0,
            application_number=0x4806,
            application_version=0x11,
            module_defs=None,
            is_secure_enabled=False,
            static=SimpleNamespace(
                script=None,
                options=None,
                code=SimpleNamespace(
                    absolute_segment=[
                        SimpleNamespace(id=_ADDR, address=0x4000, size=511),
                        SimpleNamespace(
                            id=association_id,
                            address=association_address,
                            size=511,
                        ),
                    ],
                    relative_segment=[],
                ),
                parameter_types=None,
                parameters=None,
                parameter_refs=None,
                messages=None,
                com_object_table=None,
                com_object_refs=None,
                parameter_calculations=None,
                parameter_validations=None,
                allocators=None,
                address_table=SimpleNamespace(
                    code_segment=_ADDR, offset=0, max_entries=254
                ),
                association_table=SimpleNamespace(
                    code_segment=association_id, offset=0, max_entries=255
                ),
            ),
        ),
    )
