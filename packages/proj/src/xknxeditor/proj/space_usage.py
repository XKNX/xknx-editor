"""The use of a room ("Use", ``Space/@Usage``) in the two ways ETS writes it.

Up to tool version 6.3.8272.0 it is an id of the KNX master data (``SU-1``), since then a tag of
the KNX ontology (``tag:kitchen``). The editor works with the ids: a project gives them for a tag
as well (:class:`SpaceUsageId`), and only the project store of ETS 6.4 gets tags."""

from sqlalchemy import String
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

_TAG = "tag:"

#: The uses ETS 6.4 offers for a room and their ids in the master data. ETS takes them from
#: ``mac:Room`` in https://update.knx.org/data/Semantics/ontology/v2/ontology.ttl (the ontology
#: at schema.knx.org has other tags). Buildings and floors have uses of their own, most of them
#: not in the master data.
LOCATION_USAGES = {
    "tag:kitchen": "SU-1",
    "tag:bedroom": "SU-2",
    "tag:staircase": "SU-3",
    "tag:livingRoom": "SU-4",
    "tag:diningRoom": "SU-5",
    "tag:nursery": "SU-6",
    "tag:bathroom": "SU-7",
    # "Hallway" (German "Diele") in the master data, whose "Corridor" is "tag:hallway".
    "tag:hall": "SU-8",
    "tag:hallway": "SU-9",
    "tag:utilityRoom": "SU-10",
    "tag:office": "SU-11",
    "tag:meetingRoom": "SU-12",
    "tag:garage": "SU-13",
    "tag:terrace": "SU-14",
    "tag:garden": "SU-15",
    "tag:parking": "SU-16",
    "tag:storeRoom": "SU-17",
    "tag:pool": "SU-18",
    "tag:wellness": "SU-19",
    "tag:restroom": "SU-20",
    "tag:technicalRoom": "SU-21",
    "tag:dressingRoom": "SU-22",
    "tag:gym": "SU-23",
    "tag:multimediaRoom": "SU-24",
    "tag:homeCinema": "SU-25",
    "tag:entrance": "SU-26",
    "tag:balcony": "SU-27",
}
_TAGS = {usage: tag for tag, usage in LOCATION_USAGES.items()}


def usage_id(usage: str) -> str:
    """``usage`` as an id of the master data. A tag it has no id for stays."""
    return LOCATION_USAGES.get(usage, usage)


def master_data_usage(usage: str) -> str | None:
    """``@Usage`` for ETS up to 6.3. None for no use and for one its master data does not have."""
    usage = usage_id(usage)
    return None if usage.startswith(_TAG) else usage or None


def ontology_usage(usage: str) -> str | None:
    """``@Usage`` for ETS 6.4. None for no use."""
    return _TAGS.get(usage, usage) or None


class SpaceUsageId(TypeDecorator[str]):
    """The column of a use: gives :func:`usage_id`, also where an older editor stored the tag."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        return None if value is None else usage_id(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        return None if value is None else usage_id(value)
