"""Retain observed panel resources without manufacturing an authoring project."""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from typing import Any, cast

from .blob import MAX_PROJECT_SIZE, RcpError
from .recovery import DeviceImage, functions
from .tables import Tables, recover_tables

MAGIC = b"XKNX-RCP-RECOVERY\0"


@dataclass(frozen=True)
class Snapshot:
    application_id: str
    image: DeviceImage

    def validate(self) -> None:
        if not self.application_id or len(self.application_id) > 200:
            raise RcpError("Invalid recovered application identity")
        functions(self.image.application)
        recover_tables(self.image.tables)

    def write(self) -> bytes:
        self.validate()
        tables = self.image.tables
        return MAGIC + json.dumps(
            {
                "version": 1,
                "application_id": self.application_id,
                "short": tables.short,
                **{
                    key: base64.b64encode(data).decode("ascii")
                    for key, data in (
                        ("application", self.image.application),
                        ("addresses", tables.addresses),
                        ("associations", tables.associations),
                        ("objects", tables.objects),
                        ("speakers", tables.speakers),
                    )
                },
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")

    @classmethod
    def read(cls, data: bytes) -> Snapshot:
        if not data.startswith(MAGIC) or len(data) > MAX_PROJECT_SIZE:
            raise RcpError("Invalid panel recovery snapshot")
        try:
            raw: object = json.loads(data[len(MAGIC) :])
            if not isinstance(raw, dict):
                raise RcpError("Invalid panel recovery snapshot metadata")
            value = cast(dict[str, Any], raw)
            if (
                type(value.get("version")) is not int
                or value["version"] != 1
                or type(value.get("short")) is not bool
                or not isinstance(value.get("application_id"), str)
            ):
                raise RcpError("Invalid panel recovery snapshot metadata")

            def blob(key: str) -> bytes:
                encoded = value[key]
                if not isinstance(encoded, str):
                    raise RcpError("Invalid panel recovery snapshot data")
                return base64.b64decode(encoded, validate=True)

            result = cls(
                value["application_id"],
                DeviceImage(
                    blob("application"),
                    Tables(
                        blob("addresses"),
                        blob("associations"),
                        blob("objects"),
                        blob("speakers"),
                        value["short"],
                    ),
                ),
            )
            result.validate()
            return result
        except (KeyError, TypeError, ValueError, binascii.Error) as exc:
            raise RcpError(f"Invalid panel recovery snapshot: {exc}") from exc
