"""Export a project SQLite document to a ``.knxproj`` archive.

This is a *simple* export: it writes the project structure (topology, devices with their
com-object → group-address links, the group-address tree, and the locations tree of spaces with
their device/function assignments) plus project metadata, in the .knxproj project XML shape so it
round-trips back through :func:`import_knxproj`.

The target schema is selectable: ``schema="20"`` (the default, ``project/20``), ``"23"``
(current ``project/23``), ``"22"`` (older ``project/22``) or ``"14"`` (``project/14``). They share this
subset's element shape; only the XML namespace, the tool identity (``CreatedBy``/``ToolVersion``)
and the master-data source URL differ, so the same builder emits any of them by swapping the
namespace.

Manufacturer/application data (Hardware/Catalog/application program XMLs) is **not** read from a
catalog here — this package is catalog-free. Callers that have the catalog can pass those raw
archive members via ``extra_files`` (and a merged ``knx_master.xml`` via ``master_xml``) so the
resulting archive is self-contained and applications resolve.

Signature state of the exported archive:

- The **project folder** ``{pid}.signature`` is generated with a valid signature (see
  :mod:`knxproj_signing`); manufacturer ``M-XXXX.signature`` files, when needed, come from the
  catalog via ``extra_files``. The project **certificate** (``{pid}.certificate``, the licensing
  proof for projects above the free device limit) is server-signed and bound to the folder
  signature: pass a ``certificate_signer`` (e.g. :func:`myknx_cert.myknx_certificate_signer`) to
  request and embed it during export, or pass an existing one through via ``extra_files``.
- The **MasterData signature** in ``knx_master.xml`` is *not* generated here (``Signature=""``);
  its signing key is not part of this project. A fully signed archive can be built by reusing a
  signed ``knx_master.xml`` from an existing project via :func:`read_master_xml` (the signature
  covers the master content, not the project folders, so it stays valid) or by fetching the
  current signed master with :func:`fetch_master_xml`.

Known round-trip limitations. These are detected at import (see :mod:`..core.import_notes`),
persisted on the project and echoed in :class:`ExportResult.import_notes` so the user is told what a
round-trip merges or drops:

- **Multiple installations**: the importer builds exactly one :class:`~..models.Installation`.
  xknxproject flattens every ``<Installation>/Topology`` into one areas list, discarding the
  installation boundary, so true per-installation separation is unrecoverable. Import merges the
  topology by address (no duplicate rows); a line that would collide is dropped and counted.
  Installations in files of their own (``1.xml``, …) are not read at all.
- **Newer schema than the editor knows**: the project is read as far as it is understood, its
  product data not at all.
- **Unassigned devices** (``<Topology>/<UnassignedDevices>``): the devices the editor has on no
  line are written there; those of an imported project are kept verbatim (not editable).
- **IP interface/routing device config** and **``Function`` ``@Number``/``@Implements``**: rarely set
  outside specialised projects; not modelled.
- **Multi-segment lines in a project/14+20 export**: import now keeps one
  :class:`~..models.Segment` per raw ``<Segment>`` (project/22+23), so each segment's own
  ``DomainAddress`` and device membership survive a project/22+23 round-trip. But project/14+20 is
  line-level (no ``<Segment>`` element), so a project/14+20 *export* of a multi-segment line
  necessarily merges it back to the line — a schema limitation, reported at import.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path
from typing import NamedTuple
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only, object_session, selectinload

from xknxeditor.namespaces import current_element_names
from xknxeditor.namespaces.xml_text import clean_xml_text
from xknxeditor.proj.core import import_notes
from xknxeditor.proj.core._dll_signer import sign_member_map
from xknxeditor.proj.core.acknowledgements import exported_acknowledgements
from xknxeditor.proj.core.compact import device_products, used_product_ids
from xknxeditor.proj.core.control_characters import (
    CleanedText,
    UnwritableText,
    check_secrets,
    log_cleaned,
    unwritable_values,
    xml_bytes,
)
from xknxeditor.proj.core.damaged_files import imported_members
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.file_references import (
    FILE_IDS_SINCE,
    current_file_references,
)
from xknxeditor.proj.core.function_roles import function_roles
from xknxeditor.proj.core.ga_security import exports_key, secured_group_addresses
from xknxeditor.proj.core.import_notes import ImportLoss
from xknxeditor.proj.core.knxproj_protect import protect_project_folder
from xknxeditor.proj.core.knxproj_signing import (
    SignatureAudit,
    audit_and_sign_folders,
    nls_directory_signature,
    signing_key_is_placeholder,
)
from xknxeditor.proj.core.manufacturer_xml import (
    DeviceProduct,
    combine_product_members,
    merge_members,
    missing_product_devices,
    referenced_applications,
)
from xknxeditor.proj.core.member_names import safe_members
from xknxeditor.proj.core.missing_products import MissingProduct, missing_products
from xknxeditor.proj.core.packed_members import (
    PackedMember,
    PackedMembers,
    held,
    pack,
    size_of,
    write_packed,
)
from xknxeditor.proj.core.product_data import stored_members
from xknxeditor.proj.core.product_prune import (
    ProductPruneReport,
    prune_product_members,
)
from xknxeditor.proj.core.project_secrets import (
    CONFIG_SECRET_ATTRIBUTES,
    InvalidProjectPassword,
    ProjectCipher,
    ProjectPasswordRequired,
)
from xknxeditor.proj.core.repeat_index_cache import repeat_index_cache
from xknxeditor.proj.core.schema_attributes import (
    DEVICE,
    INSTALLATION,
    LOADED_IMAGE,
    PROJECT_INFORMATION,
    known,
)
from xknxeditor.proj.core.text_limits import LongText, long_texts
from xknxeditor.proj.core.whole_file import whole_file
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import (
    UNDEFINED_STATUS,
    Area,
    ComObject,
    ComObjectLink,
    Device,
    Function,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    ModuleInstance,
    Parameter,
    Project,
    Space,
    Trade,
    installation_hints,
)
from xknxeditor.proj.models import Event as EventModel
from xknxeditor.proj.space_usage import master_data_usage

logger = logging.getLogger(__name__)

# The project schemas whose lines have segments.
_SEGMENT_SCHEMAS = frozenset({"22", "23"})
# How many of the names that are too long the message of an export has.
_LONG_TEXTS_SHOWN = 5

# A certificate signer turns the freshly computed folder signature into a project certificate.
# Args: (pid, folder_signature_b64_bytes, project_name); returns the ``{pid}.certificate`` bytes,
# or None to skip embedding a certificate. ``folder_signature_b64_bytes`` is the raw content of the
# ``{pid}.signature`` file (base64, no BOM) that the certificate cryptographically binds to.
# The concrete MyKnx implementation lives in :mod:`myknx_cert` (kept out of this module so the
# export itself performs no network I/O unless a signer is passed in).
CertificateSigner = Callable[[str, bytes, str], bytes | None]
CatalogExportSources = Callable[
    [list[DeviceProduct], list[DeviceProduct] | None],
    tuple[Mapping[str, bytes], bytes | None, bool],
]


def _project_info(
    project_guid: str, project_name: str, password_protected: bool = False
) -> bytes:
    """Return the top-level ``{pid}.info`` member.

    Archives store two-space-indented JSON with CRLF line endings and no trailing
    newline, e.g.::

        {
          "ProjectGuid": "f674776d-715f-4249-ab60-6e954f96f54d",
          "ProjectName": "Trezzo - Zivolo",
          "IsPasswordProtected": false
        }
    """
    body = json.dumps(
        {
            "ProjectGuid": project_guid,
            "ProjectName": project_name,
            "IsPasswordProtected": password_protected,
        },
        indent=2,
    )
    return body.replace("\n", "\r\n").encode("utf-8")


def validation_record(certificate: bytes, folder_signature: bytes) -> bytes:
    """Return the top-level ``.validation`` member.

    Layout verified byte-for-byte against a reference archive: the certificate inlined after
    ``certificate:``, a blank line, the folder signature after ``signature:``, then the two
    outcome lines. CRLF throughout; the certificate block already ends in one CRLF, so two more
    produce the required blank line.
    """
    cert = certificate.replace(b"\r\n", b"\n").replace(b"\r", b"\n").rstrip(b"\n")
    cert = cert.replace(b"\n", b"\r\n")
    signature = folder_signature.removeprefix(b"\xef\xbb\xbf").strip()
    return (
        b"certificate:"
        + cert
        + b"\r\n\r\n\r\n"
        + b"signature:"
        + signature
        + b"\r\ncertificate.IsValid:True"
        + b"\r\nvalidation succeeded:True\r\n"
    )


@dataclass
class ExportResult:
    """What :func:`export_knxproj` produced.

    ``schema``: the project schema actually written (may differ from the requested one; see
    :func:`export_knxproj`). ``unverifiable_folders``: folders that had no signature and got a
    best-effort one we cannot verify offline, because the order of their files depends on
    characters outside the embedded sort table; ``unverifiable_files``: the archive paths of their
    files with such characters. The importer may reject the file then. ``missing_references``:
    application-program or hardware-to-program ids the installation references that are absent from
    the bundled manufacturer data - the importer looks these up in a dictionary and aborts
    with "The given key was not present in the dictionary" when one is missing. The caller should
    surface both to the user. Both empty on a normal, self-contained export. ``missing_products``:
    the devices whose product the bundled data lacks, e.g. a color the catalog has no file of; the
    program can be there all the same. ``import_notes``: the
    lossy-import notes carried on the project (see core.import_notes), echoed so the caller can
    remind the user what a round-trip already merged or dropped. Empty for a lossless import.

    The remaining fields describe the archive just written, for a success summary: ``file_size``
    (bytes on disk), ``device_count``/``building_count``/``group_address_count`` (project contents),
    ``manufacturer_count`` (``M-`` folders bundled), ``signed`` (the project folder carries a
    signature that can be verified; false when it is one of ``unverifiable_folders``),
    ``placeholder_key`` (no signing key was set, so the signatures were made with the built-in
    placeholder and ETS rejects the archive) and ``certificate`` (a MyKnx project certificate was
    embedded). ``project_name`` is the exported ProjectInformation name and ``master_version``
    the KNX master-data version written. ``area_count``/``line_count`` describe the topology,
    ``com_object_link_count`` the group-object links written, ``floor_count``/``room_count`` the
    location spaces below buildings, and ``function_count`` the building functions.
    ``product_prune`` reports the product data left out by ``remove_unused_products``. ``cleaned_texts`` are the texts
    written without the characters XML cannot hold (see :mod:`control_characters`). ``long_texts``
    are the names longer than the project schema allows; they are written as they are.
    """

    schema: str
    unverifiable_folders: list[str] = field(default_factory=list[str])
    unverifiable_files: list[str] = field(default_factory=list[str])
    missing_references: list[str] = field(default_factory=list[str])
    missing_products: list[MissingProduct] = field(default_factory=list[MissingProduct])
    # Manufacturer product refs whose data is only available at a schema NEWER than the export
    # target (e.g. an ETS6/project-23 product in an ETS5/project-20 export). The target ETS cannot
    # read them and rejects the whole archive, so they are reported for the user to resolve.
    schema_incompatible_products: list[str] = field(default_factory=list[str])
    import_notes: list[ImportLoss] = field(default_factory=list[ImportLoss])
    file_size: int = 0
    device_count: int = 0
    building_count: int = 0
    group_address_count: int = 0
    manufacturer_count: int = 0
    signed: bool = False
    placeholder_key: bool = False
    certificate: bool = False
    project_name: str = ""
    master_version: int = 0
    area_count: int = 0
    line_count: int = 0
    com_object_link_count: int = 0
    floor_count: int = 0
    room_count: int = 0
    function_count: int = 0
    product_prune: ProductPruneReport | None = None
    long_texts: list[LongText] = field(default_factory=list[LongText])
    cleaned_texts: list[CleanedText] = field(default_factory=list[CleanedText])

    device_ids: dict[int, str] = field(default_factory=dict[int, str])
    group_address_ids: dict[int, str] = field(default_factory=dict[int, str])

    def __str__(
        self,
    ) -> str:  # keep backwards-compatible with callers that used the schema string
        return self.schema


def _audit_xml_refs(
    documents: Iterable[bytes], members: Mapping[str, bytes]
) -> list[str]:
    """Return references in ``documents`` that point outside ``members``.

    Mirrors the two dictionaries the importer builds: every
    application-program id (``M-XXXX_A-...``) an instance ref names must have its program XML in the
    bundle, and every ``Hardware2ProgramRefId`` must be declared in that manufacturer's
    ``Hardware.xml``. A miss is what makes the importer abort with "The given key was not present in
    the dictionary", so we flag it here instead of letting the import fail opaquely.
    """
    missing: set[str] = set()
    programs: dict[str, set[str]] = {}
    for data in documents:
        text = data.decode("utf-8", "replace")
        for value in re.findall(r'="([^"]+)"', text):
            parts = value.split("_")
            if (
                len(parts) >= 2
                and parts[0].startswith("M-")
                and parts[1].startswith("A-")
            ):
                app_id = f"{parts[0]}_{parts[1]}"
                if f"{parts[0]}/{app_id}.xml" not in members:
                    missing.add(f"application program {app_id}")
        for ref in re.findall(r'Hardware2ProgramRefId="([^"]+)"', text):
            programs.setdefault(ref.split("_", 1)[0], set()).add(ref)
    for mfr, refs in programs.items():
        hardware = members.get(f"{mfr}/Hardware.xml", b"").decode("utf-8", "replace")
        missing |= {
            f"hardware2program {ref}" for ref in refs if f'Id="{ref}"' not in hardware
        }
    return sorted(missing)


def _audit_installation_refs(members: Mapping[str, bytes]) -> list[str]:
    """Return references in the installation that point outside the bundled manufacturer data."""
    installations = [members[path] for path in members if path.endswith("/0.xml")]
    if not installations:
        return []
    return _audit_xml_refs(installations, members)


# Supported target schemas mapped to (CreatedBy, ToolVersion) — the tool identity validated on
# import. Verified against genuine exports: ETS5 (5.7) writes project/20; ETS6 6.3 and 6.4 both use
# project/23 natively. We stamp the 6.3 tool version (6.3.7959.0) for schema 23 so the export
# imports into 6.3 as well as 6.4+. For schema 20 we stamp a 5.7 build; ETS 5's import accepts any
# released 5.7.x build (the schema-20 gate is "ToolVersion >= 5.7.0.0", not "<= the running build"),
# verified empirically: a file stamped 5.7.1428.39779 (a 5.7.7-era build) imports into ETS 5.7.4.
# project/22 is older ETS6, project/14 ETS4.
_SCHEMA_TOOLS: dict[str, tuple[str, str]] = {
    "14": ("ETS4", "4.2.1287.32739"),
    "20": ("ETS5", "5.7.1428.39779"),
    "22": ("ETS6", "6.2.0.0"),
    "23": ("ETS6", "6.3.7959.0"),
}
DEFAULT_SCHEMA = "20"  # project/20: read by both ETS5 and ETS6

# A project id: "P-" and 4 hex digits (Project Scheme 4.2.3).
_PROJECT_ID = re.compile(r"P-[0-9A-Fa-f]{4}")


def _ns_for(schema: str) -> str:
    if schema not in _SCHEMA_TOOLS:
        raise ValueError(
            f"unsupported export schema {schema!r}; expected one of {sorted(_SCHEMA_TOOLS)}"
        )
    return f"http://knx.org/xml/project/{schema}"


# The bytes the schema detection feeds the parser at a time until the root element is read.
_HEAD_CHUNK = 64 * 1024


def _schema_of_tag(tag: str) -> str | None:
    """The ``project/<NN>`` schema number of a root ``{namespace}KNX`` tag, or ``None``."""
    if not tag.startswith("{"):
        return None
    uri = tag[1:].split("}", 1)[0]
    match = re.fullmatch(r"http://knx\.org/xml/project/(\d+)", uri)
    return match.group(1) if match else None


def _schema_from_knx_xml(xml_bytes: bytes) -> str | None:
    """Return the ``project/<NN>`` schema number from a KNX XML root namespace, or ``None``.

    Only the head of the document is parsed, up to the root element: manufacturer members are
    product XMLs of up to tens of MB and their schema is all the export needs here. Whether the
    rest is well-formed is not checked (see :func:`_schema_from_whole_xml`)."""
    return _schema_from_chunks(
        xml_bytes[offset : offset + _HEAD_CHUNK]
        for offset in range(0, len(xml_bytes), _HEAD_CHUNK)
    )


def _schema_from_chunks(chunks: Iterable[bytes]) -> str | None:
    """:func:`_schema_from_knx_xml` of a document read in pieces, as far as needed."""
    parser: ET.XMLPullParser[ET.Element] = ET.XMLPullParser(events=("start",))
    for chunk in chunks:
        broken = False
        try:
            parser.feed(chunk)
            parser.flush()
        except ET.ParseError:
            # The error may lie after the root in this chunk: its start event is still queued.
            broken = True
        try:
            for event in parser.read_events():
                element = event[-1]
                if isinstance(element, ET.Element):
                    return _schema_of_tag(element.tag)
        except ET.ParseError:
            # read_events re-raises a parse error queued before any root.
            return None
        if broken:
            return None
    return None


def _schema_from_whole_xml(xml_bytes: bytes) -> str | None:
    """:func:`_schema_from_knx_xml` of a document that must be well-formed as a whole, else
    ``None``."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    return _schema_of_tag(root.tag)


def _master_url(schema: str) -> str:
    return f"https://update.knx.org/data/XML/project-{schema}/knx_master.xml"


def _check_master(master: bytes, source: str, ns: str) -> bytes:
    root = ET.fromstring(master)
    if root.tag != f"{{{ns}}}KNX":
        raise ValueError(
            f"master from {source} uses namespace {root.tag}, expected {ns} — it would "
            "not verify against this export's project folders"
        )
    master_data = root.find(f"{{{ns}}}MasterData")
    if master_data is None or not master_data.get("Signature"):
        raise ValueError(
            f"knx_master.xml from {source} carries no MasterData signature"
        )
    return master


def _in_schema(master: bytes, schema: str) -> bool:
    """Whether ``master`` is a master of ``schema`` (its namespace)."""
    try:
        return ET.fromstring(master).tag == f"{{{_ns_for(schema)}}}KNX"
    except ET.ParseError:
        return False


def _unzip_members(blob: bytes | None) -> PackedMembers:
    """The stored manufacturer-provenance ZIP blob as ``{path: bytes}`` (empty if none)."""
    return PackedMembers.of_blob(blob, folders=True)


def _provenance_schema(
    master: bytes | None, members: Mapping[str, bytes]
) -> str | None:
    """The ``project/<NN>`` schema of stored provenance, from its master or a Hardware.xml."""
    if master is not None:
        # A master that is not well-formed is replaced on export: its schema does not count.
        detected = _schema_from_whole_xml(master)
        if detected is not None:
            return detected
    for name in members:
        if name.endswith("/Hardware.xml"):
            detected = _schema_from_knx_xml(members[name])
            if detected is not None:
                return detected
    return None


_PARAM_TYPE_SELF_CLOSED = re.compile(rb"(<ParameterType\b[^>]*?)/>")
_PARAM_TYPE_EMPTY_PAIR = re.compile(rb"(<ParameterType\b[^>]*?>)</ParameterType>")


def _restamp_tool_identity(data: bytes, schema: str) -> bytes:
    """Rewrite an existing ``CreatedBy``/``ToolVersion`` on the root to the target released pair.

    A genuine ETS export stamps *every* member (project files and each manufacturer XML) with its
    own single tool identity; a member that still names a different one (an unreleased
    ``CreatedBy="MT"``, or a release built by a newer/older ETS than the target) makes the target ETS
    reject the archive as "created with a newer version". So any existing root identity is rewritten
    to the target pair; only a member without a ``CreatedBy`` at all is left untouched (adding one
    would break byte-identity for a clean member). The folder signature is recomputed afterwards, so
    rewriting a signed member's bytes is fine."""
    created_by, tool_version = _SCHEMA_TOOLS[schema]
    match = re.search(rb"<KNX\b[^>]*>", data)
    if match is None:
        return data
    tag = match.group(0)
    current = re.search(rb'CreatedBy="([^"]*)"', tag)
    if current is None:
        return data
    version = re.search(rb'ToolVersion="([^"]*)"', tag)
    if current.group(1) == created_by.encode() and (
        version is None or version.group(1) == tool_version.encode()
    ):
        return data
    new_tag = tag.replace(current.group(0), b'CreatedBy="' + created_by.encode() + b'"')
    if version is not None:
        new_tag = new_tag.replace(
            version.group(0), b'ToolVersion="' + tool_version.encode() + b'"'
        )
    view = memoryview(data)
    return b"".join((view[: match.start()], new_tag, view[match.end() :]))


def _fill_empty_parameter_types(data: bytes) -> bytes:
    """Give every childless ``<ParameterType/>`` an explicit ``<TypeNone/>`` child.

    ETS dereferences a parameter type's child and aborts the import with a NullReferenceException
    when it has none. Types that already carry a child are left untouched."""
    data = _PARAM_TYPE_SELF_CLOSED.sub(rb"\1><TypeNone/></ParameterType>", data)
    return _PARAM_TYPE_EMPTY_PAIR.sub(rb"\1<TypeNone/></ParameterType>", data)


# An ObjectSize attribute with the value "Variable", which no KNX schema lists.
_VARIABLE_OBJECT_SIZE = re.compile(
    rb"""(?P<head>\sObjectSize\s*=\s*)(?P<quote>["'])Variable(?P=quote)"""
)


def _schema_object_sizes(data: bytes) -> bytes:
    """Write the object size "Variable" of product data as the schema's name of that
    variable-length size, "LegacyVarData", so the archive is valid for its schema."""
    if b"Variable" not in data:
        return data
    return _VARIABLE_OBJECT_SIZE.sub(rb"\g<head>\g<quote>LegacyVarData\g<quote>", data)


def _heal_manufacturer_member(data: bytes, schema: str) -> bytes:
    """Heal one manufacturer XML member for the archive.

    An object size "Variable" is written as "LegacyVarData" (see :func:`_schema_object_sizes`).

    A member of an older schema than the project's (a project/20 product inside a project/23
    archive, or a legacy project/<=14 one) is converted up to the project schema: namespace,
    released tool identity and the names of elements renamed since (see
    :func:`~xknxeditor.namespaces.current_element_names`), the rest unchanged — exactly what ETS
    writes for a project/20 product (an OpenKNX application in an ETS6 export differs from its
    .knxprod only in the root's namespace and ``CreatedBy``/``ToolVersion``), and ETS6 rejects an
    archive with a project/20 member ("unsupported namespace"). A member of a newer schema cannot
    be converted down: it is kept verbatim and reported (:func:`_schema_incompatible_folders`). A
    member already at the project schema has an unreleased tool identity restamped, and an element
    still under its older name renamed (earlier exports of this editor left it). Childless
    parameter types are always filled (ETS aborts the import with a NullReferenceException otherwise)."""
    data = _schema_object_sizes(data)
    detected = _schema_from_knx_xml(data)
    if detected is not None and detected != schema:
        if detected.isdigit() and schema.isdigit() and int(detected) < int(schema):
            data = data.replace(
                f'xmlns="http://knx.org/xml/project/{detected}"'.encode(),
                f'xmlns="http://knx.org/xml/project/{schema}"'.encode(),
            )
            data = current_element_names(data, schema)
            data = _restamp_tool_identity(data, schema)
        return _fill_empty_parameter_types(data)
    data = current_element_names(data, schema)
    data = _restamp_tool_identity(data, schema)
    return _fill_empty_parameter_types(data)


def _schema_incompatible_folders(
    members: Mapping[str, bytes], schema: str
) -> list[str]:
    """Manufacturer folders whose XML is a NEWER schema than ``schema`` (unreadable by that ETS).

    A project/23 (ETS6) product cannot be read by an ETS that speaks project/20 (ETS5): it rejects
    the whole archive. Such members are kept verbatim at their own schema (they cannot be converted
    down), so detect and report them. Returns sorted ``M-XXXX`` folder names."""
    if not schema.isdigit():
        return []
    target = int(schema)
    bad: set[str] = set()
    for name in members:
        if not _is_manufacturer_xml(name):
            continue
        member = held(members, name)
        detected = (
            _schema_from_chunks(member.chunks())
            if isinstance(member, PackedMember)
            else _schema_from_knx_xml(member)
        )
        if detected is not None and detected.isdigit() and int(detected) > target:
            bad.add(name.split("/", 1)[0])
    return sorted(bad)


def _is_manufacturer_xml(name: str) -> bool:
    return name.endswith(".xml") and name.split("/", 1)[0].startswith("M-")


# Threads that pack the members of an archive. zlib packs outside Python's global lock.
_PACK_THREADS = 4
# How much product data these threads have unpacked at a time, unless one file alone is larger
# (healing one takes twice its size for a moment). The programs of an actuator are about 10 MB, so
# that three of them are packed at once.
_UNPACKED_BYTES = 32 * 1024 * 1024


def _heal_extra_files(
    extra_files: PackedMembers, schema: str, check_cancelled: Callable[[], None]
) -> None:
    """Heal every ``M-XXXX/*.xml`` in the export-owned map in place and hold it packed, as it is
    written. The paths older programs have for their files become ids (see
    :func:`~xknxeditor.proj.core.file_references.current_file_references`). One that needs no
    healing keeps the packed data it came with. Other members (e.g.
    ``M-XXXX.signature``) pass through unchanged; stale ones are recomputed by the signature audit
    after assembly."""

    has_file_ids = schema.isdigit() and int(schema) >= FILE_IDS_SINCE

    def heal(name: str) -> PackedMember | None:
        data = extra_files[name]
        healed = _heal_manufacturer_member(data, schema)
        if has_file_ids:
            listing = f"{name.split('/', 1)[0]}/Baggages.xml"
            healed = current_file_references(
                healed, lambda: extra_files.get(listing, b"")
            )
        if healed == data and isinstance(extra_files.held(name), PackedMember):
            return None
        del data
        return pack(healed)

    running: dict[Future[PackedMember | None], str] = {}

    def take(done: Iterable[Future[PackedMember | None]]) -> None:
        for future in done:
            name = running.pop(future)
            if (member := future.result()) is not None:
                extra_files.put(name, member)

    def size(name: str) -> int:
        return size_of(extra_files.held(name))

    names = [name for name in extra_files if _is_manufacturer_xml(name)]
    pool = ThreadPoolExecutor(_PACK_THREADS, thread_name_prefix="export-pack")
    try:
        # The largest first, so that none of them is left to a single thread at the end.
        for name in sorted(names, key=lambda name: -size(name)):
            check_cancelled()
            while running and (
                len(running) >= _PACK_THREADS
                or size(name) + sum(map(size, running.values())) > _UNPACKED_BYTES
            ):
                take(wait(running, return_when=FIRST_COMPLETED).done)
            running[pool.submit(heal, name)] = name
        while running:
            check_cancelled()
            take(wait(running, return_when=FIRST_COMPLETED).done)
    finally:
        pool.shutdown(cancel_futures=True)


def _device_products(project: Project) -> list[DeviceProduct]:
    """The product data refs of the project's devices (see :class:`DeviceProduct`)."""
    session = object_session(project)
    return device_products(session) if session is not None else []


def _usable_master(master: bytes | None, schema: str) -> bytes | None:
    """``master`` when it is a signed master of ``schema``, else None."""
    if master is None:
        return None
    try:
        return _check_master(master, "the project", _ns_for(schema))
    except (ValueError, ET.ParseError):
        return None


# A cached master is refreshed from the KNX update server once it is older than this.
MASTER_MAX_AGE_SECONDS = 7 * 24 * 60 * 60


def master_cache_path(cache_dir: Path | str, schema: str) -> Path:
    """Where the current signed master for ``schema`` is cached in ``cache_dir``.

    The project/23 master keeps the plain ``knx_master.xml``; other schemas get their number."""
    name = "knx_master.xml" if schema == "23" else f"knx_master-{schema}.xml"
    return Path(cache_dir) / name


def master_cache_is_stale(cache: Path) -> bool:
    """True when the cached master is older than :data:`MASTER_MAX_AGE_SECONDS` (or its age
    cannot be read)."""
    try:
        return time.time() - cache.stat().st_mtime > MASTER_MAX_AGE_SECONDS
    except OSError:
        return True


def _master_version(master: bytes, schema: str) -> int:
    """The ``MasterData@Version`` of a usable master (0 when it carries none)."""
    master_data = ET.fromstring(master).find(f"{{{_ns_for(schema)}}}MasterData")
    version = master_data.get("Version", "") if master_data is not None else ""
    return int(version) if version.isdigit() else 0


def _source_master(master_source: Path | str | None, schema: str) -> bytes | None:
    """The signed master of the ``.knxproj`` at ``master_source``, None when it has none."""
    if master_source is None:
        return None
    try:
        return read_master_xml(master_source, schema)
    except (OSError, KeyError, ValueError, ET.ParseError, zipfile.BadZipFile) as exc:
        logger.warning("no signed master data in %s (%s)", master_source, exc)
        return None


def _newest_master(
    schema: str, cache_dir: Path | str | None, fallbacks: list[bytes | None]
) -> bytes | None:
    """The current signed master for ``schema``, as every export writes the current master data.

    The copy in ``cache_dir`` is used while it is fresh (:func:`master_cache_is_stale`); when it is
    stale, missing or unusable (or there is no ``cache_dir``), the master is downloaded from the KNX
    update server and cached. Without a download, the newest usable master of the cached copy and
    ``fallbacks`` is taken (the cached copy on a tie); None when there is none."""
    cache = master_cache_path(cache_dir, schema) if cache_dir is not None else None
    cached: bytes | None = None
    if cache is not None:
        with contextlib.suppress(OSError):
            cached = _usable_master(cache.read_bytes(), schema)
    if cache is not None and cached is not None and not master_cache_is_stale(cache):
        current = None
    else:
        try:
            current = fetch_master_xml(schema=schema)
        except Exception as exc:
            logger.warning(
                "fetching current knx_master.xml failed (%s); using the newest available",
                exc,
            )
            current = None
    if current is not None:
        if cache is not None:
            partial = cache.with_name(f"{cache.name}.{uuid4().hex}.tmp")
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                partial.write_bytes(current)
                os.replace(partial, cache)
            except OSError as exc:
                logger.warning("caching knx_master.xml failed (%s)", exc)
                partial.unlink(missing_ok=True)
        return current
    candidates = [cached, *fallbacks]
    usable = [m for m in (_usable_master(c, schema) for c in candidates) if m]
    return max(usable, key=lambda m: _master_version(m, schema), default=None)


def _stored_provenance_sources(
    project: Project,
    schema: str,
    master_xml: bytes | None,
    stored_members: PackedMembers,
) -> tuple[PackedMembers, bytes | None, str]:
    """Decide whether to re-emit the project's stored import provenance, and at which schema.

    Returns ``(members, master, schema)``. The provenance (manufacturer M-folders + knx_master.xml
    captured on import) is re-emitted when its schema matches the request, or when the request is the
    default and the provenance is a higher modern schema that cannot be converted down — the export
    then realigns up to it. Otherwise the provenance is dropped and only the supplied master is used.
    The realignment is up-only: an explicit higher request is honoured and lower provenance dropped
    rather than silently downgrading the export's schema."""
    stored_master = project.knx_master_xml
    if not stored_members and stored_master is None:
        return PackedMembers(), master_xml, schema
    prov = _provenance_schema(stored_master, stored_members)
    use = prov is not None and (
        prov == schema
        or (
            schema == DEFAULT_SCHEMA
            and prov in _SCHEMA_TOOLS
            and int(prov) > int(schema)
        )
    )
    if use:
        assert prov is not None
        return stored_members, stored_master, prov
    return PackedMembers(), master_xml, schema


def _resolve_export_sources(
    project: Project,
    schema: str,
    extra_files: Mapping[str, bytes] | None,
    master_xml: bytes | None,
    master_source: Path | str | None,
    fetch_master: bool,
    master_cache_dir: Path | str | None = None,
    catalog_sources: CatalogExportSources | None = None,
    config_app: bool = False,
) -> tuple[str, str, PackedMembers, bytes | None]:
    """Resolve the schema, namespace, manufacturer members and master XML the archive is built from.

    The project's added product data and caller-supplied ``extra_files`` (the product files the
    devices were added from) add to the project's stored import provenance what its devices need
    beyond it (``combine_product_members``),
    and its stored master is kept when it fits the schema; without them the provenance is re-emitted
    (:func:`_stored_provenance_sources`). The project files (project.xml / 0.xml) and
    knx_master.xml share ONE schema, but each ``M-xxxx/`` manufacturer folder keeps its OWN original
    schema, as ETS writes it. So the master is obtained at the project schema, with
    ``fetch_master`` the current one (:func:`_newest_master`). The manufacturer members are still
    to be healed for the schema (:func:`_heal_extra_files`)."""
    # The product data the project stores for devices added in the editor comes first, the
    # supplied files add what it lacks (e.g. a device whose product it could not store).
    session = object_session(project)
    sources = stored_members(session) if session is not None else PackedMembers()
    if extra_files:
        sources = merge_members(sources, extra_files)
    own = imported_members(project, folders=True)
    devices = (
        _device_products(project) if sources or catalog_sources is not None else []
    )
    catalog_has_products = False
    if catalog_sources is not None:
        # An unidentified device used to keep the whole catalog bundle when there
        # was no imported provenance. A missing list of None preserves that case.
        missing = (
            missing_product_devices(devices, own, sources)
            if own or all(d.hardware2program or d.product for d in devices)
            else None
        )
        catalog_files, catalog_master, catalog_has_products = catalog_sources(
            devices, missing
        )
        if catalog_files:
            sources = merge_members(sources, catalog_files)
        master_xml = master_xml or catalog_master
    if config_app and sources:
        apps = referenced_applications(sources, (d.hardware2program for d in devices))
        devices.extend(DeviceProduct("", "", app, False) for app in apps)
    if sources or catalog_has_products or (config_app and own):
        effective_extra = combine_product_members(own, sources, devices)
        effective_master = _usable_master(project.knx_master_xml, schema) or master_xml
    else:
        effective_extra, effective_master, schema = _stored_provenance_sources(
            project, schema, master_xml, own
        )

    # The project files (project.xml / 0.xml) and knx_master.xml use ONE schema (``schema``), but the
    # manufacturer data under each ``M-xxxx/`` keeps its OWN original schema — exactly what ETS writes
    # (e.g. an ETS6 project/23 archive carrying a device whose product data stays project/20). So the
    # master is obtained AT the project schema and the manufacturer members are emitted as-is; the
    # project schema is NOT bumped to match the master or the product data.
    if fetch_master:
        newest = _newest_master(
            schema,
            master_cache_dir,
            [effective_master, _source_master(master_source, schema)],
        )
        if newest is not None:
            effective_master = newest
        elif effective_master is not None:
            logger.warning(
                "no signed master data for project/%s available; writing the supplied one as-is",
                schema,
            )
    elif effective_master is None and master_source is not None:
        effective_master = _source_master(master_source, schema)
    if effective_master is not None and not _in_schema(effective_master, schema):
        # A master of another schema (a product's own project/12 one, without a download)
        # is read with that schema's layout: an import of the archive found no links in it.
        logger.warning(
            "the master data available is not of project/%s; using a generated one",
            schema,
        )
        effective_master = None
    if effective_master is None:
        logger.info("no signed master data available; using generated unsigned master")

    return schema, _ns_for(schema), effective_extra, effective_master


def read_master_xml(knxproj: Path | str, schema: str = DEFAULT_SCHEMA) -> bytes:
    """Read ``knx_master.xml`` from a (signed) ``.knxproj`` archive for reuse.

    Returns the master XML bytes as stored (so its signature stays valid). The master is a
    catalog snapshot (datapoint types, medium types, manufacturers) that does not embed
    project-specific data, so it can be shared across exports. Raises ``ValueError`` when the
    master is missing, unsigned, or its schema namespace does not match ``schema``.
    """
    with zipfile.ZipFile(knxproj) as zf:
        return _check_master(zf.read("knx_master.xml"), str(knxproj), _ns_for(schema))


def fetch_master_xml(
    knxproj: Path | str | None = None,
    timeout: float = 15.0,
    schema: str = DEFAULT_SCHEMA,
) -> bytes:
    """Return a signed master XML for ``schema``, preferring the current KNX release.

    Tries the official master data for the schema (the canonical KNX source), then falls
    back to the ``knx_master.xml`` from ``knxproj``. Raises ``OSError``/``ValueError`` when the
    download fails and no fallback archive was given. The returned bytes are always the untouched,
    signed master, so ``export_knxproj`` can pass them via ``master_xml`` directly.
    """
    ns = _ns_for(schema)
    url = _master_url(schema)
    try:
        with urlopen(Request(url), timeout=timeout) as response:
            return _check_master(response.read(), url, ns)
    except Exception as exc:
        if knxproj is None:
            raise
        logger.warning(
            "fetching current knx_master.xml failed (%s); using %s", exc, knxproj
        )
    return read_master_xml(knxproj, schema)


def _write_members(
    path: Path,
    members: PackedMembers,
    stored: Collection[str],
    check_cancelled: Callable[[], None],
) -> None:
    """Write ``members`` to the new archive ``path`` in their order, all packed but those named in
    ``stored``. What ``members`` holds packed is written so, the rest is packed in several
    threads."""
    pool = ThreadPoolExecutor(_PACK_THREADS, thread_name_prefix="export-pack")
    try:
        # The largest first, so that none of them is left to a single thread at the end.
        unpacked = {
            name: member
            for name in members
            if name not in stored
            and not isinstance(member := members.held(name), PackedMember)
        }
        packed = {
            name: pool.submit(pack, unpacked[name])
            for name in sorted(unpacked, key=lambda name: -len(unpacked[name]))
        }
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in members:
                check_cancelled()
                if name in stored:
                    zf.writestr(name, members[name], zipfile.ZIP_STORED)
                    continue
                member = members.held(name)
                if not isinstance(member, PackedMember):
                    member = packed.pop(name).result()
                write_packed(zf, name, member)
    finally:
        pool.shutdown(cancel_futures=True)


class ExportCancelled(Exception):
    """The export was cancelled; the destination file was left as it was."""


def export_knxproj(
    source: Path | str,
    dest: Path | str,
    *,
    schema: str = DEFAULT_SCHEMA,
    extra_files: Mapping[str, bytes] | None = None,
    catalog_sources: CatalogExportSources | None = None,
    master_xml: bytes | None = None,
    master_source: Path | str | None = None,
    fetch_master: bool = False,
    master_cache_dir: Path | str | None = None,
    master_version: int = 1,
    certificate_signer: CertificateSigner | None = None,
    project_name: str | None = None,
    remove_unused_products: bool = False,
    password: str | None = None,
    config_device_id: int | None = None,
    cancelled: Callable[[], bool] | None = None,
    module_arguments: Mapping[int, Mapping[str, Sequence[tuple[str, str]]]]
    | None = None,
    group_object_trees: Mapping[int, str] | None = None,
    outdated_couplers: Collection[int] = (),
    binary_data_transform: Callable[[Device, Mapping[int, str]], Mapping[str, bytes]]
    | None = None,
    editor_version: str | None = None,
) -> ExportResult:
    """Read the project at ``source`` (a ``.xknx``) and write a ``.knxproj`` archive to ``dest``.

    Returns an :class:`ExportResult`: the project schema actually written (``.schema`` — can differ
    from the requested ``schema`` because the export aligns to the bundled manufacturer/master data;
    ``str(result)`` yields it for backwards compatibility) plus ``.unverifiable_folders``
    (folders that got a best-effort, offline-unverifiable signature — empty on a normal export).

    Args:
      source: Path to the ``.xknx`` project document.
      dest: Path to write the ``.knxproj`` archive to.
      schema: Target project schema — ``"20"`` (project/20, default), ``"23"`` (current project/23),
        ``"22"`` (older project/22) or ``"14"`` (project/14). Controls the XML namespace, the tool identity
        stamped on the root and the master-data URL used by ``fetch_master``.
      extra_files: Optional raw archive members to add verbatim (e.g. manufacturer ``M-XXXX/``
        trees and their ``M-XXXX.signature`` files, supplied by a caller that has the catalog).
        Keys colliding with the export's own paths are ignored.
      catalog_sources: Optional callback receiving all device product refs and the refs whose
        members the project and ``extra_files`` lack (None to request the full sources).
        Returns the missing archive members, the master XML chosen across all devices' sources,
        and whether those sources contain any manufacturer members. The latter preserves schema
        selection when the project already supplies all the product data.
      master_xml: Optional ``knx_master.xml`` bytes to write instead of the generated one. A stored
        master of the project that fits the schema takes precedence.
      master_source: Optional signed ``.knxproj`` whose (signed) master data is reused when no
        other master is available.
      fetch_master: When true, write the current signed master for the exported schema, as a
        genuine export always carries the tool's current master data: the cached copy in
        ``master_cache_dir`` while it is fresh, else downloaded (:func:`fetch_master_xml`) and
        cached. The newest signed master of that, the project's stored one, ``master_xml`` and
        ``master_source`` is written, else the generated unsigned master. Off by default so the
        export performs no network I/O unless asked.
      master_cache_dir: Folder where ``fetch_master`` keeps the current master
        (:func:`master_cache_path`), refreshed once it is older than
        :data:`MASTER_MAX_AGE_SECONDS`. Without it, every export downloads the master.
      master_version: ``MasterData`` ``Version`` attribute for the generated master (informational;
        only meaningful when the ``knx_master.xml`` is subsequently signed by an external master-data
        signer). Ignored when a signed master is supplied/fetched/reused.
      certificate_signer: Optional callback that turns the exported folder signature into a project
        certificate. When given, it is called after the folder signature is computed and, if it
        returns bytes, they are written as ``{pid}.certificate`` into the archive (the licensing
        proof the importer checks for projects above the free device limit). Use
        :func:`myknx_cert.myknx_certificate_signer` for the MyKnx cloud signer. Off by default so
        the export performs no network I/O and needs no MyKnx account.
      project_name: Optional name for the exported ProjectInformation (shown in the
        project list). When ``None`` the project's stored name is used. Does not persist to
        the source ``.xknx``.
      remove_unused_products: Leave out the bundled product data no device uses (see
        :mod:`product_prune`). The source ``.xknx`` is not changed.
      config_device_id: Export an unprotected, secret-free copy with product data and only this device's payloads.
      password: The password of a password-protected project: it decrypts the project's secrets
        and protects the exported project folder. Raises :class:`ProjectPasswordRequired` when
        missing and :class:`InvalidProjectPassword` when wrong.
        :class:`DamagedProductFiles` is raised when a product file the project was imported with is
        damaged.
      cancelled: Polled between the export's steps and while the archive is written; when it
        returns true :class:`ExportCancelled` is raised. The archive is written to a temporary
        file that replaces ``dest`` only when it is complete, so a cancelled or failed export
        leaves ``dest`` as it was.
      module_arguments: The module instances of the devices' evaluated applications with their
        arguments, by device id and instance id: ``(argument ref id, value)`` each. An importer
        numbers the instance's group objects from the arguments. They are written for instances the project
        has none stored for (a device added in the editor), and an instance a device has not
        stored (a project saved before module instances were stored) is written from them. The
        values and group objects of an instance a device listed here neither stores nor has in
        its evaluation are left out, as a project file only has those of its module instances.
      binary_data_transform: Optional callback producing a device's binary data by name from
        the same database snapshot as its exported objects and links; it also gets the ids the
        export gives the group addresses (``GA-n`` by group address id). It may update or add
        blobs; existing entries retain their copy flags and references. Exceptions abort export.
      group_object_trees: The ``<GroupObjectTree>`` of devices whose stored one does not list all
        their active group objects (objects the editor activated), by device id, as the stored
        trees are kept (namespace-free XML). The importer takes the objects a tree lists as the
        device's active ones; a device whose tree still misses one is exported to have its
        activity calculated again (``IsActivityCalculated="false"``).
      outdated_couplers: The couplers, by device id, whose filter table changed since they were
        loaded. Their group communication is written as not loaded: the archive has no other mark
        for it, and an importer takes the table of a coupler marked as loaded to be the current one.
      editor_version: The version of the editor. With it, an imported project with an applied step
        in its edit history gets one more entry in the project history of the archive, "Edited with
        XKNX Editor <version>", dated with the project's last change. The source ``.xknx`` does not
        get it. Without a version, no entry is written.
    """

    def check_cancelled() -> None:
        if cancelled is not None and cancelled():
            raise ExportCancelled

    ns = _ns_for(schema)  # validate the requested schema early
    logger.debug(
        "export_knxproj: source=%s dest=%s schema=%s signer=%s extra_files=%d",
        source,
        dest,
        schema,
        certificate_signer is not None,
        len(extra_files) if extra_files else 0,
    )
    snapshot = (
        tempfile.TemporaryDirectory(prefix="xknx_plugin_export_")
        if binary_data_transform
        else None
    )
    try:
        database = Path(source)
        if not database.is_file():
            raise FileNotFoundError(
                f"The project file {source} was renamed, moved or deleted"
            )
        if snapshot is not None:
            database = Path(snapshot.name) / "project.xknx"
            with (
                contextlib.closing(
                    sqlite3.connect(
                        Path(source).resolve().as_uri() + "?mode=ro", uri=True
                    )
                ) as original,
                contextlib.closing(sqlite3.connect(database)) as copy,
            ):
                original.backup(copy)
        engine = make_engine(url_for(database))
    except BaseException:
        if snapshot is not None:
            snapshot.cleanup()
        raise
    import_notes_raw = ""
    effective_extra = PackedMembers()
    prune_report: ProductPruneReport | None = None
    try:
        # autoflush=False keeps this read of the LIVE working-copy file strictly read-only. The
        # project_name override below marks the ORM row dirty; with autoflush on, the next query
        # would flush it as `UPDATE projects` and hold a RESERVED write lock for the whole archive
        # build. The GUI render thread reads this same file every frame, so that lock surfaced as
        # "database is locked" out of the render loop (no busy_timeout -> a contending read fails
        # instead of waiting). With autoflush off the override stays in-memory (the writer still
        # sees it) and the session never writes; it is rolled back at close as before.
        with Session(engine, autoflush=False) as session:
            project = session.query(Project).first()
            if project is None:
                raise ValueError(f"{source} is not a project (no project row)")
            import_notes_raw = project.import_notes
            cipher: ProjectCipher | None = None
            if project.password_salt and config_device_id is None:
                if not password:
                    raise ProjectPasswordRequired("the project is password-protected")
                cipher = ProjectCipher.derive(password, project.password_salt)
                if not cipher.verify(project.password_check or ""):
                    raise InvalidProjectPassword("wrong project password")
            if project_name:
                # Override the exported ProjectInformation Name (transient: this session is never
                # committed, so the source .xknx is untouched).
                project.name = project_name
            installation = (
                session.query(Installation).order_by(Installation.index).first()
            )
            # Resolve product data from the project being exported. The caller
            # supplies the catalog members its stored product data lacks.
            schema, ns, effective_extra, master_xml = _resolve_export_sources(
                project,
                schema,
                extra_files,
                master_xml,
                master_source,
                fetch_master and config_device_id is None,
                master_cache_dir,
                catalog_sources,
                config_app=config_device_id is not None,
            )
            if config_device_id is not None:
                target = session.get(Device, config_device_id)
                if (
                    target is None
                    or not target.product_ref_id
                    or not target.hardware2program_ref_id
                ):
                    raise ValueError("Missing device product")
                used = used_product_ids(session)
                products, programs = used.products, used.hardware2programs
                applications = used.applications | referenced_applications(
                    effective_extra, programs
                )
                manufacturers = {
                    ref.partition("_")[0] for ref in products | programs | applications
                }
                for member in list(effective_extra):
                    if member.partition("/")[0].removesuffix(
                        ".signature"
                    ) not in manufacturers or member.lower().endswith(".etsapp"):
                        del effective_extra[member]
                effective_extra, prune_report = prune_product_members(
                    effective_extra,
                    products,
                    programs,
                    applications,
                )
            elif remove_unused_products and effective_extra:
                used = used_product_ids(session)
                effective_extra, prune_report = prune_product_members(
                    effective_extra,
                    used.products,
                    used.hardware2programs,
                    used.applications,
                )
            _heal_extra_files(effective_extra, schema, check_cancelled)
            without_product = missing_products(session, effective_extra)
            # Counts for the caller's success summary, read while the session is open (one DB round
            # trip each; no extra engine). Buildings are the top-level location spaces.
            device_count = session.query(Device).count()
            building_count = (
                session.query(Space).filter(Space.space_type == "Building").count()
            )
            floor_count = (
                session.query(Space).filter(Space.space_type == "Floor").count()
            )
            room_count = session.query(Space).filter(Space.space_type == "Room").count()
            group_address_count = session.query(GroupAddress).count()
            area_count = session.query(Area).count()
            line_count = session.query(Line).count()
            com_object_link_count = session.query(ComObjectLink).count()
            function_count = session.query(Function).count()
            project_name_out = project.name
            too_long = long_texts(session, project, segments=schema in _SEGMENT_SCHEMAS)
            created_by, tool_version = _SCHEMA_TOOLS[schema]
            placeholder_key = signing_key_is_placeholder()
            writer = _Writer(
                ns,
                created_by,
                tool_version,
                module_arguments=module_arguments,
                group_object_trees=group_object_trees,
                outdated_couplers=outdated_couplers,
                binary_data_transform=binary_data_transform,
            )
            try:
                audit, missing_refs, signed, certificate = writer.write_archive(
                    Path(dest),
                    project,
                    installation,
                    effective_extra,
                    master_xml,
                    master_version,
                    certificate_signer if config_device_id is None else None,
                    config_device_id=config_device_id,
                    cipher=cipher,
                    password=password if cipher is not None else None,
                    history_text=(
                        f"Edited with XKNX Editor {editor_version}"
                        if editor_version and _edited_after_import(session, project)
                        else None
                    ),
                    check_cancelled=check_cancelled,
                )
            except UnwritableText as exc:
                raise UnwritableText(unwritable_values(session)) from exc
    finally:
        engine.dispose()
        if snapshot is not None:
            snapshot.cleanup()
    for folder in audit.signed:
        logger.info("signed folder %s (missing or invalid signature)", folder)
    for folder in audit.unverifiable:
        # The order of the folder's files depends on a character outside the embedded NLS sort-key
        # table: we cannot reproduce it, so the best-effort signature may be rejected. Surface as
        # an error so the GUI can alert the user.
        logger.error(
            "folder %s cannot be signed reliably, as its file order depends on characters outside "
            "the NLS table; ETS may reject the signature. Files: %s",
            folder,
            ", ".join(
                f for f in audit.unverifiable_files if f.startswith(f"{folder}/")
            ),
        )
    for ref in missing_refs:
        # The installation references manufacturer data missing from the bundle; the importer
        # aborts with "The given key was not present in the dictionary" on such a ref.
        logger.error(
            "export references %s, which is not in the bundled manufacturer data; ETS will reject "
            "the import (the device's product data is missing from the catalog bundle)",
            ref,
        )
    if without_product:
        logger.warning(
            "the export does not have the product of these devices: %s",
            ", ".join(map(str, without_product)),
        )
    log_cleaned(writer.cleaned_texts)
    if too_long:
        # Nobody's text is cut without asking: they are written as they are and named here.
        texts = [str(text) for text in too_long]
        more = len(texts) - _LONG_TEXTS_SHOWN
        logger.warning(
            "names longer than a KNX project allows were exported unchanged, ETS may not accept "
            "them; shorten them: %s%s",
            ", ".join(texts[:_LONG_TEXTS_SHOWN]),
            f" and {more} more (see the log)" if more > 0 else "",
            extra={"names": "; ".join(texts)} if more > 0 else None,
        )
    logger.debug(
        "export_knxproj done: %s (signed=%d unverifiable=%d missing_refs=%d)",
        dest,
        len(audit.signed),
        len(audit.unverifiable),
        len(missing_refs),
    )
    try:
        file_size = Path(dest).stat().st_size
    except OSError:
        file_size = 0
    # A bundled manufacturer is a distinct top-level ``M-`` folder in the written members.
    manufacturer_count = len(
        {path.split("/", 1)[0] for path in effective_extra if path.startswith("M-")}
    )
    schema_incompatible = _schema_incompatible_folders(effective_extra, schema)
    for folder in schema_incompatible:
        # e.g. an ETS6/project-23 product bundled into an ETS5/project-20 export. ETS5 cannot read
        # it and rejects the whole archive as "created with a newer version"; name it so the user
        # can remove the device or add its ETS5 product data.
        logger.error(
            "manufacturer %s provides only project/>%s (newer-ETS) product data; the target ETS "
            "cannot import it. Remove that device or add its matching product data for this ETS "
            "version.",
            folder,
            schema,
        )
    return ExportResult(
        schema=schema,
        unverifiable_folders=audit.unverifiable,
        unverifiable_files=audit.unverifiable_files,
        missing_references=missing_refs,
        missing_products=without_product,
        schema_incompatible_products=schema_incompatible,
        import_notes=import_notes.loads(import_notes_raw),
        file_size=file_size,
        device_count=device_count,
        building_count=building_count,
        group_address_count=group_address_count,
        manufacturer_count=manufacturer_count,
        signed=signed,
        placeholder_key=placeholder_key,
        certificate=certificate,
        project_name=project_name_out,
        master_version=(
            master_version
            if master_xml is None
            else _master_version(master_xml, schema)
        ),
        area_count=area_count,
        line_count=line_count,
        com_object_link_count=com_object_link_count,
        floor_count=floor_count,
        room_count=room_count,
        function_count=function_count,
        product_prune=prune_report,
        long_texts=too_long,
        cleaned_texts=writer.cleaned_texts,
        device_ids=writer.device_ids,
        group_address_ids=writer.group_address_ids,
    )


def _edited_after_import(session: Session, project: Project) -> bool:
    """Whether ``project`` was imported and has a step in its edit history that is not undone."""
    if not project.original_project_id:
        return False
    applied = select(EventModel.id).where(EventModel.reverted.is_(False)).limit(1)
    return session.scalar(applied) is not None


def _enable(value: bool | None) -> str | None:
    """A ``knx:Enable_t`` com-object flag attribute value, or ``None`` to omit it (inherit the
    application default). ``True`` -> ``"Enabled"``, ``False`` -> ``"Disabled"``."""
    return None if value is None else ("Enabled" if value else "Disabled")


def _localname(tag: str) -> str:
    """The local part of a possibly namespaced ElementTree tag (``{ns}Name`` -> ``Name``)."""
    return tag.rsplit("}", 1)[-1]


def _encode_binary_name(name: str) -> str:
    """Encode a BinaryData ``Name`` into the id/filename form used in the archive.

    ``BinaryData@Id`` is ``{DeviceInstanceId}_{encoded Name}`` and the payload is stored in
    ``BinaryData/{Id}.dat``. A letter/digit is kept verbatim; anything else is escaped as ``.``
    plus two uppercase hex digits per UTF-8 byte, so ``DaliGC16-Backup-Store`` becomes
    ``DaliGC16.2DBackup.2DStore`` (``-`` is 0x2D) and a non-ASCII char emits one ``.XX`` per UTF-8
    byte.
    """
    out: list[str] = []
    for char in name:
        if char.isalnum():
            out.append(char)
        else:
            out.extend(f".{byte:02X}" for byte in char.encode("utf-8"))
    return "".join(out)


def _relidref(ref_id: str) -> str:
    """Strip an instance ref id to the RELIDREF form the importer resolves against the application program.

    Genuine exports store ``ComObjectInstanceRef``/``ParameterInstanceRef`` ``@RefId`` as a "relative"
    id: the parent application-program part removed, leaving e.g. ``O-<n>_R-<m>`` for com-objects or
    ``UP-<n>_R-<m>`` / ``P-<n>_R-<m>`` for parameters (spec: ``knx:RELIDREF``). Our stored ref id
    keeps the full ``M-XXXX_A-XXXX-XX-XXXX_<local>`` form, so drop the two leading tokens of the
    application-program id (``M-XXXX`` and ``A-...``, which themselves contain no ``_``). Already
    relative ids are returned unchanged. Emitting the full id makes the importer unable to resolve
    the ref, so it drops the whole device on import.
    """
    parts = ref_id.split("_")
    if len(parts) >= 3 and parts[0].startswith("M-") and parts[1].startswith("A-"):
        return "_".join(parts[2:])
    return ref_id


# The ``_MI-<n>`` part of a module instance id (``_MI-1-1-2`` for a submodule instance).
_INSTANCE_NUMBER = re.compile(r"_MI-\d+(?:-\d+)*(?=_|$)")


def _module_instances_in(ref: str) -> list[str]:
    """The module instances (relative ids) a group object, parameter or module instance ref is
    in, outermost first: ``["MD-1_M-2_MI-1"]`` for ``MD-1_M-2_MI-1_O-2-0_R-1`` or
    ``M-0001_A-1_MD-1_M-2_MI-1_P-3_R-1``, the instance and its submodule instance for a ref of a
    submodule (``MD-1_M-2_MI-1`` and ``MD-1_M-2_MI-1_SM-1_M-1_MI-1-1-1`` for
    ``MD-1_M-2_MI-1_SM-1_M-1_MI-1-1-1_SM-1_P-1_R-1``); empty for one of the application itself."""
    ref = _relidref(ref)
    return [ref[: match.end()] for match in _INSTANCE_NUMBER.finditer(ref)]


def _instance_order(instance_id: str) -> tuple[int, int, int, str, str]:
    """The key of the order a project file lists its module instances in, for a relative
    module instance id: by the number of the module definition and of the module, the
    submodule instances of the module's instances before the instances themselves (the
    innermost first), then by the instance number as text. ``MD-1_M-10_MI-1`` comes after
    ``MD-1_M-4_MI-1`` and before ``MD-2_M-5_MI-1``; ``MD-1_M-3_MI-10`` before ``MD-1_M-3_MI-2``;
    ``MD-1_M-3_MI-2_SM-1_M-1_MI-2-1`` before ``MD-1_M-3_MI-1``. The importers take the first
    instance a group object's id starts with as the one it is in, so a submodule instance has
    to come before the instance it is in."""
    match = re.match(r"MD-(\d+)_M-(\d+)_MI-([^_]*)_?(.*)$", instance_id)
    if match is None:
        return (0, 0, 0, instance_id, "")
    definition, module, number, rest = match.groups()
    depth = len(_INSTANCE_NUMBER.findall(instance_id))
    return (int(definition), int(module), -depth, number, rest)


def _submodule_instances_first(instance_ids: Iterable[str]) -> bool:
    """Whether each submodule instance of the relative module instance ids comes before the
    instance it is in, as in a project file (see :func:`_instance_order`)."""
    seen: set[str] = set()
    for instance_id in instance_ids:
        if any(outer in seen for outer in _module_instances_in(instance_id)[:-1]):
            return False
        seen.add(instance_id)
    return True


def _module_instance_of(ref: str) -> str | None:
    """The module instance (relative id) a group object or parameter ref is of (the innermost
    one, see :func:`_module_instances_in`); ``None`` for one of the application itself."""
    instances = _module_instances_in(ref)
    return instances[-1] if instances else None


# The iterations of a repeat counted at most (see module_repeat_indexes).
_MAX_REPEAT_COUNT = 1024


def _repeat_index_program(app_xml: bytes) -> ET.Element | None:
    """Keep the first program's relevant Dynamic trees and repeat metadata."""
    program: ET.Element | None = None
    program_depth = dynamic_depth = 0
    dynamic_parents: set[ET.Element] = set()
    stack: list[tuple[ET.Element, str]] = []
    # Read to EOF even after the first program so trailing XML errors still propagate.
    for event, element in ET.iterparse(io.BytesIO(app_xml), events=("start", "end")):
        if event == "start":
            tag = _tag(element)
            depth = len(stack) + 1
            if program is None and tag == "ApplicationProgram":
                program = element
                program_depth = depth
            elif program_depth and not dynamic_depth and tag == "Dynamic":
                parent, parent_tag = stack[-1]
                if (
                    parent is program or parent_tag == "ModuleDef"
                ) and parent not in dynamic_parents:
                    dynamic_depth = depth
                    dynamic_parents.add(parent)
            stack.append((element, tag))
            continue

        depth = len(stack)
        _, tag = stack.pop()
        if dynamic_depth:
            # Every element inside a selected Dynamic contributes to place numbering.
            if depth == dynamic_depth:
                dynamic_depth = 0
            continue
        if depth == program_depth:
            program_depth = 0
        if stack:
            parent, parent_tag = stack[-1]
            if not program_depth or not (
                len(element)
                or tag in {"ModuleDef", "Parameter", "ParameterRef", "ParameterType"}
                or parent_tag == "ParameterType"
            ):
                parent.remove(element)
    return program


def module_repeat_indexes(app_xml: bytes) -> dict[str, str]:
    """The ``RepeatIndex`` of every module instance of an application program, by its relative
    id (``MD-1_M-2_MI-1``), as genuine exports write it and the importer requires it (without
    it the import fails on the device).

    Each element of the program's own ``<Dynamic>`` has a place, counted in document order from
    the ``<Dynamic>`` itself (0). An instance's index is the place of its ``<Module>`` with
    ``x1``, after ``{place}x{iteration}`` of each ``<Repeat>`` it is in (outermost first,
    separated by spaces); ``MI-n`` is the n-th iteration: ``529x1``, or ``2x3 3x1`` for the third
    instance of a module in a repeat (in nested repeats counted through all of them). A repeat
    whose count a parameter gives has as many iterations as that parameter's type allows.

    A submodule instance (``MD-1_M-2_MI-3_SM-1_M-1_MI-3-1-2``, see the module state) follows
    the index of the instance it is in with the places in its module definition's
    ``<Dynamic>``, counted the same way; its id has the counters of the instance it is in, of
    that instance's Module and of each repeat it is in (``MI-3-1-1-2`` in two nested
    repeats)."""
    program = _repeat_index_program(app_xml)
    dynamic = (
        next((el for el in program if _tag(el) == "Dynamic"), None)
        if program is not None
        else None
    )
    indexes: dict[str, str] = {}
    if program is None or dynamic is None:
        return indexes
    definitions = {
        el.get("Id", ""): el for el in program.iter() if _tag(el) == "ModuleDef"
    }
    # A Repeat without a Count repeats as often as its parameter says: as often as that
    # parameter's type allows, at most.
    ref_parameters: dict[str, str] = {}
    parameter_types: dict[str, str] = {}
    type_maxima: dict[str, int] = {}
    for el in program.iter():
        tag = _tag(el)
        if tag == "ParameterRef":
            ref_parameters[el.get("Id", "")] = el.get("RefId", "")
        elif tag == "Parameter":
            parameter_types[el.get("Id", "")] = el.get("ParameterType", "")
        elif tag == "ParameterType":
            for kind in el:
                maximum = kind.get("maxInclusive")
                if maximum is not None and maximum.lstrip("-").isdigit():
                    type_maxima[el.get("Id", "")] = int(maximum)

    def repeat_count(repeat: ET.Element) -> int:
        count = repeat.get("Count") or ""
        if count.isdigit() and int(count) > 0:
            return int(count)
        parameter = ref_parameters.get(repeat.get("ParameterRefId") or "", "")
        maximum = type_maxima.get(parameter_types.get(parameter, ""), 1)
        return min(max(maximum, 1), _MAX_REPEAT_COUNT)

    def iterations(repeats: list[tuple[int, int]]) -> list[list[int]]:
        result: list[list[int]] = [[]]
        for _place, count in repeats:
            result = [[*done, n] for done in result for n in range(1, count + 1)]
        return result

    def places(repeats: list[tuple[int, int]], iteration: list[int]) -> list[str]:
        return [f"{at}x{n}" for (at, _count), n in zip(repeats, iteration, strict=True)]

    def walk(
        section: ET.Element,
        on_module: Callable[[ET.Element, int, list[tuple[int, int]]], None],
    ) -> None:
        place = 0

        def visit(element: ET.Element, repeats: list[tuple[int, int]]) -> None:
            nonlocal place
            here = place
            place += 1
            tag = _tag(element)
            if tag == "Module" and element.get("Id"):
                on_module(element, here, repeats)
            if tag == "Repeat":
                repeats = [*repeats, (here, repeat_count(element))]
            for child in element:
                visit(child, repeats)

        visit(section, [])

    def submodules(
        module: ET.Element, instance: str, index: str, counters: list[int]
    ) -> None:
        module_id = module.get("Id", "")
        definition = definitions.get(
            module.get("RefId") or module_id.rsplit("_M-", 1)[0]
        )
        inner = (
            next((el for el in definition if _tag(el) == "Dynamic"), None)
            if definition is not None
            else None
        )
        if inner is None or len(counters) > 16:
            return

        def on_submodule(
            element: ET.Element, here: int, repeats: list[tuple[int, int]]
        ) -> None:
            element_id = element.get("Id", "")
            at = element_id.rfind("_SM-")
            if at == -1:
                return
            for iteration in iterations(repeats):
                path = [*counters, 1, *iteration]
                number = "-".join(str(n) for n in path)
                sub = f"{instance}_{element_id[at + 1 :]}_MI-{number}"
                sub_index = " ".join([index, *places(repeats, iteration), f"{here}x1"])
                indexes[sub] = sub_index
                submodules(element, sub, sub_index, path)

        walk(inner, on_submodule)

    def on_module(
        element: ET.Element, here: int, repeats: list[tuple[int, int]]
    ) -> None:
        module = _relidref(element.get("Id", ""))
        for number, iteration in enumerate(iterations(repeats), start=1):
            index = " ".join([*places(repeats, iteration), f"{here}x1"])
            instance = f"{module}_MI-{number}"
            indexes[instance] = index
            submodules(element, instance, index, iteration)

    walk(dynamic, on_module)
    return indexes


def _tag(element: ET.Element) -> str:
    """The name of ``element`` without its namespace."""
    return element.tag.rsplit("}", 1)[-1]


def _has_override(co: ComObject) -> bool:
    """Whether the com-object carries a per-instance override an export must persist.

    Write condition (``!HasDefaultValues``): a text/function/description override or
    any non-inherited flag. A link is checked separately by the caller."""
    return any(
        value is not None
        for value in (
            co.text_override,
            co.function_text_override,
            co.description_override,
            co.priority,
            co.datapoint_type_override,
            co.acknowledges,
            co.read_flag_override,
            co.write_flag_override,
            co.communication_flag_override,
            co.transmit_flag_override,
            co.update_flag_override,
            co.read_on_init_flag_override,
        )
    )


def _group_object_tree_instances(raw: str) -> set[str]:
    """Instance ref ids a stored ``<GroupObjectTree>`` lists (``@GroupObjectInstances`` on the root
    and every node). Empty for an empty or malformed tree, so the COIR fallback still emits."""
    if not raw:
        return set()
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return set()
    out: set[str] = set()
    for el in root.iter():
        out.update((el.get("GroupObjectInstances") or "").split())
    return out


def tree_covers(raw: str, com_objects: Iterable[ComObject]) -> bool:
    """Whether the ``<GroupObjectTree>`` ``raw`` lists every one of the device's active
    ``com_objects`` (the importer takes the ones it lists as the active ones)."""
    listed = _group_object_tree_instances(raw)
    return all(
        _relidref(co.instance_ref_id or co.ref_id) in listed for co in com_objects
    )


class _ExportIds:
    """The ids and Puids of the exported elements.

    An imported element keeps its own: they are reserved before anything is written, the first
    element claiming one keeping it. Any other element is numbered after them: an id after the
    highest one of its kind, a Puid after the source's ``LastUsedPuid``, so no number an element had
    is given to another. Without imported ones the elements are numbered from 1 in the order they
    are written. Ids are kept without the project prefix (``A-1``, ``DI-7``, ``F-2_GF-0``)."""

    def __init__(self, last_used_puid: int | None = None) -> None:
        self._ids: dict[str, dict[str, object]] = {}
        self._counters: dict[str, int] = {}
        self._puids: dict[int, object] = {}
        self._last_used = last_used_puid or 0
        self._puid_counter: int | None = None
        self._max_puid = 0

    def reserve(
        self, kind: str, owner: object, source_id: str, puid: int | None
    ) -> None:
        local = _local_id(source_id)
        if local and re.fullmatch(rf"(?:[A-Z]+-\d+_)*{kind}-\d+", local):
            self._ids.setdefault(kind, {}).setdefault(local, owner)
        self.reserve_puid(owner, puid)

    def reserve_puid(self, owner: object, puid: int | None) -> None:
        if puid is not None and puid > 0:
            self._puids.setdefault(puid, owner)

    def reserved(self, kind: str) -> frozenset[str]:
        """The ids of ``kind`` claimed so far; before anything is numbered, those of the imported
        elements that are still there."""
        return frozenset(self._ids.get(kind, ()))

    def id(self, kind: str, owner: object, source_id: str = "") -> str:
        """``owner``'s id of ``kind``: its reserved one, else the next free ``{kind}-n``
        (numbered from 1)."""
        claims = self._ids.setdefault(kind, {})
        local = _local_id(source_id)
        if local and claims.get(local) is owner:
            return local
        n = self._counters.get(kind)
        if n is None:
            pattern = re.compile(rf"{kind}-(\d+)")
            numbers = [
                int(match.group(1))
                for claimed in claims
                if (match := pattern.fullmatch(claimed))
            ]
            n = max(numbers, default=0)
        while True:
            n += 1
            candidate = f"{kind}-{n}"
            if candidate not in claims:
                break
        self._counters[kind] = n
        claims[candidate] = owner
        return candidate

    def puid(self, owner: object, puid: int | None = None) -> int:
        """``owner``'s Puid: its reserved one, else the next free one."""
        if puid is None or self._puids.get(puid) is not owner:
            if self._puid_counter is None:
                self._puid_counter = max(self._last_used, max(self._puids, default=0))
            puid = self._puid_counter + 1
            while puid in self._puids:
                puid += 1
            self._puid_counter = puid
            self._puids[puid] = owner
        self._max_puid = max(self._max_puid, puid)
        return puid

    @property
    def last_used_puid(self) -> int:
        """The ``LastUsedPuid`` to write: the source's, or the highest Puid written if higher."""
        return max(self._last_used, self._max_puid)


def _status(status: str) -> str | None:
    """A ``CompletionStatus`` attribute value: omitted for the default "Undefined", as genuine
    projects leave it out."""
    return None if status in ("", UNDEFINED_STATUS) else status


# An id made of the one of its device and the rest: ``P-04BB-0_DI-1_CI-2``.
_IN_DEVICE = re.compile(r"P-[^_]+_DI-\d+_(.+)")


def _local_id(source_id: str) -> str:
    """``source_id`` without its project prefix (``P-04BB-0_F-1_GF-0`` -> ``F-1_GF-0``); an id
    without one is returned as is."""
    if source_id.startswith("P-") and "_" in source_id:
        return source_id.split("_", 1)[1]
    return source_id


class _ParameterValue(NamedTuple):
    ref_id: str
    value: str
    customized_text: str | None
    grant_use_by_customer: str | None


def _devices_for_export(
    devices: Sequence[Device],
) -> Iterator[tuple[Device, Sequence[Parameter | _ParameterValue]]]:
    """Load the collections written for each device in bounded batches, in topology order."""
    for batch in batched(devices, 64, strict=False):
        session = object_session(batch[0])
        if session is None:
            for device in batch:
                yield device, device.parameters
            continue
        # The topology already owns these instances. Fetch just their IDs to populate
        # the relationships on those same instances, without re-reading all columns.
        ids = [d.id for d in batch]
        query = session.query(Device).filter(Device.id.in_(ids))
        # Only assigned devices can have add-in files. Keep them for the later metadata pass.
        if batch[0].segment_id is not None:
            query = query.options(selectinload(Device.addin_data))
        query.options(
            load_only(Device.id),
            selectinload(Device.module_instances),
            selectinload(Device.com_objects).selectinload(ComObject.links),
            selectinload(Device.additional_addresses),
            selectinload(Device.binary_data),
        ).all()
        # Only the XML attributes are needed. Avoid building a tracked ORM
        # instance for each parameter, often the largest collection by far.
        values: dict[int, list[_ParameterValue]] = {key: [] for key in ids}
        rows = select(
            Parameter.device_id,
            Parameter.ref_id,
            Parameter.value,
            Parameter.customized_text,
            Parameter.grant_use_by_customer,
        ).where(Parameter.device_id.in_(ids))
        for key, ref, value, text, grant in session.execute(rows):
            values[key].append(_ParameterValue(ref, value, text, grant))
        for device in batch:
            yield device, values[device.id]
        del values
        # Keep the device rows for later space/trade references, release the contents.
        for device in batch:
            session.expire(
                device,
                [
                    "module_instances",
                    "com_objects",
                    "additional_addresses",
                    "binary_data",
                ],
            )


def _loose_devices(installation: Installation) -> list[Device]:
    """The devices on no line (unassigned in the editor), by id. A project has one installation,
    whose devices they are."""
    session = object_session(installation)
    if session is None:
        return []
    return (
        session.query(Device)
        .filter(Device.segment_id.is_(None))
        .order_by(Device.id)
        .all()
    )


def _reserve_source_identities(ids: _ExportIds, installation: Installation) -> None:
    """Reserve the imported ids and Puids of ``installation``'s elements (see :class:`_ExportIds`),
    including those of the unassigned devices, which are written verbatim."""
    for device in _loose_devices(installation):
        ids.reserve("DI", device, device.source_id, device.puid)
    for raw in installation.unassigned_devices_xml or []:
        try:
            element = ET.fromstring(raw)
        except ET.ParseError:
            continue
        owner = ("unassigned", element.get("Id", ""))
        puid = element.get("Puid", "")
        ids.reserve(
            "DI", owner, element.get("Id", ""), int(puid) if puid.isdigit() else None
        )
    for area in installation.areas:
        ids.reserve("A", area, area.source_id, area.puid)
        for line in area.lines:
            ids.reserve("L", line, line.source_id, line.puid)
            for segment in line.segments:
                ids.reserve("S", segment, segment.source_id, segment.puid)
                for device in segment.devices:
                    ids.reserve("DI", device, device.source_id, device.puid)
    for group_range in installation.group_ranges:
        ids.reserve("GR", group_range, group_range.source_id, group_range.puid)
        for ga in group_range.group_addresses:
            ids.reserve("GA", ga, ga.source_id, ga.puid)
    for space in installation.spaces:
        ids.reserve("BP", space, space.source_id, space.puid)
        for function in space.functions:
            ids.reserve("F", function, function.source_id, function.puid)
            for ref in function.group_addresses:
                ids.reserve("GF", ref, ref.source_id, ref.puid)
    for trade in installation.trades:
        ids.reserve("T", trade, trade.source_id, trade.puid)


def _assign_ids(
    pid: str, installation: Installation | None, ids: _ExportIds | None = None
) -> tuple[dict[int, str], dict[int, str]]:
    """The group-address link tokens (``GA-n``) and device ids, imported ones kept (``ids``;
    without it, numbered in order)."""
    ids = ids or _ExportIds()
    ga_link_id: dict[int, str] = {}
    di_id: dict[int, str] = {}
    if installation is None:
        return ga_link_id, di_id
    for group_range in installation.group_ranges:
        for ga in group_range.group_addresses:
            ga_link_id[ga.id] = ids.id("GA", ga, ga.source_id)
    for area in installation.areas:
        for line in area.lines:
            for segment in sorted(line.segments, key=lambda s: (s.number, s.id)):
                for device in segment.devices:
                    di_id[device.id] = (
                        f"{pid}-0_{ids.id('DI', device, device.source_id)}"
                    )
    for device in _loose_devices(installation):
        di_id[device.id] = f"{pid}-0_{ids.id('DI', device, device.source_id)}"
    return ga_link_id, di_id


def _unassigned_device_ids(installation: Installation) -> set[str]:
    """The ``@Id`` of every stored unassigned ``<DeviceInstance>``."""
    ids: set[str] = set()
    for raw in installation.unassigned_devices_xml or []:
        try:
            ids.add(ET.fromstring(raw).get("Id", ""))
        except ET.ParseError:
            continue
    ids.discard("")
    return ids


def _id_suffix(ref: str) -> str:
    """The id without its project prefix (``P-04BB-0_GA-7`` -> ``GA-7``)."""
    return ref.rsplit("_", 1)[-1]


@dataclass
class _SourceRefs:
    """Imported element ids mapped to the ids this export gives them, for references kept
    verbatim in stored subtrees. ``group_address`` is keyed by the id without its project prefix
    and maps to the export's ``GA-n``; ``device`` maps a full ``DeviceInstance`` id."""

    group_address: dict[str, str] = field(default_factory=dict[str, str])
    device: dict[str, str] = field(default_factory=dict[str, str])

    @classmethod
    def build(
        cls,
        installation: Installation,
        ga_link_id: dict[int, str],
        di_id: dict[int, str],
    ) -> _SourceRefs:
        refs = cls()
        for group_range in installation.group_ranges:
            for ga in group_range.group_addresses:
                if ga.source_id and ga.id in ga_link_id:
                    refs.group_address[_id_suffix(ga.source_id)] = ga_link_id[ga.id]
        for area in installation.areas:
            for line in area.lines:
                for segment in line.segments:
                    for device in segment.devices:
                        if device.source_id and device.id in di_id:
                            refs.device[device.source_id] = di_id[device.id]
        for device in _loose_devices(installation):
            if device.source_id and device.id in di_id:
                refs.device[device.source_id] = di_id[device.id]
        for unassigned in _unassigned_device_ids(installation):
            refs.device.setdefault(unassigned, unassigned)
        return refs

    def remap(self, src: ET.Element, pid: str) -> None:
        """Rewrite the group-address and device references in ``src`` in place: ``Links`` tokens
        and ``GroupAddressRefId`` to the exported group addresses (a ``<Connector>`` whose group
        address is gone is dropped), ``DeviceRefId`` to the exported devices."""
        for el in src.iter():
            links = el.get("Links")
            if links is not None:
                kept = [
                    f"{pid}-0_{new}" if "_" in token else new
                    for token in links.split()
                    if (new := self.group_address.get(_id_suffix(token)))
                ]
                if kept:
                    el.set("Links", " ".join(kept))
                else:
                    del el.attrib["Links"]
            device = el.get("DeviceRefId")
            if device is not None and device in self.device:
                el.set("DeviceRefId", self.device[device])
        for parent in list(src.iter()):
            for child in list(parent):
                ref = child.get("GroupAddressRefId")
                if ref is None:
                    continue
                new = self.group_address.get(_id_suffix(ref))
                if new is None:
                    parent.remove(child)
                else:
                    child.set("GroupAddressRefId", f"{pid}-0_{new}")

    def remap_p2p_links(self, src: ET.Element, pid: str) -> None:
        """Rewrite each ``<P2PLink>``'s endpoints to the exported devices in place; a link with an
        endpoint whose device is gone is dropped."""
        for link in list(src):
            endpoints = list(link)
            if not endpoints or any(
                e.get("DeviceRefId") not in self.device for e in endpoints
            ):
                src.remove(link)
                continue
            for endpoint in endpoints:
                endpoint.set(
                    "DeviceRefId", self.device[endpoint.get("DeviceRefId", "")]
                )
            link_id = link.get("Id")
            if link_id:
                link.set("Id", f"{pid}-0_{_id_suffix(link_id)}")


class _Writer:
    """Builds the ``.knxproj`` XML for one target namespace (schema 14, 20, 22 or 23)."""

    def __init__(
        self,
        ns: str,
        created_by: str,
        tool_version: str,
        *,
        module_arguments: Mapping[int, Mapping[str, Sequence[tuple[str, str]]]]
        | None = None,
        group_object_trees: Mapping[int, str] | None = None,
        outdated_couplers: Collection[int] = (),
        binary_data_transform: Callable[
            [Device, Mapping[int, str]], Mapping[str, bytes]
        ]
        | None = None,
    ) -> None:
        self._ns = ns
        self._module_arguments = module_arguments or {}
        self._group_object_trees = group_object_trees or {}
        self._outdated_couplers = frozenset(outdated_couplers)
        self._binary_data_transform = binary_data_transform
        self._created_by = created_by
        self._tool_version = tool_version
        # The texts written without characters XML cannot hold.
        self.cleaned_texts: list[CleanedText] = []
        # Ids and Puids of the written elements, set per archive in write_archive.
        self._ids = _ExportIds()
        # Imported ids -> this export's ids, for references inside verbatim stored subtrees.
        self._refs = _SourceRefs()
        self._pid = ""
        self._secured: set[int] = set()
        self._default_line_id: str | None = (
            None  # Installation DefaultLine (line holding devices)
        )
        # Line row id -> its exported @Id, for the spaces' DefaultLine.
        self._line_ids: dict[int, str] = {}
        # The imported group ranges still there, for the functions' DefaultGroupRange.
        self._imported_ranges: frozenset[str] = frozenset()
        # Topology shape differs by schema: project/22 and /23 nest devices under a
        # <Segment> that carries MediumTypeRefId; project/14 and /20 put devices directly
        # under <Line> with MediumTypeRefId on the line. Emitting the wrong shape makes the
        # importer reject the topology and import no devices.
        schema = ns.rsplit("/", 1)[-1]
        self._schema = schema
        # Source schema of the project being written; set from the project in write_archive. When it
        # differs from the written schema (a cross-schema export), only the captured device
        # attributes the written schema defines are written. Defaults to the written schema (all).
        self._source_schema = schema
        self._uses_segments = schema in _SEGMENT_SCHEMAS
        # Trade@Context only exists from project/20 onward; the v10-v14 Trade_t binding has no such
        # attribute, so emitting it produces XML that fails schema-14 validation on re-read.
        self._trade_has_context = schema in {"20", "21", "22", "23"}
        # BinaryData copy-protection flag is named differently per schema: project/23 (+22) call it
        # "DoNotCopy", project/20 "AutoCopy" (same boolean meaning, per the schema docs), project/14
        # has no such attribute. Emit the right one so the export validates.
        self._binary_copy_attr = {
            "23": "DoNotCopy",
            "22": "DoNotCopy",
            "20": "AutoCopy",
        }.get(schema)
        # Folder-relative path ("BinaryData/{Id}.dat") -> raw bytes, filled while building devices.
        # ETS stores each per-device BinaryData payload as a file, not inline; these are added to the
        # archive under the project folder and must be covered by the folder signature.
        self._binary_files: dict[str, bytes] = {}
        # The application programs written (set per archive in write_archive), and the
        # RepeatIndex of their module instances, by application program id.
        self._product_members: Mapping[str, bytes] = {}
        self._repeat_indexes: dict[str, dict[str, str]] = {}

    def _topology_name(self, name: str) -> str | None:
        """The ``@Name`` of an area or line: an empty one is left out in project/22+23, as genuine
        exports do, but kept in project/14+20, whose generation rejects an area without a name in
        its project data."""
        if not name and self._uses_segments:
            return None
        return name

    def _el(self, parent: ET.Element, tag: str, **attrs: object) -> ET.Element:
        child = ET.SubElement(parent, f"{{{self._ns}}}{tag}")
        for key, value in attrs.items():
            if value is not None:
                child.set(key, str(value))
        return child

    def _root(self) -> ET.Element:
        # The importer validates the tool identity on import, so mirror a genuine export's root:
        # the two extra schema namespaces plus CreatedBy/ToolVersion (a project/14 file with only
        # the default namespace is rejected as "Invalid import data").
        root = ET.Element(f"{{{self._ns}}}KNX")
        root.set("xmlns:xsi", "http://www.w3.org/2001/XMLSchema-instance")
        root.set("xmlns:xsd", "http://www.w3.org/2001/XMLSchema")
        root.set("CreatedBy", self._created_by)
        root.set("ToolVersion", self._tool_version)
        return root

    def _serialize(self, root: ET.Element) -> bytes:
        ET.register_namespace("", self._ns)
        # Genuine exports write every project XML as UTF-8 *with* a BOM; match it byte-for-byte so
        # the importer parses the installation files (without the BOM it can silently import
        # nothing). The folder signature is computed over exactly these bytes, so it stays
        # self-consistent.
        return (
            b"\xef\xbb\xbf"
            + b'<?xml version="1.0" encoding="utf-8"?>\n'
            + xml_bytes(root, self.cleaned_texts)
        )

    def write_archive(
        self,
        dest: Path,
        project: Project,
        installation: Installation | None,
        extra_files: Mapping[str, bytes] | None,
        master_xml: bytes | None,
        master_version: int,
        certificate_signer: CertificateSigner | None = None,
        *,
        config_device_id: int | None = None,
        cipher: ProjectCipher | None = None,
        password: str | None = None,
        history_text: str | None = None,
        check_cancelled: Callable[[], None],
    ) -> tuple[SignatureAudit, list[str], bool, bool]:
        check_cancelled()
        # An imported project is written under its source id (its own id is only unique locally).
        pid = (
            project.original_project_id
            if _PROJECT_ID.fullmatch(project.original_project_id)
            else project.id
        )
        self._source_schema = project.schema_version or self._schema
        self._product_members = extra_files or {}
        self._repeat_indexes = {}
        self._ids = _ExportIds(project.last_used_puid)
        if installation is not None:
            _reserve_source_identities(self._ids, installation)
        # Taken before the new group ranges are numbered: one can get the id of a deleted range.
        self._imported_ranges = self._ids.reserved("GR")
        ga_link_id, di_id = _assign_ids(pid, installation, self._ids)
        self._config_device_id = config_device_id
        self.device_ids = di_id
        self.group_address_ids = {
            row: f"{pid}-0_{token}" for row, token in ga_link_id.items()
        }

        if master_xml is None:
            master = self._root()
            self._el(
                master, "MasterData", Id="MD-1", Version=master_version, Signature=""
            )
            master_xml = self._serialize(master)

        # Build the installation (0.xml) first: it stamps the Puids and picks the DefaultLine, both
        # of which the project.xml metadata references (LastUsedPuid must cover every Puid used).
        zero_xml = self._build_project_xml(
            pid, project, installation, ga_link_id, di_id
        )

        proj_xml = self._root()
        p = self._el(proj_xml, "Project", Id=pid)
        # The importer expects every project to carry a Guid and a LastModified timestamp; a project
        # created from scratch here has neither, and the importer then rejects the import ("Project
        # file has no valid signature"). Fall back to a fresh Guid + the current time so a
        # from-scratch export imports.
        now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")
        # Bind the Guid once: {pid}.info repeats it, and a second `uuid4()` there would disagree
        # with project.xml.
        project_guid = project.guid or str(uuid4())
        last_modified = project.last_modified or now
        info = self._el(
            p,
            "ProjectInformation",
            Name=project.name,
            GroupAddressStyle=project.group_address_style,
            Comment=project.comment or None,
            CompletionStatus=_status(project.completion_status),
            LastUsedPuid=self._ids.last_used_puid,
            Guid=project_guid,
            LastModified=last_modified,
        )
        # ProjectInformation attributes captured on import, as far as the target schema has them.
        for key, value in (project.extra_attributes or {}).items():
            if key == "CompletionStatus":
                continue  # written from its own column above
            if known(PROJECT_INFORMATION, key, self._schema):
                info.set(key, value)
        # ProjectInformation child collections captured verbatim on import, re-emitted in schema
        # order: Tags (from project/21 on), HistoryEntries, ToDoItems, ProjectTraces,
        # DeviceCertificates.
        info_subtrees = project.info_subtrees or {}
        for name in ("Tags", "HistoryEntries", "ToDoItems"):
            if name == "Tags" and int(self._schema) < 21:
                continue
            collection = (
                self._graft(info, ET.fromstring(raw))
                if (raw := info_subtrees.get(name))
                else None
            )
            if name == "HistoryEntries" and history_text:
                if collection is None:
                    collection = self._el(info, name)
                self._el(
                    collection, "HistoryEntry", Date=last_modified, Text=history_text
                )
        # Re-emit the project log verbatim so a round-trip preserves the history. The Comment is
        # written exactly as imported (stored encrypted); Date/UserName are plaintext. Skipped when the
        # project carries no traces, keeping ProjectTraces (minOccurs=0) absent.
        if config_device_id is None and project.traces:
            traces_el = self._el(info, "ProjectTraces")
            for trace in project.traces:
                self._el(
                    traces_el,
                    "ProjectTrace",
                    Date=trace.date,
                    UserName=trace.user_name,
                    Comment=trace.comment,
                )
        if raw := info_subtrees.get("DeviceCertificates"):
            self._graft(info, ET.fromstring(raw))
        # Project-level collections captured verbatim from project.xml, re-emitted after
        # ProjectInformation in schema order (Installations live in 0.xml, not here).
        from .addin_data import export_addin_data

        addin_files: Mapping[str, bytes] = {}
        if config_device_id is None:
            if raw := (project.extra_subtrees or {}).get("UserFiles"):
                self._graft(p, ET.fromstring(raw))
            addin_metadata, addin_files = export_addin_data(project, installation)
            if len(addin_metadata):
                self._graft(p, addin_metadata)
        else:
            for root in (proj_xml, zero_xml):
                for element in root.iter():
                    for key, value in element.items():
                        if (
                            key.rpartition("}")[2] in CONFIG_SECRET_ATTRIBUTES
                            or "enc1:" in value
                        ):
                            del element.attrib[key]
                    if "enc1:" in (element.text or ""):
                        element.text = None
                    if "enc1:" in (element.tail or ""):
                        element.tail = None

        own_paths = {
            "knx_master.xml",
            ".validation",
            f"{pid}.signature",
            f"{pid}.certificate",
            f"{pid}.info",
            f"{pid}/project.xml",
            f"{pid}/0.xml",
        }
        project_xml = self._serialize(proj_xml)
        zero = self._serialize(zero_xml)
        if cipher is not None:
            # The secrets are stored encrypted with the project password; the archive carries them
            # in the clear inside its (password-protected) project folder.
            project_xml = cipher.reveal(project_xml)
            zero = cipher.reveal(zero)
            check_secrets(project_xml, zero)
        # Per-device BinaryData payloads (populated while building 0.xml) are files under the project
        # folder; ETS signs the folder recursively, so include them in the signed set (and the
        # certificate then binds to a signature that covers them).
        folder_files = {
            "project.xml": project_xml,
            "0.xml": zero,
            **self._binary_files,
            **addin_files,
        }
        # The source's other project folder files (user files, data of device configuration apps).
        project_files = (
            _unzip_members(project.imported_project_files)
            if config_device_id is None
            else PackedMembers()
        )
        kept_files = {
            rel: project_files[rel]
            for rel in safe_members(project_files, "the project folder")
            if rel not in folder_files
        }
        folder_files.update(kept_files)
        # Sign the project folder so a strict import accepts it (see knxproj_signing).
        folder_signature = nls_directory_signature(folder_files)
        if folder_signature is None:
            # The file order depends on a character we have no sort key for. The vendor assembly
            # knows it, where installed; the certificate below needs the signature already.
            project_folder = {
                f"{pid}/{rel}": data for rel, data in folder_files.items()
            }
            sign_member_map(project_folder)
            folder_signature = project_folder.get(f"{pid}.signature")
        logger.debug(
            "export: project folder signed=%s (pid=%s project.xml=%d 0.xml=%d bytes)",
            folder_signature is not None,
            pid,
            len(project_xml),
            len(zero),
        )

        # Optionally obtain the project certificate (licensing proof), which binds to the folder
        # signature just computed. Done before opening the archive so a signer failure aborts cleanly.
        # Without a reliable signature there is nothing to certify; the audit below reports it.
        certificate: bytes | None = None
        check_cancelled()
        if certificate_signer is not None and folder_signature is not None:
            logger.debug("export: requesting project certificate for %s", pid)
            # The signer's project_name is echoed by the server into the certificate's
            # `CERT KNX:"..."` header, and ETS expects that to name the certificate *file*
            # (genuine archives carry `CERT KNX:"P-0532.certificate"`). Passing project.name here
            # produced a valid certificate bound to the display name, which ETS rejected as
            # uncertified. See myknx_cert.certificate_name.
            certificate = certificate_signer(
                pid, folder_signature, f"{pid}.certificate"
            )
            logger.debug(
                "export: certificate %s",
                f"{len(certificate)} bytes" if certificate else "skipped",
            )

        # Assemble every archive member first, then run the signature audit over the whole set so
        # each folder ends up with a signature: our own project folder is signed above and
        # verified here; manufacturer folders keep their (valid) catalog signatures verbatim; any
        # folder still missing a signature is signed best-effort and reported (see audit docs).
        members = PackedMembers(
            {
                "knx_master.xml": master_xml,
                f"{pid}/project.xml": project_xml,
                f"{pid}/0.xml": zero,
            }
        )
        # Genuine exports write the .signature file as raw base64 with NO BOM (verified against
        # genuine archives, e.g. P-01D2.signature / M-0002.signature). A prepended UTF-8 BOM
        # corrupts the base64 and the importer rejects the project with "Project file has no valid
        # signature".
        if folder_signature is not None:
            members[f"{pid}.signature"] = folder_signature
        # A top-level {pid}.info sits alongside the signature; strict imports look for it.
        members[f"{pid}.info"] = _project_info(
            project_guid, clean_xml_text(project.name), bool(password)
        )
        if certificate and folder_signature is not None:
            members[f"{pid}.certificate"] = certificate
            # ETS also records the validation outcome in a top-level `.validation`, with the
            # certificate inlined and the folder signature it binds to. Genuine archives carry
            # `.validation` (and no separate `.certificate`); we emit both so either reader is
            # satisfied.
            members[".validation"] = validation_record(certificate, folder_signature)
        for rel, data in {**self._binary_files, **addin_files, **kept_files}.items():
            members[f"{pid}/{rel}"] = data
        for path in safe_members(extra_files or (), "the product data"):
            if path not in own_paths:
                members.put(path, held(extra_files or {}, path))

        # Sign through the vendor assembly when available (the primary path, as in
        # OpenKNXproducer); a no-op elsewhere, where the offline audit below still covers
        # every folder.
        check_cancelled()
        sign_member_map(members)
        audit = audit_and_sign_folders(members)
        if config_device_id is None:
            missing_refs = _audit_installation_refs(members)
        else:
            (device_xml,) = (
                item
                for item in zero_xml.iterfind(".//{*}DeviceInstance")
                if item.get("Id") == di_id[config_device_id]
            )
            missing_refs = _audit_xml_refs(
                [ET.tostring(device_xml, encoding="utf-8")], members
            )
            if any(b"enc1:" in members[name] for name in members):
                raise ValueError("Unexpected sealed value")
        check_cancelled()

        # An unsigned export carries no project certificate. An empty `{pid}_M-dummy` license marker
        # in the archive root lets a licensed ETS 5 import it (ETS 5 treats any `{pid}_M-*` entry as
        # a manufacturer-signed project by name alone). ETS 6 ignores it - it requires a real
        # certificate - so this only helps ETS 5. Added after signing/auditing (root marker, not part
        # of any signed folder); a certified export does not need it.
        if certificate is None:
            members[f"{pid}_M-dummy"] = b""
        # A password-protected project carries its (signed) folder as an encrypted zip.
        if password:
            protect_project_folder(members, pid, password)

        # Written next to ``dest`` and moved over it when complete: a cancelled or failed export
        # leaves no partial archive and an existing file unchanged.
        with whole_file(dest) as partial:
            # The encrypted folder is stored as it is, like in genuine archives.
            stored = {f"{pid}.zip"} if password else set[str]()
            _write_members(partial, members, stored, check_cancelled)
        return (
            audit,
            missing_refs,
            pid not in audit.unverifiable,
            certificate is not None,
        )

    def _build_project_xml(
        self,
        pid: str,
        project: Project,
        installation: Installation | None,
        ga_link_id: dict[int, str],
        di_id: dict[int, str],
    ) -> ET.Element:
        root = self._root()
        p = self._el(root, "Project", Id=pid)
        insts = self._el(p, "Installations")
        if installation is None:
            return root
        self._refs = _SourceRefs.build(installation, ga_link_id, di_id)
        self._pid = pid
        session = object_session(installation)
        self._secured = (
            secured_group_addresses(session) if session is not None else set[int]()
        )
        # A genuine installation carries these; the importer expects them on import.
        inst = self._el(
            insts,
            "Installation",
            Name=installation.name,
            BCUKey="4294967295",
            IPRoutingLatencyTolerance="2000",
        )
        # Installation attributes captured on import (multicast/TTL/latency/sync/SplitType/backbone
        # security and keys), as far as the target schema has them; stored values override the
        # defaults set above.
        for key, value in (installation.extra_attributes or {}).items():
            if known(INSTALLATION, key, self._schema):
                inst.set(key, value)

        topo = self._el(inst, "Topology")
        # Source line id (without project prefix) -> the id this export gives the line.
        exported_lines: dict[str, str] = {}
        for area in sorted(installation.areas, key=lambda x: x.address):
            area_el = self._el(
                topo,
                "Area",
                Id=f"{pid}-0_{self._ids.id('A', area, area.source_id)}",
                Address=area.address,
                Name=self._topology_name(area.name),
                Comment=area.comment or None,
                Description=area.description or None,
                CompletionStatus=_status(area.completion_status),
                Puid=self._ids.puid(area, area.puid),
            )
            for line in sorted(area.lines, key=lambda x: x.address):
                line_id = f"{pid}-0_{self._ids.id('L', line, line.source_id)}"
                self._line_ids[line.id] = line_id
                if line.source_id:
                    exported_lines[_local_id(line.source_id)] = line_id
                segments = sorted(line.segments, key=lambda s: (s.number, s.id))
                medium = segments[0].medium_type if segments else "MT-0"
                # RF/PL DomainAddress lives on the Segment (project/22+23) or the Line (14+20);
                # on the line it is the main segment's, never a sub-segment's.
                line_domain = segments[0].domain_address if segments else None
                # project/22+23 (segments) keeps MediumTypeRefId on the Segment; project/14+20 on the Line.
                line_el = self._el(
                    area_el,
                    "Line",
                    Id=line_id,
                    Address=line.address,
                    Name=self._topology_name(line.name),
                    Comment=line.comment or None,
                    Description=line.description or None,
                    CompletionStatus=_status(line.completion_status),
                    MediumTypeRefId=None if self._uses_segments else medium,
                    DomainAddress=None if self._uses_segments else line_domain,
                    Puid=self._ids.puid(line, line.puid),
                )
                first_segment_el: ET.Element | None = None
                any_segment_aga = False
                for segment in segments:
                    if self._uses_segments:
                        container = self._el(
                            line_el,
                            "Segment",
                            Id=f"{pid}-0_{self._ids.id('S', segment, segment.source_id)}",
                            Name=segment.name or None,
                            Number=segment.number,
                            MediumTypeRefId=segment.medium_type,
                            DomainAddress=segment.domain_address,
                            # MasterSalt only exists on the project/23 Segment.
                            MasterSalt=segment.master_salt
                            if self._schema == "23"
                            else None,
                            Comment=segment.comment or None,
                            CompletionStatus=_status(segment.completion_status),
                            Description=segment.description or None,
                            Puid=self._ids.puid(segment, segment.puid),
                        )
                        if first_segment_el is None:
                            first_segment_el = container
                    else:
                        container = line_el
                    for device, parameters in _devices_for_export(segment.devices):
                        # DefaultLine points at a line that actually holds devices.
                        if self._default_line_id is None:
                            self._default_line_id = line_id
                        self._build_device(
                            container, device, di_id[device.id], ga_link_id, parameters
                        )
                    # The bus access last used for the segment, after its devices (schema order).
                    if self._uses_segments and segment.bus_access:
                        self._el(container, "BusAccess", **segment.bus_access)
                    # Each segment's own "route regardless" pass-through addresses, as the last child
                    # of the Segment (project/22+23). Keeping them per-segment avoids collapsing a
                    # multi-segment line's addresses onto the first segment.
                    if self._uses_segments:
                        seg_extra = [
                            a
                            for a in segment.additional_group_addresses.split(",")
                            if a.strip()
                        ]
                        if seg_extra:
                            any_segment_aga = True
                            agas = self._el(container, "AdditionalGroupAddresses")
                            for addr in seg_extra:
                                self._el(agas, "GroupAddress", Address=int(addr))
                # project/14+20 keep one bus access on the Line, after all its devices.
                if not self._uses_segments:
                    bus_access = next(
                        (s.bus_access for s in segments if s.bus_access), None
                    )
                    if bus_access:
                        self._el(line_el, "BusAccess", **bus_access)
                # Line-level union: on the Line for project/14+20; for project/22+23 only as a
                # fallback when no segment carried its own (a 14/20 source or a from-scratch line),
                # emitted on the first segment to avoid losing the addresses on a schema upgrade.
                line_extra = [
                    a for a in line.additional_group_addresses.split(",") if a.strip()
                ]
                if line_extra and not (self._uses_segments and any_segment_aga):
                    target = (
                        first_segment_el
                        if self._uses_segments and first_segment_el is not None
                        else line_el
                    )
                    agas = self._el(target, "AdditionalGroupAddresses")
                    for addr in line_extra:
                        self._el(agas, "GroupAddress", Address=int(addr))

        # An imported installation keeps its own DefaultLine (none if it had none, or if that line
        # is gone); otherwise the line picked above.
        if installation.default_line is not None:
            self._default_line_id = exported_lines.get(
                _local_id(installation.default_line)
            )
        if self._default_line_id is not None:
            inst.set("DefaultLine", self._default_line_id)

        # <UnassignedDevices> (schema order: last child of <Topology>, after all <Area>). Devices not
        # placed on a line, captured verbatim on import and re-grafted here so they round-trip.
        self._build_unassigned_devices(topo, installation, di_id, ga_link_id)

        self._build_locations(inst, installation, pid, di_id, ga_link_id)

        gas = self._el(inst, "GroupAddresses")
        ranges = self._el(gas, "GroupRanges")
        roots = [gr for gr in installation.group_ranges if gr.parent_id is None]
        for group_range in sorted(roots, key=lambda x: x.range_start):
            self._build_range(ranges, group_range, pid, ga_link_id)

        # <P2PLinks> (schema order: after GroupAddresses, before Trades). Point-to-point links incl.
        # their keys/endpoint security, captured verbatim on import and re-emitted here. project/20+.
        raw_p2p = installation.p2p_links_xml
        schema = self._ns.rsplit("/", 1)[-1]
        if raw_p2p and schema.isdigit() and int(schema) >= 20:
            try:
                p2p = ET.fromstring(raw_p2p)
            except ET.ParseError:
                logger.debug("skipping malformed stored P2PLinks")
            else:
                # The links name their devices by id, and the export renumbers the devices.
                self._refs.remap_p2p_links(p2p, pid)
                if len(p2p):
                    self._graft(inst, p2p)

        self._build_trades(inst, installation, di_id)
        return root

    def _build_trades(
        self,
        inst_el: ET.Element,
        installation: Installation,
        di_id: dict[int, str],
    ) -> None:
        """Emit the ``<Trades>`` tree (Gewerke) after ``GroupAddresses`` (schema order). Each Trade
        re-lists its devices as ``DeviceInstanceRef`` and nests its child trades."""
        roots = [t for t in installation.trades if t.parent_id is None]
        if not roots:
            return
        trades_el = self._el(inst_el, "Trades")
        for trade in sorted(roots, key=lambda t: (t.order, t.id)):
            self._build_trade(trades_el, trade, di_id)

    def _build_trade(
        self,
        parent: ET.Element,
        trade: Trade,
        di_id: dict[int, str],
    ) -> None:
        trade_el = self._el(
            parent,
            "Trade",
            Id=f"{self._pid}-0_{self._ids.id('T', trade, trade.source_id)}",
            Name=trade.name,
            Number=trade.number or None,
            Comment=trade.comment or None,
            Description=trade.description or None,
            CompletionStatus=trade.completion_status or None,
            Context=(trade.context or None) if self._trade_has_context else None,
            Puid=self._ids.puid(trade, trade.puid),
        )
        for child in sorted(trade.children, key=lambda t: (t.order, t.id)):
            self._build_trade(trade_el, child, di_id)
        for link in sorted(trade.devices, key=lambda d: (d.order, d.id)):
            ref = di_id.get(link.device_id)
            if ref is not None:
                self._el(trade_el, "DeviceInstanceRef", RefId=ref)
        # Refs to unassigned devices did not resolve to a TradeDevice row; re-emit them verbatim so
        # the trade's membership round-trips (they carry their original project-prefixed @RefId).
        for ref in trade.unresolved_device_refs or []:
            self._el(trade_el, "DeviceInstanceRef", RefId=ref)

    def _build_locations(
        self,
        inst_el: ET.Element,
        installation: Installation,
        pid: str,
        di_id: dict[int, str],
        ga_link_id: dict[int, str],
    ) -> None:
        # Installation_t requires a <Locations> element (not optional), so emit the container even
        # when the project has no spaces; ETS reads an empty Locations without complaint.
        locs = self._el(inst_el, "Locations")
        roots = [s for s in installation.spaces if s.parent_id is None]
        for space in sorted(roots, key=lambda s: (s.order, s.id)):
            self._build_space(locs, space, pid, di_id, ga_link_id)

    def _build_space(
        self,
        parent: ET.Element,
        space: Space,
        pid: str,
        di_id: dict[int, str],
        ga_link_id: dict[int, str],
    ) -> None:
        sp = self._el(
            parent,
            "Space",
            Type=space.space_type or "Room",
            Id=f"{pid}-0_{self._ids.id('BP', space, space.source_id)}",
            Name=space.name,
            Number=space.number or None,
            Usage=master_data_usage(space.usage),
            Description=space.description or None,
            Comment=space.comment or None,
            CompletionStatus=_status(space.completion_status),
            DefaultLine=self._line_ids.get(space.default_line_id or 0),
            Context=space.context or None,
            Puid=self._ids.puid(space, space.puid),
        )
        # The Space content model is a strict sequence: nested Space* first, then DeviceInstanceRef*,
        # then Function*. Emitting DeviceInstanceRef/Function before child spaces violates the schema.
        for child in sorted(space.children, key=lambda s: (s.order, s.id)):
            self._build_space(sp, child, pid, di_id, ga_link_id)
        for device in space.devices:
            if device.id in di_id:
                self._el(sp, "DeviceInstanceRef", RefId=di_id[device.id])
        for fn in sorted(space.functions, key=lambda f: (f.order, f.id)):
            function_id = self._ids.id("F", fn, fn.source_id)
            fn_el = self._el(
                sp,
                "Function",
                Id=f"{pid}-0_{function_id}",
                Name=fn.name,
                Type=fn.function_type or None,
                Comment=fn.comment or None,
                Description=fn.description or None,
                CompletionStatus=_status(fn.completion_status),
                Implements=fn.implements or None,
                Number=fn.number or None,
                DefaultGroupRange=self._default_group_range(fn, pid),
                Context=fn.context or None,
                Puid=self._ids.puid(fn, fn.puid),
            )
            links = [
                fga for fga in fn.group_addresses if fga.group_address_id in ga_link_id
            ]
            # Each group address's role in the function, from the function type, as genuine
            # exports have it (a link made in the editor stores none).
            roles = function_roles(
                fn.function_type,
                [(fga.role, fga.group_address.datapoint_type) for fga in links],
            )
            for fga, role in zip(links, roles, strict=True):
                # GroupAddressRef_t requires Name and Puid (schema); the importer crashes building
                # the buildings tree when they are missing. A new Id is numbered in the project
                # (``GF-1``, ``GF-2``, …) as genuine exports write it; the importer rejects one
                # scoped under the function.
                ref_id = self._ids.id("GF", fga, fga.source_id)
                self._el(
                    fn_el,
                    "GroupAddressRef",
                    Id=f"{pid}-0_{ref_id}",
                    Name=fga.name,
                    RefId=f"{pid}-0_{ga_link_id[fga.group_address_id]}",
                    Role=role or None,
                    Context=fga.context or None,
                    Puid=self._ids.puid(fga, fga.puid),
                )

    def _default_group_range(self, function: Function, pid: str) -> str | None:
        """The id of the function's default group range, None when that range is gone. The function
        names it as the source did, and an imported range keeps its id."""
        local = _local_id(function.default_group_range)
        return f"{pid}-0_{local}" if local in self._imported_ranges else None

    def _build_device(
        self,
        line_el: ET.Element,
        device: Device,
        device_id: str,
        ga_link_id: dict[int, str],
        parameters: Sequence[Parameter | _ParameterValue],
    ) -> None:
        di = self._el(
            line_el,
            "DeviceInstance",
            Id=device_id,
            Address=device.address,
            Name=device.name,
            ProductRefId=device.product_ref_id,
            Hardware2ProgramRefId=device.hardware2program_ref_id,
            Comment=device.comment or None,
            Description=device.description or None,
            CompletionStatus=_status(device.completion_status),
            InstallationHints=installation_hints(device) or None,
            LastModified=device.last_modified or None,
            # Commissioning state ("loaded" ticks + serial / last download). Emit the flags
            # only when set; an absent attribute means "not loaded" (matching genuine exports and
            # round-trips).
            SerialNumber=device.serial_number or None,
            LastDownload=device.last_download or None,
            IndividualAddressLoaded="true"
            if device.individual_address_loaded
            else None,
            ApplicationProgramLoaded="true"
            if device.application_program_loaded
            else None,
            CommunicationPartLoaded="true"
            if device.communication_part_loaded
            and device.id not in self._outdated_couplers
            else None,
            MediumConfigLoaded="true" if device.medium_config_loaded else None,
            ParametersLoaded="true" if device.parameters_loaded else None,
            Puid=self._ids.puid(device, device.puid),
        )
        # DeviceInstance attributes captured verbatim on import (everything the columns above don't
        # cover). To the schema they came from all are written, to another one those it defines,
        # without what the device was loaded with (see LOADED_IMAGE).
        same_schema = self._schema == self._source_schema
        for key, value in (device.extra_attributes or {}).items():
            if key in ("InstallationHints", "CompletionStatus"):
                continue  # written from their own columns above
            if same_schema or (
                key not in LOADED_IMAGE and known(DEVICE, key, self._schema)
            ):
                di.set(key, value)
        # The importer takes the objects the group object tree lists as the active ones when the
        # activity counts as calculated; a tree that misses one has it calculated again.
        tree = self._device_tree(device)
        if di.get("IsActivityCalculated") == "true" and not tree_covers(
            tree, device.com_objects
        ):
            di.set("IsActivityCalculated", "false")
        # Every parameter value and group object of a module instance is written with the
        # <ModuleInstance> of the device it belongs to (a project file has no other); one of an
        # instance the evaluated application no longer reaches (left from an earlier
        # configuration) is not written, as the importers cannot place it.
        instances = self._device_module_instances(device)
        written_instances = {instance_id for instance_id, _, _ in instances}
        evaluated = device.id in self._module_arguments
        # Genuine exports order the device's children ParameterInstanceRefs, then
        # ComObjectInstanceRefs.
        # NOTE: unlike ComObjectInstanceRef (a RELIDREF), ParameterInstanceRef/@RefId is the FULL
        # id ("M-XXXX_A-..._P-n_R-m"); the importer reconstructs it via its parameter-id parser and
        # crashes (IndexOutOfRange in ParameterRefId.GetLongId) on a stripped id, dropping every
        # device.
        params_written = [
            param
            for param in parameters
            if not evaluated
            or (instance := _module_instance_of(param.ref_id)) is None
            or instance in written_instances
        ]
        if len(params_written) < len(parameters):
            logger.debug(
                "skipping %d values of module instances device %s has not",
                len(parameters) - len(params_written),
                device.address,
            )
        if params_written:
            params = self._el(di, "ParameterInstanceRefs")
            for param in params_written:
                self._el(
                    params,
                    "ParameterInstanceRef",
                    RefId=param.ref_id,
                    Value=param.value,
                    CustomizedText=param.customized_text or None,
                    GrantUseByCustomer=param.grant_use_by_customer or None,
                )
        # Emit a <ComObjectInstanceRef> only for objects an export writes: those with a
        # link or a per-instance override (the !HasDefaultValues condition). An active-but-unlinked
        # object is carried by <GroupObjectTree>/@GroupObjectInstances and re-materialised on import,
        # so writing a COIR for it too would diverge from genuine exports. Fallback: an object the
        # tree does NOT cover (a from-scratch device has no tree) is still emitted so its
        # instantiation is not lost.
        tree_instances = _group_object_tree_instances(tree)
        pending: list[tuple[ComObject, str, str]] = []
        for co in device.com_objects:
            # Genuine exports order the sending link first; our ComObjectLink.is_sending marks it.
            ordered = sorted(co.links, key=lambda link: not link.is_sending)
            links = " ".join(
                ga_link_id[link.group_address_id]
                for link in ordered
                if link.group_address_id in ga_link_id
            )
            # RefId is a RELIDREF (app-program parent stripped); the full id would make the importer
            # unable to resolve the com-object and drop the whole device. Prefer the instance's own
            # ref id: for a module-based application ``ref_id`` is the shared definition, so writing
            # it collapses the instances onto one id that no longer resolves to a ModuleInstance.
            ref = _relidref(co.instance_ref_id or co.ref_id)
            if not (co.links or _has_override(co) or ref not in tree_instances):
                continue
            instance = _module_instance_of(ref)
            if instance is not None and instance not in written_instances:
                logger.warning(
                    "skipping group object %s of module instance %s the device has not",
                    ref,
                    instance,
                )
                continue
            pending.append((co, ref, links))
        # An empty <ComObjectInstanceRefs> violates the schema, so only open it when non-empty.
        if pending:
            refs = self._el(di, "ComObjectInstanceRefs")
            for co, ref, links in pending:
                # ChannelId (``CH-n``, already relative) places the object in its application channel.
                # Links is omitted when unlinked. Each flag is emitted only when set (non-None): our
                # stored flags are the effective flags, so a user override survives export/re-import;
                # a reconcile-added object with all-None flags emits none and inherits the app default.
                # Before project/20 the links are <Connectors> instead of attributes.
                acknowledged = exported_acknowledgements(co, ga_link_id)
                as_attributes = int(self._schema) >= 20
                ref_el = self._el(
                    refs,
                    "ComObjectInstanceRef",
                    RefId=ref,
                    ChannelId=co.channel_id,
                    Text=co.text_override or None,
                    FunctionText=co.function_text_override or None,
                    Description=co.description_override or None,
                    Priority=co.priority or None,
                    DatapointType=co.datapoint_type_override or None,
                    Acknowledges=acknowledged if as_attributes else None,
                    Links=(links or None) if as_attributes else None,
                    ReadFlag=_enable(co.read_flag_override),
                    WriteFlag=_enable(co.write_flag_override),
                    CommunicationFlag=_enable(co.communication_flag_override),
                    TransmitFlag=_enable(co.transmit_flag_override),
                    UpdateFlag=_enable(co.update_flag_override),
                    ReadOnInitFlag=_enable(co.read_on_init_flag_override),
                )
                if links and not as_attributes:
                    self._build_connectors(ref_el, links, acknowledged or "")
        # <ChannelInstances> (schema order: after ComObjectInstanceRefs, before ModuleInstances).
        # Channel-instance names/overrides, captured verbatim on import and re-emitted here.
        self._build_device_subtree(di, device, "ChannelInstances")
        # <ModuleInstances> (schema order: after ComObjectInstanceRefs). Module-based devices
        # (e.g. the MDT DALI gateway: 16 group + 64 ECG repeating modules) carry their config in
        # module-scoped ParameterInstanceRefs, which reference these instances by their relative
        # @Id; without the block ETS can't resolve those refs. The on-disk @RefId is the instance_id
        # with its trailing "_MI-<n>" removed (RELID/RELIDREF, relative to the DeviceInstance).
        self._build_module_instances(di, device, instances)
        # <GroupObjectTree> (schema order: after ModuleInstances, before BinaryData). The channel/
        # folder grouping of the device's group objects, captured verbatim on import and re-emitted
        # here so it round-trips (issue #14); xknxproject gives only a part of it.
        self._build_group_object_tree(di, device)
        # <AdditionalAddresses> (schema order: after GroupObjectTree, before BinaryData). Extra
        # individual addresses a coupler/interface reserves, captured on import and re-emitted here.
        self._build_additional_addresses(di, device)
        # <BinaryData> (schema order: later still). A DCA's persisted state (e.g. the MDT DALI
        # "DaliGC16-Backup-Store") lives here; re-emit it verbatim so it round-trips.
        if self._config_device_id in (None, device.id):
            self._build_binary_data(di, device, device_id, ga_link_id)
        # <IPConfig> (schema order: after BinaryData, before Security). IP interface/router config
        # (assign method, static IP/subnet/gateway/MAC), captured verbatim on import and re-emitted.
        self._build_ip_config(di, device)
        # <Security> (schema order: after IPConfig, before BusInterfaces). The device's tool key,
        # authentication code, management password and sequence number, captured on import; without
        # them a secure device can no longer be programmed after the project is imported back.
        self._build_device_security(di, device)
        # <BusInterfaces> then <RfFastAckSlots> (schema order: after Security, the last children of
        # DeviceInstance). Bus-interface endpoints (incl. their secure config) and RF fast-ack slots,
        # captured verbatim on import and re-emitted here.
        self._build_device_subtree(di, device, "BusInterfaces")
        self._build_device_subtree(di, device, "RfFastAckSlots")

    def _build_connectors(
        self, ref_el: ET.Element, links: str, acknowledged: str
    ) -> None:
        """The group addresses ``links`` of a group object as project/14 has them: the first, the
        sending one, as ``<Send>``, the others as ``<Receive>``."""
        connectors = self._el(ref_el, "Connectors")
        for index, link in enumerate(links.split()):
            self._el(
                connectors,
                "Receive" if index else "Send",
                GroupAddressRefId=f"{self._pid}-0_{link}",
                Acknowledge="true" if link in acknowledged.split() else None,
            )

    def _build_ip_config(self, di: ET.Element, device: Device) -> None:
        """Re-emit the device's captured ``<IPConfig>`` attributes. Skipped when the device has none.

        The stored dict holds only the attributes present in the source (local names), so emitting
        them verbatim is a lossless round-trip. ``_el`` writes each as a string attribute."""
        if device.ip_config:
            self._el(di, "IPConfig", **device.ip_config)

    def _build_device_security(self, di: ET.Element, device: Device) -> None:
        """Re-emit the device's captured ``<Security>`` under ``di``, keeping what the target schema
        defines: ``@UnicastBroadcastBlocking`` exists from project/20 on and ``@LoadedMasterSalt``
        from project/21 on, while the ``<Role>`` children only exist in project/14. A malformed
        stored element is skipped rather than aborting the export."""
        raw = (device.extra_subtrees or {}).get("Security")
        if not raw:
            return
        try:
            src = ET.fromstring(raw)
        except ET.ParseError:
            logger.debug("skipping malformed stored Security for device %s", device.id)
            return
        schema = self._ns.rsplit("/", 1)[-1]
        version = int(schema) if schema.isdigit() else 0
        dropped = {
            name
            for name, since in (
                ("UnicastBroadcastBlocking", 20),
                ("LoadedMasterSalt", 21),
            )
            if version < since
        }
        el = self._el(di, "Security")
        for key, value in src.attrib.items():
            if _localname(key) not in dropped:
                el.set(_localname(key), value)
        if version < 20:
            for child in src:
                self._graft(el, child)

    def _build_additional_addresses(self, di: ET.Element, device: Device) -> None:
        """Re-emit the device's extra individual addresses (``<AdditionalAddresses>``), e.g. the
        addresses a coupler or IP interface reserves. Skipped when the device has none.

        ``Address`` is optional in project/22+23 but required in project/14+20, so an address-less
        entry (only possible from a 22/23 source) is dropped when exporting to an older schema — it
        cannot be represented there and would make the archive schema-invalid."""
        entries = [
            addr
            for addr in device.additional_addresses
            if self._uses_segments or addr.address is not None
        ]
        if not entries:
            return
        container = self._el(di, "AdditionalAddresses")
        for addr in entries:
            self._el(
                container,
                "Address",
                Address=addr.address,
                # Written also when empty, as genuine exports do.
                Name=addr.name,
                Description=addr.description or None,
                Comment=addr.comment or None,
            )

    def _build_device_subtree(self, di: ET.Element, device: Device, name: str) -> None:
        """Re-emit a captured verbatim DeviceInstance subtree (ChannelInstances/BusInterfaces/
        RfFastAckSlots) under ``di``. Only from project/20 onward (older schemas lack them); a
        malformed stored subtree is skipped rather than aborting the export."""
        raw = (device.extra_subtrees or {}).get(name)
        if not raw:
            return
        schema = self._ns.rsplit("/", 1)[-1]
        if not (schema.isdigit() and int(schema) >= 20):
            return
        try:
            src = ET.fromstring(raw)
        except ET.ParseError:
            logger.debug("skipping malformed stored %s for device %s", name, device.id)
            return
        # A bus interface's Connectors name group addresses by id, which the export renumbers.
        self._refs.remap(src, self._pid)
        for channel in src.iter("ChannelInstance"):
            # An id that names its device: a copy has the one of its source.
            if part := _IN_DEVICE.fullmatch(channel.get("Id", "")):
                channel.set("Id", f"{di.get('Id')}_{part[1]}")
        self._graft(di, src)

    def _device_tree(self, device: Device) -> str:
        """The device's ``<GroupObjectTree>``: the one given for it, else the stored one."""
        return self._group_object_trees.get(device.id) or device.group_object_tree

    def _build_group_object_tree(self, di: ET.Element, device: Device) -> None:
        """Re-emit the device's captured ``<GroupObjectTree>`` under ``di`` in the target namespace.

        The stored string is the namespace-stripped subtree from import; rebuild it element by
        element so every tag gets the exporter's namespace and the nesting, order and attributes
        (Type/RefId/Text/GroupObjectInstances) are preserved exactly. Best-effort: a malformed
        stored tree is skipped rather than aborting the export.
        """
        raw = self._device_tree(device)
        if not raw:
            return
        # DeviceInstance/GroupObjectTree only exists from project/20 onward; project/14 (ETS4/5 old
        # schema) has no such element, so emitting it there produces XML the importer rejects. Skip
        # it for schemas below 20 rather than write an invalid tree.
        schema = self._ns.rsplit("/", 1)[-1]
        if not (schema.isdigit() and int(schema) >= 20):
            logger.debug(
                "schema %s has no GroupObjectTree; skipping for device %s",
                schema,
                device.id,
            )
            return
        try:
            src = ET.fromstring(raw)
        except ET.ParseError:
            logger.debug(
                "skipping malformed stored GroupObjectTree for device %s", device.id
            )
            return
        # Prune @GroupObjectInstances to the device's current active com-object set so a channel
        # removed since import is not resurrected on re-import (reconciliation deletes the row but
        # the stored tree is verbatim). A no-op for a straight round-trip (active set == imported
        # tree); a newly-activated object the tree lacks survives as a ComObjectInstanceRef above.
        # With no com-objects there is no active-set information (import always materialises the
        # tree's instances into com_objects), so re-emit verbatim rather than empty every node.
        if not device.com_objects:
            self._graft(di, src)
            return
        active = {
            _relidref(co.instance_ref_id or co.ref_id) for co in device.com_objects
        }
        self._graft_group_object_tree(di, src, active)

    def _graft_group_object_tree(
        self, parent: ET.Element, src: ET.Element, active: set[str]
    ) -> ET.Element:
        """Like :meth:`_graft`, but drop ``@GroupObjectInstances`` tokens not in ``active``."""
        el = ET.SubElement(parent, f"{{{self._ns}}}{_localname(src.tag)}")
        for key, value in src.attrib.items():
            name = _localname(key)
            if name == "GroupObjectInstances":
                kept = " ".join(tok for tok in value.split() if tok in active)
                if not kept:
                    continue
                value = kept
            el.set(name, value)
        for child in src:
            self._graft_group_object_tree(el, child, active)
        return el

    def _graft(self, parent: ET.Element, src: ET.Element) -> ET.Element:
        """Append a namespaced deep copy of ``src`` (a namespace-stripped element) under ``parent``."""
        el = ET.SubElement(parent, f"{{{self._ns}}}{_localname(src.tag)}")
        for key, value in src.attrib.items():
            el.set(_localname(key), value)
        for child in src:
            self._graft(el, child)
        return el

    def _build_unassigned_devices(
        self,
        topo: ET.Element,
        installation: Installation,
        di_id: dict[int, str],
        ga_link_id: dict[int, str],
    ) -> None:
        """``<UnassignedDevices>`` under ``topo`` (last child of ``<Topology>``): the devices on no
        line, then the captured ones of the import. Each stored string is a namespace-stripped
        ``<DeviceInstance>`` subtree, re-grafted in the target namespace. Skipped when there are
        none.

        The captured subtrees carry project/20+ elements (e.g. GroupObjectTree, IPConfig), so they
        are left out of a project/14 rather than writing XML the importer would reject. The devices
        on no line are written as those on a line are, with what the schema defines."""
        stored = (
            installation.unassigned_devices_xml or []
            if self._config_device_id is None
            else []
        )
        schema = self._ns.rsplit("/", 1)[-1]
        if stored and not (schema.isdigit() and int(schema) >= 20):
            logger.debug("captured unassigned devices left out for schema %s", schema)
            stored = []
        loose = _loose_devices(installation)
        if not stored and not loose:
            return
        container = self._el(topo, "UnassignedDevices")
        for device, parameters in _devices_for_export(loose):
            self._build_device(
                container, device, di_id[device.id], ga_link_id, parameters
            )
        for raw in stored:
            try:
                src = ET.fromstring(raw)
            except ET.ParseError:
                logger.debug("skipping malformed stored UnassignedDevices entry")
                continue
            # Kept with their own id, but their links name renumbered group addresses.
            self._refs.remap(src, self._pid)
            self._graft(container, src)

    def _repeat_index(self, device: Device, instance_id: str) -> str:
        return device_repeat_index(
            device, instance_id, self._product_members, self._repeat_indexes
        )

    def _device_module_instances(
        self, device: Device
    ) -> list[tuple[str, str, ModuleInstance | None]]:
        return device_module_instances(device, self._module_arguments)

    def _build_module_instances(
        self,
        di: ET.Element,
        device: Device,
        instances: Sequence[tuple[str, str, ModuleInstance | None]],
    ) -> None:
        if not instances:
            return
        container = self._el(di, "ModuleInstances")
        computed = {
            _relidref(instance_id): arguments
            for instance_id, arguments in self._module_arguments.get(
                device.id, {}
            ).items()
        }
        for relative, instance_id, mi in instances:
            arguments = (mi.arguments if mi is not None else None) or [
                {"ref_id": ref_id, "value": value}
                for ref_id, value in computed.get(relative, ())
            ]
            module = self._el(
                container,
                "ModuleInstance",
                # Relative, like the group object refs that name the instance; a device added in
                # the editor stores the full id.
                Id=relative,
                # The Module the instance is of; for a submodule instance, as genuine exports
                # write it, the Module of the instance it is in (``MD-4_M-15`` for
                # ``MD-4_M-15_MI-1_SM-1_M-1_MI-1-1-1``).
                RefId=_relidref(re.sub(r"_MI-.*$", "", instance_id)),
                # A device added in the editor has none stored: the importer needs one.
                RepeatIndex=(mi.repeat_index if mi is not None else "")
                or self._repeat_index(device, instance_id)
                or None,
            )
            if arguments:
                args = self._el(module, "Arguments")
                for arg in arguments:
                    self._el(
                        args,
                        "Argument",
                        RefId=arg.get("ref_id"),
                        Value=arg.get("value", ""),
                    )

    def _build_binary_data(
        self,
        di: ET.Element,
        device: Device,
        device_id: str,
        ga_link_id: Mapping[int, str],
    ) -> None:
        entries = {bd.name: bd for bd in device.binary_data}
        payloads = {name: bd.data for name, bd in entries.items()}
        if self._binary_data_transform is not None:
            payloads.update(self._binary_data_transform(device, ga_link_id))
        if not payloads:
            return
        container = self._el(di, "BinaryData")
        for name, data in payloads.items():
            bd = entries.get(name)
            entry_id = f"{device_id}_{_encode_binary_name(name)}"
            copy_flag = (
                {self._binary_copy_attr: "true" if bd and bd.do_not_copy else "false"}
                if self._binary_copy_attr is not None
                else {}
            )
            self._el(
                container,
                "BinaryData",
                Id=entry_id,
                Name=name,
                RefId=bd.ref_id or None if bd else None,
                **copy_flag,
            )
            if data:
                self._binary_files[f"BinaryData/{entry_id}.dat"] = data

    def _build_range(
        self,
        parent: ET.Element,
        group_range: GroupRange,
        pid: str,
        ga_link_id: dict[int, str],
    ) -> None:
        gr_el = self._el(
            parent,
            "GroupRange",
            Id=f"{pid}-0_{self._ids.id('GR', group_range, group_range.source_id)}",
            RangeStart=group_range.range_start,
            RangeEnd=group_range.range_end,
            Name=group_range.name,
            Comment=group_range.comment or None,
            Description=group_range.description or None,
            # Coupler pass-through flag; emit only when set (absent means filtered).
            Unfiltered="true" if group_range.unfiltered else None,
            Security=group_range.security_mode or None,
            Puid=self._ids.puid(group_range, group_range.puid),
        )
        # GroupRange_t is a strict sequence: nested GroupRange* first, then GroupAddress*. Emitting
        # addresses before child ranges violates the schema when a range holds both (Free style).
        for child in sorted(group_range.children, key=lambda x: x.range_start):
            self._build_range(gr_el, child, pid, ga_link_id)
        for ga in sorted(group_range.group_addresses, key=lambda x: x.address):
            # Heal a stored datapoint type to ETS token form; a value ETS cannot open is rejected
            # loudly, naming the group address so the user can fix it.
            try:
                datapoint_type = normalize_datapoint_type(ga.datapoint_type)
            except ValueError as exc:
                raise ValueError(f"group address {ga.name!r}: {exc}") from exc
            self._el(
                gr_el,
                "GroupAddress",
                Id=f"{pid}-0_{ga_link_id[ga.id]}",
                Address=ga.address,
                Name=ga.name,
                Description=ga.description or None,
                Comment=ga.comment or None,
                DatapointType=datapoint_type,
                Central="true" if ga.central else None,
                Unfiltered="true" if ga.unfiltered else None,
                Global="true" if ga.is_global else None,
                Security=ga.security_mode or None,
                Key=ga.security_key
                if ga.security_key is not None
                and exports_key(ga, ga.id in self._secured)
                else None,
                Context=ga.context or None,
                Puid=self._ids.puid(ga, ga.puid),
            )


def device_repeat_index(
    device: Device,
    instance_id: str,
    product_members: Mapping[str, bytes],
    cache: dict[str, dict[str, str]],
) -> str:
    """The ``RepeatIndex`` of the module instance ``instance_id`` of ``device``, from its
    application program in ``product_members`` (see :func:`module_repeat_indexes`); ``""`` when
    that is not there. ``cache`` holds parsed maps per application id for the export."""
    parts = instance_id.split("_")
    app_id = (
        f"{parts[0]}_{parts[1]}"
        if len(parts) >= 3 and parts[0].startswith("M-")
        else device.application_program_ref_id or ""
    )
    if not app_id:
        return ""
    indexes = cache.get(app_id)
    if indexes is None:
        data = product_members.get(f"{app_id.split('_', 1)[0]}/{app_id}.xml")
        try:
            indexes = (
                repeat_index_cache.get(data, module_repeat_indexes) if data else {}
            )
        except ET.ParseError:
            indexes = {}
        cache[app_id] = indexes
    return indexes.get(_relidref(instance_id), "")


def device_module_instances(
    device: Device,
    module_arguments: Mapping[int, Mapping[str, Sequence[tuple[str, str]]]],
) -> list[tuple[str, str, ModuleInstance | None]]:
    """The module instances an export writes for ``device``, each as ``(relative id, id as stored
    or evaluated, stored row or None)``: the stored ones and those of its evaluated application
    (``module_arguments``) the stored ones lack. A project file has a ``<ModuleInstance>`` for
    every instance the application reaches, so a device saved before its module instances were
    stored, or with one missing, still has the values and group objects of each instance written
    with it, all instances in the order of a project file (see :func:`_instance_order`); a device
    whose stored instances are complete, each submodule instance before the instance it is in, is
    written as stored."""
    instances: list[tuple[str, str, ModuleInstance | None]] = [
        (_relidref(mi.instance_id), mi.instance_id, mi)
        for mi in device.module_instances
    ]
    known = {instance_id for instance_id, _, _ in instances}
    complete = True
    for instance_id in module_arguments.get(device.id, {}):
        relative = _relidref(instance_id)
        if relative not in known:
            instances.append((relative, instance_id, None))
            known.add(relative)
            complete = False
    if not complete or not _submodule_instances_first(
        instance_id for instance_id, _, _ in instances
    ):
        # In the order of a project file (see _instance_order); a device added in the
        # editor stores its submodule instances after the instance they are in.
        instances.sort(key=lambda instance: _instance_order(instance[0]))
    return instances


# Object-model id/ref helpers shared with the ETS project-store serializer
# (:mod:`project_store_serialize`), which emits the same model in a different stream shape.
assign_ids = _assign_ids
audit_xml_refs = _audit_xml_refs
encode_binary_name = _encode_binary_name
enable = _enable
group_object_tree_instances = _group_object_tree_instances
has_override = _has_override
heal_extra_files = _heal_extra_files
localname = _localname
loose_devices = _loose_devices
module_instance_of = _module_instance_of
module_instances_in = _module_instances_in
relidref = _relidref
