"""Keyring service: import a password-protected KNX ``.knxkeys`` keyring, hold its decrypted
contents in memory, and export (convert) it under a new password.

Uses this project's own, verified ``xknxeditor-datasecure`` crypto (``xknxeditor.datasecure``) — decrypt,
re-encrypt and re-sign — rather than xknx's read-only loader. The keyring is runtime-only state
(never persisted into the project document)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from xml.etree import ElementTree

from xknx.exceptions import CouldNotParseAddress
from xknx.telegram.address import IndividualAddress

from xknxeditor.datasecure import (
    DecryptedKeyring,
    KeyringSignatureError,
    load_and_decrypt,
    load_keyring,
    reencrypt_keyring,
    serialize_keyring,
)
from xknxeditor.datasecure.files.knx_keyring import InterfaceType, Keyring
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.download.data_secure import DeviceSecurity


@dataclass(frozen=True)
class KeyringIpSecrets:
    """The KNX IP Secure passwords a keyring holds for an IP device: its device authentication
    code, its management password and its tunnels as ``(user id, tunnelling address, password)``.
    """

    device_authentication_code: str | None
    management_password: str | None
    tunnels: list[tuple[int, str, str]]


class SecuredAddress(Protocol):
    """What is read of a group address of the project."""

    @property
    def raw(self) -> int: ...
    @property
    def data_secure(self) -> bool: ...


@dataclass(frozen=True)
class KeyringGroupKey:
    """The key of a group address in a keyring: the address in the project's style, the key and
    whether the address is secured in the project."""

    address: str
    key: bytes
    in_project: bool


def group_keys_in_project(
    keyring: DecryptedKeyring,
    group_addresses: Iterable[SecuredAddress],
    style: GroupAddressStyle,
) -> list[KeyringGroupKey]:
    """The group keys of ``keyring`` by address, compared with the group addresses of the project.
    The address is compared as a number: its text depends on the project's ``style``."""
    secured = {ga.raw for ga in group_addresses if ga.data_secure}
    return [
        KeyringGroupKey(format_ga(raw, style), key, raw in secured)
        for raw, key in sorted(keyring.group_keys.items())
    ]


class KeyringService:
    def __init__(self) -> None:
        self._log: Logger
        self._model: Keyring | None = None
        self._decrypted: DecryptedKeyring | None = None
        self._password: str | None = None
        self._path: Path | None = None
        # The keyring's date as its file has it, which its secrets are encrypted with; the model
        # may write the same time in another form ("Z" for "+00:00").
        self._created: str | None = None
        self._changes = 0

    def set_logger(self, log: Logger) -> None:
        self._log = log

    @property
    def keyring(self) -> Keyring | None:
        """The parsed keyring model (metadata + encrypted attributes), or ``None``."""
        return self._model

    @property
    def decrypted(self) -> DecryptedKeyring | None:
        """The decrypted key material, or ``None`` when no keyring is loaded."""
        return self._decrypted

    @property
    def changes(self) -> int:
        """How often a keyring was loaded or cleared."""
        return self._changes

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def project_name(self) -> str:
        return self._model.project if self._model is not None else ""

    @property
    def created_by(self) -> str:
        return self._model.created_by if self._model is not None else ""

    def load(self, path: Path, password: str) -> None:
        """Decrypt and load a keyring. Raises on a wrong password / invalid file.

        Verification runs over the original bytes (authoritative), then the model
        is parsed for metadata and re-export.
        """
        try:
            data = path.read_bytes()
            decrypted = load_and_decrypt(data, password)  # raises KeyringSignatureError
            model = load_keyring(data)
        except Exception as e:
            # The user gets a sentence instead of this.
            self._log.info(
                "keyring not loaded", path=str(path), error=f"{type(e).__name__}: {e}"
            )
            raise
        self._model = model
        self._created = ElementTree.fromstring(data).get("Created")
        self._decrypted = decrypted
        self._password = password
        self._path = path
        self._changes += 1
        self._log.info("keyring loaded", path=str(path))

    def export(
        self, path: Path, password: str, *, new_created: str | None = None
    ) -> None:
        """Write the loaded keyring to ``path``, re-encrypted+signed under ``password``.

        The same key material under a (possibly) different keyring password — a
        "convert / export keyring" operation. Requires a keyring to be loaded.
        """
        if self._model is None or self._password is None:
            raise KeyringSignatureError("no keyring loaded to export")
        converted = reencrypt_keyring(
            self._model,
            self._password,
            password,
            created=self._created,
            new_created=new_created,
        )
        write_whole(path, serialize_keyring(converted))
        self._log.info("keyring exported", path=str(path))

    def clear(self) -> None:
        self._model = None
        self._decrypted = None
        self._password = None
        self._path = None
        self._created = None
        self._changes += 1

    def device_security(self, individual_address: str) -> DeviceSecurity | None:
        """KNX Data Secure Tool-Key material for ``individual_address`` from the loaded keyring, or
        ``None`` when no keyring is loaded or it holds no tool key for that address.

        A returned value means the device was commissioned secure and a point-to-point download to
        it must be secured with this tool key; ``None`` means program in the clear."""
        # Snapshot once: load()/clear() may run on another thread (the MCP server).
        decrypted = self._decrypted
        if decrypted is None or not individual_address:
            return None
        from xknxeditor.download.data_secure import DeviceSecurity

        try:
            target = IndividualAddress(individual_address)
        except CouldNotParseAddress:
            return None
        for device in decrypted.devices:
            if device.tool_key is None:
                continue
            try:
                if IndividualAddress(device.individual_address) == target:
                    return DeviceSecurity(target, device.tool_key)
            except CouldNotParseAddress:
                continue
        return None

    def ip_secrets(self, individual_address: str) -> KeyringIpSecrets | None:
        """The KNX IP Secure passwords of the IP device at ``individual_address`` from the loaded
        keyring, or ``None`` when it holds none."""
        decrypted = self._decrypted
        if decrypted is None or not individual_address:
            return None
        try:
            target = IndividualAddress(individual_address)
        except CouldNotParseAddress:
            return None

        def same(address: str | None) -> bool:
            try:
                return address is not None and IndividualAddress(address) == target
            except CouldNotParseAddress:
                return False

        device = next(
            (d for d in decrypted.devices if same(d.individual_address)), None
        )
        interfaces = [
            interface
            for interface in decrypted.interfaces
            if interface.type is InterfaceType.TUNNELING and same(interface.host)
        ]
        tunnels = [
            (interface.user_id, interface.individual_address, interface.password)
            for interface in interfaces
            if interface.user_id is not None
            and interface.individual_address
            and interface.password
        ]
        if device is None and not tunnels:
            return None
        # A keyring may have the code only with the device's tunnels.
        authentication = (device.authentication if device else None) or next(
            (i.authentication for i in interfaces if i.authentication), None
        )
        return KeyringIpSecrets(
            device_authentication_code=authentication,
            management_password=device.management_password if device else None,
            tunnels=tunnels,
        )

    def backbone_key(self) -> bytes | None:
        """The loaded keyring's routing backbone key."""
        decrypted = self._decrypted
        return decrypted.backbone_key if decrypted is not None else None

    def data_secure_tables(self) -> tuple[dict[int, bytes], dict[int, int]] | None:
        """The loaded keyring's group keys (raw group address -> key) and the devices it holds
        with their Sequence Numbers (raw individual address -> last valid)."""
        decrypted = self._decrypted
        if decrypted is None or not decrypted.group_keys:
            return None
        senders: dict[int, int] = {}
        for device in decrypted.devices:
            try:
                address = IndividualAddress(device.individual_address).raw
            except CouldNotParseAddress:
                continue
            senders[address] = max((device.sequence_number or 0) - 1, 0)
        return dict(decrypted.group_keys), senders

    def is_loaded(self) -> bool:
        """Whether a keyring is currently loaded (a single snapshot read)."""
        return self._model is not None
