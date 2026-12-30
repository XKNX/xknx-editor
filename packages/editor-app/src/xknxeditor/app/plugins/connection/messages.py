"""Connection texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("connection", _locale_dir)


class ConnectionMessages:
    @property
    def PROGRAMMING_CONFLICT(self) -> str:
        return _(
            "Device {device} is queued for programming or is being programmed. "
            "Wait for it to finish or cancel the operation."
        )

    @property
    def LOCAL_NETWORK_HINT(self) -> str:
        return _(
            "macOS may not let XKNX Editor into the local network. Allow it in "
            "System Settings > Privacy & Security > Local Network."
        )

    @property
    def SEARCH_CONTAINER_HINT(self) -> str:
        return _(
            "The network of the container may not pass on the search. Enter the IP address of the "
            "interface by hand, or run the container with the host network."
        )

    @property
    def SEARCH_FIREWALL_HINT(self) -> str:
        return _(
            "A firewall may hold back the answers. Allow XKNX Editor in it, or enter the IP "
            "address of the interface by hand."
        )

    @property
    def SEARCH_HOME_ASSISTANT_HINT(self) -> str:
        return _("You can also enter the IP address of the interface by hand.")

    @property
    def USB_ADDRESS_INVALID(self) -> str:
        return _("{address} is not an individual address (area.line.device).")

    @property
    def USB_ADDRESS_COUPLER(self) -> str:
        return _(
            "{address} is the address of a coupler (device address 0); a USB interface "
            "can't have it."
        )

    @property
    def USB_ADDRESS_DEFAULT(self) -> str:
        return _(
            "{address} is the default individual address; a USB interface can't have it."
        )

    @property
    def USB_ADDRESS_BUSY(self) -> str:
        return _("The individual address of the interface is being set or checked.")

    @property
    def USB_NOT_CONNECTED_HERE(self) -> str:
        return _("Not connected through a USB interface.")

    @property
    def USB_ADDRESS_FAILED(self) -> str:
        return _("The individual address could not be set: {error}")

    @property
    def USB_ADDRESS_CHECK_FAILED(self) -> str:
        return _("The individual address could not be checked: {error}")

    @property
    def USB_DOMAIN_ADDRESS_INVALID(self) -> str:
        return _(
            "{address} is not an RF domain address (4 and 8 hexadecimal digits, e.g. "
            "0001:23456789)."
        )

    @property
    def USB_DOMAIN_ADDRESS_BUSY(self) -> str:
        return _("The domain address of the interface is being set.")

    @property
    def USB_NOT_RF(self) -> str:
        return _("The connected USB interface is not a KNX RF interface.")

    @property
    def USB_DOMAIN_ADDRESS_FAILED(self) -> str:
        return _("The domain address could not be set: {error}")

    @property
    def LOCAL_DEVICE_ADDRESS_UNKNOWN(self) -> str:
        # stands for the individual address of the interface's own device when it is unknown
        return _("(address unknown)")

    @property
    def USB_LOCAL_DEVICE_FAILED(self) -> str:
        return _("The connection could not be switched: {error}")

    @property
    def USB_LOCAL_DEVICE_BUSY(self) -> str:
        return _("The connection of the interface is being switched.")

    @property
    def LOCAL_DEVICE_OTHER_DEVICE(self) -> str:
        # {local}: the individual address of the USB interface's own device
        return _(
            "Through local device access only the USB interface's own device {local} can be "
            "reached, not {address}."
        )

    @property
    def LOCAL_DEVICE_NO_GROUP_TELEGRAMS(self) -> str:
        return _(
            "Through local device access only the USB interface's own device {local} can be "
            "reached: group telegrams can't be sent."
        )

    @property
    def LOCAL_DEVICE_NO_BROADCASTS(self) -> str:
        return _(
            "Through local device access only the USB interface's own device {local} can be "
            "reached: broadcasts can't be sent."
        )

    @property
    def LOCAL_DEVICE_NO_BUS_MONITOR(self) -> str:
        return _(
            "Through local device access only the USB interface's own device {local} can be "
            "reached: the bus monitor can't run."
        )

    @property
    def LOCAL_DEVICE_SCAN_RANGE(self) -> str:
        return _(
            "Through local device access only the USB interface's own device {local} can be "
            "reached: scan from {local} to {local}."
        )

    @property
    def IP_SERVER_NO_ADDRESSES(self) -> str:
        return _("At least one tunnel address is needed.")

    @property
    def IP_SERVER_ADDRESS_TWICE(self) -> str:
        return _("The tunnel address {address} is given twice.")

    @property
    def IP_SERVER_ADDRESS_INTERFACE(self) -> str:
        return _("{address} is the individual address of the interface itself.")

    @property
    def IP_SERVER_ADDRESS_LINE(self) -> str:
        # {line}: the line of the interface, e.g. 1.1
        return _("{address} is not on the line of the interface ({line}).")

    @property
    def IP_SERVER_ADDRESS_USED(self) -> str:
        return _("{address} is the individual address of the device {name}.")

    @property
    def IP_SERVER_PORT_INVALID(self) -> str:
        return _("{port} is not a port (1 to 65535).")

    @property
    def IP_SERVER_NEEDS_USB(self) -> str:
        return _(
            "The KNXnet/IP server runs only while the editor is connected through a KNX USB "
            "interface."
        )

    @property
    def IP_SERVER_NOT_LOCAL(self) -> str:
        return _(
            "The KNXnet/IP server doesn't run with local device access: the connection "
            "reaches only the interface's own device."
        )

    @property
    def IP_SERVER_BUSY(self) -> str:
        return _("The KNXnet/IP server is being started or stopped.")

    @property
    def IP_SERVER_FAILED(self) -> str:
        return _("The KNXnet/IP server could not start: {error}")

    @property
    def CONN_TYPE_TUNNELING(self) -> str:
        return _("UDP tunneling")

    @property
    def CONN_TYPE_TCP_TUNNELING(self) -> str:
        return _("TCP tunneling")

    @property
    def CONN_TYPE_ROUTING(self) -> str:
        return _("Routing")

    @property
    def STATUS_BUSMONITOR_BLOCKED(self) -> str:
        return _("Not possible while the bus monitor is running")

    @property
    def REFUSED_NOT_CONNECTED(self) -> str:
        return _("Not connected to the bus. Connect in the Gateway menu first.")

    @property
    def REFUSED_WRITES_BLOCKED(self) -> str:
        return _(
            "Nothing was written to the bus, because Block Bus Writes is on (Settings > Connection)."
        )

    @property
    def REFUSED_READ_ONLY(self) -> str:
        return _(
            "The editor can only read this DALI gateway so far. Nothing was written to it."
        )

    @property
    def REFUSED_PROJECT_CLOSED(self) -> str:
        return _("The operation was not started, because the project was closed.")

    @property
    def REFUSED_BUSY(self) -> str:
        return _(
            "Another operation is running on the bus. Try again when it has ended."
        )

    @property
    def REFUSED_NO_ADDRESS(self) -> str:
        return _("{device} has no individual address. Give it one first.")

    @property
    def REFUSED_NO_CURRENT_ADDRESS(self) -> str:
        return _("The individual address {device} has now is missing. Enter it first.")

    @property
    def REFUSED_NEEDS_PLUGIN(self) -> str:
        return _("{device} can only be programmed with the manufacturer's plug-in.")

    @property
    def REFUSED_ADDRESS_TEST(self) -> str:
        return _("Programming only the individual address cannot be tested.")

    @property
    def REFUSED_NO_PATH(self) -> str:
        return _(
            "The operation was not started, because the way to the device could not be prepared: {error}"
        )

    @property
    def NO_KEY_IN_KEYRING(self) -> str:
        return _(
            "The loaded keyring has no key for {device}, so the device is accessed without KNX Secure. If it was commissioned securely, load its keyring first."
        )

    @property
    def NO_SECURE_SENDER_WRITE(self) -> str:
        return _(
            "The value was not sent to {address}: no securely commissioned device can send it. Commission a device that sends to this address first."
        )

    @property
    def NO_SECURE_SENDER_READ(self) -> str:
        return _(
            "{address} was not read: no securely commissioned device can send the request. Commission a device that sends to this address first."
        )

    @property
    def SECURE_SEND_FAILED(self) -> str:
        # {sender}: the individual address of the device that should have sent it
        return _(
            "The device {sender} did not send the secured telegram to {address}: {error}"
        )

    @property
    def SEND_DAMAGED(self) -> str:
        return _("The telegram is damaged and was not sent.")

    @property
    def SEND_PROTECTED(self) -> str:
        return _(
            "Nothing was sent, because the group address is protected (Settings > Connection)."
        )

    @property
    def SEND_NOT_CONFIRMED(self) -> str:
        return _(
            "The interface did not confirm the telegram. Check the connection to the bus."
        )

    @property
    def SEND_FAILED(self) -> str:
        return _("The telegram was not sent: {error}")

    @property
    def DALI_NOT_VERIFIED(self) -> str:
        # {address}: the individual address of the gateway
        return _(
            "The DALI gateway {address} did not keep everything that was written. Repeat the operation."
        )

    @property
    def NO_GATEWAY_ADDRESS(self) -> str:
        return _(
            "No gateway address is set. Enter one or choose an interface in the Gateway menu."
        )

    @property
    def CONNECT_FAILED(self) -> str:
        # {target}: the interface; {error}: a sentence
        return _("Could not connect to {target}: {error}")

    @property
    def NO_INTERFACE_FOUND(self) -> str:
        return _(
            "No KNX interface was found on the network. Check that it is switched on, or enter its address in the Gateway menu."
        )

    @property
    def SCAN_FAILED(self) -> str:
        return _("The search for KNX interfaces failed: {error}")

    @property
    def USB_NOT_PLUGGED_IN(self) -> str:
        return _(
            "The USB interface {interface} is not plugged in. Plug it in or choose another connection."
        )

    @property
    def PROTECTED_LEFT_OUT(self) -> str:
        return _(
            "{entry} is no group address and is not protected. Correct the protected group addresses in Settings > Connection."
        )

    @property
    def OPERATION_ON_CONNECTION(self) -> str:
        return _("Not possible while an operation uses the connection: {operation}")

    @property
    def CONNECT_SECURE_NO_CREDENTIALS(self) -> str:
        return _(
            "The interface requires KNX IP Secure, but neither the project nor a loaded keyring has its passwords."
        )

    @property
    def CONNECT_SECURED_BEFORE(self) -> str:
        return _(
            "This interface was secured with KNX IP Secure, but now it does not report it or does not answer. The editor connects without KNX IP Secure only if you choose so."
        )

    @property
    def CONNECT_NOT_REACHED(self) -> str:
        return _("The interface cannot be reached or does not answer.")

    @property
    def CONNECT_NO_FREE_TUNNEL(self) -> str:
        return _("All tunnels of the interface are in use.")

    @property
    def CONNECT_NO_UNIQUE_ADDRESS(self) -> str:
        return _(
            "The interface has no free tunnel with a unique individual address. Check the tunnel addresses of the interface."
        )

    @property
    def CONNECT_TUNNEL_IN_USE(self) -> str:
        return _("The requested tunnel of the interface is already in use.")

    @property
    def CONNECT_TUNNEL_NOT_ALLOWED(self) -> str:
        return _(
            "The passwords used do not allow access to the requested tunnel. Check that the project or keyring matches the interface."
        )

    @property
    def CONNECT_NO_TUNNEL_ADDRESS(self) -> str:
        return _(
            "The requested address is not a tunnel address of the interface. Check that the project or keyring matches the interface."
        )

    @property
    def CONNECT_REFUSED(self) -> str:
        return _("The interface refused the connection ({code}).")

    @property
    def CONNECT_SECURE_REFUSED(self) -> str:
        return _("The interface did not accept the passwords for KNX IP Secure.")

    @property
    def STATUS_CONNECTION_FAILED(self) -> str:
        return _("Connection failed")

    @property
    def RETRY_CONFIGURED_GONE(self) -> str:
        return _("This configured connection was deleted or its address was changed.")

    @property
    def RETRY_PROJECT_GONE(self) -> str:
        return _("This connection of the project was changed or is no longer in use.")

    @property
    def RETRY_USB_GONE(self) -> str:
        return _("The USB interface is no longer plugged in.")

    @property
    def BUS_CONNECTION_UNSUPPORTED(self) -> str:
        return _("This kind of connection is not supported.")

    @property
    def CONFIGURED_HOST_INVALID(self) -> str:
        return _("The address is neither an IP address nor a valid host name.")

    @property
    def CONFIGURED_HOST_MULTICAST(self) -> str:
        return _("This is a multicast address. No interface can have it.")

    @property
    def CONFIGURED_HOST_IPV6(self) -> str:
        return _(
            "The editor cannot connect to an IPv6 address. Enter an IPv4 address or a host "
            "name."
        )

    @property
    def CONFIGURED_DEFAULT_NAME(self) -> str:
        return _("IP Tunneling")


S = ConnectionMessages()
