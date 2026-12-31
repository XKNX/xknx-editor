"""Texts of the Griesser tab (the facade product and motor of each actuator channel)."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("griesser", _locale_dir)

# The products named after the product line and its state.
_OPEN_CLOSED = ("Lamisol", "Grinotex", "Solomatic", "Aluflex")


class GriesserStrings:
    @property
    def TAB(self) -> str:
        return _("Griesser")

    @property
    def CHANNEL(self) -> str:
        return _("Channel")

    @property
    def DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def PRODUCT(self) -> str:
        return _("Product")

    @property
    def MOTOR(self) -> str:
        return _("Motor")

    @property
    def HINT(self) -> str:
        return _(
            "The product sets the channel's positioning and product settings, the motor its "
            "motor settings. Choosing the same product or motor again sets them anew."
        )

    @property
    def CHANGED(self) -> str:
        return _("(changed)")

    @property
    def PRODUCT_CHANGED(self) -> str:
        return _("A setting of the product has another value than the product gives.")

    @property
    def MOTOR_CHANGED(self) -> str:
        return _("A setting of the motor has another value than the motor gives.")

    @property
    def COPY_TO_ALL(self) -> str:
        return _("Copy to All Channels")

    @property
    def COPY_TO_ALL_TIP(self) -> str:
        return _(
            "Gives every other channel this channel's product and motor with their settings "
            "as they are here."
        )

    def unknown_product(self, text: str) -> str:
        return _("Unknown ({text})").format(text=text)

    def choice(self, library: str, product: str) -> str:
        return _("{library}: {product}").format(library=library, product=product)

    def library_name(self, key: str) -> str:
        return {"GENERAL": _("General"), "GRIESSER": self.TAB}.get(key, key)

    def product_name(self, name: str) -> str:
        names = {
            "Venetian blind open": _("Venetian blind open"),
            "Venetian blind closed": _("Venetian blind closed"),
            "Roller shutter": _("Roller shutter"),
            "Projection awning": _("Projection awning"),
            "Patio awning": _("Patio awning"),
            "Window": _("Window"),
            "Vertical awning": _("Vertical awning"),
        }
        for line in _OPEN_CLOSED:
            names[f"{line} open"] = _("{product} open").format(product=line)
            names[f"{line} closed"] = _("{product} closed").format(product=line)
        return names.get(name, name)

    def motor_name(self, name: str) -> str:
        return {"Standard": _("Standard")}.get(name, name)

    # -- history and errors

    @property
    def CHANGE_PRODUCT(self) -> str:
        return _("Change Griesser facade product")

    @property
    def CHANGE_MOTOR(self) -> str:
        return _("Change Griesser motor")

    @property
    def NOT_AN_ACTUATOR(self) -> str:
        return _("The device is no Griesser actuator with facade products.")

    @property
    def NO_CHANNEL(self) -> str:
        return _("No channel is given.")

    @property
    def NOTHING_TO_CHANGE(self) -> str:
        return _("Give a product, a motor or both.")

    @property
    def UNKNOWN_PRODUCT(self) -> str:
        return _("No library has this product.")

    @property
    def UNKNOWN_MOTOR(self) -> str:
        return _("There is no such motor.")

    @property
    def ONLY_CHANNEL(self) -> str:
        return _("The device has no other channel.")

    @property
    def UNKNOWN_CHANNEL(self) -> str:
        return _("The device has no channel {channel}.")

    @property
    def MOTOR_NOT_OFFERED(self) -> str:
        return _("The product of channel {channel} cannot have this motor.")


S = GriesserStrings()
