from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.namespaces.intermediate.hawk_configuration_data_t import (
    HawkConfigurationData,
)
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.master_data_t import MasterData
from xknxeditor.prod import Application

MAPPING = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}


def mask_fixture() -> tuple[Application, MasterData]:
    configuration = XmlParser().from_path(
        Path(__file__).parent / "fixtures/systemb_master.xml", HawkConfigurationData
    )
    mask = SimpleNamespace(id="MV-07B0", hawk_configuration_data=[configuration])
    master = cast(
        "MasterData",
        SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask])),
    )
    application = cast(
        "Application",
        SimpleNamespace(
            manufacturer_id="M-00FA",
            load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
            load_procedures=None,
            program=SimpleNamespace(
                mask_version="MV-07B0",
                application_number=0x0200,
                application_version=0x10,
            ),
        ),
    )
    return application, master
