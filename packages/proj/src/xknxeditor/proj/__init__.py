"""xknxeditor-proj: an editable KNX project backed by one relational SQLite file.

Each project is a single on-disk database. All edits run through the command-based
:class:`~xknxeditor.proj.core.service.ProjectService`, which logs every command to an ``events``
table so undo/redo works. Topology and group-address models (:mod:`xknxeditor.proj.models`) are
the package's own, a slice of the KNX IR rather than the IR. See :mod:`xknxeditor.proj.core`.

Ref-only by design: a device keeps a ``product_ref_id`` and ``hardware2program_ref_id`` but nothing
here touches the catalog to resolve the application. The caller (the GUI, which holds the catalog)
expands it and hands the parameters and com-object refs to :meth:`ProjectService.add_device`.
"""

__version__ = "0.1.0"

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.proj.core.knxproj_import import import_knxproj
    from xknxeditor.proj.core.project_model import build_project_model

from xknxeditor.proj.core import (
    DLL_NAME,
    MASTER_MAX_AGE_SECONDS,
    MYKNX_DLL_NAME,
    TRACE_DLL_NAME,
    AdditionalAddressError,
    AdditionalAddressInfo,
    CompactCancelled,
    CompactChanged,
    CompactResult,
    EtsAddResult,
    EtsDetection,
    EtsExportError,
    EtsInstall,
    EtsSignResult,
    ExportCancelled,
    ExportResult,
    GroupAddressInUseError,
    GroupAddressSecurityError,
    GroupMoveError,
    GroupMoveRefusal,
    IndividualAddressInUseError,
    KeyExtractionError,
    MyKnxError,
    MyKnxSession,
    NoFreeGroupAddressError,
    ProductPruneReport,
    ProjectService,
    ReservedGroupAddressError,
    current_marker,
    current_signing_key,
    decrypt_comment,
    default_dll_path,
    default_myknx_dll_path,
    default_trace_dll_path,
    detect_ets,
    detect_ets5,
    detect_local_ets,
    encrypt_comment,
    ets5_local_available,
    ets5_local_sign,
    ets_local_add,
    ets_local_available,
    ets_local_sign,
    export_knxproj,
    extract_converter_key,
    extract_oauth_credentials,
    extract_trace_key,
    extraction_backend,
    fetch_master_xml,
    fetch_myknx_products,
    import_ga_export,
    is_encrypted,
    is_ga_export,
    looks_encrypted,
    master_cache_is_stale,
    master_cache_path,
    myknx_certificate_signer,
    prune_product_blob,
    prune_product_members,
    read_master_xml,
    reset_signing_key,
    reset_trace_key,
    session_certificate_signer,
    session_products,
    set_signing_key,
    set_trace_key,
    sign_exported_knxproj,
    signing_key_is_placeholder,
    trace_key_available,
    write_ga_export,
)
from xknxeditor.proj.core.export_inputs import ExportInputs, evaluate_export_inputs
from xknxeditor.proj.core.project_secrets import (
    InvalidProjectPassword,
    ProjectPasswordRequired,
)
from xknxeditor.proj.db import (
    NewerProject,
    ProjectStorageError,
    ProjectUnreachableError,
    ProjectWriteError,
    WriteProblem,
    ensure_sqlite_writable,
)

__all__ = [
    "DLL_NAME",
    "MASTER_MAX_AGE_SECONDS",
    "MYKNX_DLL_NAME",
    "TRACE_DLL_NAME",
    "AdditionalAddressError",
    "AdditionalAddressInfo",
    "CompactCancelled",
    "CompactChanged",
    "CompactResult",
    "EtsAddResult",
    "EtsDetection",
    "EtsExportError",
    "EtsInstall",
    "EtsSignResult",
    "ExportCancelled",
    "ExportInputs",
    "ExportResult",
    "GroupAddressInUseError",
    "GroupAddressSecurityError",
    "GroupMoveError",
    "GroupMoveRefusal",
    "IndividualAddressInUseError",
    "InvalidProjectPassword",
    "KeyExtractionError",
    "MyKnxError",
    "MyKnxSession",
    "NewerProject",
    "NoFreeGroupAddressError",
    "ProductPruneReport",
    "ProjectPasswordRequired",
    "ProjectService",
    "ProjectStorageError",
    "ProjectUnreachableError",
    "ProjectWriteError",
    "ReservedGroupAddressError",
    "WriteProblem",
    "build_project_model",
    "current_marker",
    "current_signing_key",
    "decrypt_comment",
    "default_dll_path",
    "default_myknx_dll_path",
    "default_trace_dll_path",
    "detect_ets",
    "detect_ets5",
    "detect_local_ets",
    "encrypt_comment",
    "ensure_sqlite_writable",
    "ets5_local_available",
    "ets5_local_sign",
    "ets_local_add",
    "ets_local_available",
    "ets_local_sign",
    "evaluate_export_inputs",
    "export_knxproj",
    "extract_converter_key",
    "extract_oauth_credentials",
    "extract_trace_key",
    "extraction_backend",
    "fetch_master_xml",
    "fetch_myknx_products",
    "import_ga_export",
    "import_knxproj",
    "is_encrypted",
    "is_ga_export",
    "looks_encrypted",
    "master_cache_is_stale",
    "master_cache_path",
    "myknx_certificate_signer",
    "prune_product_blob",
    "prune_product_members",
    "read_master_xml",
    "reset_signing_key",
    "reset_trace_key",
    "session_certificate_signer",
    "session_products",
    "set_signing_key",
    "set_trace_key",
    "sign_exported_knxproj",
    "signing_key_is_placeholder",
    "trace_key_available",
    "write_ga_export",
]


def __getattr__(name: str) -> object:
    # Same as xknxeditor.proj.core: the importer pulls in xknxproject and loads on first use.
    if name == "import_knxproj":
        from xknxeditor.proj.core.knxproj_import import import_knxproj

        globals()[name] = import_knxproj
        return import_knxproj
    if name == "build_project_model":
        from xknxeditor.proj.core.project_model import build_project_model

        globals()[name] = build_project_model
        return build_project_model
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
