"""Core project domain: a SQLite-backed store mutated via a command/event log."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.proj.core.knxproj_import import import_knxproj

from xknxeditor.proj.core.compact import CompactCancelled, CompactChanged, CompactResult
from xknxeditor.proj.core.ets_export import (
    EtsAddResult,
    EtsDetection,
    EtsExportError,
    EtsInstall,
    EtsSignResult,
    detect_ets,
    detect_ets5,
    detect_local_ets,
    ets5_local_available,
    ets5_local_sign,
    ets_local_add,
    ets_local_available,
    ets_local_sign,
)
from xknxeditor.proj.core.event_store import EventStore
from xknxeditor.proj.core.ga_export import (
    GaExport,
    import_ga_export,
    is_ga_export,
    read_ga_export,
    write_ga_export,
)
from xknxeditor.proj.core.key_extract import (
    DLL_NAME,
    MYKNX_DLL_NAME,
    TRACE_DLL_NAME,
    KeyExtractionError,
    default_dll_path,
    default_myknx_dll_path,
    default_trace_dll_path,
    extract_converter_key,
    extract_oauth_credentials,
    extract_trace_key,
    extraction_backend,
)
from xknxeditor.proj.core.knxproj_export import (
    MASTER_MAX_AGE_SECONDS,
    ExportCancelled,
    ExportResult,
    export_knxproj,
    fetch_master_xml,
    master_cache_is_stale,
    master_cache_path,
    read_master_xml,
)
from xknxeditor.proj.core.knxproj_signing import (
    current_signing_key,
    reset_signing_key,
    set_signing_key,
    signing_key_is_placeholder,
)
from xknxeditor.proj.core.myknx_cert import (
    MyKnxError,
    MyKnxSession,
    fetch_myknx_products,
    myknx_certificate_signer,
    session_certificate_signer,
    session_products,
    sign_exported_knxproj,
)
from xknxeditor.proj.core.product_prune import (
    ProductPruneReport,
    prune_product_blob,
    prune_product_members,
)
from xknxeditor.proj.core.service import (
    AdditionalAddressError,
    AdditionalAddressInfo,
    GroupAddressInUseError,
    GroupAddressSecurityError,
    GroupMoveError,
    GroupMoveRefusal,
    IndividualAddressInUseError,
    NoFreeGroupAddressError,
    ProjectService,
    ReservedGroupAddressError,
)
from xknxeditor.proj.core.trace_crypto import (
    current_marker,
    decrypt_comment,
    encrypt_comment,
    is_encrypted,
    looks_encrypted,
    reset_trace_key,
    set_trace_key,
    trace_key_available,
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
    "EventStore",
    "ExportCancelled",
    "ExportResult",
    "GaExport",
    "GroupAddressInUseError",
    "GroupAddressSecurityError",
    "GroupMoveError",
    "GroupMoveRefusal",
    "IndividualAddressInUseError",
    "KeyExtractionError",
    "MyKnxError",
    "MyKnxSession",
    "NoFreeGroupAddressError",
    "ProductPruneReport",
    "ProjectService",
    "ReservedGroupAddressError",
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
    "ets5_local_available",
    "ets5_local_sign",
    "ets_local_add",
    "ets_local_available",
    "ets_local_sign",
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
    "read_ga_export",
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
    # The importer pulls in xknxproject, so it loads on first use instead of with the package.
    if name == "import_knxproj":
        from xknxeditor.proj.core.knxproj_import import import_knxproj

        globals()[name] = import_knxproj
        return import_knxproj
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
