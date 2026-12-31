"""Health texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("health", _locale_dir)


class HealthMessages:
    @property
    def PANEL_HEALTH(self) -> str:
        return _("Health")

    @property
    def HEALTH_NO_ADDRESS(self) -> str:
        return _("{device}: no individual address")

    @property
    def HEALTH_DUPLICATE_ADDRESS(self) -> str:
        return _("Duplicate individual address {address}: {devices}")

    @property
    def HEALTH_GROUP_ADDRESS_PLACES(self) -> str:
        return _("{device}: places for group addresses: {places}, needed: {needed}")

    @property
    def HEALTH_LINK_PLACES(self) -> str:
        return _("{device}: places for links: {places}, needed: {needed}")

    @property
    def HEALTH_ADDITIONAL_ADDRESS(self) -> str:
        return _("{device} (additional address {index})")

    @property
    def HEALTH_INVALID_ADDRESS(self) -> str:
        return _("Invalid individual address {address} ({device})")

    @property
    def HEALTH_COUPLER_ADDRESS(self) -> str:
        return _(
            "{device}: a coupler gets a filter table only at {address}, "
            "and a full download needs one"
        )

    @property
    def HEALTH_COUPLER_ADDRESS_USED(self) -> str:
        return _(
            "{device}: a coupler gets a filter table only at {address} "
            "(now used by {other}), and a full download needs one"
        )

    @property
    def HEALTH_COUPLER_OR_REPEATER(self) -> str:
        return _("{message}; a line repeater keeps its address")

    @property
    def HEALTH_DUPLICATE_GROUP_ADDRESS(self) -> str:
        return _("{address} {name}: duplicate group address")

    @property
    def HEALTH_INVALID_GROUP_ADDRESS(self) -> str:
        return _("{address} {name}: invalid group address")

    @property
    def HEALTH_IP_NO_ADDRESS(self) -> str:
        return _("{device}: static IP address missing")

    @property
    def HEALTH_IP_NO_MASK(self) -> str:
        return _("{device}: subnet mask missing")

    @property
    def HEALTH_IP_DUPLICATE(self) -> str:
        return _("{device}: duplicate IP address {address}")

    @property
    def HEALTH_IP_REASON(self) -> str:
        return _("{device}: {reason}")

    @property
    def HEALTH_IP_UNREADABLE(self) -> str:
        return _("{device}: invalid IP address {address}")

    @property
    def HEALTH_IP_NETWORK_ADDRESS(self) -> str:
        return _(
            "{device}: {address} is the network address of its subnet "
            "(subnet mask {mask})"
        )

    @property
    def HEALTH_IP_NETWORK_BROADCAST(self) -> str:
        return _(
            "{device}: {address} is the broadcast address of its subnet "
            "(subnet mask {mask})"
        )

    @property
    def HEALTH_IP_GATEWAY_OUTSIDE(self) -> str:
        return _(
            "{device}: default gateway {gateway} is outside the subnet of {address} "
            "(subnet mask {mask})"
        )

    @property
    def HEALTH_ROUTER_NOT_SECURED(self) -> str:
        return _(
            "{device}: cut off from the routers that use secured routing on the IP "
            "backbone; activate its secure commissioning, or turn off the security of "
            "the backbone"
        )

    @property
    def HEALTH_ROUTER_CANNOT_BE_SECURED(self) -> str:
        return _(
            "{device}: cut off from the routers that use secured routing on the IP "
            "backbone, which it does not support; replace it, or turn off the security "
            "of the backbone"
        )

    @property
    def HEALTH_SIZE_MISMATCH(self) -> str:
        return _(
            "{device}: group object {object} ({size}) does not fit "
            "{address} {name} ({type}, {type_size})"
        )

    @property
    def HEALTH_NO_PRODUCT_DATA(self) -> str:
        return _("{device}: product data missing")

    def HEALTH_UNLINKED(self, count: int) -> str:
        return _.plural(
            "{device}: {count} unlinked group object",
            "{device}: {count} unlinked group objects",
            count,
        )

    @property
    def HEALTH_NO_DPT(self) -> str:
        return _("{address} {name}: no datapoint type")

    @property
    def HEALTH_NO_SENDER(self) -> str:
        return _("{address} {name}: no known value source in the project")

    def HEALTH_SENDERS(self, count: int) -> str:
        return _.plural(
            "{address} {name}: {count} transmit-capable group object; check assignment",
            "{address} {name}: {count} transmit-capable group objects; check assignment",
            count,
        )

    @property
    def HEALTH_BUS_CURRENT(self) -> str:
        return _(
            "{line}: by their product data the devices need {needed}, "
            "the power supplies give {supplied}"
        )

    # --- checks: the name of each kind of finding, as its group's header shows it ---

    @property
    def CHECK_BUS_CURRENT(self) -> str:
        return _("Not Enough Bus Current")

    @property
    def CHECK_NO_ADDRESS(self) -> str:
        return _("No Individual Address")

    @property
    def CHECK_DUPLICATE_ADDRESS(self) -> str:
        return _("Duplicate Individual Address")

    @property
    def CHECK_INVALID_ADDRESS(self) -> str:
        return _("Invalid Individual Address")

    @property
    def CHECK_COUPLER_WITHOUT_FILTER_TABLE(self) -> str:
        return _("Coupler Without Filter Table")

    @property
    def CHECK_DUPLICATE_GROUP_ADDRESS(self) -> str:
        return _("Duplicate Group Address")

    @property
    def CHECK_INVALID_GROUP_ADDRESS(self) -> str:
        return _("Invalid Group Address")

    @property
    def CHECK_INCOMPLETE_IP_SETTINGS(self) -> str:
        return _("Incomplete IP Configuration")

    @property
    def CHECK_DUPLICATE_IP_ADDRESS(self) -> str:
        return _("Duplicate IP Address")

    @property
    def CHECK_INVALID_IP_ADDRESS(self) -> str:
        return _("Invalid IP Address")

    @property
    def CHECK_INVALID_SUBNET_MASK(self) -> str:
        return _("Invalid Subnet Mask")

    @property
    def CHECK_GATEWAY_OUTSIDE(self) -> str:
        return _("Default Gateway Outside the Subnet")

    @property
    def CHECK_ROUTER_WITHOUT_SECURED_ROUTING(self) -> str:
        return _("Router Without Secured Routing")

    @property
    def CHECK_SECURE_TABLES_TOO_SMALL(self) -> str:
        return _("KNX Secure Tables Too Small")

    @property
    def CHECK_GROUP_TABLES_TOO_SMALL(self) -> str:
        return _("Too Many Group Addresses or Links")

    @property
    def CHECK_SIZE_MISMATCH(self) -> str:
        return _("Group Object Size Mismatch")

    @property
    def CHECK_MISSING_APPLICATION(self) -> str:
        return _("Product Data Missing")

    @property
    def CHECK_DOWNLOAD_PENDING(self) -> str:
        return _("Programming Pending")

    @property
    def CHECK_UNLINKED_OBJECTS(self) -> str:
        return _("Unlinked Group Objects")

    @property
    def CHECK_NO_DATAPOINT_TYPE(self) -> str:
        return _("No Datapoint Type")

    @property
    def CHECK_NO_VALUE_SOURCE(self) -> str:
        return _("No Known Value Source")

    @property
    def CHECK_SEVERAL_SENDERS(self) -> str:
        return _("Several Transmit-Capable Group Objects")

    # --- what a check counts, where its name does not tell it all (its group's tooltip) ---

    @property
    def CHECK_UNLINKED_OBJECTS_HINT(self) -> str:
        return _(
            "Group objects without a group address.\n"
            "Those with the Communication flag off are not counted, as they neither send nor "
            "receive."
        )

    @property
    def CHECK_BUS_CURRENT_HINT(self) -> str:
        return _(
            "Lines and segments whose devices need more bus current than the power supplies "
            "in them give.\n"
            "Only values from product data count. Nothing is reported without a power supply, "
            "or when the current of one is unknown."
        )

    @property
    def CHECK_NO_VALUE_SOURCE_HINT(self) -> str:
        return _(
            "Group addresses no device of the project sends to.\n"
            "Also counted as a source:\n"
            "- Home Assistant\n"
            '- the mark "Written by Another Program"\n'
            "- Group Monitor telegrams from outside the project"
        )

    @property
    def CHECK_GROUP_TABLES_TOO_SMALL_HINT(self) -> str:
        return _(
            "Devices with more group addresses or links than their application allows. Their "
            "next download is refused.\n"
            "- group addresses: each counts once, however many group objects use it\n"
            "- links: each group address of each group object counts\n"
            "Inactive group objects do not count."
        )

    @property
    def CHECK_SECURE_TABLES_TOO_SMALL_HINT(self) -> str:
        return _(
            "Devices that need more places in their KNX Secure tables than their "
            "application allows. Their next download is refused.\n"
            "What helps:\n"
            "- group keys: fewer secured group addresses on the device\n"
            "- senders: fewer devices that send on its secured group addresses"
        )

    @property
    def HEALTH_SEVERITY_ERROR(self) -> str:
        return _("Error")

    @property
    def HEALTH_SEVERITY_WARNING(self) -> str:
        return _("Warning")

    @property
    def HEALTH_SEVERITY_HINT(self) -> str:
        return _("Hint")

    @property
    def EXPORT_SEVERITY(self) -> str:
        return _("Severity")

    @property
    def EXPORT_CHECK(self) -> str:
        return _("Check")

    @property
    def EXPORT_CATEGORY(self) -> str:
        return _("Category")

    @property
    def EXPORT_MESSAGE(self) -> str:
        return _("Message")

    @property
    def EXPORT_DEVICE(self) -> str:
        return _("Device")

    @property
    def EXPORT_GROUP_ADDRESS(self) -> str:
        return _("Group Address")


S = HealthMessages()
