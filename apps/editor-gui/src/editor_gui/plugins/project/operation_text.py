"""Labels shared by the operations queue and its panel."""

from editor_gui.plugins.project.strings import S
from xknxeditor.download.scope import DownloadScope


def scope_label(scope: DownloadScope | None) -> str:
    """The scope as the operations list shows it, e.g. "Parameters"."""
    match scope:
        case DownloadScope.PARTIAL:
            return S.SCOPE_PARTIAL
        case DownloadScope.PARAMETERS:
            return S.SCOPE_PARAMETERS
        case DownloadScope.GROUP_COMMUNICATION:
            return S.SCOPE_GROUP_COMMUNICATION
        case DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION:
            return f"{S.SCOPE_PARAMETERS}, {S.SCOPE_GROUP_COMMUNICATION}"
        case DownloadScope.APPLICATION:
            return S.SCOPE_APPLICATION
        case DownloadScope.UNLOAD:
            return S.SCOPE_UNLOAD
        case DownloadScope.UNLOAD_ALL:
            return S.SCOPE_UNLOAD_ALL
        case DownloadScope.INDIVIDUAL_ADDRESS:
            return S.SCOPE_INDIVIDUAL_ADDRESS
        case DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS:
            return S.SCOPE_OVERWRITE_INDIVIDUAL_ADDRESS
        case _:
            return S.SCOPE_FULL


def reset_presets() -> list[tuple[str, int]]:
    """(label, KNX A_Restart_Master_Reset erase code). Codes per the KNX Application Layer spec
    (verified: 2=FactoryReset, 7=FactoryResetWithoutIA, 3=ResetIA, 4=ResetAP, 5=ResetParam,
    6=ResetLinks, 1=ConfirmedRestart)."""
    return [
        (S.RESET_FACTORY, 2),
        (S.RESET_FACTORY_KEEP_IA, 7),
        (S.RESET_IA, 3),
        (S.RESET_AP, 4),
        (S.RESET_PARAM, 5),
        (S.RESET_LINKS, 6),
        (S.RESET_CONFIRMED_RESTART, 1),
    ]
