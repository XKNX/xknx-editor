from io import BytesIO
from zipfile import ZipFile


def without_attached_app(project):
    row = project._svc.project(project._pid)
    output = BytesIO()
    with (
        ZipFile(BytesIO(row.imported_project_files)) as source,
        ZipFile(output, "w") as target,
    ):
        raw = source.read("UserFiles/M0083-A0041.etsapp")
        for name in source.namelist():
            if not name.endswith("M0083-A0041.etsapp"):
                target.writestr(name, source.read(name))
    row.imported_project_files = output.getvalue()
    project._svc._state(project._pid).session.commit()
    project._bump(structural=False)
    return raw
