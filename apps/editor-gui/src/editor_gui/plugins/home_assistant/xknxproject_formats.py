"""The formats of xknxproject's project data the editor writes for Home Assistant.

Home Assistant's KNX integration takes project data only in the format of the xknxproject it has
installed: the major.minor of ``info.xknxproject_version`` has to be its own. The editor builds
the model in the format of its own xknxproject (:mod:`.project_model`, 3.12) and turns it into
the format of Home Assistant's version here.

The formats differ in ``xknxproject/models/knxproject.py`` of the tags 3.9.0 to 3.12.0 (the
shapes in ``tests/xknxproject_shapes`` are generated from them, and the tests check every
format against them):

- 3.9 and 3.10 are the same.
- 3.11 renamed ``CommunicationObject.module`` to ``module_def`` and added
  ``CommunicationObject.text_parameter``, the device keys of :data:`_DEVICE_KEYS_3_11` and the
  top level ``trades``.
- 3.12 made ``ProjectInfo.guid`` ``str | None`` (``str`` before).

Home Assistant validates the data with ``probatio.TypedDictSchema(KNXProject, ...,
extra=ALLOW_EXTRA)``. In probatio 0.13.0 (Home Assistant's pin) ``ALLOW_EXTRA`` applies at every
depth: ``create_typeddict_schema`` hands ``extra`` to ``_annotation_to_schema``, which passes it
on into the schema of each nested TypedDict, also of those in lists and dict values. Checked with
probatio 0.13.0 and xknxproject 3.12.0: extra keys in ``info``, in a trade of a trade and an old
``module`` in a communication object are accepted, while the default ``PREVENT_EXTRA`` refuses
``info.<extra key>``. Extra keys would pass; the data still has exactly the keys of the target
format: before Home Assistant 2026.12 the integration stores it unchecked, and a stricter check
later would refuse extra keys.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from importlib.metadata import version
from typing import Any, Final, cast

# The major.minor versions of xknxproject the editor writes project data for, oldest first: from
# the xknxproject of the oldest Home Assistant the integration supports (its hacs.json) up to
# that of Home Assistant's development branch. The last one is the editor's own (the format
# project_model builds). A literal: the scheduled check of Home Assistant's pins reads it
# without importing the editor.
SUPPORTED_VERSIONS: Final = ("3.9", "3.10", "3.11", "3.12")

# The xknxproject the editor has installed (its .knxproj import, and the format it builds).
INSTALLED_VERSION: Final = version("xknxproject")

# The keys xknxproject 3.11 added to a device.
_DEVICE_KEYS_3_11: Final = frozenset(
    {
        "product_id",
        "hardware_id",
        "hardware_program_id",
        "space_id",
        "trade_id",
        "group_object_tree",
        "serial_number",
        "last_download",
        "individual_address_loaded",
        "application_program_loaded",
        "communication_part_loaded",
        "medium_config_loaded",
        "parameters_loaded",
    }
)
# The keys xknxproject 3.11 added to a communication object.
_OBJECT_KEYS_3_11: Final = frozenset({"text_parameter"})
_VERSION = re.compile(r"\s*(\d+)\.(\d+)")


def major_minor(version: str) -> str | None:
    """The major.minor of a version ("3.12.0" -> "3.12"); None when it has none."""
    match = _VERSION.match(version)
    if match is None:
        return None
    return f"{int(match.group(1))}.{int(match.group(2))}"


def stamped_version(home_assistant: str | None) -> str:
    """The version the data is stamped with: Home Assistant's xknxproject, or the editor's own
    when it is not known (an integration that does not report it)."""
    return home_assistant or INSTALLED_VERSION


def target_format(home_assistant: str | None) -> str | None:
    """The format (a major.minor of :data:`SUPPORTED_VERSIONS`) to write for Home Assistant's
    xknxproject ``home_assistant`` (None or "": not known, the editor's own then); None when
    the editor cannot write data for that version."""
    found = major_minor(stamped_version(home_assistant))
    return found if found in SUPPORTED_VERSIONS else None


def adapt(model: Mapping[str, Any], target: str, version: str) -> dict[str, Any]:
    """``model``, in the format of the installed xknxproject, in the format ``target`` with
    exactly its keys, its ``info.xknxproject_version`` ``version``. ``model`` is not changed;
    the parts the format leaves as they are are shared with it."""
    if target not in SUPPORTED_VERSIONS:
        raise ValueError(f"xknxproject {target} is not supported")
    data = dict(model)
    info = dict(cast("Mapping[str, Any]", data.get("info") or {}))
    info["xknxproject_version"] = version
    data["info"] = info
    if isinstance(functions := data.get("functions"), Mapping):
        data["functions"] = {
            key: _function(value)
            for key, value in cast("Mapping[str, Mapping[str, Any]]", functions).items()
        }
    if target == "3.12":
        return data
    # 3.11: the guid is a text.
    if "guid" in info and info["guid"] is None:
        info["guid"] = ""
    if target == "3.11":
        return data
    # 3.10 and 3.9.
    data.pop("trades", None)
    if isinstance(objects := data.get("communication_objects"), Mapping):
        data["communication_objects"] = {
            key: _object_3_10(value)
            for key, value in cast("Mapping[str, Mapping[str, Any]]", objects).items()
        }
    if isinstance(devices := data.get("devices"), Mapping):
        data["devices"] = {
            key: {k: v for k, v in value.items() if k not in _DEVICE_KEYS_3_11}
            for key, value in cast("Mapping[str, Mapping[str, Any]]", devices).items()
        }
    return data


def _function(value: Mapping[str, Any]) -> dict[str, Any]:
    """A function whose group address references all have a name: xknxproject reads none for
    a reference without a name of its own, but its types (and Home Assistant, which checks the
    data against them) want a text."""
    function = dict(value)
    refs = function.get("group_addresses")
    if isinstance(refs, Mapping):
        function["group_addresses"] = {
            address: {**ref, "name": ref.get("name") or ""}
            for address, ref in cast("Mapping[str, Mapping[str, Any]]", refs).items()
        }
    return function


def _object_3_10(value: Mapping[str, Any]) -> dict[str, Any]:
    """A communication object in the format of 3.10: ``module`` (in its place) for
    ``module_def``, without the keys of 3.11."""
    return {
        ("module" if key == "module_def" else key): item
        for key, item in value.items()
        if key not in _OBJECT_KEYS_3_11
    }
