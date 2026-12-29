from pathlib import Path

from editor_gui.plugins.project.ui.group_address_import import GroupAddressImportDialog
from xknxeditor.app.plugins.project.service import ProjectService


def import_dialog(project: ProjectService) -> GroupAddressImportDialog:
    return GroupAddressImportDialog(
        project.import_group_addresses, project.import_group_addresses_again
    )


def _import(project: ProjectService, path: Path) -> str:
    """The text of the result dialog after ``path`` was chosen."""
    dialog = import_dialog(project)
    dialog.import_file(path)
    return dialog.message
