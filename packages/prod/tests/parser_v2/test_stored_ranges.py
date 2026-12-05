"""Calculations over values read from a device whose settings have more values than are tried
one by one: the settings are found from the RL transformation's value brought into their range,
and by halving the range."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2 import calculation
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

APP = "M-00FA_A-0003-01-0000"
TIME, TIME_VALUE = f"{APP}_P-1_R-1", f"{APP}_P-2_R-2"
DELAY, DELAY_VALUE, DELAY_LEFT = f"{APP}_P-3_R-3", f"{APP}_P-4_R-4", f"{APP}_P-5_R-5"
PAUSE, PAUSE_VALUE = f"{APP}_P-6_R-6", f"{APP}_P-7_R-7"
RATIO, POWER_UP = f"{APP}_P-8_R-8", f"{APP}_P-9_R-9"
UP, DOWN, ADJUST = f"{APP}_P-10_R-10", f"{APP}_P-11_R-11", f"{APP}_P-12_R-12"
MINUTES, SECONDS, TOTAL = f"{APP}_P-13_R-13", f"{APP}_P-14_R-14", f"{APP}_P-15_R-15"
LABEL = f"{APP}_P-16_R-16"
LABEL_VALUES = [f"{APP}_P-{n}_R-{n}" for n in range(17, 21)]
FIXED = f"{APP}_P-21_R-21"
SMALL, LARGE, SHARED = f"{APP}_P-22_R-22", f"{APP}_P-23_R-23", f"{APP}_P-24_R-24"


def _ref(n: int) -> str:
    return f'<ParameterRef Id="{APP}_P-{n}_R-{n}" RefId="{APP}_P-{n}" />'


XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="3" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Ranges"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <ParameterTypes>
          <ParameterType Id="{APP}_PT-Word" Name="Word">
            <TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="65535" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Time" Name="Time">
            <TypeTime SizeInBit="32" Unit="Milliseconds" minInclusive="1000" maxInclusive="3600000" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Delay" Name="Delay">
            <TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="3000" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Step" Name="Step">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Minutes" Name="Minutes">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="60" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Seconds" Name="Seconds">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="59" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Label" Name="Label">
            <TypeText SizeInBit="64" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Dword" Name="Dword">
            <TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Long" Name="Long">
            <TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="1000000" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Ratio" Name="Ratio">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" />
          </ParameterType>
          <ParameterType Id="{APP}_PT-Pause" Name="Pause">
            <TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="990" Increment="10" />
          </ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{APP}_P-1" Name="Time" ParameterType="{APP}_PT-Time" Text="Time" Value="60000" />
          <Parameter Id="{APP}_P-2" Name="TimeValue" ParameterType="{APP}_PT-Word" Text="" Access="None" Value="0" />
          <Parameter Id="{APP}_P-3" Name="Delay" ParameterType="{APP}_PT-Delay" Text="Delay" Value="10" />
          <Parameter Id="{APP}_P-4" Name="DelayValue" ParameterType="{APP}_PT-Word" Text="" Access="None" Value="10" />
          <Parameter Id="{APP}_P-5" Name="DelayLeft" ParameterType="{APP}_PT-Word" Text="" Access="None" Value="2995" />
          <Parameter Id="{APP}_P-6" Name="Pause" ParameterType="{APP}_PT-Pause" Text="Pause" Value="100" />
          <Parameter Id="{APP}_P-7" Name="PauseValue" ParameterType="{APP}_PT-Word" Text="" Access="None" Value="100" />
          <Parameter Id="{APP}_P-8" Name="Ratio" ParameterType="{APP}_PT-Ratio" Text="Ratio" Value="50" />
          <Parameter Id="{APP}_P-9" Name="PowerUp" ParameterType="{APP}_PT-Word" Text="Power Up Value" Value="127" />
          <Parameter Id="{APP}_P-10" Name="Up" ParameterType="{APP}_PT-Step" Text="Up" Value="3" />
          <Parameter Id="{APP}_P-11" Name="Down" ParameterType="{APP}_PT-Step" Text="Down" Value="3" />
          <Parameter Id="{APP}_P-12" Name="Adjust" ParameterType="{APP}_PT-Word" Text="" Access="None" Value="51" />
          <Parameter Id="{APP}_P-13" Name="Minutes" ParameterType="{APP}_PT-Minutes" Text="Minutes" Value="0" />
          <Parameter Id="{APP}_P-14" Name="Seconds" ParameterType="{APP}_PT-Seconds" Text="Seconds" Value="30" />
          <Parameter Id="{APP}_P-15" Name="Total" ParameterType="{APP}_PT-Long" Text="" Access="None" Value="30000" />
          <Parameter Id="{APP}_P-16" Name="Label" ParameterType="{APP}_PT-Label" Text="Label" Value="Channel" />
          <Parameter Id="{APP}_P-21" Name="Fixed" ParameterType="{APP}_PT-Step" Text="Fixed Time" Value="0" />
          <Parameter Id="{APP}_P-22" Name="Small" ParameterType="{APP}_PT-Step" Text="Small" Value="1" />
          <Parameter Id="{APP}_P-23" Name="Large" ParameterType="{APP}_PT-Ratio" Text="Large" Value="1" />
          <Parameter Id="{APP}_P-24" Name="Shared" ParameterType="{APP}_PT-Word" Text="" Access="None" Value="1" />
          <Parameter Id="{APP}_P-17" Name="LabelValue17" ParameterType="{APP}_PT-Dword" Text="" Access="None" Value="0" />
          <Parameter Id="{APP}_P-18" Name="LabelValue18" ParameterType="{APP}_PT-Dword" Text="" Access="None" Value="0" />
          <Parameter Id="{APP}_P-19" Name="LabelValue19" ParameterType="{APP}_PT-Dword" Text="" Access="None" Value="0" />
          <Parameter Id="{APP}_P-20" Name="LabelValue20" ParameterType="{APP}_PT-Dword" Text="" Access="None" Value="0" />
        </Parameters>
        <ParameterRefs>{"".join(_ref(n) for n in range(1, 25))}</ParameterRefs>
        <ParameterCalculations>
          <!-- A time kept as steps of a base doubled: the RL transformation computes a time past
               the longest one for the longest. -->
          <ParameterCalculation Id="{APP}_PC-1" Name="Time" Language="JavaScript">
            <RLTransformation>t = (tv &amp; 255) * 5 * Math.pow(2, tv &gt;&gt; 8);</RLTransformation>
            <LRTransformation>var i = 0; var f = t / 5;
while (f &gt; 127 &amp;&amp; i &lt; 24) {{ i++; f = t / (5 * Math.pow(2, i)); }}
tv = i * 256 + Math.round(f);</LRTransformation>
            <LParameters><ParameterRefRef RefId="{TIME}" AliasName="t" /></LParameters>
            <RParameters><ParameterRefRef RefId="{TIME_VALUE}" AliasName="tv" /></RParameters>
          </ParameterCalculation>
          <!-- No RL transformation: a copy, and what is left of the longest delay. -->
          <ParameterCalculation Id="{APP}_PC-2" Name="Delay" Language="JavaScript">
            <LRTransformation>dv = d; dl = 3000 - d;</LRTransformation>
            <LParameters><ParameterRefRef RefId="{DELAY}" AliasName="d" /></LParameters>
            <RParameters>
              <ParameterRefRef RefId="{DELAY_VALUE}" AliasName="dv" />
              <ParameterRefRef RefId="{DELAY_LEFT}" AliasName="dl" />
            </RParameters>
          </ParameterCalculation>
          <!-- The RL transformation computes no pause below 100. -->
          <ParameterCalculation Id="{APP}_PC-3" Name="Pause" Language="JavaScript">
            <RLTransformation>p = pv &lt; 100 ? 100 : pv;</RLTransformation>
            <LRTransformation>pv = p;</LRTransformation>
            <LParameters><ParameterRefRef RefId="{PAUSE}" AliasName="p" /></LParameters>
            <RParameters><ParameterRefRef RefId="{PAUSE_VALUE}" AliasName="pv" /></RParameters>
          </ParameterCalculation>
          <!-- A setting the user edits too, which no ratio gives every value of. -->
          <ParameterCalculation Id="{APP}_PC-4" Name="Ratio" Language="JavaScript">
            <RLTransformation>r = r;</RLTransformation>
            <LRTransformation>v = Math.floor(r / 100 * 255);</LRTransformation>
            <LParameters><ParameterRefRef RefId="{RATIO}" AliasName="r" /></LParameters>
            <RParameters><ParameterRefRef RefId="{POWER_UP}" AliasName="v" /></RParameters>
          </ParameterCalculation>
          <!-- Two steps in the low and the high four bits of one byte; no RL transformation. -->
          <ParameterCalculation Id="{APP}_PC-5" Name="Adjust" Language="JavaScript">
            <RLTransformation>u = u;</RLTransformation>
            <LRTransformation>a = u | (d * 16);</LRTransformation>
            <LParameters>
              <ParameterRefRef RefId="{UP}" AliasName="u" />
              <ParameterRefRef RefId="{DOWN}" AliasName="d" />
            </LParameters>
            <RParameters><ParameterRefRef RefId="{ADJUST}" AliasName="a" /></RParameters>
          </ParameterCalculation>
          <!-- Minutes and seconds in milliseconds; no RL transformation. -->
          <ParameterCalculation Id="{APP}_PC-6" Name="Total" Language="JavaScript">
            <RLTransformation>m = m;</RLTransformation>
            <LRTransformation>t = m * 60000 + s * 1000;</LRTransformation>
            <LParameters>
              <ParameterRefRef RefId="{MINUTES}" AliasName="m" />
              <ParameterRefRef RefId="{SECONDS}" AliasName="s" />
            </LParameters>
            <RParameters><ParameterRefRef RefId="{TOTAL}" AliasName="t" /></RParameters>
          </ParameterCalculation>
          <!-- A label as UTF-16 in four numbers of four bytes; no RL transformation. -->
          <ParameterCalculation Id="{APP}_PC-7" Name="Label" Language="JavaScript">
            <RLTransformation>//Not implemented</RLTransformation>
            <LRTransformation>var b = [];
for (var i = 0; i &lt; 8; i++) {{ var c = i &lt; t.length ? t.charCodeAt(i) : 0; b.push(c &amp; 255); b.push(c &gt;&gt; 8); }}
function n(k) {{ return ((b[k] &lt;&lt; 24) | (b[k + 1] &lt;&lt; 16) | (b[k + 2] &lt;&lt; 8) | b[k + 3]) &gt;&gt;&gt; 0; }}
v1 = n(0); v2 = n(4); v3 = n(8); v4 = n(12);</LRTransformation>
            <LParameters><ParameterRefRef RefId="{LABEL}" AliasName="t" /></LParameters>
            <RParameters>
              <ParameterRefRef RefId="{APP}_P-17_R-17" AliasName="v1" />
              <ParameterRefRef RefId="{APP}_P-18_R-18" AliasName="v2" />
              <ParameterRefRef RefId="{APP}_P-19_R-19" AliasName="v3" />
              <ParameterRefRef RefId="{APP}_P-20_R-20" AliasName="v4" />
            </RParameters>
          </ParameterCalculation>
          <!-- Two settings copied into one stored value (each in a mode of its own). -->
          <ParameterCalculation Id="{APP}_PC-8" Name="Small" Language="JavaScript">
            <RLTransformation>a = 1;</RLTransformation>
            <LRTransformation>v = a;</LRTransformation>
            <LParameters><ParameterRefRef RefId="{SMALL}" AliasName="a" /></LParameters>
            <RParameters><ParameterRefRef RefId="{SHARED}" AliasName="v" /></RParameters>
          </ParameterCalculation>
          <ParameterCalculation Id="{APP}_PC-9" Name="Large" Language="JavaScript">
            <RLTransformation>b = 1;</RLTransformation>
            <LRTransformation>v = b;</LRTransformation>
            <LParameters><ParameterRefRef RefId="{LARGE}" AliasName="b" /></LParameters>
            <RParameters><ParameterRefRef RefId="{SHARED}" AliasName="v" /></RParameters>
          </ParameterCalculation>
        </ParameterCalculations>
      </Static>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{APP}_PB-1" Text="Main">
            {"".join(f'<ParameterRefRef RefId="{APP}_P-{n}_R-{n}" />' for n in range(1, 25))}
            <choose ParamRefId="{FIXED}">
              <when test="1"><Assign TargetParamRefRef="{TOTAL}" Value="123" /></when>
            </choose>
          </ParameterBlock>
        </ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


@pytest.fixture
def ui(monkeypatch: pytest.MonkeyPatch) -> DynamicUI:
    monkeypatch.setattr(calculation, "_failures_logged", set())
    app = parse_application_xml(XML.encode(), "M-00FA")[0]
    dui = DynamicUI(app.program)
    dui.ui()
    return dui


def _read(ui: DynamicUI, values: dict[str, str], **kwargs: object) -> None:
    """Recalculate ``values`` as read from a device."""
    ui.apply_parameter_values(values)
    ui.recalculate(list(values), stored=True, **kwargs)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("stored", "time"),
    [
        # 13 doublings of 88 steps: 3604480 ms, past the longest time, which keeps the same.
        ("3416", "3600000"),
        # The RL transformation's own value gives the stored one back.
        ("2648", "450560"),
    ],
)
def test_the_value_computed_back_is_brought_into_the_range(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture, stored: str, time: str
) -> None:
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {TIME_VALUE: stored})
    assert ui.get_value(TIME) == time
    assert caplog.records == []


@pytest.mark.parametrize(
    ("values", "delay"),
    [
        # A copy: the value itself, found by halving the range.
        ({DELAY_VALUE: "256"}, "256"),
        # Falling with the delay.
        ({DELAY_LEFT: "1000"}, "2000"),
        ({DELAY_VALUE: "2999", DELAY_LEFT: "1"}, "2999"),
    ],
)
def test_a_setting_without_rl_transformation_is_found_by_halving(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture, values: dict[str, str], delay: str
) -> None:
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, values)
    assert ui.get_value(DELAY) == delay
    assert caplog.records == []


def test_the_values_of_a_range_with_an_increment_are_tried(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    # 100 pauses in steps of 10 (991 numbers): each is tried, the RL transformation gives 100.
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {PAUSE_VALUE: "0"})
    assert ui.get_value(PAUSE) == "0"
    assert caplog.records == []


def test_a_value_no_setting_gives_back_is_reported_or_collected(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    message = (
        f"parameter calculation {APP}_PC-2 gives no settings for the stored values "
        f"{DELAY_VALUE}=5000"
    )
    collected: list[calculation.Unmatched] = []
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {DELAY_VALUE: "5000"}, unmatched=collected)
    # Collected for whoever ran it to tell, when the values are those it returns.
    assert collected == [calculation.Unmatched(message, (DELAY_VALUE,))]
    assert caplog.records == []

    with caplog.at_level("WARNING", logger=calculation.__name__):
        calculation.report_unmatched(collected)
        calculation.report_unmatched(collected)
        _read(ui, {DELAY_VALUE: "6000"})
    assert [r.getMessage() for r in caplog.records] == [
        message,
        message.replace("5000", "6000"),
    ]


def test_a_value_the_user_edits_is_not_reported(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    # The user entered it: no ratio gives 157 (61 gives 155, 62 gives 158).
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {POWER_UP: "157"})
    assert ui.get_value(POWER_UP) == "157"
    assert caplog.records == []


def test_a_default_no_setting_gives_back_is_not_reported(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    # The delay left at its default: the product's default of the value left (2995) is not what
    # the default delay gives (3000 - 10), the device keeps it until the delay is edited.
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {DELAY_LEFT: "2995", DELAY_VALUE: "10"})
    assert ui.get_value(DELAY) == "10"
    assert caplog.records == []
    # Another value no delay gives along with the one copied is told.
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {DELAY_LEFT: "2996", DELAY_VALUE: "10"})
    assert [r.getMessage() for r in caplog.records] == [
        f"parameter calculation {APP}_PC-2 gives no settings for the stored values "
        f"{DELAY_LEFT}=2996"
    ]


@pytest.mark.parametrize(
    ("values", "settings"),
    [
        # Neither step alone comes nearer; the high one first, then the low one.
        ({ADJUST: "153"}, {UP: "9", DOWN: "9"}),
        # 3 | 16 is nearer 9 than any low step with the high one at 3: both are tried together.
        ({ADJUST: "9"}, {UP: "9", DOWN: "0"}),
        ({TOTAL: "125000"}, {MINUTES: "2", SECONDS: "5"}),
        ({TOTAL: "300000"}, {MINUTES: "5", SECONDS: "0"}),
        ({TOTAL: "999000"}, {MINUTES: "16", SECONDS: "39"}),
    ],
)
def test_settings_that_only_together_give_a_value_back_are_found(
    ui: DynamicUI,
    caplog: pytest.LogCaptureFixture,
    values: dict[str, str],
    settings: dict[str, str],
) -> None:
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, values)
    assert {ref: ui.get_value(ref) for ref in settings} == settings
    assert caplog.records == []


@pytest.mark.parametrize("label", ["Kitchen", "Bad", "Küche Nr", "Stair 2"])
def test_a_text_kept_as_numbers_is_found_from_them(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture, label: str
) -> None:
    # The numbers an edit of the label stores, read back without it.
    ui.edit_parameter(LABEL, label)
    stored = {ref: ui.get_value(ref) or "" for ref in LABEL_VALUES}
    ui.edit_parameter(LABEL, "Channel")
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, stored)
    assert ui.get_value(LABEL) == label
    assert caplog.records == []


def test_a_setting_is_not_moved_past_a_value_others_cannot_take_back(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    # With no seconds, two minutes (120 s) are nearer 95 s than one minute, but no seconds
    # take the time back: one minute is kept and the seconds are found.
    ui.apply_parameter_values({SECONDS: "0"})
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {TOTAL: "95000"})
    assert (ui.get_value(MINUTES), ui.get_value(SECONDS)) == ("1", "35")
    assert caplog.records == []


def test_a_value_an_assign_gives_is_not_matched(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    # The fixed time mode assigns a value no minutes and seconds give: it tells nothing of them.
    ui.edit_parameter(FIXED, "1")
    assert ui.get_value(TOTAL) == "123"
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {TOTAL: "123"})
    assert (ui.get_value(MINUTES), ui.get_value(SECONDS)) == ("0", "30")
    assert caplog.records == []


def test_a_value_another_calculation_gives_back_is_not_reported(
    ui: DynamicUI, caplog: pytest.LogCaptureFixture
) -> None:
    # No small setting (up to 9) gives 50; the large one copied into the same value does.
    with caplog.at_level("WARNING", logger=calculation.__name__):
        _read(ui, {SHARED: "50"})
    assert ui.get_value(LARGE) == "50"
    assert caplog.records == []
