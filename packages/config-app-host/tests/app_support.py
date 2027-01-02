import zipfile
from pathlib import Path

APP = "M-00FA_A-0001-01-0000"


def app_file(path: Path, version: str, app_id: str, oem: str = "") -> Path:
    with zipfile.ZipFile(path, "w") as file:
        file.writestr(
            "AddInManifest.xml",
            f'<Knxapp AppId="{app_id}" Version="{version}"><DeviceConfiguration><ApplicationProgram Id="{APP}{oem}"/></DeviceConfiguration></Knxapp>',
        )
    return path
