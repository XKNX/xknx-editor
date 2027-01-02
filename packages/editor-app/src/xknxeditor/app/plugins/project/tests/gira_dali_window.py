from __future__ import annotations

from .gira_dali_support import _PanelFakeProgrammer


class Gateway(_PanelFakeProgrammer):
    """The simulated gateway with both DALI lines, which notes the line of what it gets."""

    def __init__(self) -> None:
        super().__init__()
        for (_, pid), table in list(self._tables.items()):
            self._tables[(12, pid)] = table
        # (object index, telegram): 11 is the first DALI line, 12 the second.
        self.sent: list[tuple[int, bytes]] = []

    async def function_property_raw(
        self, object_index: int, property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        if command:
            self.sent.append((object_index, data))
        elif self._last_func in (13, 14, 16, 18):
            # The answer names the ECG that was asked.
            answer = bytearray(
                await super().function_property_raw(
                    object_index, property_id, data, command=False
                )
            )
            answer[1] = self._last_cmd[1]
            if self._last_func == 18:
                answer[2] = self._last_cmd[2]  # RGB or RGBW, as asked
            return bytes(answer)
        elif self._last_func in (23, 26, 28):
            channel = self._last_cmd[1:3]
            value = {
                23: bytes([150]),
                26: (3500).to_bytes(2, "big"),
                28: self._last_cmd[3:4] + bytes([1, 2, 3, 4]),
            }[self._last_func]
            return bytes([self._last_func]) + channel + value + bytes([1])
        return await super().function_property_raw(
            object_index, property_id, data, command=command
        )
