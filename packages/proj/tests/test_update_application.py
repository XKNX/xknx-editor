"""Tests for :class:`UpdateDeviceApplication` (ETS-style application update)."""

from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.models import ComObject

OLD = "M-0001_A-0010-01-AAAA"
NEW = "M-0001_A-0010-02-BBBB"
OLD_PRODUCT = "M-0001_H-x-1_P-1"
NEW_PRODUCT = "M-0001_H-y-2_P-2"
OLD_H2P = "M-0001_H-x-1_HP-1"
NEW_H2P = "M-0001_H-y-2_HP-2"


def _new(tmp_path: Path) -> tuple[ProjectService, str]:
    svc = ProjectService()
    pid = svc.create(
        tmp_path / "p.xknx", "P-0001", group_address_style=GroupAddressStyle.THREE_LEVEL
    )
    return svc, pid


def _seg(svc: ProjectService, pid: str) -> int:
    return svc.topology(pid, 0).areas[0].lines[0].segments[0].id


def _device_with_config(svc: ProjectService, pid: str) -> int:
    seg = _seg(svc, pid)
    device_id = svc.add_device(
        pid,
        seg,
        OLD_PRODUCT,
        address=1,
        name="D",
        hardware2program_ref_id=OLD_H2P,
        application_program_ref_id=OLD,
        parameters=[
            (f"{OLD}_P-1_R-1", "42"),  # carried
            (f"{OLD}_P-9_R-9", "7"),  # dropped (not in new app)
        ],
        com_objects=[
            (f"{OLD}_O-1_R-1", None),  # carried
            (f"{OLD}_O-5_R-5", None),  # dropped
        ],
    )
    assert device_id is not None
    return device_id


def _update(svc: ProjectService, pid: str, device_id: int) -> tuple[int, int]:
    return svc.update_device_application(
        pid,
        device_id,
        product_ref_id=NEW_PRODUCT,
        hardware2program_ref_id=NEW_H2P,
        old_app_id=OLD,
        new_app_id=NEW,
        valid_ref_ids=[f"{NEW}_P-1_R-1", f"{NEW}_O-1_R-1"],
        order_number="ORD2",
    )


def test_update_keeps_params_links_and_drops_incompatible(tmp_path: Path):
    svc, pid = _new(tmp_path)
    device_id = _device_with_config(svc, pid)

    assert svc.devices(pid)[0].application_program_ref_id == OLD  # captured on add

    ga = svc.create_group_address(pid, 0, 1, "GA")
    ga2 = svc.create_group_address(pid, 0, 2, "GA2")
    device = svc.devices(pid)[0]
    co_keep = next(c for c in device.com_objects if c.ref_id == f"{OLD}_O-1_R-1")
    co_drop = next(c for c in device.com_objects if c.ref_id == f"{OLD}_O-5_R-5")
    svc.link_com_object(pid, co_keep.id, ga, sending=True)
    svc.link_com_object(pid, co_drop.id, ga2)

    kept, dropped = _update(svc, pid, device_id)
    assert (kept, dropped) == (2, 2)  # P-1 + O-1 kept; P-9 + O-5 dropped

    device = svc.devices(pid)[0]
    assert device.product_ref_id == NEW_PRODUCT
    assert device.hardware2program_ref_id == NEW_H2P
    assert device.application_program_ref_id == NEW  # fallback ref follows the repoint
    assert device.order_number == "ORD2"

    params = {p.ref_id: p.value for p in device.parameters}
    assert params == {f"{NEW}_P-1_R-1": "42"}  # carried + re-prefixed, dropped gone

    cos = {c.ref_id: c for c in device.com_objects}
    assert set(cos) == {f"{NEW}_O-1_R-1"}  # carried + re-prefixed, dropped gone
    # link on the carried com-object is preserved (still sending, same GA)
    kept_links = cos[f"{NEW}_O-1_R-1"].links
    assert [(ln.group_address_id, ln.is_sending) for ln in kept_links] == [(ga, True)]


def test_update_keeps_a_value_stored_under_another_spelling_of_its_id(tmp_path: Path):
    # The project stores the ids without leading zeros, the new application writes them with;
    # a ref stored under both spellings keeps the row the new application spells the same way.
    svc, pid = _new(tmp_path)
    device_id = svc.add_device(
        pid,
        _seg(svc, pid),
        OLD_PRODUCT,
        address=1,
        name="D",
        hardware2program_ref_id=OLD_H2P,
        application_program_ref_id=OLD,
        parameters=[
            (f"{OLD}_UP-99811_R-9981101", "0"),
            (f"{OLD}_UP-99823_R-9982301", "0"),
            (f"{OLD}_UP-0099823_R-009982301", "1"),
        ],
    )
    assert device_id is not None
    kept, dropped = svc.update_device_application(
        pid,
        device_id,
        product_ref_id=NEW_PRODUCT,
        hardware2program_ref_id=NEW_H2P,
        old_app_id=OLD,
        new_app_id=NEW,
        valid_ref_ids=[
            f"{NEW}_UP-0099811_R-009981101",
            f"{NEW}_UP-0099823_R-009982301",
        ],
    )
    assert (kept, dropped) == (2, 1)
    params = {p.ref_id: p.value for p in svc.devices(pid)[0].parameters}
    assert params == {
        f"{NEW}_UP-0099811_R-009981101": "0",
        f"{NEW}_UP-0099823_R-009982301": "1",
    }
    assert svc.undo(pid)
    params = {p.ref_id: p.value for p in svc.devices(pid)[0].parameters}
    assert params == {
        f"{OLD}_UP-99811_R-9981101": "0",
        f"{OLD}_UP-99823_R-9982301": "0",
        f"{OLD}_UP-0099823_R-009982301": "1",
    }


def test_update_undo_restores_everything(tmp_path: Path):
    svc, pid = _new(tmp_path)
    device_id = _device_with_config(svc, pid)
    ga = svc.create_group_address(pid, 0, 1, "GA")
    device = svc.devices(pid)[0]
    co_drop = next(c for c in device.com_objects if c.ref_id == f"{OLD}_O-5_R-5")
    svc.link_com_object(pid, co_drop.id, ga, sending=True)

    _update(svc, pid, device_id)
    assert svc.undo(pid)

    device = svc.devices(pid)[0]
    assert device.product_ref_id == OLD_PRODUCT
    assert device.hardware2program_ref_id == OLD_H2P
    assert device.application_program_ref_id == OLD  # fallback ref restored on undo
    assert device.order_number == ""  # display restored
    assert {p.ref_id for p in device.parameters} == {
        f"{OLD}_P-1_R-1",
        f"{OLD}_P-9_R-9",
    }
    cos = {c.ref_id: c for c in device.com_objects}
    assert set(cos) == {f"{OLD}_O-1_R-1", f"{OLD}_O-5_R-5"}
    # the dropped com-object's link is restored too
    restored_links = cos[f"{OLD}_O-5_R-5"].links
    assert [(ln.group_address_id, ln.is_sending) for ln in restored_links] == [
        (ga, True)
    ]


def test_module_refs_carried_unchanged(tmp_path: Path):
    svc, pid = _new(tmp_path)
    seg = _seg(svc, pid)
    device_id = svc.add_device(
        pid,
        seg,
        OLD_PRODUCT,
        address=1,
        name="D",
        hardware2program_ref_id=OLD_H2P,
        application_program_ref_id=OLD,
        parameters=[("M-100_MI-1_P-2_R-2", "9")],  # module-scoped, not app-prefixed
    )
    assert device_id is not None
    _update(svc, pid, device_id)
    params = {p.ref_id: p.value for p in svc.devices(pid)[0].parameters}
    assert params == {"M-100_MI-1_P-2_R-2": "9"}  # untouched


def test_update_clears_the_application_loaded_flags(tmp_path: Path):
    svc, pid = _new(tmp_path)
    device_id = _device_with_config(svc, pid)
    svc.set_device_commissioning(
        pid,
        device_id,
        individual_address_loaded=True,
        application_program_loaded=True,
        parameters_loaded=True,
        communication_part_loaded=True,
    )
    _update(svc, pid, device_id)
    device = svc.devices(pid)[0]
    assert device.individual_address_loaded
    assert not device.application_program_loaded
    assert not device.parameters_loaded
    assert not device.communication_part_loaded

    assert svc.undo(pid)
    device = svc.devices(pid)[0]
    assert device.application_program_loaded and device.parameters_loaded
    assert device.communication_part_loaded


def test_application_change_clears_and_restores_loaded_image_attrs() -> None:
    """An application change invalidates the loaded-image blobs (CheckSums/LoadedImage) captured
    from the source: they must be dropped so a later export doesn't attach the old program's image
    to the new one, and restored on undo. Other captured attributes are kept."""
    from xknxeditor.proj.core.events import (
        _clear_application_loaded,
        _restore_application_loaded,
    )
    from xknxeditor.proj.models import Device

    device = Device(
        segment_id=1,
        address=1,
        name="D",
        product_ref_id="P",
        hardware2program_ref_id="H2P",
    )
    device.application_program_loaded = True
    device.extra_attributes = {
        "CheckSums": "sum",
        "LoadedImage": "img",
        "IsActivityCalculated": "true",
    }

    saved = _clear_application_loaded(device)
    assert device.extra_attributes == {"IsActivityCalculated": "true"}
    assert device.application_program_loaded is False

    _restore_application_loaded(device, saved)
    assert device.extra_attributes == {
        "CheckSums": "sum",
        "LoadedImage": "img",
        "IsActivityCalculated": "true",
    }
    assert device.application_program_loaded is True


def _update_padded(svc: ProjectService, pid: str, device_id: int) -> tuple[int, int]:
    """To an application that writes the numbers of its ids with leading zeros."""
    return svc.update_device_application(
        pid,
        device_id,
        product_ref_id=NEW_PRODUCT,
        hardware2program_ref_id=NEW_H2P,
        old_app_id=OLD,
        new_app_id=NEW,
        valid_ref_ids=[f"{NEW}_O-05_R-0501", f"{NEW}_MD-1_O-2-0_R-01"],
    )


@pytest.mark.parametrize("prefix", ["", f"{OLD}_"])
def test_update_keeps_objects_stored_under_another_spelling_of_their_id(
    tmp_path: Path, prefix: str
) -> None:
    """With their links, also those of module instances, and the device finds them: it looks for
    the ``@RefId`` an imported object is stored with (``prefix``: as ETS4 can write it)."""
    svc, pid = _new(tmp_path)
    device_id = svc.add_device(
        pid,
        _seg(svc, pid),
        OLD_PRODUCT,
        address=1,
        hardware2program_ref_id=OLD_H2P,
        application_program_ref_id=OLD,
    )
    state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    for ref, instance in (
        (f"{OLD}_O-5_R-501", f"{prefix}O-5_R-501"),
        (f"{OLD}_MD-1_O-2-0_R-1", f"{prefix}MD-1_M-1_MI-1_O-2-0_R-1"),
        (f"{OLD}_MD-1_O-2-0_R-1", f"{prefix}MD-1_M-1_MI-2_O-2-0_R-1"),
    ):
        state.session.add(
            ComObject(device_id=device_id, ref_id=ref, instance_ref_id=instance)
        )
    state.session.commit()
    for number, co in enumerate(svc.devices(pid)[0].com_objects, start=1):
        ga = svc.create_group_address(pid, 0, number, "")
        svc.link_com_object(pid, co.id, ga)

    def stored() -> dict[str, tuple[str, list[int]]]:
        state.session.expire_all()
        return {
            co.instance_ref_id: (
                co.ref_id,
                [link.group_address_id for link in co.links],
            )
            for co in svc.devices(pid)[0].com_objects
        }

    before = stored()
    assert _update_padded(svc, pid, device_id) == (3, 0)
    now = f"{NEW}_" if prefix else ""
    gas = [ids for _, ids in before.values()]
    assert stored() == {
        f"{now}O-05_R-0501": (f"{NEW}_O-05_R-0501", gas[0]),
        f"{now}MD-1_M-1_MI-1_O-2-0_R-01": (f"{NEW}_MD-1_O-2-0_R-01", gas[1]),
        f"{now}MD-1_M-1_MI-2_O-2-0_R-01": (f"{NEW}_MD-1_O-2-0_R-01", gas[2]),
    }
    after = stored()
    assert svc.undo(pid)
    assert stored() == before
    assert svc.redo(pid)
    assert stored() == after


def test_update_keeps_the_linked_one_of_an_object_stored_under_two_spellings(
    tmp_path: Path,
) -> None:
    svc, pid = _new(tmp_path)
    device_id = svc.add_device(
        pid,
        _seg(svc, pid),
        OLD_PRODUCT,
        address=1,
        hardware2program_ref_id=OLD_H2P,
        application_program_ref_id=OLD,
        com_objects=[(f"{OLD}_O-05_R-0501", None), (f"{OLD}_O-5_R-501", None)],
    )
    ga = svc.create_group_address(pid, 0, 1, "GA")
    _, linked = sorted(svc.devices(pid)[0].com_objects, key=lambda co: co.id)
    svc.link_com_object(pid, linked.id, ga)
    assert _update_padded(svc, pid, device_id) == (1, 1)
    (kept,) = svc.devices(pid)[0].com_objects
    assert (kept.id, kept.ref_id) == (linked.id, f"{NEW}_O-05_R-0501")
    assert [link.group_address_id for link in kept.links] == [ga]
    assert svc.undo(pid)
    assert {co.ref_id for co in svc.devices(pid)[0].com_objects} == {
        f"{OLD}_O-05_R-0501",
        f"{OLD}_O-5_R-501",
    }
