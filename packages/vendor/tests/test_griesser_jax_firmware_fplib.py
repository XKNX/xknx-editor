from collections import Counter

from xknxeditor.vendor.griesser.jax import fplib


def test_the_kinds_of_products():
    kinds = Counter(type(p).__name__ for p in fplib.PRODUCTS.values())
    assert kinds == {
        "ShutterProduct": 13,
        "AngleShutterProduct": 13,
        "OpenAngleShutterProduct": 14,
        "MurksShutterProduct": 3,
    }
    assert all(i == p.id for i, p in fplib.PRODUCTS.items())
    assert max(fplib.PRODUCTS) == 51


def test_a_product_has_the_columns_of_every_table_that_lists_it():
    product = fplib.PRODUCTS[39]
    assert isinstance(product, fplib.MurksShutterProduct)
    assert (product.name, product.c_axis, product.phi_step) == (
        "AR 63 Z ECN",
        78.5398163397447,
        25.0,
    )
    assert (product.a_close, product.angle_tolerance, product.a_to_phi) == (
        90.0,
        4,
        -1.82,
    )
    assert product.a_work == 64.25
    assert (product.phi_close_start_down, product.phi_open_start) == (150.0, 1170.0)


def test_the_product_of_the_dca_device():
    product = fplib.PRODUCTS[22]
    assert type(product) is fplib.ShutterProduct
    assert product.name == "Rollladen mit Schlitzen"
    assert fplib.PRODUCT_FAMILIES[product.family_id].name == "Rollladen"
    assert product.c_axis == 219.911485751285
    assert product.p1_height == product.p4_height == 952.949768066406
    assert (product.phi_step, product.height_tolerance, product.type_id) == (
        62.4000015258789,
        2,
        None,
    )
    assert fplib.MOTOR_GROUPS[product.motor_group_id].motor_ids == (1,)


def test_motors():
    motor = fplib.MOTORS[1]
    assert motor.name == "Standard (2 Endschalter)"
    assert (motor.speed, motor.ref_down1, motor.near_end_sw, motor.loading) == (
        26,
        180,
        4,
        4000,
    )
    assert (motor.relais_switch_delay, motor.power_detection, motor.ecm) == (
        1000,
        True,
        None,
    )
    assert motor.manufacturer_id is not None
    assert fplib.MANUFACTURERS[motor.manufacturer_id].name == "Elero"
    ecm = fplib.MOTORS[3].ecm
    assert ecm == fplib.GriesserEcm(
        omega_trailing_pointer=9,
        omega_slow_range=9,
        omega_close=5,
        phi_trailing_p=180,
        phi_slow_range_area=180,
        phi_close_area=36,
    )
    assert [i for i, m in fplib.MOTORS.items() if m.ecm] == [3, 4]


def test_every_reference_resolves():
    for product in fplib.PRODUCTS.values():
        assert product.family_id in fplib.PRODUCT_FAMILIES
        assert product.type_id is None or product.type_id in fplib.PRODUCT_TYPES
        assert product.motor_group_id in fplib.MOTOR_GROUPS
        assert product.status_id in fplib.STATUSES
    for motor in fplib.MOTORS.values():
        assert (
            motor.manufacturer_id is None
            or motor.manufacturer_id in fplib.MANUFACTURERS
        )
        assert motor.status_id in fplib.STATUSES
    for group in fplib.MOTOR_GROUPS.values():
        assert all(m in fplib.MOTORS for m in group.motor_ids)
    for kind in fplib.PRODUCT_TYPES.values():
        assert (
            kind.manufacturer_id is None or kind.manufacturer_id in fplib.MANUFACTURERS
        )


def test_statuses():
    assert {i: s.status_type for i, s in fplib.STATUSES.items()} == {
        1: fplib.StatusType.CURRENT,
        2: fplib.StatusType.OBSOLETE,
        3: fplib.StatusType.FUTURE,
    }
