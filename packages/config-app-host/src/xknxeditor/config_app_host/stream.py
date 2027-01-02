"""Framed stage updates on a private inherited pipe."""

from __future__ import annotations

import json
import os
import struct
import subprocess
from collections.abc import Callable
from contextlib import ExitStack
from queue import SimpleQueue
from typing import Any


class Stage:
    def __init__(self, wake: Callable[[], None]) -> None:
        self.events: SimpleQueue[dict[str, Any]] = SimpleQueue()
        self._wake = wake
        self.modal = False
        self.picking = False
        self._data = bytearray()
        self._header: dict[str, Any] | None = None
        self._size = 0

    def pipe(
        self, lifetime: ExitStack, launch: ExitStack
    ) -> tuple[str, dict[str, Any]]:
        read, write = os.pipe()
        lifetime.callback(os.close, read)
        launch.callback(os.close, write)
        os.set_blocking(read, False)
        self._read = read
        if os.name == "nt":
            import msvcrt

            handle = msvcrt.get_osfhandle(write)
            os.set_handle_inheritable(handle, True)
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {"handle_list": [handle]}
            return str(handle), {"startupinfo": startup}
        return str(write), {"pass_fds": (write,)}

    def poll(self) -> bool:
        try:
            chunk = os.read(self._read, 262144)
        except (BlockingIOError, BrokenPipeError):
            return False
        if chunk:
            self.feed(chunk)
        return bool(chunk)

    def feed(self, chunk: bytes) -> None:
        data = self._data
        data.extend(chunk)
        while True:
            if self._header is None:
                if len(data) < 4:
                    return
                length = struct.unpack_from("<I", data)[0]
                if length > 1024 * 1024:
                    raise ValueError("Stage message too large")
                if len(data) < 4 + length:
                    return
                header: dict[str, Any] = json.loads(data[4 : 4 + length])
                del data[: 4 + length]
                self._size = 0
                if "rect" in header:
                    width, height, x, y, w, h = header["rect"]
                    if not (
                        0 <= x < x + w <= width <= 4096
                        and 0 <= y < y + h <= height <= 4096
                    ):
                        raise ValueError("Invalid stage rectangle")
                    self._size = w * h * 4
                self._header = header
            if len(data) < self._size:
                return
            if self._size:
                self._header["pixels"] = bytes(memoryview(data)[: self._size])
                del data[: self._size]
            if "waiting" in self._header:
                self.modal = self._header["waiting"]
            if "pick" in self._header:
                self.picking = True
            elif "picked" in self._header:
                self.picking = False
            self.events.put(self._header)
            self._header = None
            self._wake()
