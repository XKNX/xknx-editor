"""Adapt the gateway's stored configuration to the shared recovery workflow."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from xknxeditor.dali import gira_gateway_recovery
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile
from xknxeditor.download import DeviceProgrammer
from xknxeditor.prod import Application
from xknxeditor.prod.parser_v2.encode import TypedPropertyKey
from xknxeditor.recover.native import ParameterReadResult
from xknxeditor.recover.parameters import RecoveredParameters


async def read(
    programmer: DeviceProgrammer, *, profile: GiraGatewayProfile = GIRA_TW
) -> ParameterReadResult:
    return ParameterReadResult(
        await gira_gateway_recovery.read(programmer, profile=profile)
    )


def decode(
    application: Application,
    segments: Mapping[str, bytes],
    properties: Mapping[TypedPropertyKey, bytes],
    encoding: str | None,
    cancel: Callable[[], bool] | None,
) -> RecoveredParameters:
    result = gira_gateway_recovery.parameters(
        application, segments, properties, encoding, cancel
    )
    return RecoveredParameters(
        result.values,
        result.unknown,
        differing_bytes=result.differing_bytes,
        limited=result.limited,
    )
