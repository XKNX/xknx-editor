"""SMARTtouch project creation, inspection and file exchange from local product data."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from xknxeditor.app.languages import product_language
from xknxeditor.app.plugin_params import PluginParameter, PluginSectionView
from xknxeditor.app.plugin_providers import (
    NativeConfiguration,
    NativeObject,
    PluginCapabilities,
)
from xknxeditor.app.title_case import title_case
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.vendor.rcp import (
    Channel,
    CommunicationObject,
    ObjectFlags,
    Panel,
    RcpError,
    Setting,
    read_panel,
    read_project,
)
from xknxeditor.vendor.rcp.assets import Language
from xknxeditor.vendor.rcp.cache import ProductCache
from xknxeditor.vendor.rcp.compiler import compile_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor
from xknxeditor.vendor.rcp.image import Image
from xknxeditor.vendor.rcp.pdb import Database
from xknxeditor.vendor.rcp.prepare import prepare_image, qualify
from xknxeditor.vendor.rcp.profiles import Profile, profile_for_order, project_profile
from xknxeditor.vendor.rcp.project import Project, packaged, unpack_project
from xknxeditor.vendor.rcp.recovery_snapshot import MAGIC as RECOVERY_MAGIC
from xknxeditor.vendor.rcp.recovery_snapshot import Snapshot

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.download.project_data import GroupObjectLink

STORED_BLOB_NAME = "SystemBDownload"
# The RCP tool's installer in the ABB Library.
PRODUCT_DATA_URL = (
    "https://search.abb.com/library/Download.aspx?DocumentID=9AKK108466A4787"
)


def project_import_required() -> str:
    """Explain which project import accepts a replacement configuration."""
    from xknxeditor.app.plugins.project.messages import S

    return S.RCP_PROJECT_IMPORT_ONLY


_LOGGER = logging.getLogger("xknxeditor.vendor.rcp")
_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")
_FLAG_LETTERS = "CRWTUI"
_CACHE: OrderedDict[bytes, tuple[Database | None, Panel | str]] = OrderedDict()
_PROFILES: OrderedDict[bytes, Profile] = OrderedDict()
_CACHE_SIZE = 4
_APPLICATION = re.compile(r"M-(?:0002|0007)_A-(6136|6936)-(10|22|30)-[A-Z0-9-]+")


def stored_panel(
    data: bytes,
    database: Database | None = None,
    opened: Project | Editor | None = None,
) -> Panel:
    """The panel of the ``SystemBDownload`` data ``data`` (already open as ``opened``), read
    once per content; with its product data ``database``, with the object types the
    parameters give."""
    key = hashlib.sha256(data).digest()
    entry = _CACHE.get(key)
    if entry is None or entry[0] is not database:
        try:
            result = _typed_panel(data if opened is None else opened, database)
        except RcpError as exc:
            result = str(exc)
        _CACHE[key] = (database, result)
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    else:
        _CACHE.move_to_end(key)
        result = entry[1]
    if isinstance(result, str):
        raise RcpError(result)
    return result


def _stored_profile(data: bytes, project: Project | None = None) -> Profile:
    """The profile of the ``SystemBDownload`` data ``data`` (already open as ``project``),
    read once per content."""
    key = hashlib.sha256(data).digest()
    profile = _PROFILES.get(key)
    if profile is None:
        profile = project_profile(Project(data) if project is None else project)
        _PROFILES[key] = profile
        while len(_PROFILES) > _CACHE_SIZE:
            _PROFILES.popitem(last=False)
    else:
        _PROFILES.move_to_end(key)
    return profile


def _typed_panel(project: Project | Editor | bytes, database: Database | None) -> Panel:
    """The panel of ``project`` (or its stored data); with its product data ``database``,
    with the object types the parameters give. A project the editor cannot open or the
    product data cannot evaluate keeps its stored types."""
    if isinstance(project, Editor):
        try:
            return project.panel()
        except RcpError as exc:
            _LOGGER.warning("RCP object types taken as stored: %s", exc)
            project = project.project
    elif database is not None:
        try:
            project = project if isinstance(project, Project) else Project(project)
            return Editor(project, database).panel()
        except RcpError as exc:
            _LOGGER.warning("RCP object types taken as stored: %s", exc)
    if isinstance(project, Project):
        return read_project(project.document)
    return read_panel(project)


def _blobs(device: Device, name: str) -> list[bytes]:
    return [bytes(r.data) for r in device.binary_data if r.name == name]


def _stored(device: Device) -> bytes | None:
    blobs = _blobs(device, STORED_BLOB_NAME)
    if len(blobs) > 1:
        raise ValueError("Duplicate RCP configurations")
    return blobs[0] if blobs else None


def panel(device: Device) -> Panel:
    """The panel configuration read from ``device``'s original data."""
    return PROVIDER.panel(device)


def roles(device: Device, value: Panel) -> tuple[NativeObject, ...]:
    """The application's group objects the panel's objects are linked through: one per
    size of the panel's linked objects (or the device already has), with the group addresses
    of all the panel's objects of that size; the first sending address of the lowest-numbered of
    them is the sending one."""
    if device.app is None:
        raise ValueError("Device has no application")
    unknown = [
        obj.number
        for obj in value.objects
        if obj.size is None and any(not link.internal for link in obj.links)
    ]
    if unknown:
        from xknxeditor.app.plugins.project.messages import S

        raise ValueError(
            S.RCP_UNKNOWN_OBJECT_SIZE.format(objects=", ".join(map(str, unknown)))
        )
    catalog = ApplicationIndexer(device.app.program)
    by_size: dict[str, str] = {}
    for ref in sorted(
        catalog.com_object_refs.values(),
        key=lambda r: catalog.com_objects[r.ref_id].number,
    ):
        base = catalog.com_objects[ref.ref_id]
        by_size.setdefault((ref.object_size or base.object_size).value, ref.id)
    groups: dict[str, list[CommunicationObject]] = {}
    for obj in value.objects:
        if obj.size is not None and any(not link.internal for link in obj.links):
            groups.setdefault(obj.size, []).append(obj)
    missing = sorted(set(groups) - set(by_size))
    if missing:
        raise ValueError(
            "The application has no group object of size " + ", ".join(missing)
        )
    existing = {r.ref_id for r in device.com_object_instance_refs}
    result: list[NativeObject] = []
    for size, reference in by_size.items():
        linked = groups.get(size, [])
        if not linked and reference not in existing:
            continue
        links: dict[int, bool] = {}
        sender = False
        for obj in linked:
            for link in obj.links:
                if link.internal:
                    continue
                sending = link.sending and not sender
                sender = sender or sending
                links[link.address] = links.get(link.address, False) or sending
        result.append(
            NativeObject(
                f"size:{size}",
                reference,
                size,
                "",
                {name: any(getattr(o.flags, name) for o in linked) for name in _FLAGS},
                links=tuple(links.items()),
            )
        )
    return tuple(result)


def _flags_text(flags: ObjectFlags) -> str:
    return "".join(
        letter if getattr(flags, name) else "-"
        for letter, name in zip(_FLAG_LETTERS, _FLAGS, strict=True)
    )


def _address_text(address: int) -> str:
    from xknx.telegram import GroupAddress

    return str(GroupAddress(address))


def _with_files(capabilities: PluginCapabilities) -> PluginCapabilities:
    """``capabilities`` with the RCP tool's files: its .rcp projects and its product data."""
    from xknxeditor.app.plugins.project.messages import S

    return replace(
        capabilities,
        project_file_extension=".rcp",
        product_data_import=True,
        product_data_url=PRODUCT_DATA_URL,
        product_data_folder_hint=S.RCP_PRODUCT_FOLDER_HINT,
        plugin_config_files=False,
    )


class BuschJaegerRcpProvider:
    id = "busch-jaeger-rcp"
    blob_name = STORED_BLOB_NAME
    parameter_prefix = "busch-jaeger-rcp:"

    def product_data_status(self) -> list[dict[str, Any]]:
        return [asdict(entry) for entry in self._cache().status()]

    def import_product_data(
        self,
        paths: tuple[str, ...],
        progress: Callable[[int, int], None] | None = None,
    ) -> list[dict[str, Any]]:
        return [
            asdict(entry)
            for entry in self._cache().import_sources(
                tuple(Path(p) for p in paths), progress
            )
        ]

    @staticmethod
    def _cache() -> ProductCache:
        from xknxeditor.app.settings import config_dir

        return ProductCache(config_dir() / "rcp-product-data")

    def _missing_product_data(self, profile: Profile) -> str:
        """How to import the RCP tool's files when the product data of ``profile`` is missing,
        else ""."""
        from xknxeditor.app.plugins.project.messages import S

        if any(e.code == profile.code and e.supported for e in self._cache().status()):
            return ""
        return S.RCP_PRODUCT_DATA_MISSING.format(order_number=profile.order_number)

    def database(
        self, device: Device, project: Project | None = None
    ) -> Database | None:
        """The product data of ``device``'s panel; None while it is not imported."""
        try:
            return self._database(self.profile(device, project))
        except (ValueError, OSError):
            return None

    def _database(self, profile: Profile) -> Database | None:
        try:
            return self._cache().database(profile)
        except (ValueError, OSError):
            return None

    def panel(self, device: Device) -> Panel:
        return self._panel_view(device)[0]

    def _panel_view(
        self, device: Device, *, editable: bool = False
    ) -> tuple[Panel, Editor | None]:
        """Read the panel and, for parameter rows, reuse its graph in a local editor."""
        stored = _stored(device)
        if stored is None:
            raise RcpError("The device holds no RCP configuration")
        if stored.startswith(RECOVERY_MAGIC):
            return self.recovery_panel(device, stored), None
        project = None
        if not device.order_number and hashlib.sha256(stored).digest() not in _PROFILES:
            try:
                project = Project(stored)
                _stored_profile(stored, project)
            except RcpError:
                return stored_panel(stored, opened=project), None
        database = self.database(device, project)
        editor = None
        if editable and database is not None:
            try:
                if project is None:
                    project = Project(stored)
                self._profile(device, _stored_profile(stored, project))
                editor = Editor(project, database, culture=product_language())
            except (ValueError, OSError):
                # The read-only panel can still use the stored object types.
                database = None
        return stored_panel(stored, database, editor or project), editor

    def profile(self, device: Device, project: Project | None = None) -> Profile:
        return self._profile(
            device, None if project is None else project_profile(project)
        )

    def _profile(self, device: Device, incoming: Profile | None) -> Profile:
        """The profile of ``device``; ``incoming``, the profile of a configuration for it,
        has to match."""
        if device.app is None:
            raise RcpError("The RCP panel has no application")
        match = _APPLICATION.fullmatch(device.app.id)
        if match is None:
            raise RcpError("Unknown RCP application profile")
        if device.order_number:
            profile = profile_for_order(device.order_number)
        elif incoming is not None:
            profile = incoming
        else:
            stored = _stored(device)
            if stored is None:
                raise RcpError(
                    "The RCP panel has no recognized order number or stored profile"
                )
            profile = _stored_profile(stored)
        revision = {"10": "", "22": "101", "30": "102"}[match[2]]
        if profile.family != match[1] or profile.revision != revision:
            raise RcpError("RCP panel profile does not match the device application")
        if incoming is not None and incoming != profile:
            raise RcpError("RCP project profile does not match the device")
        return profile

    def import_project(self, device: Device, data: bytes) -> NativeConfiguration:
        project = Project(data)
        stored = packaged(data)
        incoming = _stored_profile(stored, project)
        if self.profile(device) != incoming:
            raise RcpError("RCP project profile does not match the device")
        database = self.database(device, project)
        return NativeConfiguration(
            stored,
            {},
            roles(device, stored_panel(stored, database, project)),
            replace_links=True,
        )

    def export_project(
        self,
        device: Device,
        *,
        require_readable: bool = False,
        links: Sequence[GroupObjectLink] = (),
    ) -> bytes:
        stored = self._stored_project_data(device)
        key = hashlib.sha256(stored).digest()
        project = None
        profile = _PROFILES.get(key)
        if profile is None:
            project = Project(stored)
            profile = _stored_profile(stored, project)
        else:
            with suppress(KeyError):  # another caller may already have evicted it
                _PROFILES.move_to_end(key)
        profile = self._profile(device, profile)
        if require_readable:
            database = self._database(profile)
            entry = _CACHE.get(key)
            if entry is None or entry[0] is not database:
                if project is None:
                    project = Project(stored)
                stored_panel(stored, database, project)
            else:
                with suppress(KeyError):
                    _CACHE.move_to_end(key)
                if isinstance(entry[1], str):
                    raise RcpError(entry[1])
        # The cached profile belongs to these exact bytes from a validated project.
        return unpack_project(stored)[1] if project is None else project.original_stream

    @staticmethod
    def _stored_project_data(device: Device) -> bytes:
        stored = _stored(device)
        if stored is None:
            raise RcpError("The device holds no RCP configuration")
        if stored.startswith(RECOVERY_MAGIC):
            from xknxeditor.app.plugins.project.messages import S

            raise RcpError(S.RCP_RECOVERY_READ_ONLY)
        return stored

    def _open_stored_project(self, device: Device) -> tuple[bytes, Project, Profile]:
        """Open the stored project once and check that its profile matches the device."""
        stored = self._stored_project_data(device)
        project = Project(stored)
        return stored, project, self._profile(device, _stored_profile(stored, project))

    def validate_binary_export(self, data: bytes) -> None:
        if data.startswith(RECOVERY_MAGIC):
            from xknxeditor.app.plugins.project.messages import S

            raise RcpError(S.RCP_RECOVERY_READ_ONLY)

    def validate_object_edit(self, device: Device, changes: Mapping[str, Any]) -> None:
        from xknxeditor.app.plugins.project.messages import S

        if (_stored(device) or b"").startswith(RECOVERY_MAGIC):
            raise RcpError(S.RCP_RECOVERY_READ_ONLY)
        raise RcpError(S.RCP_NATIVE_OBJECT_EDIT_REQUIRED)

    def decides_sending(self, device: Device, com_object_ref: str) -> bool:
        """Always: the links of the panel's controls say which one sends, and a download
        refuses a project that differs from them."""
        return True

    # A download refuses a device whose links in the project differ from those in its data.
    holds_links = True

    def data_for(self, device: Device, data: bytes) -> tuple[bytes, Mapping[str, str]]:
        """The project as it is, for a panel of the same model; what was read off a panel is
        that panel's only."""
        self.validate_binary_export(data)
        try:
            incoming = _stored_profile(data)
        except RcpError:
            return data, {}  # A version that is only read.
        self._profile(device, incoming)
        return data, {}

    def update_groups(
        self,
        device: Device,
        changes: Mapping[int, tuple[int, str] | None],
        *,
        other: bool = False,
    ) -> bytes | None:
        from xknxeditor.vendor.rcp.groups import update_groups

        stored = _stored(device)
        if stored is None:
            return None
        if stored.startswith(RECOVERY_MAGIC):
            self._recovery_snapshot(device, stored)
            return None
        project = Project(stored)
        self._profile(device, _stored_profile(stored, project))
        return update_groups(project, changes, other=other)

    def export_image(
        self, device: Device, communication: GroupCommunication | None
    ) -> bytes:
        _, project, profile = self._open_stored_project(device)
        return self._compile_image(device, communication, project, profile).write()

    def _compile_image(
        self,
        device: Device,
        communication: GroupCommunication | None,
        project: Project,
        profile: Profile,
    ) -> Image:
        from xknx.telegram import IndividualAddress

        database = self._database(profile) if communication is not None else None
        if communication is not None:
            from xknxeditor.download.project_data import (
                GroupObjectLink,
                with_sending_links,
            )

            expected = {
                (link.com_object_ref_id, link.group_address, link.sending)
                for link in with_sending_links(
                    [
                        GroupObjectLink(role.reference, address, sending)
                        for role in roles(device, _typed_panel(project, database))
                        for address, sending in role.links
                    ]
                )
            }
            actual = {
                (link.com_object_ref_id, link.group_address, link.sending)
                for link in communication.links
            }
            if actual != expected:
                from xknxeditor.app.plugins.project.messages import S

                raise RcpError(S.RCP_NATIVE_LINKS_DIFFER)
        if missing := self._missing_product_data(profile):
            raise RcpError(missing)
        cache = self._cache()
        language = None
        # The first generation has no system texts (no font/symbol resource).
        if (
            profile.code > 6
            and project.document.resolve(project.root.members.get("rcpSystemTexts"))
            is None
        ):
            language = Language.from_xml(cache.language_resource(product_language()))
        return compile_project(
            project,
            database if database is not None else cache.database(profile),
            individual_address=IndividualAddress(
                device.individual_address or "0.0.0"
            ).raw,
            domain_address=(communication.domain_address or 0) if communication else 0,
            language=language,
            culture=product_language(),
        ).image

    def capabilities(self, device: Device) -> PluginCapabilities:
        from xknxeditor.app.plugins.project.messages import S

        try:
            stored_data = _stored(device)
        except ValueError as exc:
            return PluginCapabilities(
                True, False, False, str(exc), str(exc), plugin_config_files=False
            )
        if stored_data is not None and stored_data.startswith(RECOVERY_MAGIC):
            self._recovery_snapshot(device, stored_data)
            return _with_files(
                PluginCapabilities(
                    True,
                    True,
                    False,
                    S.RCP_RECOVERY_READ_ONLY,
                    S.RCP_RECOVERY_READ_ONLY,
                    readable=True,
                    stored_configuration=True,
                    project_file_export=False,
                )
            )
        stored = stored_data is not None
        configured = stored
        try:
            if not stored:
                profile = self.profile(device)
                if missing := self._missing_product_data(profile):
                    return _with_files(
                        PluginCapabilities(False, False, False, missing, missing)
                    )
                entry = next(
                    e for e in self._cache().status() if e.code == profile.code
                )
                if not entry.supported:
                    raise RcpError(entry.reason)
                return _with_files(
                    PluginCapabilities(False, True, False, S.PLUGIN_NATIVE_SETUP)
                )
            self.read(device)
        except ValueError as exc:
            return _with_files(
                PluginCapabilities(
                    configured,
                    False,
                    False,
                    str(exc),
                    str(exc),
                    stored_configuration=stored,
                )
            )
        from xknxeditor.download.scope import DownloadScope

        missing = ""
        try:
            assert device.app is not None
            secondary = (
                device.second_application() if device.second_application else None
            )
            profile = self.profile(device)
            missing = self._missing_product_data(profile)
            reason = qualify(profile, device.app, secondary)
            preflight = not missing
        except ValueError as exc:
            reason, preflight = str(exc), False
        return _with_files(
            PluginCapabilities(
                configured,
                True,
                preflight,
                reason or missing or None,
                missing or reason,
                importable_blob=STORED_BLOB_NAME,
                stored_configuration=stored,
                readable=True,
                compiled_file_extension=".sysb",
                action_editor=True,
                download_scopes=(DownloadScope.FULL,),
            )
        )

    def _state(self, device: Device, value: Panel, data: bytes) -> NativeConfiguration:
        return NativeConfiguration(
            data, {}, roles(device, value), preserve_project_flags=True
        )

    def setup(self, device: Device) -> NativeConfiguration:
        if _stored(device) is None:
            profile = self.profile(device)
            database = self._cache().database(profile)
            project = create_project(database, profile.code, culture=product_language())
            return NativeConfiguration(
                project.as_container(),
                {},
                roles(device, _typed_panel(project, database)),
                replace_links=True,
            )
        return self.read(device)

    def read(self, device: Device) -> NativeConfiguration:
        value = panel(device)
        return self._state(device, value, _stored(device) or b"")

    def decode(self, device: Device, data: bytes) -> NativeConfiguration:
        if data.startswith(RECOVERY_MAGIC):
            return self.recover(device, self._recovery_snapshot(device, data))
        if data != _stored(device):
            raise ValueError(project_import_required())
        return self.read(device)

    def editor(self, device: Device) -> Editor:
        _, project, profile = self._open_stored_project(device)
        return Editor(
            project,
            self._cache().database(profile),
            culture=product_language(),
        )

    def edit_actions(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> NativeConfiguration:
        editor = self.editor(device)
        editor.apply(edits)
        data = editor.project.save()
        _stored_profile(data, editor.project)
        return NativeConfiguration(
            data, {}, roles(device, editor.panel()), replace_links=True
        )

    def edit(self, device: Device, ref_id: str, value: str) -> NativeConfiguration:
        if not ref_id.startswith(self.parameter_prefix):
            raise RcpError("Unknown panel parameter")
        channel, separator, key = ref_id[len(self.parameter_prefix) :].partition("/")
        if not separator:
            raise RcpError("Missing panel parameter key")
        edit: dict[str, Any] = {"channel": channel}
        if key == "@application":
            edit.update(action="application", application=value)
        elif key == "@name":
            edit.update(action="name", name=value)
        elif key.startswith("@links/"):
            from xknx.telegram import GroupAddress

            links: list[dict[str, Any]] = []
            for part in value.split(","):
                token = part.strip()
                if not token:
                    continue
                sending = token.endswith("*")
                token = token.removesuffix("*").strip()
                internal = token.startswith("@")
                address = int(token[1:]) if internal else GroupAddress(token).raw
                links.append(
                    {"address": address, "internal": internal, "sending": sending}
                )
            edit.update(action="links", object=key.removeprefix("@links/"), links=links)
        elif key.startswith("@flags/"):
            flags = value.upper().replace("-", "").replace(" ", "")
            if any(letter not in _FLAG_LETTERS for letter in flags):
                raise RcpError("Object flags must use C, R, W, T, U or I")
            edit.update(
                action="flags",
                object=key.removeprefix("@flags/"),
                flags={
                    name: letter in flags
                    for name, letter in zip(_FLAGS, _FLAG_LETTERS, strict=True)
                },
            )
        else:
            edit.update(action="parameter", parameter=key, value=value)
        return self.edit_actions(device, [edit])

    def export(self, device: Device) -> bytes:
        """Export the read-only view as JSON; imports use only the original stored data."""
        value = panel(device)
        return (
            json.dumps(
                {
                    "start_page": value.start_page,
                    "counts": counts(value),
                    "functions": [
                        {
                            "key": function.key,
                            "name": function.name,
                            "channels": [
                                channel_dict(channel, settings=True)
                                for channel in function.channels
                            ],
                        }
                        for function in value.functions
                    ],
                },
                ensure_ascii=False,
                indent=1,
            ).encode()
            + b"\n"
        )

    def serialize(
        self,
        device: Device,
        config: NativeConfiguration,
        objects: tuple[NativeObject, ...],
    ) -> NativeConfiguration:
        if config.data.startswith(RECOVERY_MAGIC):
            self._recovery_snapshot(device, config.data)
            return config
        if config.data != _stored(device):
            self._profile(device, _stored_profile(config.data))
        return config

    def sections(self, device: Device) -> list[PluginSectionView]:
        try:
            value, editor = self._panel_view(device, editable=True)
        except ValueError:
            return []
        sections: list[PluginSectionView] = []

        def channel_section(channel: Channel, parent: str) -> None:
            if not channel.visible:
                return
            rows = self._rows(channel, channel.title, editor)
            sections.append(
                PluginSectionView(
                    channel.title,
                    rows,
                    collapsed=not channel.active,
                    key=channel.key,
                    parent_key=parent,
                )
            )
            for child in channel.channels:
                channel_section(child, channel.key)

        for function in value.functions:
            key = "function:" + function.key
            sections.append(PluginSectionView(title_case(function.name), key=key))
            for channel in function.channels:
                channel_section(channel, key)
        return sections

    def _rows(
        self,
        channel: Channel,
        section: str,
        editor: Editor | None = None,
    ) -> list[PluginParameter]:
        """The rows of ``channel``: its visible settings, then its group objects (number and
        name; addresses, the sending one first, flags, size)."""
        rows: list[PluginParameter] = []

        def add(
            key: str,
            label: str,
            value: str,
            *,
            writable: bool = False,
            choices: tuple[tuple[str, str], ...] = (),
            hint: str = "",
            default: str = "",
        ) -> None:
            rows.append(
                PluginParameter(
                    ref_id=f"{self.parameter_prefix}{channel.key}/{key}",
                    name=key,
                    label=label,
                    value=value,
                    default_value=default,
                    section=section,
                    display_order=len(rows),
                    writable=writable,
                    choices=choices,
                    hint=hint,
                )
            )

        native = editor.channel(channel.key) if editor is not None else None
        if editor is not None and native is not None:
            from xknxeditor.app.plugins.project.messages import S

            add(
                "@name",
                S.CONFIGURE_NAME,
                channel.name,
                writable=True,
                default=editor.text(native, "channelTextItem"),
            )
            applications = editor.applications(native)
            add(
                "@application",
                S.CONFIGURE_APPLICATION,
                channel.application,
                writable=True,
                choices=applications,
                default=applications[0][0],
            )

        def settings(items: tuple[Setting, ...]) -> None:
            for setting in items:
                if setting.kind == "table":
                    matrix(setting)
                    continue
                if setting.visible and setting.kind not in ("group", "column"):
                    if editor is not None and native is not None:
                        try:
                            field = editor.field(native, setting.key)
                            add(
                                setting.key,
                                title_case(setting.label),
                                field.value,
                                writable=field.writable,
                                choices=field.choices,
                                default=field.default,
                            )
                        except ValueError:
                            add(setting.key, title_case(setting.label), setting.value)
                    else:
                        add(setting.key, title_case(setting.label), setting.value)
                settings(setting.settings)

        def matrix(table: Setting) -> None:
            def cells(items: tuple[Setting, ...]) -> list[Setting]:
                return [
                    item
                    for setting in items
                    if setting.visible
                    for item in (setting, *cells(setting.settings))
                ]

            if not table.settings:
                return
            headings = cells(table.settings[0].settings)
            for column_index, column in enumerate(table.settings):
                column_label = column.value if column.kind == "text" else column.label
                if column.kind == "text":
                    if editor is not None and native is not None:
                        field = editor.field(native, column.key)
                        add(
                            column.key,
                            title_case(column.label or column.key),
                            field.value,
                            writable=field.writable,
                            default=field.default,
                        )
                    else:
                        add(
                            column.key,
                            title_case(column.label or column.key),
                            column.value,
                        )
                for row_index, cell in enumerate(cells(column.settings)):
                    if cell.kind in ("group", "column", "table"):
                        continue
                    label = cell.label or (
                        headings[row_index].label
                        if row_index < len(headings)
                        else cell.key
                    )
                    label = f"{column_label}: {label}" if column_index else label
                    if editor is not None and native is not None:
                        field = editor.field(native, cell.key)
                        add(
                            cell.key,
                            title_case(label),
                            field.value,
                            writable=field.writable,
                            choices=field.choices,
                            default=field.default,
                        )
                    else:
                        add(cell.key, title_case(label), cell.value)

        settings(channel.settings)
        for obj in channel.objects:
            if editor is not None:
                add(
                    f"@flags/{obj.key}",
                    f"{obj.number}  {obj.name} (CRWTUI)",
                    _flags_text(obj.flags),
                    writable=True,
                    default=_flags_text(obj.default_flags)
                    if obj.default_flags is not None
                    else "",
                )
            if editor is not None:
                from xknxeditor.app.plugins.project.messages import S

                add(
                    f"@links/{obj.key}",
                    f"{obj.number}  {obj.name}: {S.RCP_LINKS}",
                    ", ".join(
                        (
                            f"@{link.address}"
                            if link.internal
                            else _address_text(link.address)
                        )
                        + ("*" if link.sending else "")
                        for link in obj.links
                    ),
                    writable=True,
                    hint=S.RCP_LINKS_HINT,
                )
            links = ", ".join(
                _address_text(link.address)
                for link in sorted(obj.links, key=lambda link: not link.sending)
                if not link.internal
            )
            add(
                f"object/{obj.number}",
                f"{obj.number}  {obj.name}",
                "  ".join(
                    part
                    for part in (links, _flags_text(obj.flags), obj.size or "")
                    if part
                ),
            )
        return rows

    def install_view(self, device: Device) -> None:
        """The device shows the application's own group objects: nothing to install."""

    keeps_object_flags = True

    @staticmethod
    def _recovery_snapshot(device: Device, data: bytes) -> Snapshot:
        snapshot = Snapshot.read(data)
        if device.app is None or snapshot.application_id != device.app.id:
            raise RcpError("Recovered application does not match the device")
        return snapshot

    async def read_device(self, programmer: Any, device: Device) -> object:
        from xknxeditor.app.plugin_providers.rcp_recovery import read

        if device.app is None or not _APPLICATION.fullmatch(device.app.id):
            raise RcpError("Unknown RCP application profile")
        return await read(programmer, device.app.id)

    def recover(self, device: Device, image: object) -> NativeConfiguration:
        from xknxeditor.app.plugin_providers.rcp_recovery import (
            panel as recovered_panel,
        )

        if isinstance(image, bytes):
            image = self._recovery_snapshot(device, image)
        if not isinstance(image, Snapshot):
            raise RcpError("Missing panel recovery evidence")
        data = image.write()
        self._recovery_snapshot(device, data)
        return NativeConfiguration(
            data, {}, roles(device, recovered_panel(image)), replace_links=True
        )

    def slot_references(self, device: Device) -> dict[int, str]:
        # Native roles already project all external associations by object size.
        return {}

    def recovery_panel(self, device: Device, data: bytes) -> Panel:
        from xknxeditor.app.plugin_providers.rcp_recovery import (
            panel as recovered_panel,
        )

        snapshot = self._recovery_snapshot(device, data)
        try:
            profile = self.profile(device)
            database = self._cache().database(profile)
        except (ValueError, OSError):
            return recovered_panel(snapshot)
        return recovered_panel(snapshot, database, profile.encoding)

    def recovery_report(self, device: Device) -> dict[str, Any]:
        from xknxeditor.app.plugin_providers.rcp_recovery import report

        snapshot = self._recovery_snapshot(device, _stored(device) or b"")
        profile = self.profile(device)
        return report(snapshot, self._cache().database(profile), profile.encoding)

    def prepare(
        self, device: Device, communication: GroupCommunication | None
    ) -> PreparedDownload:
        _, project, profile = self._open_stored_project(device)
        assert device.app is not None
        secondary = device.second_application() if device.second_application else None
        qualify(profile, device.app, secondary)
        return prepare_image(
            self._compile_image(device, communication, project, profile),
            profile,
            device.app,
            secondary,
        )


PROVIDER = BuschJaegerRcpProvider()


def _setting_dict(setting: Setting) -> dict[str, Any]:
    result: dict[str, Any] = {
        "key": setting.key,
        "label": setting.label,
        "value": setting.value,
        "raw": setting.raw,
        "kind": setting.kind,
        "visible": setting.visible,
    }
    if setting.settings:
        result["settings"] = [_setting_dict(s) for s in setting.settings]
    return result


def _object_dict(obj: CommunicationObject) -> dict[str, Any]:
    return {
        "number": obj.number,
        "key": obj.key,
        "name": obj.name,
        "size": obj.size,
        "dpt": obj.dpt,
        "flags": _flags_text(obj.flags),
        "links": [
            {
                "group_address": _address_text(link.address),
                "name": link.name,
                "sending": link.sending,
                "internal": link.internal,
            }
            for link in obj.links
        ],
    }


def channel_dict(channel: Channel, settings: bool = False) -> dict[str, Any]:
    """``channel`` for an MCP client: names, kind, symbols, group objects with their links,
    the sub-channels and, with ``settings``, its settings."""
    result: dict[str, Any] = {
        "key": channel.key,
        "name": channel.name,
        "text": channel.text,
        "kind": channel.kind,
        "active": channel.active,
        "visible": channel.visible,
        "symbols": [{"label": label, "number": n} for label, n in channel.symbols],
        "objects": [_object_dict(obj) for obj in channel.objects],
        "channels": [channel_dict(child, settings) for child in channel.channels],
    }
    if settings:
        result["settings"] = [_setting_dict(s) for s in channel.settings]
    return result


def counts(value: Panel) -> dict[str, int]:
    """Visible pages, visible controls (the channels of a page), group objects and links of
    ``value``; the active controls are those on active pages."""
    pages = [page for page in value.pages if page.visible]
    active = [page for page in pages if page.active]
    return {
        "pages": len(pages),
        "active_pages": len(active),
        "controls": sum(
            1 for page in pages for control in page.channels if control.visible
        ),
        "active_controls": sum(
            1
            for page in active
            for control in page.channels
            if control.active and control.visible
        ),
        "objects": len(value.objects),
        "links": value.links,
        "group_addresses": len(value.group_addresses),
    }


def compare_links(
    value: Panel, device_links: Mapping[str, set[int]]
) -> list[dict[str, Any]]:
    """Per object size, the group addresses of the panel's objects (``panel``) against those
    the device's group objects of that size are linked to (``device_links``, raw addresses by
    size): ``missing`` from the device, ``extra`` on it. Sizes linked on neither side are
    left out. Linked objects of unknown size appear in a row with ``size=None`` and their
    numbers in ``objects``."""
    wanted: dict[str, set[int]] = {}
    unknown: list[int] = []
    unknown_addresses: set[int] = set()
    for obj in value.objects:
        if obj.size is None:
            external = {link.address for link in obj.links if not link.internal}
            if external:
                unknown.append(obj.number)
                unknown_addresses.update(external)
            continue
        addresses = wanted.setdefault(obj.size, set())
        addresses.update(link.address for link in obj.links if not link.internal)
    result: list[dict[str, Any]] = []
    for size in sorted(wanted.keys() | device_links.keys()):
        panel_set = wanted.get(size, set())
        device_set = device_links.get(size, set())
        if not panel_set and not device_set:
            continue

        def texts(addresses: set[int]) -> list[str]:
            return [_address_text(a) for a in sorted(addresses)]

        result.append(
            {
                "size": size,
                "panel": len(panel_set),
                "device": len(device_set),
                "missing": texts(panel_set - device_set),
                "extra": texts(device_set - panel_set),
            }
        )
    if unknown:
        result.append(
            {
                "size": None,
                "panel": len(unknown_addresses),
                "device": 0,
                "missing": [_address_text(a) for a in sorted(unknown_addresses)],
                "extra": [],
                "objects": unknown,
            }
        )
    return result
