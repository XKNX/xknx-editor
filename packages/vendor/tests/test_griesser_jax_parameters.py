import base64
import re
from collections import Counter

import pytest

from packages.vendor.tests.griesser_jax_support import (
    CLASSIC_DEVICE,
    CONFIG_FILE,
    DCA_DEVICE,
    SYNTHETIC_ID,
    application,
    com_object_refs,
    device_values,
    fixture,
    synthetic,
    synthetic_xml,
)
from xknxeditor.vendor.griesser.jax import (
    CAPABILITIES,
    GroupObjectSlot,
    SectorLayout,
    StorageVersion,
    capabilities,
    capabilities_size,
    capabilities_value,
    capability_name,
    config_blob,
    config_hash,
    config_stream,
    configuration,
    dca_mode,
    group_object_slots,
    in_sync,
    is_jax,
    named_values,
    sector_layout,
    sector_values,
)

# The 9-channel applications of both versions and the 3-channel one of the first.
NINE = SectorLayout(559, 6148, 2240)
NINE_FIRST = SectorLayout(396, 6148, 1588)
THREE_FIRST = SectorLayout(132, 4100, 532)


@pytest.mark.parametrize(
    ("layout", "sector_clusters", "raw_clusters", "raw_start", "max_size"),
    [
        (NINE, 34, 61, 0, 5889),
        (NINE_FIRST, 24, 71, 12, 5889),
        (THREE_FIRST, 8, 55, 44, 3905),
        (SectorLayout(48, 0, 0), 3, 0, 0, 185),
    ],
)
def test_the_layout_of_the_clusters(
    layout: SectorLayout,
    sector_clusters: int,
    raw_clusters: int,
    raw_start: int,
    max_size: int,
):
    assert layout.sector_clusters == sector_clusters
    assert layout.raw_clusters == raw_clusters
    assert layout.raw_start == raw_start
    assert layout.max_config_size == max_size
    if layout.code_segment_size:
        # The clusters fill the segment after its first word, the skipped one included.
        assert (sector_clusters + 1 + raw_clusters) * 64 + 4 == layout.code_segment_size


@pytest.mark.parametrize("layout", [NINE, NINE_FIRST, THREE_FIRST])
@pytest.mark.parametrize("size", [0, 61, 62, 2305, "max"])
def test_a_blob_comes_back_from_its_clusters(layout: SectorLayout, size: int | str):
    length = layout.max_config_size if size == "max" else int(size)
    blob = bytes((i * 7 + 3) % 256 for i in range(length))
    values = sector_values(blob, layout)
    assert config_blob(values, layout) == blob
    assert config_stream(values, layout) == b"\x10" + blob


def test_only_the_covered_sectors_are_written():
    # One cluster: its 16 sectors, nothing raw, the other sectors keep their values.
    values = sector_values(b"\x01\x02", NINE)
    assert set(values) == {f"Sector{i}" for i in range(16)}
    assert values["Sector0"] == str(int.from_bytes(b"\x0c\x00\x10\x01", "little"))
    assert values["Sector1"] == str(int.from_bytes(b"\x02\x00\x00\x00", "little"))
    stale = {f"Sector{i}": "4294967295" for i in range(NINE.sector_count)}
    assert config_blob(stale | values, NINE) == b"\x01\x02"


def test_the_raw_parameter_starts_after_its_unused_bytes():
    # The first raw cluster is numbered one past the sector clusters.
    blob = bytes(NINE_FIRST.sector_clusters * 62)
    values = sector_values(blob, NINE_FIRST)
    last = NINE_FIRST.sector_clusters * 16 - 16
    assert int(values[f"Sector{last}"]) & 0xFFFF == (62 << 2 | 0) | 25 << 8
    raw = base64.b64decode(values["RawDataSectors"])
    assert raw[:12] == bytes(12) and len(raw) == 12 + 64
    assert raw[12:14] == bytes([1 << 2, 0]) and raw[14] == 0


def test_a_blob_too_long_for_the_device_is_refused():
    with pytest.raises(ValueError, match="at most 185"):
        sector_values(bytes(186), SectorLayout(48, 0, 0))
    assert config_blob(
        sector_values(bytes(185), SectorLayout(48, 0, 0)), SectorLayout(48, 0, 0)
    ) == bytes(185)


def test_parameters_without_a_blob():
    assert config_blob({}, NINE) is None
    assert config_stream({}, NINE) == b""


def _cluster(length: int, following: int, data: bytes = b"") -> bytes:
    header = bytes([length << 2 | following >> 8, following & 0xFF])
    return (header + data).ljust(64, b"\0")


def _sectors(*clusters: bytes) -> dict[str, str]:
    words = b"".join(clusters)
    return {
        f"Sector{i}": str(int.from_bytes(words[4 * i : 4 * i + 4], "little"))
        for i in range(len(words) // 4)
    }


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (_sectors(_cluster(1, 0, b"\x20")), "not a record"),
        (_sectors(_cluster(1, 1, b"\x10"), _cluster(1, 0)), None),
        (_sectors(_cluster(1, 1, b"\x10"), _cluster(0, 1)), "returns to cluster 1"),
        (_sectors(_cluster(1, 34, b"\x10")), "never used"),
        (_sectors(_cluster(1, 97, b"\x10")), "beyond"),
        (_sectors(_cluster(63, 0, b"\x10")), "claims 63 bytes"),
        ({"Sector0": "4294967296"}, "out of range"),
        ({"Sector0": "x"}, "not a number"),
        ({"RawDataSectors": "!!"}, "not base64"),
    ],
)
def test_broken_chains_are_refused(values: dict[str, str], message: str | None):
    if message is None:
        assert config_blob(values, NINE) == b"\0"
        return
    with pytest.raises(ValueError, match=message):
        config_blob(values, NINE)


def test_the_hash_of_a_blob():
    blob = b"configuration"
    version = StorageVersion(
        id=1,
        version=10,
        dca_version=None,
        dca_config_version=None,
        config_app="DCA",
        dca_config_hash=config_hash(blob),
    )
    assert in_sync(version, blob)
    assert not in_sync(version, blob + b"!")
    assert not in_sync(version, None)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), (" 1 ", True), ("0", False), ("2", False), (None, False)],
)
def test_the_mode(value: str | None, expected: bool):
    assert dca_mode({} if value is None else {"FormatType": value}) is expected


def test_capabilities_are_bits_from_the_most_significant_one():
    data = base64.b64encode(bytes([0x80, 0x01, 0x40])).decode()
    assert capabilities({"PID_CapabilitiesRequested": data}) == (0, 15, 17)
    assert capabilities({}) == ()
    assert capability_name(0) == "CHFA_CH_CHANNEL_0v0"
    assert capability_name(len(CAPABILITIES) - 1) == "O_CHST_RGBKNX_0v1"
    assert capability_name(len(CAPABILITIES)) == f"#{len(CAPABILITIES)}"
    assert len(CAPABILITIES) == 98


@pytest.mark.parametrize(
    ("indices", "data"),
    [
        ([], b""),
        ([0], b"\x80"),
        ([7, 8], b"\x01\x80"),
        ([15, 0, 15], b"\x80\x01"),
        ([len(CAPABILITIES) - 1], bytes(12) + b"\x40"),
    ],
)
def test_capabilities_back_to_their_value(indices: list[int], data: bytes):
    value = capabilities_value(indices)
    assert base64.b64decode(value) == data
    assert capabilities({"PID_CapabilitiesRequested": value}) == tuple(
        sorted(set(indices))
    )


def test_a_negative_capability_is_refused():
    with pytest.raises(ValueError, match="No capability -1"):
        capabilities_value([-1, 3])


def test_capabilities_fit_into_their_parameter():
    size = capabilities_size(synthetic())
    assert size == capabilities_size(application()) == 100
    assert len(base64.b64decode(capabilities_value([3, 799], size))) == 100
    with pytest.raises(ValueError, match="No capability 800"):
        capabilities_value([3, 800], size)
    # Without the parameter's size, only the bits of known modules.
    last = len(CAPABILITIES) - 1
    assert capabilities_value([last]) == capabilities_value([last], size)
    with pytest.raises(ValueError, match=f"No capability {last + 1}"):
        capabilities_value([last + 1])


def test_capabilities_that_are_not_base64_are_refused():
    with pytest.raises(ValueError, match="PID_CapabilitiesRequested is not base64"):
        capabilities({"PID_CapabilitiesRequested": "not base64!"})


def test_the_active_group_objects():
    values = {
        # Of the device: no channel bits.
        "GO0002_0": "1",
        "GO0002_1": "Alarm",
        "GO0002_2": "On / Off",
        "GO0002_3": "1",
        # Probed, not active.
        "GO0003_0": "24",
        # Channels 1, 3 and 9, numbered differently.
        "GO0004_0": "8",
        "GO0004_3": "1",
        "GO0004_4": "40",
        "GO0004_5": "5",
        "GO0004_6": "0",
        "GO0004_7": "4",
        "Sector1": "1",
    }
    assert group_object_slots(values) == (
        GroupObjectSlot(
            number=2, bit_size=1, name="Alarm", function="On / Off", channels=()
        ),
        GroupObjectSlot(
            number=40, bit_size=8, name="", function="", channels=(1, 3, 9)
        ),
    )
    with pytest.raises(ValueError, match="GO0002_0 is not a number"):
        group_object_slots(values | {"GO0002_0": "x"})


def test_the_applications():
    assert is_jax("M-00EE_A-7009-21-6483")
    assert is_jax("M-00EE_A-7001-11-0000")
    assert not is_jax("M-00EE_A-6109-21-8E60")
    assert not is_jax(None)


def test_the_layout_and_the_values_of_an_application():
    app = synthetic()
    layout = sector_layout(app)
    assert layout == SectorLayout(63, 2052, 256)
    assert (layout.sector_clusters, layout.raw_clusters, layout.raw_start) == (3, 28, 0)
    values = {
        f"{SYNTHETIC_ID}_P-1_R-0": "1",
        f"{SYNTHETIC_ID}_UP-1_R-0": "5",
        f"{SYNTHETIC_ID}_P-2_R-0": "AA==",
        "M-00EE_A-7001-21-0000_P-99_R-0": "7",
    }
    assert named_values(app, values) == {
        "FormatType": "1",
        "Sector0": "5",
        "RawDataSectors": "AA==",
    }


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        (synthetic_xml(sectors=0), "has no Sector parameters"),
        (synthetic_xml(raw=False), "has no RawDataSectors parameter"),
        (synthetic_xml(raw_segment="RS-09-00000"), "has no code segment"),
    ],
)
def test_an_application_without_the_clusters(xml: bytes, message: str):
    with pytest.raises(ValueError, match=message):
        sector_layout(synthetic(xml))


def test_the_layout_of_the_product_s_application():
    assert sector_layout(application()) == NINE


def test_the_project_s_device_in_the_app_s_mode():
    app = application()
    layout = sector_layout(app)
    values = named_values(app, device_values(DCA_DEVICE))
    assert dca_mode(values)
    assert len(base64.b64decode(values["RawDataSectors"])) == 256
    blob = config_blob(values, layout)
    assert blob is not None and len(blob) == 2305
    assert base64.b64encode(config_hash(blob)) == b"AEJiPR8HGxGpPzG1rZMV6w=="
    assert in_sync(configuration(fixture(CONFIG_FILE)).version, blob)
    # Writing the blob again gives the parameters the app wrote: the 34 sector clusters
    # and the four raw ones, the sectors after them untouched.
    written = sector_values(blob, layout)
    assert set(written) == {f"Sector{i}" for i in range(544)} | {"RawDataSectors"}
    assert all(values.get(k, "0") == v for k, v in written.items())
    assert (
        capabilities_value(capabilities(values)) == values["PID_CapabilitiesRequested"]
    )
    caps = base64.b64decode(values["PID_CapabilitiesRequested"])
    assert caps.hex() == "aca0483780809000800c000a"
    found = capabilities(values)
    assert found[:4] == (0, 2, 4, 5)
    assert [capability_name(i) for i in found[-2:]] == ["O_CHST_3v0", "LOG_0v0"]


def _number(ref_id: str) -> int:
    found = re.match(r"O-(\d+)_", ref_id)
    assert found is not None
    return int(found[1])


def test_the_project_s_group_objects():
    app = application()
    slots = group_object_slots(named_values(app, device_values(DCA_DEVICE)))
    assert len(slots) == 96
    refs = {_number(r["RefId"]): r for r in com_object_refs(DCA_DEVICE)}
    assert set(refs) == {s.number for s in slots}
    for slot in slots:
        assert refs[slot.number]["Text"] == slot.name
        assert refs[slot.number]["FunctionText"] == slot.function
        if len(slot.channels) == 1:
            assert refs[slot.number]["ChannelId"] == f"CH-CH{slot.channels[0]}"
    assert Counter(s.bit_size for s in slots) == {1: 84, 24: 10, 8: 2}
    # The same objects as the configuration's sensors and outputs, besides object 1.
    groups = configuration(fixture(CONFIG_FILE)).group_objects()
    assert set(groups) - {1} == {s.number for s in slots}


def test_the_project_s_device_never_opened_in_the_app():
    app = application()
    values = named_values(app, device_values(CLASSIC_DEVICE))
    assert not dca_mode(values)
    assert config_blob(values, sector_layout(app)) is None
    assert capabilities(values) == ()
    assert group_object_slots(values) == ()
