"""A project in which a light can be made of chosen group objects: a push button and an actuator,
both made from the button interface. Also a dimmer and a push button that dims, and the same for a blind."""

from __future__ import annotations

from pathlib import Path

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.proj.core.function_preview import ChosenObject, FunctionRequest

from .test_device_config_copy_paste import _add, _com_object, _fixture

SWITCHING, STATE = "SwitchOnOff", "InfoOnOff"
DIMMING, VALUE_STATE = "DimmingControl", "InfoDimmingValue"

# The group objects of a channel that dims, those of one that moves a blind, and that of one that
# sends a brightness or position.
DIM_SWITCHING, DIM_STEPS = "M-100_MI-1_O-4-0_R-3", "M-100_MI-1_O-4-1_R-4"
STOP, UP_DOWN = "M-100_MI-1_O-6-0_R-6", "M-100_MI-1_O-6-1_R-7"
BRIGHTNESS = "M-200_MI-1_O-8-0_R-100002"


def make_actuator(project: ProjectService, node_id: int) -> None:
    """Give the first channel of a button interface the flags of a switching actuator: its output
    becomes the command, its input the state."""
    actuator = project.find_device_by_node_id(node_id)
    assert actuator is not None
    for suffix, listens in (("O-2-0_R-1", True), ("O-2-1_R-2", False)):
        ref_id = _com_object(project, node_id, f"M-100_MI-1_{suffix}").id
        for flag, value in (
            ("transmit", not listens),
            ("read", not listens),
            ("write", listens),
        ):
            project.set_com_object_flags(actuator, [ref_id], flag, value)


def make_dimming(
    project: ProjectService, node_id: int, *, actuator: bool = False
) -> tuple[int, int, int]:
    """Let the first channel of a button interface dim and the second send a brightness. Returns
    the ids of the objects for switching, dimming and the brightness. An ``actuator`` has the flags
    of a dimmer: the first two are its commands, the last one tells the brightness."""
    return _make(project, node_id, "1", (DIM_SWITCHING, DIM_STEPS), actuator)


def make_blind(
    project: ProjectService, node_id: int, *, actuator: bool = False
) -> tuple[int, int, int]:
    """:func:`make_dimming` for a blind: the ids of the objects for up/down, the stop and a
    position."""
    return _make(project, node_id, "2", (UP_DOWN, STOP), actuator)


def _make(
    project: ProjectService,
    node_id: int,
    function: str,
    commands: tuple[str, str],
    actuator: bool,
) -> tuple[int, int, int]:
    for suffix, value in (
        ("M-100_MI-1_P-2_R-2", function),
        ("M-200_MI-1_P-2_R-2", "3"),
        ("M-200_MI-1_UP-42_R-420", "2"),
    ):
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        prefix = device.com_objects[0].id.split("_M-")[0]
        project.set_param(device, f"{prefix}_{suffix}", value)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    found = [_com_object(project, node_id, s) for s in (*commands, BRIGHTNESS)]
    if actuator:
        for flag, value in (("transmit", False), ("read", False), ("write", True)):
            project.set_com_object_flags(device, [c.id for c in found[:2]], flag, value)
    first, second, percentage = (c.db_id for c in found)
    assert first is not None and second is not None and percentage is not None
    return first, second, percentage


class LightProject:
    """The actuator's objects are ``command`` and ``state``, the push button's ``output`` and
    ``shown`` (what shows the state). Their flags do not tell what the latter two are for. The
    group addresses 1/0/1 and 1/0/2 are in the group ``range_id``, linked with nothing."""

    def __init__(self, folder: Path) -> None:
        catalog = CatalogService(folder / "c.xknxcatalog")
        catalog.import_knxprod(_fixture())
        self.project = ProjectService(catalog)
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(folder / "p.xknx")
        project = self.project
        kitchen = project.create_space(
            project.get_space_tree()[0].id, "Room", "Kitchen"
        )
        assert kitchen is not None
        self.kitchen = kitchen
        self.button = _add(project, catalog, "Button")
        self.actuator = _add(project, catalog, "Actuator")

        def object_id(node_id: int, suffix: str) -> int:
            found = _com_object(project, node_id, suffix).db_id
            assert found is not None
            return found

        self.command = object_id(self.actuator, "M-100_MI-1_O-2-0_R-1")
        self.state = object_id(self.actuator, "M-100_MI-1_O-2-1_R-2")
        self.output = object_id(self.button, "M-100_MI-1_O-2-0_R-1")
        self.shown = object_id(self.button, "M-100_MI-1_O-2-1_R-2")
        make_actuator(project, self.actuator)
        self.gas = [self.ga("1/0/1", "First"), self.ga("1/0/2", "Second")]
        self.range_id = project.get_group_range_tree()[0].children[0].id

    def ga(self, address: str, name: str) -> int:
        ga_id = self.project.create_group_address(address, name)
        assert ga_id is not None
        return ga_id

    def link(self, com_object_id: int, ga_id: int) -> None:
        assert self.project.link_com_object_to_ga(com_object_id, ga_id) is not None

    def request(self, *chosen: ChosenObject) -> FunctionRequest:
        """The whole light, with the roles its objects do not tell."""
        return FunctionRequest(
            "FT-1",
            "Lamp",
            chosen
            or (
                ChosenObject(self.command),
                ChosenObject(self.state),
                ChosenObject(self.output, SWITCHING),
                ChosenObject(self.shown, STATE),
            ),
            self.kitchen,
            self.range_id,
        )

    def links(self, com_object_id: int) -> dict[str, bool]:
        """The group addresses the object is linked with, and whether it sends on them."""
        found: dict[str, bool] = {}
        for link in self.project.get_links_for_com_object(com_object_id):
            ga = self.project.get_group_address(link.group_address_id)
            assert ga is not None
            found[ga.address] = link.is_sending
        return found

    def functions(self) -> list[tuple[str, str, list[tuple[str, str]]]]:
        """Name, type and group addresses with their roles of each function in the kitchen."""
        space = self.project.find_space(self.kitchen)
        assert space is not None
        return [
            (f.name, f.function_type, [(g.text, g.role) for g in f.group_addresses])
            for f in space.functions
        ]
