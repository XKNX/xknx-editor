from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from editor_gui.plugins.project.service_mixins.carry_over import (
    ObjectSettings,
)
from editor_gui.plugins.project.service_mixins.plugin_copy import (
    PluginData,
)

if TYPE_CHECKING:
    from xknxeditor.catalog import ProductSummary

__all__ = [
    "AddedDevices",
    "ChannelEdit",
    "DeviceConfigClipboard",
    "DeviceProduct",
    "RemovedLink",
    "RemovesLinks",
]


@dataclass(frozen=True)
class RemovedLink:
    """A group address link a parameter change removed with its group object, as shown."""

    group_object: str  # as the history names it, e.g. "1.1.5 #1 Step"
    group_address: str  # e.g. "0/0/1 Light"


class RemovesLinks(ValueError):
    """A parameter change was refused, as it would remove ``links`` (see
    :meth:`ProjectService.refuse_removed_links`)."""

    def __init__(self, links: list[RemovedLink]) -> None:
        super().__init__(
            ", ".join(f"{link.group_object}: {link.group_address}" for link in links)
        )
        self.links = links


@dataclass(frozen=True)
class ChannelEdit[PrimaryResult]:
    """What "Apply Changes to All Channels" did, besides the edit of the parameter itself."""

    result: PrimaryResult
    applied: list[str]  # the same parameter in the other channels that took the value
    skipped: list[str]  # names of the channels that have no such parameter to edit now
    rejected: list[tuple[str, str, str]]  # (parameter, name of its channel, message)

    @property
    def left_out(self) -> list[str]:
        """The names of the channels that keep their value."""
        return [*self.skipped, *(name for _, name, _ in self.rejected)]


@dataclass
class DeviceConfigClipboard:
    """A copied device configuration for pasting onto another device of the same application.

    ``params`` are (ref_id, value) parameter overrides. ``links`` are
    (com_object_number, com_object_size, group_address_id, is_sending) tuples, re-attached to a
    target's com-objects matched by number (guarded by object size). Their group addresses are
    ids of the project copied from: they are only linked in its ``session``
    (:attr:`ProjectService.download_generation`). ``objects`` are the flags of the group
    objects, matched like the links: their texts, priority and datapoint type are the target's
    own. Of a Carel gateway ``params`` are all of the configuration, and ``carel_types`` the
    datapoint types of its objects, which belong to its datapoints."""

    app_id: str
    source_label: str
    params: list[tuple[str, str]]
    links: list[tuple[int, str, int, bool]]
    session: int
    addin_data: tuple[tuple[str, str, bytes, str], ...] = ()
    objects: tuple[ObjectSettings, ...] = ()
    plugin_data: PluginData = field(default_factory=PluginData)
    carel_types: tuple[ObjectSettings, ...] = ()


@dataclass(frozen=True)
class DeviceProduct:
    """Display fields of a device's product, stored on the device like an imported one has them."""

    product_name: str = ""
    hardware_name: str = ""
    order_number: str = ""
    manufacturer_name: str = ""

    @classmethod
    def of(
        cls, product: "ProductSummary", product_name: str | None = None
    ) -> "DeviceProduct":
        """The fields of catalog product ``product``; ``product_name`` in place of its own name
        (its name in the product language)."""
        return cls(
            product_name=product_name or product.name or "",
            hardware_name=product.hardware_name or "",
            order_number=product.order_number or "",
            manufacturer_name=product.manufacturer_name or "",
        )


@dataclass(frozen=True)
class AddedDevices:
    """What :meth:`ProjectService.add_same_devices` added, and what kept it from adding more."""

    node_ids: list[int]
    # The line has no free individual address left.
    line_full: bool = False
    # Why the next device was refused, as the user is told; "" when none was.
    refused: str = ""
