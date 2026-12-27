from __future__ import annotations

from typing import Any

from xknxeditor.prod.vd.database import Database

MASTER = b"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/23">
  <MasterData>
    <DatapointTypes>
      <DatapointType Id="DPT-1" Number="1" SizeInBit="1">
        <DatapointSubtypes>
          <DatapointSubtype Id="DPST-1-1" Number="1" />
        </DatapointSubtypes>
      </DatapointType>
      <DatapointType Id="DPT-5" Number="5" SizeInBit="8" />
    </DatapointTypes>
    <MediumTypes><MediumType Id="MT-0" Number="0" Name="TP" /></MediumTypes>
    <MaskVersions>
      <MaskVersion Id="MV-0012" MaskVersion="18" ManagementModel="Bcu1" MediumTypeRefId="MT-0" />
      <MaskVersion Id="MV-0701" MaskVersion="1793" ManagementModel="BimM112" MediumTypeRefId="MT-0">
        <HawkConfigurationData><Features><Feature Name="FirstAppObjectIdx" Value="5" /></Features></HawkConfigurationData>
      </MaskVersion>
    </MaskVersions>
    <Manufacturers>
      <Manufacturer Id="M-0083" KnxManufacturerId="131" Name="Test" DefaultLanguage="en-US" />
    </Manufacturers>
  </MasterData>
</KNX>"""

Rows = list[dict[str, Any]]


def _db(tables: dict[str, Rows]) -> Database:
    db = Database((6 << 16) | 3)
    for name, rows in tables.items():
        columns: list[str] = []
        for r in rows:
            for c in r:
                if c.upper() not in columns:
                    columns.append(c.upper())
        table = db.add_table(name, columns)
        for r in rows:
            table.append({k.upper(): v for k, v in r.items()})
    return db


def _base() -> dict[str, Rows]:
    """A database with one device: catalog entry, hardware, program, virtual device."""
    return {
        "manufacturer": [{"MANUFACTURER_ID": 131, "MANUFACTURER_NAME": "Test"}],
        "functional_entity": [
            {
                "FUNCTIONAL_ENTITY_ID": 10,
                "MANUFACTURER_ID": 131,
                "FUNCTIONAL_ENTITY_NAME": "Lighting",
                "FUNCTIONAL_ENTITY_NUMB": "L 1",
                "FUNCTIONAL_ENTITY_DESCRIPTION": None,
                "FUN_FUNCTIONAL_ENTITY_ID": None,
            },
            {
                "FUNCTIONAL_ENTITY_ID": 11,
                "MANUFACTURER_ID": 131,
                "FUNCTIONAL_ENTITY_NAME": "Dimmers",
                "FUNCTIONAL_ENTITY_NUMB": "D",
                "FUNCTIONAL_ENTITY_DESCRIPTION": "dim",
                "FUN_FUNCTIONAL_ENTITY_ID": 10,
            },
        ],
        "hw_product": [
            {
                "PRODUCT_ID": 20,
                "MANUFACTURER_ID": 131,
                "PRODUCT_NAME": "Dimmer HW",
                "PRODUCT_VERSION_NUMBER": 2,
                "COMPONENT_ATTRIBUTES": 10,
                "BUS_CURRENT": 10,
                "PRODUCT_SERIAL_NUMBER": "D/1",
                "ORIGINAL_MANUFACTURER_ID": None,
                "PRODUCT_HANDLING": None,
            }
        ],
        "catalog_entry": [
            {
                "CATALOG_ENTRY_ID": 30,
                "PRODUCT_ID": 20,
                "MANUFACTURER_ID": 131,
                "ORDER_NUMBER": "D-1",
                "ENTRY_NAME": "Dimmer",
                "ENTRY_WIDTH_IN_MODULES": "2",
                "ENTRY_WIDTH_IN_MILLIMETERS": None,
                "DIN_FLAG": 1,
                "SERIES": "S1",
                "ENTRY_STATUS_CODE": 10,
                "REGISTRATION_DATE": "2010-05-04",
            }
        ],
        "application_program": [
            {
                "PROGRAM_ID": 40,
                "MASK_ID": 50,
                "PROGRAM_NAME": "Dimmer app",
                "PROGRAM_VERSION": "1.2",
                "LINKABLE": 0,
                "DEVICE_TYPE": 0x1234,
                "PEI_TYPE": 0,
                "ADDRESS_TAB_SIZE": 9,
                "ASSOCTAB_ADDRESS": 0x4100,
                "ASSOCTAB_SIZE": 5,
                "COMMSTAB_ADDRESS": 0x4200,
                "MANUFACTURER_ID": 131,
                "DYNAMIC_MANAGEMENT": 1,
                "PROGRAM_TYPE": 0,
                "PROGRAM_STYLE": 1,
            }
        ],
        "mask": [{"MASK_ID": 50, "MASK_VERSION": 0x701}],
        "product_to_program": [
            {
                "PROD2PROG_ID": 60,
                "PRODUCT_ID": 20,
                "PROGRAM_ID": 40,
                "PEI_PROGRAM_ID": None,
                "PROD2PROG_STATUS_CODE": 10,
                "REGISTRATION_NUMBER": 77,
                "REGISTRATION_YEAR": 110,
                "REGISTRATION_DATE": "2010-05-04",
            }
        ],
        "product_to_program_to_mt": [
            {"PROD2PROG2MT_ID": 61, "PROD2PROG_ID": 60, "MEDIUM_TYPE_NUMBER": 0}
        ],
        "virtual_device": [
            {
                "VIRTUAL_DEVICE_ID": 70,
                "CATALOG_ENTRY_ID": 30,
                "PROGRAM_ID": 40,
                "VIRTUAL_DEVICE_NAME": "Dimmer 1-fold",
                "VIRTUAL_DEVICE_DESCRIPTION": None,
                "FUNCTIONAL_ENTITY_ID": 11,
                "PEI_PROGRAM_ID": None,
                "VIRTUAL_DEVICE_NUMBER": 1,
            }
        ],
        "ete_language": [
            {"LANGUAGE_ID": 1031, "LANGUAGE_NAME": "German", "DATABASE_LANGUAGE": 0},
            {"LANGUAGE_ID": 1033, "LANGUAGE_NAME": "English", "DATABASE_LANGUAGE": 1},
        ],
        "text_attribute": [
            _text(1, 1031, 30, 10, "Beleuchtung"),
            _text(2, 1033, 30, 10, "Lighting EN"),
            _text(3, 1031, 30, 11, "Dimmer"),
            _text(4, 1033, 1, 30, "Dimmer EN"),
            _text(5, 1031, 3, 30, "Serie"),
            _text(6, 1031, 80, 40, "Dimmer Applikation"),
            _text(7, 1033, 41, 70, None),
        ],
    }


def _text(
    ident: int, lcid: int, column: int, entity: int, text: str | None
) -> dict[str, Any]:
    return {
        "TEXT_ATTRIBUTE_ID": ident,
        "LANGUAGE_ID": lcid,
        "COLUMN_ID": column,
        "ENTITY_ID": entity,
        "TEXT_ATTRIBUTE_TEXT": text,
    }
