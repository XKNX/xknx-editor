"""The Gira SmartSensor (ELKA LkExt plug-in): its configuration in the device's ``244_Info``
data, edited, compiled and downloaded without the plug-in.

The product's application is a shell of 102 group objects; the parameter ``Objekt N`` of each
gives the type of object N, which selects its ComObjectRef. The plug-in data holds the element
tree, the objects with their links and the display's character set."""

from __future__ import annotations

import base64
import dataclasses
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.plugin_params import (
    PluginAction,
    PluginParameter,
    PluginSectionView,
)
from xknxeditor.app.plugin_providers import (
    NativeConfiguration,
    NativeObject,
    PluginCapabilities,
    PluginConfirmation,
)
from xknxeditor.proj.core.whole_file import write_whole
from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.blob import (
    INFO_NAME,
    Blob,
    DBStream,
    read_blob,
    read_stream,
    write_blob,
    write_stream,
)
from xknxeditor.vendor.lkext.records import LkExtError
from xknxeditor.vendor.lkext.smartsensor.defaults import with_device_id
from xknxeditor.vendor.lkext.smartsensor.model import (
    ComObject,
    ConfirmationRequired,
    ModelError,
    ObjectFlags,
    Text,
    new_device,
)
from xknxeditor.vendor.lkext.smartsensor.model import Device as Model

if TYPE_CHECKING:
    from collections.abc import Callable

    from xknxeditor.app.device import Device
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.download.project_data import GroupObjectLink
    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )
    from xknxeditor.proj.models import Device as DeviceRow
    from xknxeditor.vendor.lkext.records import Record
    from xknxeditor.vendor.lkext.smartsensor.recover import Default, DeviceImage
    from xknxeditor.vendor.lkext.x19 import CompilerOutput

BLOB_NAME = INFO_NAME
PROVIDER_ID = "gira-lkext"
PREFIX = "gira-lkext:"
# The field of display level 0 that names its background picture.
_PICTURE_FIELD = "picture"
_ACTIONS = frozenset(
    {
        "reset",
        *("set", "add", "delete", "move"),
        *("internal_create", "internal_rename", "internal_delete"),
        *("internal_link", "internal_unlink"),
        *("picture_add", "picture_rename", "picture_delete"),
    }
)
# The application a SmartSensor configuration declares.
_APPLICATION = "0x5012"
# Where an imported character set is kept, under the settings folder.
CHARSET_FILE = "gira_smartsensor_charset.ezs"
_CHARSET_SECTION = "CharSet"
_CHARSET_MARK = b"Characterset_SmartSensor"
_DEVICE_ID_BASE = 0x60000
_GROUP_ID_BASE = 0x10000
_OBJECT_PARAMETER = re.compile(r"Objekt (\d+)")
_OBJECT_NUMBER = re.compile(r"(?:^|_)O-(\d+)_R-\d+$")
_GROUP_NUMBER = re.compile(r"(?:^|_)GA-(\d+)$")
_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")
_FLAG_LETTERS = "CRWTUI"
# The longest object text the plug-in writes; a longer one is cut and ends with "...".
_TEXT_LENGTH = 49
_PRODUCTS: dict[str, _Product] = {}


@dataclasses.dataclass(frozen=True)
class _Product:
    """What ties the plug-in data to the product: per object number its parameter (id and
    ParameterRef), per object number and type its ComObjectRef, the size of each ComObjectRef
    and the ParameterRef of the device id."""

    object_parameters: Mapping[int, tuple[int, str]]
    object_refs: Mapping[tuple[int, int], str]
    sizes: Mapping[str, str]
    device_id_ref: str

    def tags(self) -> dict[tuple[int, int], int]:
        return {
            key: int(reference.rsplit("_R-", 1)[1])
            for key, reference in self.object_refs.items()
        }

    def parameter_ids(self) -> dict[int, int]:
        return {number: pid for number, (pid, _ref) in self.object_parameters.items()}


def _product(device: Device) -> _Product:
    if device.app is None:
        raise ValueError("Device has no application")
    product = _PRODUCTS.get(device.app.id)
    if product is None:
        product = _PRODUCTS[device.app.id] = _read_product(device.app.program)
    return product


def _read_product(program: ApplicationProgram) -> _Product:
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    index = ApplicationIndexer(program)
    numbers: dict[str, int] = {}
    parameters: dict[int, tuple[int, str]] = {}
    device_id_ref = ""
    for ref in index.parameter_refs.values():
        name = getattr(index.parameters.get(ref.ref_id), "name", "") or ""
        if match := _OBJECT_PARAMETER.fullmatch(name):
            number = int(match.group(1))
            numbers[ref.id] = number
            parameters[number] = (int(ref.ref_id.rsplit("_P-", 1)[1]), ref.id)
        elif name == "DeviceId":
            device_id_ref = ref.id
    refs: dict[tuple[int, int], str] = {}
    for parameter, test, reference in _choices(program.dynamic):
        number = numbers.get(parameter)
        if number is not None and test.isdigit():
            refs[number, int(test)] = reference
    sizes: dict[str, str] = {}
    for ref in index.com_object_refs.values():
        sizes[ref.id] = (
            ref.object_size or index.com_objects[ref.ref_id].object_size
        ).value
    if not parameters or not refs:
        raise ValueError("The application is no SmartSensor application")
    return _Product(parameters, refs, sizes, device_id_ref)


def _choices(
    node: object, parameter: str = "", test: str = ""
) -> Iterator[tuple[str, str, str]]:
    """The ComObjectRefRefs of a dynamic section with the ParameterRef and value that choose
    them."""
    if isinstance(node, list):
        for item in cast("list[object]", node):
            yield from _choices(item, parameter, test)
        return
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return
    kind = type(node).__name__
    if kind == "ComObjectRefRef":
        yield parameter, test, str(getattr(node, "ref_id", ""))
        return
    if kind.endswith("Choose"):
        parameter = str(getattr(node, "param_ref_id", "") or "")
    elif kind.endswith("When"):
        test = str(getattr(node, "test", "") or "")
    for item in dataclasses.fields(node):
        yield from _choices(getattr(node, item.name), parameter, test)


def _stored(device: Device) -> bytes | None:
    blobs = [bytes(r.data) for r in device.binary_data if r.name == BLOB_NAME]
    if len(blobs) > 1:
        raise ValueError("Duplicate SmartSensor configurations")
    return blobs[0] if blobs else None


def text(value: Text) -> str:
    """A text of the plug-in in the current language."""
    from xknxeditor.app.plugins.project.gira_lkext.strings import label

    return label(value.english).format_map(dict(value.values))


def _message(error: ModelError) -> str:
    return "\n".join(
        part if isinstance(part, str) else text(part) for part in error.parts
    )


def _open(data: bytes, device: Device | None = None) -> tuple[Blob, Model]:
    """The stored value and the model of its data stream; ``device`` gives the model the ids of
    its product."""
    blob = read_blob(data)
    if blob.stream is None:
        raise LkExtError("The plug-in data holds no configuration")
    model = Model.read(blob.stream)
    if device is not None:
        product = _product(device)
        model.object_refs.update(product.tags())
        model.object_parameter_ids.update(product.parameter_ids())
    return blob, model


def _save(blob: Blob, model: Model) -> bytes:
    return write_blob(dataclasses.replace(blob, stream=model.stream()))


def _device_id(device: Device) -> int:
    """The id a new configuration of ``device`` gets."""
    return _DEVICE_ID_BASE + (device.node_id & 0xFFFF)


def _new_model(device: Device, device_id: int, charset: bytes = b"") -> Model:
    """A new configuration with the plug-in's defaults and the imported character set, else
    ``charset``."""
    product = _product(device)
    return new_device(
        device_id,
        datetime.now(),
        imported_charset() or charset,
        object_refs=product.tags(),
        object_parameter_ids=product.parameter_ids(),
    )


def _new_blob(device_id: int, stream: DBStream) -> Blob:
    return Blob(
        device_id,
        (("fBlobDataExtern", "0"), ("BlobFile", f"SmartSensor{device_id}.blob")),
        stream,
    )


def _recovered(
    device: Device, image: DeviceImage, device_id: int
) -> tuple[Model, tuple[Default, ...]]:
    """The configuration read back off a device and what the reconstruction set to its
    defaults; what the device does not keep is that of a new configuration."""
    from xknxeditor.vendor.lkext.smartsensor.recover import reconstruct, with_framework

    result = reconstruct(image)
    fresh = _new_model(device, device_id).stream()
    rebuilt = {section.tag: section for section in result.sections}
    sections = [rebuilt.pop(section.tag, section) for section in fresh.sections]
    stream = dataclasses.replace(
        fresh,
        records=tuple(with_framework(result, fresh.records)),
        sections=(*sections, *rebuilt.values()),
    )
    model = Model.read(stream)
    product = _product(device)
    model.object_refs.update(product.tags())
    model.object_parameter_ids.update(product.parameter_ids())
    return model, result.defaults


def _default_line(default: Default) -> str:
    """A parameter the reconstruction set to its default, in the current language."""
    from xknxeditor.app.plugins.project.messages import S

    def shown(value: Text | str) -> str:
        return value if isinstance(value, str) else text(value)

    return S.GIRA_LKEXT_RECOVERY_DEFAULT.format(
        unit=default.unit,
        parameter=shown(default.parameter),
        value=shown(default.value),
    )


def _object_text(obj: ComObject) -> str:
    value = f"{obj.name} [{obj.function}]" if obj.function else obj.name
    return value if len(value) <= _TEXT_LENGTH else value[: _TEXT_LENGTH - 3] + "..."


def _flags(flags: ObjectFlags) -> dict[str, bool]:
    return {
        "communication": flags.communication,
        "read": flags.read,
        "write": flags.write,
        "transmit": flags.transmit,
        "update": flags.update,
        "read_on_init": flags.status_request,
    }


def _flags_text(flags: Mapping[str, bool]) -> str:
    return "".join(
        letter if flags.get(name) else "-"
        for letter, name in zip(_FLAG_LETTERS, _FLAGS, strict=True)
    )


def _charset_path() -> Path:
    from xknxeditor.app.settings import config_dir

    return config_dir() / CHARSET_FILE


def imported_charset() -> bytes:
    """The character set imported with the product data, empty without one."""
    try:
        return _charset_path().read_bytes()
    except OSError:
        return b""


def _charset_of(data: bytes) -> bytes:
    """The character set of a file: the vendor's character set file, a configuration export or
    a project holding SmartSensor configurations; empty when it holds none."""
    import io
    import zipfile

    if _CHARSET_MARK in data[:200]:
        return data if _readable_charset(data) else b""
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                if name.endswith(".dat") and "BinaryData" in name:
                    try:
                        found = _stream_charset(read_blob(archive.read(name)).stream)
                    except (LkExtError, ValueError):
                        continue
                    if _readable_charset(found):
                        return found
        return b""
    try:
        found = _stream_charset(read_stream(data))
    except (LkExtError, ValueError):
        return b""
    return found if _readable_charset(found) else b""


def _readable_charset(charset: bytes) -> bool:
    """Whether ``charset`` is a character set file the compiler reads: its header line, then
    records with glyph data."""
    from xknxeditor.vendor.lkext.x19 import parse_hex

    lines = charset.decode("latin-1").split("\n")
    header = lines[0]
    if not header.startswith("SX Version:") or _CHARSET_MARK.decode() not in header:
        return False
    try:
        return bool(parse_hex(lines))
    except LkExtError:
        return False


def _stream_charset(stream: Any) -> bytes:
    section = None if stream is None else stream.section(_CHARSET_SECTION)
    content = b"" if section is None else bytes(section.content)
    return content if _CHARSET_MARK in content[:200] else b""


class GiraLkExtProvider:
    id = PROVIDER_ID
    blob_name = BLOB_NAME
    parameter_prefix = PREFIX
    keeps_object_flags = True
    # The plug-in knows no priority of a group object: its compiler writes Low for each.
    fixed_priority = "Low"

    # Product data: the display's character set.

    def product_data_status(self) -> list[dict[str, Any]]:
        charset = imported_charset()
        if not charset:
            return []
        first = charset.split(b"\n", 1)[0].decode("latin-1")
        match = re.search(r"Version:\s*([\d. ]+)", first)
        version = match.group(1).replace(" ", "").strip(".") if match else ""
        return [{"order_number": "Characterset_SmartSensor", "version": version}]

    def import_product_data(
        self,
        paths: tuple[str, ...],
        progress: Callable[[int, int], None] | None = None,
    ) -> list[dict[str, Any]]:
        files: list[Path] = []
        for path in map(Path, paths):
            files += (
                sorted(p for p in path.rglob("*") if p.is_file())
                if path.is_dir()
                else [path]
            )
        for done, file in enumerate(files, start=1):
            if progress is not None:
                progress(done, len(files))
            if file.stat().st_size > 1 << 30:
                continue
            charset = _charset_of(file.read_bytes())
            if charset:
                target = _charset_path()
                target.parent.mkdir(parents=True, exist_ok=True)
                write_whole(target, charset)
                return self.product_data_status()
        from xknxeditor.app.plugins.project.messages import S

        raise ValueError(S.GIRA_LKEXT_NO_CHARSET)

    # The configuration.

    def capabilities(self, device: Device) -> PluginCapabilities:
        from xknxeditor.app.plugins.project.messages import S
        from xknxeditor.download.scope import DownloadScope

        stored: bytes | None = None
        try:
            stored = _stored(device)
            if stored is None:
                _product(device)
                return _with_files(
                    PluginCapabilities(False, True, False, S.PLUGIN_NATIVE_SETUP)
                )
            blob, model = _open(stored, device)
            self._objects(device, model, links=False)
        except ValueError as exc:
            return _with_files(
                PluginCapabilities(
                    stored is not None,
                    False,
                    False,
                    str(exc),
                    str(exc),
                    stored_configuration=stored is not None,
                )
            )
        missing = (
            ""
            if _stream_charset(blob.stream) or imported_charset()
            else S.GIRA_LKEXT_CHARSET_MISSING
        )
        return _with_files(
            PluginCapabilities(
                True,
                True,
                not missing,
                missing or None,
                missing,
                importable_blob=BLOB_NAME,
                stored_configuration=True,
                readable=True,
                action_editor=True,
                download_scopes=(DownloadScope.FULL,) if not missing else (),
            )
        )

    def _config(
        self, device: Device, blob: Blob, model: Model, *, links: bool = False
    ) -> NativeConfiguration:
        return NativeConfiguration(
            _save(blob, model),
            self._parameters(device, blob, model),
            self._objects(device, model, links=links),
            replace_links=links,
            preserve_project_flags=not links,
            forced=links,
        )

    def _parameters(self, device: Device, blob: Blob, model: Model) -> dict[str, str]:
        product = _product(device)
        types = model.object_parameters()
        values = {
            ref: str(types.get(number, 0))
            for number, (_pid, ref) in product.object_parameters.items()
        }
        if product.device_id_ref:
            values[product.device_id_ref] = str(blob.device_id)
        return values

    def _objects(
        self, device: Device, model: Model, *, links: bool
    ) -> tuple[NativeObject, ...]:
        from xknxeditor.app.plugins.project.messages import S

        product = _product(device)
        result: list[NativeObject] = []
        for obj in model.objects():
            reference = product.object_refs.get((obj.number, obj.object_type))
            if reference is None:
                raise ValueError(
                    S.GIRA_LKEXT_UNKNOWN_OBJECT.format(
                        number=obj.number, type=obj.object_type
                    )
                )
            result.append(
                NativeObject(
                    f"object:{obj.number}:{obj.handle}",
                    reference,
                    product.sizes.get(reference, ""),
                    "",
                    _flags(obj.flags),
                    links=obj.links if links else (),
                    text=_object_text(obj),
                )
            )
        return tuple(result)

    def _model(self, device: Device) -> tuple[Blob, Model]:
        stored = _stored(device)
        if stored is None:
            raise LkExtError("The device holds no SmartSensor configuration")
        return _open(stored, device)

    def setup(self, device: Device) -> NativeConfiguration:
        if _stored(device) is not None:
            return self.read(device)
        device_id = _device_id(device)
        model = _new_model(device, device_id)
        return self._config(device, _new_blob(device_id, model.stream()), model)

    def read(self, device: Device) -> NativeConfiguration:
        blob, model = self._model(device)
        return self._config(device, blob, model)

    def decode(self, device: Device, data: bytes) -> NativeConfiguration:
        from xknxeditor.app.plugins.project.messages import S

        blob, model = _open(data, device)
        if not any(
            r.record_type == RecordType.SYSTEM for r in model.records().values()
        ):
            raise ValueError(S.GIRA_LKEXT_NO_CONFIGURATION)
        if invalid := model.invalid_group_addresses():
            raise ValueError(f"The file links invalid group addresses {invalid}")
        return self._config(device, blob, model, links=True)

    def edit(self, device: Device, ref_id: str, value: str) -> NativeConfiguration:
        return self._edit(device, [_reference_edit(ref_id, value)], None)

    def edit_linked(
        self,
        device: Device,
        ref_id: str,
        value: str,
        links: Sequence[GroupObjectLink],
    ) -> NativeConfiguration:
        return self._edit(device, [_reference_edit(ref_id, value)], links)

    def edit_linked_actions(
        self,
        device: Device,
        edits: Sequence[Mapping[str, Any]],
        links: Sequence[GroupObjectLink],
    ) -> NativeConfiguration:
        return self._edit(device, edits, links)

    def edit_actions(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> NativeConfiguration:
        """Apply ``edits`` in order, each a mapping with ``action``:

        - ``set``: ``element`` (handle), ``field`` (key of one of its rows), ``value``
        - ``add``: ``element`` (the parent's handle), ``type`` (record type of the child)
        - ``delete``: ``element``
        - ``reset``: replace the configuration with a new one with the plug-in's defaults (the
          device id stays; the group objects lose their links)
        - ``move``: ``element``, ``up`` (true: up, false: down)
        - ``internal_create``: ``name`` and ``number`` (both optional: the plug-in's default
          name and the next number)
        - ``internal_rename``: ``group`` (handle), ``name``
        - ``internal_delete``: ``group``
        - ``internal_link`` / ``internal_unlink``: ``group``, ``object`` (its number)
        - ``picture_add``: ``data`` (the image file, bytes or base64), ``name`` (optional,
          else from ``file``, the file's name)
        - ``picture_rename``: ``name``, ``new_name``
        - ``picture_delete``: ``name``

        Display level 0's ``picture`` field takes the name of a picture, empty for none.

        ``confirm`` true accepts the plug-in's question before the change; without it a change
        the plug-in asks about raises ``PluginConfirmation``.
        """
        return self._edit(device, edits, None)

    def _edit(
        self,
        device: Device,
        edits: Sequence[Mapping[str, Any]],
        links: Sequence[GroupObjectLink] | None,
    ) -> NativeConfiguration:
        """``links``: the project's links, which the edits see as the plug-in does (they
        decide e.g. whether an object's internal group address comes first)."""
        from xknxeditor.app.plugins.project.messages import S

        blob, model = self._model(device)
        if links is not None:
            self._link(device, model, links)
        before = model.stream()
        reset = False
        for index, edit in enumerate(edits):
            action = edit.get("action")
            if action not in _ACTIONS:
                raise ValueError(
                    f"Unknown SmartSensor action {action!r} (edit {index})"
                )
            confirm = edit.get("confirm") is True
            if action == "reset":
                if not confirm:
                    raise PluginConfirmation(
                        S.GIRA_LKEXT_RESET_QUESTION, {**edit, "confirm": True}, index
                    )
                charset = _stream_charset(blob.stream)
                model = _new_model(device, blob.device_id, charset)
                blob = _new_blob(blob.device_id, model.stream())
                reset = True
                continue
            try:
                if str(action).startswith("picture_") or _picture_field(model, edit):
                    model = _restream(
                        model, _picture_edit(model.stream(), edit, confirm)
                    )
                elif str(action).startswith("internal_"):
                    _internal_edit(model, edit, confirm)
                else:
                    _element_edit(model, edit, confirm)
            except ConfirmationRequired as question:
                raise PluginConfirmation(
                    _message(question), {**edit, "confirm": True}, index
                ) from None
            except ModelError as error:
                raise ValueError(_message(error)) from None
            except KeyError as error:
                raise ValueError(
                    f"Invalid SmartSensor action {action!r} (edit {index}): "
                    f"the field {error} is missing"
                ) from None
            except TypeError as error:
                raise ValueError(
                    f"Invalid SmartSensor action {action!r} (edit {index}): {error}"
                ) from None
        if not reset and model.stream() == before:
            return self.read(device)
        return self._config(device, blob, model, links=reset)

    def object_defaults(self, device: Device) -> tuple[NativeObject, ...]:
        _blob, model = self._model(device)
        defaults = model.default_flags()
        return tuple(
            dataclasses.replace(obj, flags=_flags(defaults[number]))
            for obj in self._objects(device, model, links=False)
            if (number := int(obj.key.split(":")[1])) in defaults
        )

    def export(self, device: Device) -> bytes:
        stored = _stored(device)
        if stored is None:
            raise ValueError("The device holds no SmartSensor configuration")
        return stored

    def serialize(
        self,
        device: Device,
        config: NativeConfiguration,
        objects: tuple[NativeObject, ...],
    ) -> NativeConfiguration:
        """Store the flags the project changes in this step in the plug-in data. The others stay
        as the data has them: the project does not show all of them (the plug-in never writes
        the read-on-init flag to the project)."""
        blob, model = _open(config.data, device)
        shown = {
            int(match.group(1)): co.flags
            for co in device.com_objects
            if (match := _OBJECT_NUMBER.search(co.id)) is not None
        }
        stored = {obj.number: _flags(obj.flags) for obj in model.objects()}
        if config.replace_links:
            # The data keeps the links the project gets (none for an import without them).
            wanted = {int(obj.key.split(":")[1]): obj.links for obj in objects}
            for item in model.objects():
                links = sorted(
                    wanted.get(item.number, ()), key=lambda link: not link[1]
                )
                addresses = list(dict.fromkeys(address for address, _ in links))
                if addresses != [address for address, _ in item.links]:
                    model.set_links(item.number, addresses)
        for obj in objects:
            number = int(obj.key.split(":")[1])
            if number not in stored:
                continue
            before = shown.get(number)
            flags = {
                name: value
                if before is None or getattr(before, name) != value
                else stored[number][name]
                for name, value in obj.flags.items()
            }
            if flags != stored[number]:
                model.set_flags(number, _object_flags(flags))
        return dataclasses.replace(config, data=_save(blob, model))

    def validate_object_edit(self, device: Device, changes: Mapping[str, Any]) -> None:
        """Only the priority is fixed; None (the application's) may replace another one."""
        from xknxeditor.app.device import priority_text
        from xknxeditor.app.plugins.project.messages import S

        if changes.get("priority") not in (None, self.fixed_priority):
            raise ValueError(
                S.GIRA_LKEXT_FIXED_PRIORITY.format(
                    priority=priority_text(self.fixed_priority)
                )
            )

    def decides_sending(self, device: Device, com_object_ref: str) -> bool:
        """Whether an internal group of the configuration comes before the object's group
        addresses: the object sends on that one."""
        if _stored(device) is None:
            return False
        numbers = {ref: n for (n, _type), ref in _product(device).object_refs.items()}
        number = numbers.get(com_object_ref)
        _blob, model = self._model(device)
        return any(
            obj.number == number and obj.internal_first and obj.internal_links
            for obj in model.objects()
        )

    def install_view(self, device: Device) -> None:
        """The device shows the application's own group objects: nothing to install."""

    def sections(self, device: Device) -> list[PluginSectionView]:
        from xknxeditor.app.plugins.project.messages import S

        try:
            _blob, model = self._model(device)
        except ValueError:
            return []
        owned: dict[int, list[ComObject]] = {}
        for obj in model.objects():
            owned.setdefault(_tree_owner(model, obj.owner), []).append(obj)
        sections: list[PluginSectionView] = []

        def add(handle: int, parent: str) -> None:
            element = model.element(handle)
            record_type = element.record.record_type
            cls = model.classes.get(record_type)
            title = element.name or (text(cls.name) if cls is not None else str(handle))
            key = f"element:{handle}"
            actions = _actions(model, handle)
            if record_type == RecordType.INTERNAL_ADDRESS_FOLDER:
                create = PluginAction(
                    S.GIRA_LKEXT_INTERNAL_CREATE, {"action": "internal_create"}
                )
                actions = (*actions, create)
            sections.append(
                PluginSectionView(
                    title,
                    _rows(model, handle, title, owned.get(handle, ())),
                    key=key,
                    parent_key=parent,
                    actions=actions,
                )
            )
            for child in _in_order(model, model.children(handle)):
                add(child, key)
            if record_type == RecordType.DISPLAY_LEVEL_0:
                sections.extend(_picture_sections(model, key))
            elif record_type == RecordType.INTERNAL_ADDRESS_FOLDER:
                sections.extend(_internal_sections(model, key))

        for root in model.roots():
            add(root, "")
        if sections:
            first = sections[0]
            reset = PluginAction(S.GIRA_LKEXT_RESET, {"action": "reset"})
            sections[0] = dataclasses.replace(first, actions=(*first.actions, reset))
        return sections

    def status_section(
        self, device: Device, links: Sequence[GroupObjectLink]
    ) -> PluginSectionView | None:
        """The memory and table use of the configuration with the project's links, as the
        plug-in's status bar shows it (used / maximum)."""
        from xknxeditor.app.plugins.project.messages import S
        from xknxeditor.vendor.lkext.smartsensor.resources import resources

        try:
            _blob, model = self._model(device)
        except ValueError:
            return None
        # Every linked group address counts once, by its sub-group id.
        next_id = max(model.group_ids.values(), default=0) + 1
        for link in links:
            if link.group_address not in model.group_ids:
                model.group_ids[link.group_address] = next_id
                next_id += 1
        self._link(device, model, links)
        for obj in model.objects():
            if obj.links:
                model.set_links(obj.number, [address for address, _ in obj.links])
        title = S.GIRA_LKEXT_RESOURCES
        return PluginSectionView(
            title,
            [
                PluginParameter(
                    ref_id=f"{PREFIX}resources/{index}",
                    name=resource.label.english,
                    label=text(resource.label),
                    value=f"{resource.used} / {resource.maximum}",
                    default_value="",
                    section=title,
                    display_order=index,
                    writable=False,
                )
                for index, resource in enumerate(resources(model))
            ],
            key="resources",
        )

    def update_groups(
        self,
        device: Device,
        changes: Mapping[int, tuple[int, str] | None],
        *,
        other: bool = False,
    ) -> bytes | None:
        """The plug-in data with group addresses renumbered (``changes``: old raw address to
        the new one with its name) or removed (None)."""
        stored = _stored(device)
        if stored is None:
            return None
        blob, model = _open(stored)
        if not other:
            # An address keeps its id (0: it has none), also when its new number is the old one
            # of another address.
            ids = {a: i for a, i in model.group_ids.items() if a not in changes}
            for address, target in changes.items():
                if target is not None:
                    ids.setdefault(target[0], model.group_ids.get(address, 0))
            model.group_ids = ids
        changed = False
        for obj in model.objects():
            addresses: list[int] = []
            for address, _sending in obj.links:
                if address in changes:
                    changed = True
                    target = changes[address]
                    if target is None:
                        continue
                    address = target[0]
                if address not in addresses:
                    addresses.append(address)
            if addresses != [address for address, _ in obj.links]:
                model.set_links(obj.number, addresses)
        return _save(blob, model) if changed else None

    def export_binary_data(
        self, row: DeviceRow, group_address_ids: Mapping[int, str]
    ) -> dict[str, bytes]:
        """The plug-in data of a device being exported, with the group links of its objects in
        the project (their flags are in the data already); ``group_address_ids`` are the ids the
        export gives the group addresses (``GA-n`` by group address id)."""
        stored = next(
            (bytes(r.data) for r in row.binary_data if r.name == BLOB_NAME), None
        )
        if stored is None:
            return {}
        blob, model = _open(stored)
        numbers = {obj.number for obj in model.objects()}
        for co in row.com_objects:
            match = _OBJECT_NUMBER.search(co.ref_id)
            if match is None or int(match.group(1)) not in numbers:
                continue
            number = int(match.group(1))
            links = sorted(co.links, key=lambda link: not link.is_sending)
            for link in links:
                ga = link.group_address
                group = _GROUP_NUMBER.search(
                    group_address_ids.get(ga.id) or ga.source_id or ""
                )
                if group is not None:
                    model.group_ids[ga.address] = _GROUP_ID_BASE + int(group.group(1))
            model.set_links(number, [link.group_address.address for link in links])
        data = _save(blob, model)
        return {} if data == stored else {BLOB_NAME: data}

    def data_for(self, device: Device, data: bytes) -> tuple[bytes, Mapping[str, str]]:
        """The configuration with the id of ``device``."""
        blob, model = _open(data, device)
        stored = _stored(device)
        own = _device_id(device) if stored is None else read_blob(stored).device_id
        info = dict(_new_blob(own, model.stream()).info or ())
        blob = dataclasses.replace(
            blob,
            device_id=own,
            info=None
            if blob.info is None
            else tuple(
                (key, info[key] if key == "BlobFile" else value)
                for key, value in blob.info
            ),
            stream=with_device_id(model.stream(), own),
        )
        reference = _product(device).device_id_ref
        return write_blob(blob), {reference: str(own)} if reference else {}

    # Project files: the plug-in's configuration export (.rbg).

    def import_project(self, device: Device, data: bytes) -> NativeConfiguration:
        """The configuration of a configuration export (.rbg), or the one reconstructed from a
        compiled device image (.x19), its objects linked as the file links them."""
        from xknxeditor.app.plugins.project.messages import S

        if data.startswith(b"<") and not data.startswith(b"<Version>"):
            return self._import_image(device, data)
        stream = read_stream(data)
        application = dict(stream.version).get("Application", "")
        if application.lower() != _APPLICATION:
            raise ValueError(
                S.GIRA_LKEXT_OTHER_APPLICATION.format(application=application or "-")
            )
        stored = _stored(device)
        blob = (
            _new_blob(_device_id(device), stream)
            if stored is None
            else dataclasses.replace(read_blob(stored), stream=stream)
        )
        # A file of another device takes the id of this one.
        blob = dataclasses.replace(blob, stream=with_device_id(stream, blob.device_id))
        return self.decode(device, write_blob(blob))

    def _import_image(self, device: Device, data: bytes) -> NativeConfiguration:
        from xknxeditor.vendor.lkext.smartsensor.recover import DeviceImage
        from xknxeditor.vendor.lkext.x19 import read_x19

        image = DeviceImage.from_output(read_x19(data))
        stored = _stored(device)
        device_id = (
            _device_id(device) if stored is None else read_blob(stored).device_id
        )
        model, _defaults = _recovered(device, image, device_id)
        return self._config(
            device, _new_blob(device_id, model.stream()), model, links=True
        )

    def export_project(
        self,
        device: Device,
        *,
        require_readable: bool = False,
        links: Sequence[GroupObjectLink] = (),
    ) -> bytes:
        """The configuration as the plug-in exports it, with the project's group links."""
        _blob, model = self._model(device)
        self._link(device, model, links)
        return write_stream(model.stream())

    # Compile and download.

    def compile(
        self,
        device: Device,
        communication: GroupCommunication | None,
        unique_ids: bytes | None = None,
    ) -> CompilerOutput:
        """The compiler output of the configuration with the group links of the project."""
        from xknxeditor.vendor.lkext.smartsensor.compiler import compile_device

        records, charset, image, address = self._compile_input(device, communication)
        if unique_ids is None:
            return compile_device(
                records, physical_address=address, charset=charset, image=image
            )
        return compile_device(
            records,
            physical_address=address,
            charset=charset,
            image=image,
            unique_ids=unique_ids,
        )

    def _compile_input(
        self, device: Device, communication: GroupCommunication | None
    ) -> tuple[tuple[Record, ...], bytes | None, bytes | None, int]:
        from xknxeditor.app.plugins.project.messages import S
        from xknxeditor.vendor.lkext.smartsensor.charset import convert_charset
        from xknxeditor.vendor.lkext.smartsensor.compiler import background_image

        if communication is None:
            raise ValueError(S.GIRA_LKEXT_NO_ADDRESS)
        blob, model = self._model(device)
        self._link(device, model, communication.links)
        source = _stream_charset(blob.stream) or imported_charset()
        charset = convert_charset(source) if source else None
        stream = model.stream()
        image = background_image(stream)
        return stream.records, charset, image, communication.device_address

    def _link(
        self, device: Device, model: Model, project_links: Iterable[GroupObjectLink]
    ) -> None:
        """Link the objects of ``model`` as the project links the device's group objects,
        the sending group address first."""
        product = _product(device)
        numbers = {
            reference: number
            for (number, _type), reference in product.object_refs.items()
        }
        links: dict[int, list[tuple[int, bool]]] = {}
        for link in project_links:
            number = numbers.get(link.com_object_ref_id)
            if number is not None:
                links.setdefault(number, []).append((link.group_address, link.sending))
        for obj in model.objects():
            wanted = sorted(links.get(obj.number, ()), key=lambda link: not link[1])
            addresses = list(dict.fromkeys(address for address, _ in wanted))
            if addresses != [address for address, _ in obj.links]:
                model.set_links(obj.number, addresses)

    def export_image(
        self, device: Device, communication: GroupCommunication | None
    ) -> bytes:
        from xknxeditor.vendor.lkext.x19 import write_x19

        return write_x19(self.compile(device, communication))

    def prepare(
        self, device: Device, communication: GroupCommunication | None
    ) -> PreparedDownload:
        from xknxeditor.download.conditions import DeviceRoutine
        from xknxeditor.download.image import DownloadImage
        from xknxeditor.download.prepared import PreparedDownload
        from xknxeditor.download.programmer import DeviceProgrammer
        from xknxeditor.download.scope import DownloadScope
        from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
        from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import (
            LdCtrlDisconnect,
        )
        from xknxeditor.vendor.lkext.smartsensor.compiler import compile_device
        from xknxeditor.vendor.lkext.smartsensor.download import download, plan

        records, charset, image, address = self._compile_input(device, communication)
        output = compile_device(
            records, physical_address=address, charset=charset, image=image
        )
        plan(output)

        def recompile(unique_ids: bytes) -> CompilerOutput:
            return compile_device(
                records,
                physical_address=address,
                charset=charset,
                image=image,
                unique_ids=unique_ids,
            )

        async def run(
            programmer: DeviceProgrammer,
            reconnect: Callable[[], Any],
            progress: Callable[[int, int], None] | None,
        ) -> None:
            async def again() -> DeviceProgrammer:
                connected: DeviceProgrammer = await reconnect()
                connected.skip_property_verify_probe()
                return connected

            programmer.skip_property_verify_probe()
            await download(
                programmer,
                output,
                progress=progress,
                reconnect=again,
                recompile=recompile,
            )

        def procedure(_controls: Sequence[object]) -> list[object]:
            return [
                LdCtrlConnect(),
                DeviceRoutine(run, "SmartSensor"),
                LdCtrlDisconnect(),
            ]

        return PreparedDownload(
            DownloadImage((), ()),
            {},
            programming_allowed=True,
            programming_reason="",
            allowed_scopes=frozenset({DownloadScope.FULL}),
            procedure_builder=procedure,
        )

    # Recovery: the configuration read back off the device.

    async def read_device(self, programmer: Any, device: Device) -> object:
        """The SmartSensor's memories, with the links of its objects for the recovery to
        make (see ``slot_references``); only ``device``'s application is used."""
        from xknxeditor.app.plugins.project.messages import S
        from xknxeditor.recover.native import NativeReadResult
        from xknxeditor.recover.read_config import RawGroupCommunication
        from xknxeditor.recover.tables_decode import DecodedLink
        from xknxeditor.vendor.lkext.smartsensor.recover import read_device

        programmer.skip_property_verify_probe()
        image = await read_device(programmer)
        model, defaults = _recovered(device, image, _DEVICE_ID_BASE)
        links = [
            DecodedLink(address, obj.number, sending)
            for obj in model.objects()
            for address, sending in obj.links
        ]
        communication = RawGroupCommunication(
            None, sorted({link.group_address for link in links}), links, {}
        )
        return NativeReadResult(
            image,
            communication,
            (S.GIRA_LKEXT_RECOVERY_DEFAULTS, *map(_default_line, defaults)),
            image.to_bytes(),
        )

    def recover(self, device: Device, image: object) -> NativeConfiguration:
        """The configuration read back, without group links: the recovery links the
        objects in the project."""
        from xknxeditor.vendor.lkext.smartsensor.recover import DeviceImage

        if isinstance(image, bytes):
            image = DeviceImage.from_bytes(image)
        if not isinstance(image, DeviceImage):
            raise ValueError("Missing SmartSensor image")
        device_id = _device_id(device)
        model, _defaults = _recovered(device, image, device_id)
        for obj in model.objects():
            if obj.links:
                model.set_links(obj.number, [])
        return self._config(device, _new_blob(device_id, model.stream()), model)

    def slot_references(self, device: Device) -> dict[int, str]:
        """The group object of each object number."""
        return {co.number: co.id for co in device.com_objects}


PROVIDER = GiraLkExtProvider()


def _with_files(capabilities: PluginCapabilities) -> PluginCapabilities:
    """``capabilities`` with the plug-in's files: its configuration export, the compiler
    output and the character set."""
    from xknxeditor.app.plugins.project.messages import S

    return dataclasses.replace(
        capabilities,
        project_file_extension=".rbg",
        product_data_import=True,
        product_data_hint=S.GIRA_LKEXT_CHARSET_HINT,
        product_data_folder_hint=S.GIRA_LKEXT_CHARSET_FOLDER_HINT,
        product_data_filter=(S.GIRA_LKEXT_CHARSET_FILES, "*.ezs *.rbg *.knxproj"),
        compiled_file_extension=".x19",
        import_without_links=True,
        compiled_file_import=True,
        plugin_config_files=False,
    )


def _reference_edit(ref_id: str, value: str) -> dict[str, Any]:
    """The edit a change of the row ``ref_id`` makes."""
    kind, separator, rest = ref_id.removeprefix(PREFIX).partition("/")
    if ref_id.startswith(PREFIX) and separator:
        if kind == "picture":
            return {"action": "picture_rename", "name": rest, "new_name": value}
        group, _, key = rest.partition("/")
        if kind == "internal" and group.isdigit() and key == "name":
            return {"action": "internal_rename", "group": int(group), "name": value}
        if kind == "internal" and group.isdigit() and key == "link":
            return {"action": "internal_link", "group": int(group), "object": value}
        if kind.isdigit():
            return {
                "action": "set",
                "element": int(kind),
                "field": rest,
                "value": value,
            }
    raise ValueError("Unknown SmartSensor parameter")


def _element_edit(model: Model, edit: Mapping[str, Any], confirm: bool) -> None:
    action = edit.get("action")
    handle = _number(edit, "element")
    if action == "set":
        model.set(handle, str(edit["field"]), str(edit["value"]), confirm=confirm)
    elif action == "add":
        model.add(handle, _number(edit, "type"))
    elif action == "delete":
        model.delete(handle, confirm=confirm)
    else:
        up = edit["up"]
        if not isinstance(up, bool):
            raise TypeError("up must be true or false")
        model.move(handle, up)


def _internal_edit(model: Model, edit: Mapping[str, Any], confirm: bool) -> None:
    action = edit.get("action")
    if action == "internal_create":
        number = edit.get("number")
        model.create_internal_group(
            str(edit.get("name", "")),
            None if number is None else _number(edit, "number"),
        )
        return
    group = _number(edit, "group")
    if action == "internal_rename":
        model.rename_internal_group(group, str(edit["name"]))
    elif action == "internal_delete":
        model.delete_internal_group(group, confirm=confirm)
    elif action == "internal_link":
        model.link_internal_group(_number(edit, "object"), group)
    else:
        model.unlink_internal_group(_number(edit, "object"), group)


def _number(edit: Mapping[str, Any], name: str) -> int:
    """The whole number in field ``name`` of an edit."""
    value = edit[name]
    try:
        if isinstance(value, bool) or not isinstance(value, int | str):
            raise ValueError
        return int(value)
    except ValueError:
        raise TypeError(f"{name} must be a whole number") from None


def _picture_field(model: Model, edit: Mapping[str, Any]) -> bool:
    """Whether ``edit`` sets the picture of display level 0."""
    if edit.get("action") != "set" or edit.get("field") != _PICTURE_FIELD:
        return False
    record = model.element(_number(edit, "element")).record
    return record.record_type == RecordType.DISPLAY_LEVEL_0


def _picture_edit(stream: DBStream, edit: Mapping[str, Any], confirm: bool) -> DBStream:
    from xknxeditor.vendor.lkext.smartsensor import images

    action = edit.get("action")
    if action == "set":
        return images.use_picture(stream, str(edit["value"]) or None)
    if action == "picture_add":
        data = edit["data"]
        if isinstance(data, str):
            try:
                data = base64.b64decode(data, validate=True)
            except ValueError:
                raise TypeError("data must be base64") from None
        name = edit.get("name")
        if name is None:
            name = images.picture_name(str(edit["file"]))
        return images.add_picture(stream, str(name), bytes(data), confirm=confirm)
    if action == "picture_rename":
        return images.rename_picture(stream, str(edit["name"]), str(edit["new_name"]))
    return images.delete_picture(stream, str(edit["name"]), confirm=confirm)


def _restream(model: Model, stream: DBStream) -> Model:
    """The model of ``stream``, a changed stream of ``model``, with its ids."""
    changed = Model.read(stream, model.classes, next_handle=model.next_handle)
    changed.object_refs.update(model.object_refs)
    changed.object_parameter_ids.update(model.object_parameter_ids)
    changed.group_ids.update(model.group_ids)
    return changed


def _in_order(model: Model, handles: Sequence[int]) -> list[int]:
    """The children with the elements Up and Down move in the order of their positions
    (Param1), in the places of their type."""
    ordered = list(handles)
    groups: dict[int, list[int]] = {}
    for index, handle in enumerate(ordered):
        groups.setdefault(model.record(handle).record_type, []).append(index)
    for places in groups.values():
        members = [ordered[index] for index in places]
        if any(model.movable(handle) != (False, False) for handle in members):
            members.sort(key=lambda handle: model.record(handle).params[0])
            for index, handle in zip(places, members, strict=True):
                ordered[index] = handle
    return ordered


def _object_flags(flags: Mapping[str, bool]) -> ObjectFlags:
    return ObjectFlags(
        communication=flags.get("communication", False),
        read=flags.get("read", False),
        write=flags.get("write", False),
        transmit=flags.get("transmit", False),
        update=flags.get("update", False),
        status_request=flags.get("read_on_init", False),
    )


def _tree_owner(model: Model, handle: int) -> int:
    """The element of the tree an object's owner is or is part of."""
    seen: set[int] = set()
    while handle in model.records() and handle not in seen:
        seen.add(handle)
        record = model.record(handle)
        cls = model.classes.get(record.record_type)
        if cls is None or not cls.role:
            return handle
        handle = record.parent
    return handle


def _rows(
    model: Model, handle: int, section: str, objects: Sequence[ComObject]
) -> list[PluginParameter]:
    from xknxeditor.app.plugins.project.messages import S

    rows: list[PluginParameter] = []
    level_0 = model.element(handle).record.record_type == RecordType.DISPLAY_LEVEL_0
    for row in model.fields(handle):
        choices = tuple((str(c.value), text(c.text)) for c in row.choices)
        editable = row.editable
        if level_0 and row.key == _PICTURE_FIELD:
            choices, editable = _picture_choices(model), True
        rows.append(
            PluginParameter(
                ref_id=f"{PREFIX}{handle}/{row.key}",
                name=row.key,
                label=text(row.label),
                value=row.value,
                default_value="",
                section=section,
                display_order=len(rows),
                writable=editable,
                choices=choices,
                hint=text(row.caption) if row.caption is not None else "",
            )
        )
    for obj in objects:
        rows.append(
            PluginParameter(
                ref_id=f"{PREFIX}{handle}/@object/{obj.number}",
                name=f"@object/{obj.number}",
                label=S.GIRA_LKEXT_OBJECT.format(number=obj.number),
                value=f"{_object_text(obj)}  {_flags_text(_flags(obj.flags))}",
                default_value="",
                section=section,
                display_order=len(rows),
                writable=False,
            )
        )
    return rows


def _actions(model: Model, handle: int) -> tuple[PluginAction, ...]:
    from xknxeditor.app.plugins.project.messages import S

    actions = [
        PluginAction(
            text(rule.add),
            {"action": "add", "element": handle, "type": rule.record_type},
        )
        for rule in model.addable(handle)
    ]
    delete = model.deletable(handle)
    if delete is not None:
        actions.append(
            PluginAction(text(delete), {"action": "delete", "element": handle})
        )
    up, down = model.movable(handle)
    for label, possible, direction in (
        (S.GIRA_LKEXT_MOVE_UP, up, True),
        (S.GIRA_LKEXT_MOVE_DOWN, down, False),
    ):
        if possible:
            edit = {"action": "move", "element": handle, "up": direction}
            actions.append(PluginAction(label, edit))
    return tuple(actions)


def _picture_choices(model: Model) -> tuple[tuple[str, str], ...]:
    from xknxeditor.vendor.lkext.smartsensor import images

    names = [picture.name for picture in images.pictures(model.stream())]
    return (("", text(images.NO_PICTURE)), *((name, name) for name in names if name))


_PICTURE_FILES = "*.bmp *.png *.gif *.jpg *.jpeg *.tif *.tiff"


def _picture_sections(model: Model, parent: str) -> list[PluginSectionView]:
    """The library of background pictures, below display level 0."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.vendor.lkext.smartsensor import images

    key = "pictures"
    title = S.GIRA_LKEXT_PICTURES
    add = PluginAction(
        S.GIRA_LKEXT_PICTURE_ADD,
        {"action": "picture_add"},
        open_filters=(
            f"{S.GIRA_LKEXT_PICTURE_FILES} ({_PICTURE_FILES})",
            _PICTURE_FILES,
        ),
    )
    sections = [PluginSectionView(title, key=key, parent_key=parent, actions=(add,))]
    for picture in images.pictures(model.stream()):
        name = picture.name
        sections.append(
            PluginSectionView(
                name or text(images.NO_PICTURE),
                [
                    PluginParameter(
                        ref_id=f"{PREFIX}picture/{name}",
                        name="name",
                        label=S.GIRA_LKEXT_NAME,
                        value=name,
                        default_value="",
                        section=name,
                        display_order=0,
                        writable=True,
                    )
                ],
                key=f"picture:{name}",
                parent_key=key,
                actions=(
                    PluginAction(
                        S.GIRA_LKEXT_PICTURE_EXPORT,
                        {},
                        save=(f"{name or 'picture'}.bmp", picture.bmp),
                    ),
                    PluginAction(
                        S.GIRA_LKEXT_DELETE, {"action": "picture_delete", "name": name}
                    ),
                ),
            )
        )
    return sections


def _internal_sections(model: Model, parent: str) -> list[PluginSectionView]:
    """The internal group addresses, below their folder: their name, the objects linked
    to them and the objects that can be linked."""
    from xknxeditor.app.plugins.project.messages import S

    objects = {obj.number: obj for obj in model.objects()}
    sections: list[PluginSectionView] = []
    for group in model.internal_groups():
        title = f"[{group.number}] {group.name}"
        reference = f"{PREFIX}internal/{group.handle}"
        rows = [
            PluginParameter(
                ref_id=f"{reference}/name",
                name="name",
                label=S.GIRA_LKEXT_NAME,
                value=group.name,
                default_value="",
                section=title,
                display_order=0,
                writable=True,
            ),
            PluginParameter(
                ref_id=f"{reference}/link",
                name="link",
                label=S.GIRA_LKEXT_INTERNAL_LINK,
                value="",
                default_value="",
                section=title,
                display_order=1,
                writable=True,
                choices=tuple(
                    (str(number), _labelled_object(obj))
                    for number, obj in objects.items()
                    if number not in group.objects
                ),
            ),
        ]
        actions: list[PluginAction] = []
        for number in group.objects:
            rows.append(
                PluginParameter(
                    ref_id=f"{reference}/object/{number}",
                    name=f"object/{number}",
                    label=S.GIRA_LKEXT_OBJECT.format(number=number),
                    value=_object_text(objects[number]) if number in objects else "",
                    default_value="",
                    section=title,
                    display_order=len(rows),
                    writable=False,
                )
            )
            actions.append(
                PluginAction(
                    S.GIRA_LKEXT_INTERNAL_UNLINK.format(number=number),
                    {
                        "action": "internal_unlink",
                        "group": group.handle,
                        "object": number,
                    },
                )
            )
        actions.append(
            PluginAction(
                S.GIRA_LKEXT_DELETE,
                {"action": "internal_delete", "group": group.handle},
            )
        )
        sections.append(
            PluginSectionView(
                title,
                rows,
                key=f"internal:{group.handle}",
                parent_key=parent,
                actions=tuple(actions),
            )
        )
    return sections


def _labelled_object(obj: ComObject) -> str:
    from xknxeditor.app.plugins.project.messages import S

    return f"{S.GIRA_LKEXT_OBJECT.format(number=obj.number)}: {_object_text(obj)}"
