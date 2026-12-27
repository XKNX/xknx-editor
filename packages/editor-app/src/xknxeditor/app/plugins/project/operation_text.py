"""Labels shared by the operations queue and its panel."""

from xknxeditor.app.plugins.project.abb_ibus.strings import S as IBUS
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.download.scope import DownloadScope

# The erase code of a Master Reset that only restarts the device and erases nothing.
CONFIRMED_RESTART = 1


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
        (S.RESET_CONFIRMED_RESTART, CONFIRMED_RESTART),
    ]


# The bus operations the queue has no entry for, by kind (see ConnectionService.begin_operation).
def _bus_operation_names() -> dict[str, str]:
    return {
        "test": S.BTN_EVAL_DEVICE,
        "restart": S.BTN_RESTART_DEVICE,
        "programming_mode_on": S.BTN_PROGRAMMING_LED_ON,
        "programming_mode_off": S.BTN_PROGRAMMING_LED_OFF,
        "reset": S.RESET_POPUP_TITLE,
        "dali": S.EDITOR_TAB_DALI,
        "gira_dali": S.EDITOR_TAB_GIRA_DALI,
        "siemens_dali": S.EDITOR_TAB_SIEMENS_DALI,
        "abb_ibus": IBUS.TAB,
        "siemens_dca": S.PLUGIN_PARAMS_PROGRAM_DCA,
        "read_memory": S.MEMORY_READ,
        "read_plugin_memory": S.MEMORY_READ,
        "recover": S.OPERATION_RECOVER,
        "scan_progmode": S.OPERATION_PROGRAMMING_MODE,
    }


# Addresses that only name a step of an operation, not where it runs.
_STEPS = frozenset({"broadcast", "read-back", "verify"})


def bus_operation_text(kind: str, address: str) -> str:
    """A running bus operation as the Operations panel and the status bar name it: what it does
    and where ("Recover Project from Bus 1.0.1..1.0.20")."""
    name = _bus_operation_names().get(kind, kind)
    return f"{name} {address}".strip() if address not in _STEPS else name


def operation_text(item: QueueItem) -> str:
    """What an operation of the queue does, as its entry names it ("Download (Parameters)")."""
    if item.bus_operation is not None:
        return bus_operation_text(*item.bus_operation)
    if item.script is not None:
        return S.SCRIPT_OPERATION
    if item.action is not None:
        return item.action.text
    if item.device_info is not None:
        return S.DEVICE_INFO_GROUPS if item.device_info else S.DEVICE_INFO
    if item.test:
        return f"{S.BTN_EVAL_DEVICE} ({scope_label(item.scope)})"
    if item.scope is DownloadScope.INDIVIDUAL_ADDRESS and item.serial_number:
        return f"{S.OPERATION_DOWNLOAD} ({S.SCOPE_INDIVIDUAL_ADDRESS_SERIAL})"
    return f"{S.OPERATION_DOWNLOAD} ({scope_label(item.scope)})"


def not_done(item: QueueItem, error: str = "") -> str:
    """Why an ended operation did not do what was asked, "" when it did. ``error`` is what the
    device answered; one refused before (Block Bus Writes, no connection) has only the queue's
    reason."""
    if item.state is OperationState.CANCELED:
        return item.message or S.OPERATION_CANCELED
    if item.state is OperationState.FAILED:
        return error or item.message or S.OPERATION_FAILED
    return error


def state_text(item: QueueItem, connecting: bool = False) -> str:
    """How far an operation of the queue is, as its entry shows it ("Waiting", "Downloading" …);
    ``connecting`` while it waits for the connection opened for it."""
    match item.state:
        case OperationState.WAITING:
            return S.OPERATION_WAITING
        case OperationState.RUNNING:
            if item.canceled_by_user:
                return S.SCRIPT_CANCELING
            if connecting:
                return S.OPERATION_CONNECTING
            if item.device_info is not None or item.test:
                return S.OPERATION_READING
            if item.action is not None:
                return S.OPERATION_RUNNING
            if item.script is None:
                if item.waiting_for_button:
                    return S.OPERATION_PRESS_PROGRAMMING_BUTTON
                if (
                    item.full_download_question is not None
                    or item.serial_number_question is not None
                ):
                    return S.OPERATION_CONFIRM
                return S.OPERATION_DOWNLOADING
            return S.SCRIPT_CANCELING if item.script.canceled else S.SCRIPT_RUNNING
        case OperationState.FINISHED:
            return (
                S.OPERATION_NOT_CONFIRMED if item.unconfirmed else S.OPERATION_FINISHED
            )
        case OperationState.CANCELED:
            return S.OPERATION_CANCELED
        case OperationState.FAILED:
            return S.OPERATION_FAILED
