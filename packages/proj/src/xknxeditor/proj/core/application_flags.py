"""The flags of the group objects from the application programs of a ``.knxproj``.

Of all that xknxproject reads from the programs, the import stores only the flags a device's group
objects take over from them (texts, channels and data point types come from the project itself).
Their numbers and texts are read too, to name them where the import tells of one.
Reading a program completely for that takes most of the time of reading a project: here its group
objects are found with a regular expression, and only those of the devices are looked at. A
program that is not written in the simple way they all are is left to xknxproject, also a damaged
one, so the import tells about it as before.
"""

from __future__ import annotations

import logging
import re
import threading
import zipfile
import zlib
from collections.abc import Collection, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from html import unescape
from typing import TYPE_CHECKING

from xknxproject.loader import ApplicationProgramLoader
from xknxproject.models.models import DeviceInstance

if TYPE_CHECKING:
    from xknxproject.models.models import ApplicationProgram, ComObjectInstanceRef

logger = logging.getLogger(__name__)

# The flags by their attribute in xknxproject's group objects, and their XML attributes.
FLAGS = {
    "read_flag": b"ReadFlag",
    "write_flag": b"WriteFlag",
    "communication_flag": b"CommunicationFlag",
    "transmit_flag": b"TransmitFlag",
    "update_flag": b"UpdateFlag",
    "read_on_init_flag": b"ReadOnInitFlag",
}
# The values of FLAGS in the same order; None: the element has no such attribute.
type _Flags = tuple[bool | None, ...]

_ELEMENT = re.compile(rb"""<ComObject(Ref)?\s+((?:[^>"']++|"[^"]*+"|'[^']*+')*+)>""")
_ID_FIRST = re.compile(rb'Id="([^"&]*)"')
# A name only begins after a space: else a long one without a value is tried from each letter.
_ATTRIBUTE = re.compile(rb"""(?<!\S)([^\s=]++)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
# Comments, CDATA, a DOCTYPE and elements with a prefix can hold or rename what is searched for.
_UNUSUAL = (b"<!", b":ComObject")
_OTHER_ENCODING = re.compile(rb"""encoding\s*=\s*["'](?!utf-8["'])""", re.IGNORECASE)


def _attributes(element: bytes) -> dict[bytes, bytes]:
    return {name: a or b for name, a, b in _ATTRIBUTE.findall(element)}


def _flags(attributes: dict[bytes, bytes]) -> _Flags:
    return tuple(
        None if (value := attributes.get(name)) is None else value == b"Enabled"
        for name in FLAGS.values()
    )


def _has_references(attributes: dict[bytes, bytes]) -> bool:
    """Whether what is read of an element is written with character references (``&#69;``)."""
    return any(b"&" in attributes.get(n, b"") for n in (b"RefId", *FLAGS.values()))


@dataclass(frozen=True, slots=True)
class ApplicationFlags:
    """The flags of the group objects of one application program that its devices use."""

    # By the id of the ComObjectRef: the id of its ComObject and its own flags.
    refs: dict[str, tuple[str, _Flags]]
    objects: dict[str, _Flags]
    # By the id of the ComObjectRef: the number and the text of the group object, in the language
    # the program is written in.
    labels: dict[str, tuple[int | None, str]] = field(
        default_factory=dict[str, tuple[int | None, str]]
    )

    def fill(self, instance: ComObjectInstanceRef) -> None:
        """Give ``instance``, a group object of a device, the flags it does not have itself:
        those of its ComObjectRef, else of the ComObject, whose missing ones are off. Also its
        number and text."""
        ref = self.refs.get(instance.com_object_ref_id or "")
        if ref is None:
            logger.warning(
                "the application program has no group object %s",
                instance.com_object_ref_id,
            )
            return
        object_id, own = ref
        inherited = self.objects.get(object_id)
        for i, name in enumerate(FLAGS):
            if getattr(instance, name) is None:
                flag = own[i]
                if flag is None and inherited is not None:
                    flag = bool(inherited[i])
                setattr(instance, name, flag)
        number, text = self.labels.get(instance.com_object_ref_id or "", (None, ""))
        instance.number = number
        instance.text = instance.text or text or None


def read_application_flags(
    xml: bytes, used: Collection[str]
) -> ApplicationFlags | None:
    """The flags of the group objects ``used`` (ids of ComObjectRefs) in the application program
    ``xml``; ``None`` when it is damaged or written in a way that needs a complete XML parser."""
    root = xml.find(b"<KNX", 0, 4096)
    if root < 0 or not xml[-64:].rstrip().endswith(b"</KNX>"):
        return None
    content = xml.find(b">", root)
    if (
        any(xml.find(mark) >= 0 for mark in _UNUSUAL)
        or _OTHER_ENCODING.search(xml, 0, root)
        or xml.find(b"<?", root) >= 0
        or xml.find(b"xmlns", content) >= 0
    ):
        return None
    refs: dict[bytes, bytes] = {}
    objects: dict[bytes, bytes] = {}
    wanted = {ref.encode() for ref in used}
    # The translations follow the program and are most of what is left.
    end = xml.find(b"<Languages", content)
    for match in _ELEMENT.finditer(xml, content, end if end >= 0 else len(xml)):
        is_ref, element = match.groups()
        first = _ID_FIRST.match(element)
        key = first[1] if first is not None else _attributes(element).get(b"Id", b"")
        if b"&" in key:
            return None
        if not is_ref:
            objects[key] = element
        elif key in wanted:
            refs[key] = element
    found = ApplicationFlags({}, {})
    for key, element in refs.items():
        attributes = _attributes(element)
        object_id = attributes.get(b"RefId", b"")
        if _has_references(attributes):
            return None
        found.refs[key.decode()] = (object_id.decode(), _flags(attributes))
        inherited = _attributes(objects.get(object_id, b""))
        if object_id in objects and object_id.decode() not in found.objects:
            if _has_references(inherited):
                return None
            found.objects[object_id.decode()] = _flags(inherited)
        number = inherited.get(b"Number", b"")
        text = attributes.get(b"Text") or inherited.get(b"Text", b"")
        found.labels[key.decode()] = (
            int(number) if number.isdigit() else None,
            unescape(text.decode(errors="replace")),
        )
    return found


_patching = threading.Lock()


@contextmanager
def only_flags_read() -> Generator[None]:
    """Let xknxproject take only the flags of the group objects from the application programs that
    this thread reads while the block runs (see :func:`read_application_flags`)."""
    thread = threading.get_ident()
    with _patching:
        load = ApplicationProgramLoader.load
        merge = DeviceInstance.merge_application_program_info

        def load_flags(
            application_program_path: zipfile.Path,
            devices: list[DeviceInstance],
            language_code: str | None,
        ) -> ApplicationProgram | ApplicationFlags:
            if threading.get_ident() != thread:
                return load(application_program_path, devices, language_code)
            used = {
                instance.com_object_ref_id
                for device in devices
                for instance in device.com_object_instance_refs
                if instance.com_object_ref_id is not None
            }
            try:
                flags = read_application_flags(
                    application_program_path.read_bytes(), used
                )
            except (zipfile.BadZipFile, zlib.error):
                flags = None  # xknxproject tells what is wrong with the file
            if flags is not None:
                return flags
            logger.info("reading %s completely", application_program_path.name)
            return load(application_program_path, devices, language_code)

        def merge_flags(
            self: DeviceInstance, application: ApplicationProgram | ApplicationFlags
        ) -> None:
            if not isinstance(application, ApplicationFlags):
                merge(self, application)
                return
            for instance in self.com_object_instance_refs:
                application.fill(instance)

        ApplicationProgramLoader.load = staticmethod(load_flags)  # pyright: ignore[reportAttributeAccessIssue]
        DeviceInstance.merge_application_program_info = merge_flags
        try:
            yield
        finally:
            ApplicationProgramLoader.load = staticmethod(load)
            DeviceInstance.merge_application_program_info = merge
