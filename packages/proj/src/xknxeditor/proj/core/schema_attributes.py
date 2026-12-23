"""The attributes the ``.knxproj`` import keeps as they are, with the project schemas that define
them: the import reads them by these tables, and the export writes those its target schema knows.
``test_export_attributes`` checks the tables against the bindings of every schema version."""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple


class Schemas(NamedTuple):
    """The first and the last project schema version that defines an attribute."""

    first: int = 0
    last: int = 99


_ALL = Schemas()

# ``ProjectInformation``. Not kept: ``ProjectPassword`` (up to project/20), a secret.
PROJECT_INFORMATION: Mapping[str, Schemas] = {
    "ProjectStart": _ALL,
    "ProjectNumber": _ALL,
    "ContractNumber": _ALL,
    "ProjectEnd": _ALL,
    "ProjectId": _ALL,
    "CompletionStatus": _ALL,
    "ProjectTracingPassword": Schemas(11),
    "ProjectType": Schemas(21),
    "ArchivedVersion": Schemas(21),
    "CodePage": Schemas(11),
    "BusAccessLegacyMode": Schemas(12),
    "ProjectTracingLevel": _ALL,
    "Hide16BitGroupsFromLegacyPlugins": _ALL,
    "Security": Schemas(20),
}

# ``Installation``. The keys (BCUKey, IPRoutingBackboneKey) are kept like the group-address and
# device keys, so a re-imported project can still reach its secured devices. ``DefaultLine`` is
# kept separately (``Installation.default_line``, a line id). The ``<SplitInfos>`` element is not
# kept: its ``ObjectPath`` names elements in a form no schema describes, so it could not follow the
# new ids of an export.
INSTALLATION: Mapping[str, Schemas] = {
    "InstallationId": _ALL,
    "IPRoutingMulticastAddress": _ALL,
    "MulticastTTL": Schemas(12),
    "IPRoutingLatencyTolerance": Schemas(13),
    "IPSyncLatencyFraction": Schemas(13),
    "SplitType": Schemas(11),
    "IPRoutingBackboneSecurity": Schemas(13),
    "IPRoutingBackboneKey": Schemas(13),
    "BCUKey": _ALL,
    "CompletionStatus": _ALL,
    "Context": Schemas(21),
    "Ipv6InstallationId": Schemas(22),
}

# What a ``DeviceInstance`` was last loaded with. Written only to the schema it came from: an export
# to another one converts the product data, and nothing shows that these still fit it.
LOADED_IMAGE = frozenset({"CheckSums", "LoadedImage"})

# ``DeviceInstance``: the attributes without a column of their own. The import keeps every other
# attribute as well, but one that is not listed here is only written to the schema it came from.
DEVICE: Mapping[str, Schemas] = {
    "LoadedImage": _ALL,
    "CheckSums": _ALL,
    "IsCommunicationObjectVisibilityCalculated": Schemas(last=14),
    "Broken": Schemas(11),
    "UniqueId": Schemas(11),
    "LastUsedAPDULength": Schemas(12),
    "ReadMaxAPDULength": Schemas(12),
    "ReadMaxRoutingAPDULength": Schemas(12),
    "IsRFRetransmitter": Schemas(12),
    "DownloadCounter": Schemas(14),
    "IsActivityCalculated": Schemas(20),
    "Context": Schemas(20),
    "IsSlowResender": Schemas(22),
    "InitialValueLanguage": Schemas(23),
}


def known(attributes: Mapping[str, Schemas], name: str, schema: str) -> bool:
    """Whether ``schema`` defines the attribute ``name``, as far as ``attributes`` tells."""
    schemas = attributes.get(name)
    return schemas is not None and schemas.first <= int(schema) <= schemas.last
