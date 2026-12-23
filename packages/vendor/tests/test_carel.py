"""The Carel gateway's configuration: its binary data, variable files and value rules, and its
operations on the parameters of a synthetic gateway application."""

from decimal import Decimal

import pytest

from packages.vendor.tests.carel_fixtures import OBJECTS, Gateway, product, synthetic
from xknxeditor.vendor.carel import gateway as g
from xknxeditor.vendor.carel import is_carel_gateway, rules
from xknxeditor.vendor.carel.blob import (
    Catalogue,
    Language,
    Languages,
    Translation,
    Variable,
    decode,
    encode,
)
from xknxeditor.vendor.carel.files import (
    NOT_DEFINED,
    apply_crosstable,
    description,
    parse_2cf,
    parse_2ct,
    read_variable_files,
    referenced_only,
    translation,
)

TEMP = Variable("Temp", "K1", 2, 1, 1, 16, 16, 0, 1, 3)
EXAMPLE = bytes.fromhex(
    "010000000454656d70024b31020000000100000001000000100000001000000000000000010000000300000000000000"
    "0002454e0100000002454e01000000024b3109526f6f6d2074656d7000"
)
EXAMPLE_LANGUAGES = Languages(
    "EN", (Language("EN", (Translation("K1", "Room temp"),)),)
)

PLANT_2CF = b"""<?xml version="1.0" encoding="utf-8"?>
<FILE_2CF>
  <HEADER GENERATOR=" 1 " />
  <SV_VARIABLES>
    <SV_VARIABLE VAR_MNEMONIC_NAME="Temp" LANGUAGE_DESCRIPTION_KEY="K1" VAR_TYPE="2" VAR_INDEX="1"
      VAR_INDEX_WRITE="1" VAR_DIMENSION="16" VAR_LENGTH="16" VAR_BIT_POSITION="0"
      SIGNED_UNSIGNED="1" VAR_RW="3" VAR_UNIT="0" VAR_VISIBILITY="" />
    <SV_VARIABLE VAR_MNEMONIC_NAME="Alarm" LANGUAGE_DESCRIPTION_KEY="K2" VAR_TYPE="1" VAR_INDEX="5"
      VAR_INDEX_WRITE="5" VAR_DIMENSION="1" VAR_LENGTH="1" VAR_BIT_POSITION="0"
      SIGNED_UNSIGNED="0" VAR_RW="1" VAR_UNIT="0" VAR_VISIBILITY="" />
    <SV_VARIABLE VAR_MNEMONIC_NAME="Hours" LANGUAGE_DESCRIPTION_KEY="K3" VAR_TYPE="3" VAR_INDEX="10"
      VAR_INDEX_WRITE="200" VAR_DIMENSION="16" VAR_LENGTH="16" VAR_BIT_POSITION="0"
      SIGNED_UNSIGNED="0" VAR_RW="1" VAR_UNIT="0" VAR_VISIBILITY="" />
  </SV_VARIABLES>
</FILE_2CF>"""

PLANT_2CT = b"""<?xml version="1.0" encoding="utf-8"?>
<FILE_2CT>
  <LANGUAGES_DEFINITION ISO_NAME_DEFAULT="EN">
    <LANGUAGES>
      <LANGUAGE ISO_NAME="EN">
        <LANGUAGE_DESCRIPTION_KEYS>
          <LANGUAGE_DESCRIPTION_KEY NAME="K1">
            <TRANSLATIONS><TRANSLATION DESCRIPTION="Room temp" LONG_DESCRIPTION="" /></TRANSLATIONS>
          </LANGUAGE_DESCRIPTION_KEY>
          <LANGUAGE_DESCRIPTION_KEY NAME="K2">
            <TRANSLATIONS><TRANSLATION DESCRIPTION="Alarm" LONG_DESCRIPTION="General alarm" /></TRANSLATIONS>
          </LANGUAGE_DESCRIPTION_KEY>
          <LANGUAGE_DESCRIPTION_KEY NAME="UNUSED">
            <TRANSLATIONS><TRANSLATION DESCRIPTION="Nobody" /></TRANSLATIONS>
          </LANGUAGE_DESCRIPTION_KEY>
        </LANGUAGE_DESCRIPTION_KEYS>
      </LANGUAGE>
      <LANGUAGE ISO_NAME="DE">
        <LANGUAGE_DESCRIPTION_KEYS>
          <LANGUAGE_DESCRIPTION_KEY NAME="K1">
            <TRANSLATIONS><TRANSLATION DESCRIPTION="Raumtemperatur" /></TRANSLATIONS>
          </LANGUAGE_DESCRIPTION_KEY>
        </LANGUAGE_DESCRIPTION_KEYS>
      </LANGUAGE>
    </LANGUAGES>
  </LANGUAGES_DEFINITION>
</FILE_2CT>"""


# -- binary data ---------------------------------------------------------------------------


def test_blob_matches_the_worked_example():
    assert encode((TEMP,), EXAMPLE_LANGUAGES) == EXAMPLE
    assert len(EXAMPLE) == 77
    assert decode(EXAMPLE) == Catalogue((TEMP,), EXAMPLE_LANGUAGES)


def test_empty_import_is_nine_bytes():
    data = encode((), Languages())
    assert data == bytes(9)
    assert decode(data) == Catalogue((), Languages())


def test_long_and_non_ascii_strings_round_trip():
    variable = Variable("x" * 300, "Ä€", visibility="ü")
    data = encode((variable,), Languages())
    assert data[4:6] == bytes([0xAC, 0x02])  # 300 as a 7-bit varint
    assert decode(data).variables == (variable,)


def test_unreadable_parts_count_as_missing():
    assert decode(None) == Catalogue()
    assert decode(EXAMPLE[:30]) == Catalogue(None, Languages())
    # The variables are read, the languages are cut off.
    assert decode(EXAMPLE[:60]) == Catalogue((TEMP,), Languages())
    # A negative count reads no items.
    assert decode(bytes.fromhex("ffffffff") + bytes(5)).variables == ()


# -- variable files ------------------------------------------------------------------------


def test_2cf_with_crosstable_moves_integer_addresses_only():
    file = parse_2cf(PLANT_2CF)
    assert file.asks_crosstable
    assert [v.mnemonic for v in file.variables] == ["Temp", "Alarm", "Hours"]
    assert file.variables[0] == TEMP
    moved = apply_crosstable(file.variables, 1)
    assert (moved[2].index, moved[2].index_write) == (138, 200)  # 200 is out of 1..127
    assert moved[:2] == file.variables[:2]
    assert apply_crosstable(file.variables, 3)[2].index == 5011


def test_2ct_translations_and_their_fallbacks():
    file = parse_2cf(PLANT_2CF)
    languages = referenced_only(parse_2ct(PLANT_2CT), file.variables)
    english = languages.languages[0]
    assert [k.name for k in english.keys] == ["K1", "K2"]
    assert translation(languages, "K1", "de") == "Raumtemperatur"
    assert (
        translation(languages, "K2", "de") == "General alarm"
    )  # long wins, from English
    assert translation(languages, "K1", "fr") == "Room temp"
    assert translation(languages, "K3", "en") == "K3" + NOT_DEFINED
    assert [description(languages, v, "en") for v in file.variables] == [
        "Room temp",
        "General alarm",
        "Hours",
    ]
    assert description(Languages(), TEMP, "en") == "Temp"


def test_without_english_no_other_language_is_searched():
    languages = Languages(
        "",
        (
            Language("DE", (Translation("A", "a-de"),)),
            Language("IT", (Translation("B", "b-it"),)),
        ),
    )
    assert translation(languages, "B", "de") == "B" + NOT_DEFINED
    assert translation(languages, "B", "it") == "b-it"


@pytest.mark.parametrize(
    "data",
    [
        b"<FILE_2CT/>",
        b"<FILE_2CF><SV_VARIABLES><SV_VARIABLE VAR_TYPE='x'/></SV_VARIABLES></FILE_2CF>",
        b"not xml",
        b"<?xml version='1.0' encoding='X-UNKNOWN'?><FILE_2CF/>",
    ],
)
def test_malformed_2cf_is_refused(data):
    with pytest.raises(ValueError):
        parse_2cf(data)


def test_files_with_and_without_translations(tmp_path):
    variables = tmp_path / "plant.2cf"
    variables.write_bytes(b"cf")
    assert read_variable_files([variables]) == (b"cf", None)
    (tmp_path / "plant.2ct").write_bytes(b"ct")
    assert read_variable_files([variables]) == (b"cf", b"ct")
    other = tmp_path / "other.2ct"
    other.write_bytes(b"other")
    assert read_variable_files([other, variables]) == (b"cf", b"other")


def test_2cf_without_header_asks_for_no_crosstable():
    assert not parse_2cf(b"<FILE_2CF/>").asks_crosstable
    assert parse_2ct(b"<FILE_2CT/>") == Languages()


# -- value rules ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("var_type", "rw", "expected"),
    [
        (1, 1, rules.DISCRETE_INPUT),
        (4, 3, rules.COIL),
        (2, 1, rules.INPUT_REGISTER),
        (3, 3, rules.HOLDING_REGISTER),
        (2, 2, None),
        (5, 1, None),
    ],
)
def test_modbus_type(var_type, rw, expected):
    assert rules.modbus_type(Variable(var_type=var_type, rw=rw)) == expected


def test_value_type():
    assert rules.value_type(Variable(var_type=1, signed=1)) == rules.BOOLEAN
    assert rules.value_type(Variable(var_type=2, dimension=32)) == rules.FLOAT
    assert rules.value_type(Variable(var_type=3, signed=1)) == rules.SIGNED
    assert rules.value_type(Variable(var_type=4)) == rules.UNSIGNED


def test_knx_types_select_their_group_object():
    assert rules.object_size_index(0) is None
    assert [rules.object_size_index(t) for t in (1, 23, 201, 9, 27, 16)] == [
        0,
        1,
        2,
        3,
        4,
        5,
    ]
    assert rules.knx_type_of(5, 1) == rules.PERCENT
    assert rules.knx_type_of(5, 3) == rules.ANGLE
    assert rules.knx_type_of(5, 10) == 5
    assert rules.knx_type_of(9, None) == 9
    assert rules.datapoint_type(9, None) == "DPT-9"
    assert rules.datapoint_type(5, 1) == "DPST-5-1"


def test_flags_follow_the_access():
    read_only = rules.flags_for_access(1)
    assert (read_only["read"], read_only["transmit"], read_only["write"]) == (
        True,
        True,
        False,
    )
    write_only = rules.flags_for_access(2)
    assert (write_only["read"], write_only["write"], write_only["update"]) == (
        False,
        True,
        True,
    )
    assert all(v for k, v in rules.flags_for_access(3).items() if k != "read_on_init")


def test_sending_difference():
    assert rules.send_conditions(1) == (0, 1)
    assert rules.send_conditions(rules.ANGLE) == (0, 1, 2)
    assert rules.encode_difference(9, Decimal("0.29")) == 29
    assert rules.decode_difference(9, 29) == Decimal("0.29")
    assert rules.encode_difference(9, Decimal("1.239")) == 123  # cut to two decimals
    raw = rules.encode_difference(14, Decimal("0.5"))
    assert raw == 0x3F000000
    assert rules.decode_difference(14, raw) == Decimal("0.5")
    assert rules.encode_difference(7, Decimal(32767)) == 32767
    for knx_type, value in (
        (5, 129),
        (rules.PERCENT, 51),
        (6, 64),
        (rules.ANGLE, 181),
        (7, 0),
        (9, Decimal("1e200")),
        (14, Decimal("1e39")),
        (14, Decimal("1e1000000")),
    ):
        with pytest.raises(ValueError):
            rules.encode_difference(knx_type, Decimal(value))
    huge = rules.encode_difference(14, Decimal("10000000000000000000000000"))
    assert rules.decode_difference(14, huge) > Decimal("9.9e24")
    # The largest difference reads back as text that can be stored again.
    with pytest.raises(ValueError, match="too large"):
        rules.encode_difference(14, Decimal("1" + "0" * 1000 + ".0000"))
    largest = rules.encode_difference(14, Decimal("3.4028234e38"))
    text = rules.difference_text(rules.decode_difference(14, largest))
    assert rules.encode_difference(14, rules.parse_decimal(text)) == largest


def test_scaling():
    assert rules.scaling("1.5", "-2") == (15, -20, 10)
    assert rules.scaling("0", "0.25") == (100, 25, 100)
    assert rules.scaling("2.12345", "1") == (2123, 1000, 1000)
    assert rules.scaled(15, 10) == "1.5"
    assert rules.scaled(-20, 10) == "-2"
    with pytest.raises(ValueError):
        rules.scaling("3000000", "0.001")
    with pytest.raises(ValueError):
        rules.scaling("abc", "0")
    with pytest.raises(ValueError):
        rules.scaling("1e1000000", "0")


def test_truth_value():
    assert rules.truth_limits(rules.UNSIGNED, 8) == (0, 255)
    assert rules.truth_limits(rules.SIGNED, 8) == (-128, 127)
    assert rules.truth_limits(rules.UNSIGNED, 0) == (0, 65535)
    assert rules.encode_truth(-1) == 0xFFFFFFFF
    assert rules.decode_truth(0xFFFFFFFF, rules.SIGNED) == -1
    assert rules.decode_truth(0xFFFFFFFF, rules.UNSIGNED) == 0xFFFFFFFF


def test_endianness_and_bits():
    assert rules.endianness_choices(16, 1) == (0, 2)
    assert rules.endianness_choices(32, 2) == (0, 1, 2, 3)
    assert rules.endianness_choices(8, 1) == ()
    assert rules.endianness_choices(48, 3) == ()
    assert rules.max_bits(2) == 32
    assert rules.max_bit_position(1, 4) == 12


def test_string_table_entries():
    values = [5, 9, -1, 7] + [-1] * 12
    assert rules.entry_count(values) == 2
    assert rules.with_entry_count(values, 4)[:5] == [5, 9, 2, 7, -1]
    assert rules.with_entry_count(values, 1)[:3] == [5, -1, -1]
    assert rules.entry_count(list(range(16))) == 16


def test_chaining_groups_neighbouring_addresses_per_type():
    members = [
        rules.ChainMember(1, rules.HOLDING_REGISTER, 10),
        rules.ChainMember(2, rules.COIL, 1),
        rules.ChainMember(3, rules.HOLDING_REGISTER, 14),
        rules.ChainMember(4, rules.HOLDING_REGISTER, 19),
        rules.ChainMember(5, rules.COIL, 17),
        rules.ChainMember(6, rules.COIL, 18),
    ]
    assert rules.chaining(members, 2000, 125) == {
        2: (0, 4),  # coils 1 and 17 are 16 apart
        5: (1, 5),
        6: (1, -1),
        1: (0, 2),  # registers 10 and 14 are 4 apart, 19 is 5 further
        3: (1, -1),
        4: (0, -1),
    }
    # At most two coils per request: the span from the first is checked.
    assert rules.chaining(members, 17, 125)[5] == (1, -1)
    assert rules.chaining(members, 17, 125)[6] == (0, -1)


# -- operations ----------------------------------------------------------------------------


def gateway() -> Gateway:
    return Gateway(synthetic())


def test_is_carel_gateway():
    assert is_carel_gateway("M-018A_A-0002-11-E925")
    assert is_carel_gateway("M-018A_A-005D-10-0000")
    assert not is_carel_gateway("M-018A_A-0003-11-0000")
    assert not is_carel_gateway(None)


def test_object_count_and_keys():
    gw = gateway()
    assert g.object_count(gw.refs) == OBJECTS
    assert g.key("endiannType@1Reg", 2) == "objParam_endiannType_1@1Reg"
    assert {g.key(f, 1) for f in g.FIELDS} <= gw.refs.keys()


def test_open_page_hides_the_parameter_hint():
    gw = gateway()
    plan = gw.plan()
    g.open_page(plan)
    assert plan.edits() == [("d_enableNote", "0")]


def test_add_fills_the_first_free_object():
    gw = gateway()
    plan = gw.plan()
    assert g.add(plan, OBJECTS, TEMP, "Room temp") == 1
    gw.apply(plan)
    point = g.datapoint(gw.plan(), 1)
    assert point.enabled and point.knx_type == 1
    assert (point.modbus, point.value_kind, point.registers) == (
        rules.HOLDING_REGISTER,
        rules.SIGNED,
        1,
    )
    assert (point.varname, point.name, point.description) == (
        "Temp",
        "Temp",
        "Room temp",
    )
    assert (point.skip, point.next_object, point.string_table) == (0, -1, 255)
    assert g.general(gw.plan()).last_object == 0
    assert gw.active_com_objects() == {f"{gw.program.id}_O-1_R-10000"}
    plan = gw.plan()
    assert g.add(plan, OBJECTS, Variable("Next", var_type=2, index=2, rw=1), "") == 2
    gw.apply(plan)
    assert (
        g.datapoint(gw.plan(), 1).next_object == -1
    )  # input and holding registers differ


def test_add_refuses_a_variable_the_gateway_cannot_read():
    plan = gateway().plan()
    with pytest.raises(ValueError, match="cannot use"):
        g.add(plan, OBJECTS, Variable("W", var_type=2, rw=2), "")
    assert plan.changes == {}


def test_add_fails_when_every_object_is_used():
    gw = gateway()
    plan = gw.plan()
    for n in range(OBJECTS):
        g.add(plan, OBJECTS, Variable(f"V{n}", var_type=2, index=n, rw=3), "")
    with pytest.raises(ValueError, match="Every object"):
        g.add(plan, OBJECTS, TEMP, "")


def test_texts_are_cut_to_the_parameter():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, Variable("€" * 70, var_type=2, rw=3), "d" * 80)
    gw.apply(plan)
    point = g.datapoint(gw.plan(), 1)
    assert point.varname == "€" * 64
    assert point.description == "d" * 64


def test_delete_moves_the_later_datapoints_down():
    gw = gateway()
    plan = gw.plan()
    for n in range(3):
        g.add(plan, OBJECTS, Variable(f"V{n}", var_type=2, index=10 + n, rw=3), "")
    g.set_knx_type(plan, 3, 9)
    gw.apply(plan)
    plan = gw.plan()
    assert g.delete(plan, OBJECTS, 1) == [(2, 1), (3, 2)]
    gw.apply(plan)
    points = [g.datapoint(gw.plan(), n) for n in (1, 2, 3)]
    assert [p.varname for p in points[:2]] == ["V1", "V2"]
    assert points[1].knx_type == 9
    assert not points[2].enabled and points[2].knx_type == 0
    assert (points[0].skip, points[0].next_object, points[1].skip) == (0, 1, 1)
    assert g.general(gw.plan()).last_object == 1
    assert gw.active_com_objects() == {
        f"{gw.program.id}_O-1_R-10000",
        f"{gw.program.id}_O-2_R-10009",
    }


def test_delete_of_the_last_datapoint_empties_the_list():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, TEMP, "")
    gw.apply(plan)
    plan = gw.plan()
    assert g.delete(plan, OBJECTS, 1) == []
    gw.apply(plan)
    assert g.general(gw.plan()).last_object == -1
    with pytest.raises(ValueError):
        g.delete(gw.plan(), OBJECTS, 1)


def test_import_disables_every_datapoint():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, TEMP, "")
    gw.apply(plan)
    plan = gw.plan()
    file = parse_2cf(PLANT_2CF)
    variables, languages = g.import_file(plan, OBJECTS, file, parse_2ct(PLANT_2CT), 2)
    assert variables[2].index == 218
    assert all(k.name != "UNUSED" for k in languages.languages[0].keys)
    gw.apply(plan)
    assert g.enabled_numbers(gw.plan(), OBJECTS) == []
    assert g.general(gw.plan()).crosstable == 2
    assert gw.active_com_objects() == set()
    # No choice keeps the setting; a file without GENERATOR 1 clears it.
    plan = gw.plan()
    assert g.import_file(plan, OBJECTS, file, Languages(), None)[0] == file.variables
    assert g.general(plan).crosstable == 2
    g.import_file(plan, OBJECTS, parse_2cf(b"<FILE_2CF/>"), Languages(), None)
    assert g.general(plan).crosstable == 0
    with pytest.raises(ValueError):
        g.import_file(plan, OBJECTS, file, Languages(), 6)


def test_knx_type_resets_the_difference_and_the_send_condition():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, TEMP, "")
    g.set_knx_type(plan, 1, 9)
    g.set_send_condition(plan, 1, rules.ON_DIFFERENCE)
    g.set_difference(plan, 1, "0,5")
    assert g.datapoint(plan, 1).difference == Decimal("0.5")
    g.set_knx_type(plan, 1, rules.ANGLE)
    point = g.datapoint(plan, 1)
    assert (point.send_condition, point.difference_raw) == (rules.ON_DIFFERENCE, 1)
    g.set_knx_type(plan, 1, 1)
    assert g.datapoint(plan, 1).send_condition == rules.NO_SEND
    with pytest.raises(ValueError):
        g.set_send_condition(plan, 1, rules.ON_DIFFERENCE)
    with pytest.raises(ValueError):
        g.set_knx_type(plan, 1, 3)


def test_bits_clamp_the_position_and_the_truth_value():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, TEMP, "")
    g.set_bit_position(plan, 1, 0)
    g.set_truth_value(plan, 1, -300)
    g.set_num_bits(plan, 1, 16)
    g.set_bit_position(plan, 1, 0)
    g.set_num_bits(plan, 1, 4)
    g.set_bit_position(plan, 1, 12)
    g.set_num_bits(plan, 1, 8)
    point = g.datapoint(plan, 1)
    assert (point.bit_position, point.num_bits, point.truth_value) == (8, 8, -8)
    with pytest.raises(ValueError):
        g.set_bit_position(plan, 1, 9)
    with pytest.raises(ValueError):
        g.set_num_bits(plan, 1, 17)


def test_coils_have_no_register_settings():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, Variable("C", var_type=1, dimension=1, length=1, rw=3), "")
    point = g.datapoint(plan, 1)
    assert point.modbus == rules.COIL and point.registers == 1
    assert point.endianness_choices == ()
    for change in (
        lambda: g.set_truth_value(plan, 1, 1),
        lambda: g.set_num_bits(plan, 1, 1),
        lambda: g.set_endianness(plan, 1, 0),
    ):
        with pytest.raises(ValueError):
            change()


def test_endianness_writes_the_active_parameter():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, TEMP, "")
    g.add(plan, OBJECTS, Variable("F", var_type=2, dimension=32, index=5, rw=3), "")
    g.set_endianness(plan, 1, 2)
    g.set_endianness(plan, 2, 3)
    assert plan.get("objParam_endiannType_0@1Reg") == "2"
    assert plan.get("objParam_endiannType_1") == "3"
    assert g.datapoint(plan, 1).endianness == 2
    with pytest.raises(ValueError):
        g.set_endianness(plan, 1, 1)


def test_general_settings_rechain():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, Variable("A", var_type=2, index=1, rw=3), "")
    g.add(plan, OBJECTS, Variable("B", var_type=2, index=3, rw=3), "")
    assert g.datapoint(plan, 1).next_object == 1
    g.set_general(plan, OBJECTS, g.MAX_REGISTERS, 2)
    assert g.datapoint(plan, 1).next_object == -1
    g.set_general(plan, OBJECTS, g.BAUD, 1152)
    assert g.general(plan).baud == 1152
    for k, value in (
        (g.BAUD, 100),
        (g.SLAVE_ADDRESS, 248),
        (g.TELEGRAMS_PER_SECOND, -1),
    ):
        with pytest.raises(ValueError):
            g.set_general(plan, OBJECTS, k, value)


def test_string_tables():
    gw = gateway()
    plan = gw.plan()
    assert g.string_table(plan, 0).count == 0
    g.set_entry_count(plan, 0, 3)
    g.set_entry(plan, 0, 1, 40, "forty")
    g.set_table_name(plan, 0, "Modes")
    gw.apply(plan)
    table = g.string_table(gw.plan(), 0)
    assert (table.name, table.count, table.values[:4]) == ("Modes", 3, (0, 40, 2, -1))
    assert table.texts[1] == "forty"
    plan = gw.plan()
    for change in (
        lambda: g.set_entry(plan, 0, 3, 1, None),
        lambda: g.set_entry(plan, 0, 0, 32768, None),
        lambda: g.set_entry(plan, 0, 0, None, "x" * 15),
        lambda: g.set_entry_count(plan, 0, 17),
        lambda: g.set_table_name(plan, 0, "x" * 33),
    ):
        with pytest.raises(ValueError):
            change()


def test_scaling_and_choices():
    gw = gateway()
    plan = gw.plan()
    g.add(plan, OBJECTS, TEMP, "")
    g.set_knx_type(plan, 1, 9)
    g.set_scaling(plan, 1, "0.1", "-5")
    g.set_choice(plan, 1, "rounding", 4)
    g.set_choice(plan, 1, "enableCyclicSend", 1)
    g.set_interval(plan, 1, 60)
    point = g.datapoint(plan, 1)
    assert (point.factor, point.offset, point.c) == ("0.1", "-5", 10)
    assert (point.rounding, point.cyclic, point.interval) == (4, True, 60)
    with pytest.raises(ValueError):
        g.set_choice(plan, 1, "stringTableIndex", 8)
    with pytest.raises(ValueError):
        g.set_interval(plan, 1, 0)


def test_genuine_application():
    """The operations on the gateway's own application (skips without the product file)."""
    gw = Gateway(product())
    assert g.object_count(gw.refs) == 250
    assert {g.key(f, n) for n in (1, 250) for f in g.FIELDS} <= gw.refs.keys()
    plan = gw.plan()
    for n in range(3):
        g.add(plan, 250, Variable(f"V{n}", var_type=2, index=10 + n, rw=3), "")
    g.set_knx_type(plan, 2, 14)
    gw.apply(plan)
    plan = gw.plan()
    g.delete(plan, 250, 1)
    gw.apply(plan)
    assert gw.active_com_objects() == {
        f"{gw.program.id}_O-1_R-10004",
        f"{gw.program.id}_O-2_R-10006",
    }
