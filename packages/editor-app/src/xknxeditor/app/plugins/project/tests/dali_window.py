from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

from xknxeditor.dali.model import (
    DaliBusState,
    EcgAssignment,
    EcgState,
    Scene,
    SceneValue,
    Template,
)
from xknxeditor.dali.profiles import profile_for

APP_ID = "M-0083_A-0154-40-0F69-O00EF"


def lamp(slot: int, group: int, address: int) -> EcgState:
    return EcgState(
        slot,
        True,
        ecg_type=6,
        group_index=group,
        ets_ecg_index=slot,
        long_address=address,
    )


class Gateway:
    """The gateway's DALI channels: what is written changes them, and every write is recorded."""

    def __init__(self) -> None:
        self.lamps = {
            0: [lamp(0, 1, 0xA0), lamp(1, 2, 0xA1), lamp(2, 16, 0xA2)],
            1: [lamp(0, 3, 0xB0), lamp(1, 4, 0xB1)],
        }
        # The lamps an installation finds, by channel.
        self.found: dict[int, list[EcgState]] = {}
        self.sent: list[tuple[Any, ...]] = []
        # The time control, by channel.
        self.templates: dict[int, list[Template]] = {0: [], 1: []}
        # The scenes, by channel and number.
        self.scenes = {
            channel: {3: Scene(3, values=[SceneValue(3, 1, 200)])} for channel in (0, 1)
        }
        # Raised by the next operation once it reached the gateway.
        self.failure: BaseException | None = None

    def on(self, channel: int) -> Any:
        """The commissioner of a channel."""

        async def scan() -> DaliBusState:
            self._reached()
            return self._state(channel)

        async def commission(assignments: list[EcgAssignment]) -> bool:
            groups = {a.slot: (a.ets_index, a.group_index) for a in assignments}
            numbers = {a.ets_index for a in assignments} - {255}
            self.sent.append(("groups", channel, groups))
            self._reached()
            for ecg in self.lamps[channel]:
                if ecg.slot in groups:
                    ecg.ets_ecg_index, ecg.group_index = groups[ecg.slot]
                elif ecg.ets_ecg_index in numbers:  # it loses its number and its group
                    ecg.ets_ecg_index, ecg.group_index = 255, 32
            return True

        async def write_scenes(
            scenes: Sequence[Scene], *, levels_only: bool = False
        ) -> None:
            levels = {
                s.index: {v.target_index: v.level for v in s.values} for s in scenes
            }
            kind = "scenes" if levels_only else "saved scenes"
            self.sent.append((kind, channel, levels))
            self._reached()
            if not levels_only:
                self.scenes[channel].update({s.index: s for s in scenes})

        async def read_scenes() -> list[Scene]:
            return deepcopy(list(self.scenes[channel].values()))

        def install(kind: str) -> Callable[..., Awaitable[DaliBusState]]:
            async def run(*, on_progress: Any = None) -> DaliBusState:
                self.sent.append((kind, channel))
                self.lamps[channel] = self.found.get(channel, self.lamps[channel])
                self._reached()
                return self._state(channel)

            return run

        async def broadcast(on: bool) -> None:
            self.sent.append(("all", channel, on))
            self._reached()

        async def blink_ecg(slot: int, on: bool) -> None:
            self.sent.append(("blink", channel, slot, on))
            self._reached()

        async def read_templates() -> list[Template]:
            return list(self.templates[channel])

        async def write_templates(templates: Sequence[Template]) -> None:
            self.sent.append(("templates", channel, [t.index for t in templates]))
            self._reached()
            self.templates[channel] = list(templates)

        return SimpleNamespace(
            connection=SimpleNamespace(profile=profile_for(APP_ID), channel=channel),
            read_templates=read_templates,
            write_templates=write_templates,
            scan=scan,
            commission=commission,
            write_scenes=write_scenes,
            read_scenes=read_scenes,
            new_installation=install("new"),
            post_installation=install("post"),
            replace_ecg=install("replace"),
            broadcast=broadcast,
            blink_ecg=blink_ecg,
        )

    def _state(self, channel: int) -> DaliBusState:
        return DaliBusState(channel, (1, 2, 3), deepcopy(self.lamps[channel]))

    def _reached(self) -> None:
        failure, self.failure = self.failure, None
        if failure is not None:
            raise failure
