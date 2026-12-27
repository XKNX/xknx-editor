from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
    synthetic_application,
)
from xknxeditor.dali.profiles import GIRA_CLASSIC


def classic_application():
    return synthetic_application(
        {
            721: "0",
            722: "0",
            723: "0",
            737: "16777216",
            742: "0",
            746: "1",
            804: "",
            16100: "0",
            16101: "Group 16",
            16102: "1",
            16103: "173",
            16108: "173",
            16123: "0",
            16420: "89",
            16500: "0",
            32101: "Group 32",
            32123: "0",
            32102: "1",
            32103: "173",
            1601: "Scene",
            16602: "0",
            1641: "173",
            464: "Last gear",
            564: "0",
            664: "0",
        },
        profile=GIRA_CLASSIC,
        objects=True,
    )


def add_classic(project):
    node = project.add_device(
        "P-Classic", "HP-Classic", "Classic", classic_application()
    )
    return project.find_device_by_node_id(node)
