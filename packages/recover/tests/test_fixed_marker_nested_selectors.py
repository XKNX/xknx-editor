"""Selectors the device keeps no copy of, nested in each other, told by a hidden marker the
product fixes per branch of the innermost one only.

A push-button extension (``on``) shows its type (``kind``), the type shows the mode of a rocker
(``mode``); each branch of the innermost has a reference of a hidden setting the device stores,
with its own fixed value. The outer selectors' own branches have no marker that fits: only the
markers behind the selectors they show tell their values. So the marker the memory holds names
the branch of the outermost selector, and with it the selectors it shows, one after another.
"""

from __future__ import annotations

from typing import Any

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover import parameters
from xknxeditor.recover.parameters import (
    RecoveredParameters,
    RecoveryEffort,
    recover_parameters,
)

_APP = "M-00FA_A-0D02-01-0000"
_SEGMENT = f"{_APP}_AS-0000"
_ON = f"{_APP}_P-1_R-1"
_KIND = f"{_APP}_P-3_R-3"
_MODE = f"{_APP}_P-4_R-4"
_LEVEL = f"{_APP}_P-5_R-5"

_XML = f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{_APP}" ApplicationNumber="13" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Nested markers"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="2"><Data>AAA=</Data></AbsoluteSegment></Code>
<ParameterTypes>
<ParameterType Id="{_APP}_PT-OnOff" Name="OnOff"><TypeRestriction Base="Value" SizeInBit="8">
<Enumeration Text="Off" Value="0" Id="{_APP}_PT-OnOff_EN-0" />
<Enumeration Text="On" Value="1" Id="{_APP}_PT-OnOff_EN-1" />
</TypeRestriction></ParameterType>
<ParameterType Id="{_APP}_PT-N" Name="N"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
</ParameterTypes>
<Parameters>
<Parameter Id="{_APP}_P-1" Name="On" ParameterType="{_APP}_PT-OnOff" Text="Extension" Value="0" />
<Parameter Id="{_APP}_P-2" Name="Marker" ParameterType="{_APP}_PT-N" Text="" Access="None" Value="0">
<Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" /></Parameter>
<Parameter Id="{_APP}_P-3" Name="Kind" ParameterType="{_APP}_PT-OnOff" Text="Kind" Value="0" />
<Parameter Id="{_APP}_P-4" Name="Mode" ParameterType="{_APP}_PT-OnOff" Text="Mode" Value="0" />
<Parameter Id="{_APP}_P-5" Name="Level" ParameterType="{_APP}_PT-N" Text="Level" Value="0">
<Memory CodeSegment="{_SEGMENT}" Offset="1" BitOffset="0" /></Parameter>
</Parameters>
<ParameterRefs>
<ParameterRef Id="{_ON}" RefId="{_APP}_P-1" />
<ParameterRef Id="{_APP}_P-2_R-20" RefId="{_APP}_P-2" Value="0" />
<ParameterRef Id="{_APP}_P-2_R-21" RefId="{_APP}_P-2" Value="5" />
<ParameterRef Id="{_APP}_P-2_R-22" RefId="{_APP}_P-2" Value="7" />
<ParameterRef Id="{_APP}_P-2_R-23" RefId="{_APP}_P-2" Value="6" />
<ParameterRef Id="{_KIND}" RefId="{_APP}_P-3" />
<ParameterRef Id="{_MODE}" RefId="{_APP}_P-4" />
<ParameterRef Id="{_LEVEL}" RefId="{_APP}_P-5" />
</ParameterRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="Channel">
<ParameterRefRef RefId="{_ON}" />
<choose ParamRefId="{_ON}">
<when test="0"><ParameterRefRef RefId="{_APP}_P-2_R-20" /></when>
<when test="1"><ParameterRefRef RefId="{_KIND}" />
<choose ParamRefId="{_KIND}">
<when test="0"><ParameterRefRef RefId="{_APP}_P-2_R-21" /></when>
<when test="1"><ParameterRefRef RefId="{_MODE}" />
<choose ParamRefId="{_MODE}">
<when test="0"><ParameterRefRef RefId="{_APP}_P-2_R-22" /></when>
<when test="1"><ParameterRefRef RefId="{_APP}_P-2_R-23" /><ParameterRefRef RefId="{_LEVEL}" /></when>
</choose></when>
</choose></when>
</choose>
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""


def _application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _device(application: Application, *values: tuple[str, str]) -> dict[str, bytes]:
    """The memory of a device configured with ``values`` (ref id, value), set in order."""
    ui = application.dynamic_ui()
    assert ui is not None
    for ref_id, value in values:
        ui.set_parameter_ref(ref_id, value)
    return ui.encode_to_memory()


def test_the_marker_names_the_outer_selectors_too() -> None:
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    values, _unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, {}, fixed={}
    )
    ui = application.dynamic_ui()
    assert ui is not None
    fixed = parameters._fixed_values(application, ui)  # pyright: ignore[reportPrivateUsage]
    named = parameters._infer_from_fixed(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, values, set(), {}, fixed
    )
    assert named == {_ON: "1", _KIND: "1", _MODE: "1"}


def test_a_marker_its_own_branch_holds_is_named_alone() -> None:
    # The type's own branch holds the marker: no selector further in is needed.
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "0"))
    values, _unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, {}, fixed={}
    )
    ui = application.dynamic_ui()
    assert ui is not None
    fixed = parameters._fixed_values(application, ui)  # pyright: ignore[reportPrivateUsage]
    named = parameters._infer_from_fixed(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, values, set(), {}, fixed
    )
    assert named == {_ON: "1"}


def test_no_branch_holds_the_marker() -> None:
    # A value no marker has: nothing is named.
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    segments[_SEGMENT] = bytes((9,)) + segments[_SEGMENT][1:]
    values, _unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, {}, fixed={}
    )
    ui = application.dynamic_ui()
    assert ui is not None
    fixed = parameters._fixed_values(application, ui)  # pyright: ignore[reportPrivateUsage]
    assert (
        parameters._infer_from_fixed(  # pyright: ignore[reportPrivateUsage]
            application, segments, None, None, values, set(), {}, fixed
        )
        == {}
    )


@pytest.mark.parametrize("effort", [RecoveryEffort.FAST, RecoveryEffort.MEDIUM])
def test_the_search_reads_the_nested_selectors_back(effort: RecoveryEffort) -> None:
    application = _application()
    segments = _device(
        application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"), (_LEVEL, "42")
    )
    recovered = recover_parameters(application, segments, effort=effort)
    assert recovered.complete
    assert recovered.values[_ON] == "1"
    assert recovered.values[_KIND] == "1"
    assert recovered.values[_MODE] == "1"
    assert recovered.values[_LEVEL] == "42"


def _named_in_a_correction(
    application: Application, *values: tuple[str, str]
) -> dict[str, str]:
    """What :func:`parameters._infer_from_fixed` names for a device configured with ``values``
    in the inference behind a correction of a search."""
    segments = _device(application, *values)
    decoded, _unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, segments, None, None, {}, fixed={}
    )
    ui = application.dynamic_ui()
    assert ui is not None
    fixed = parameters._fixed_values(application, ui)  # pyright: ignore[reportPrivateUsage]
    parameters._SEARCH.nested = False  # pyright: ignore[reportPrivateUsage]
    try:
        return parameters._infer_from_fixed(  # pyright: ignore[reportPrivateUsage]
            application, segments, None, None, decoded, set(), {}, fixed
        )
    finally:
        parameters._SEARCH.nested = None  # pyright: ignore[reportPrivateUsage]


def test_a_correction_does_not_look_further_out() -> None:
    # The markers sit behind selectors the device keeps no copy of: outside a search they
    # name the outer selectors (see above), in a correction nothing.
    application = _application()
    assert (
        _named_in_a_correction(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
        == {}
    )
    assert _named_in_a_correction(application, (_ON, "1"), (_KIND, "0")) == {}


@pytest.mark.parametrize("effort", [RecoveryEffort.FAST, RecoveryEffort.MEDIUM])
def test_the_search_starts_from_the_selectors_further_out(
    monkeypatch: pytest.MonkeyPatch, effort: RecoveryEffort
) -> None:
    # The inference the search starts from names the outer selectors; the corrections after
    # it do not look further out, and the search runs once.
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    refine = parameters._refine  # pyright: ignore[reportPrivateUsage]
    starts: list[tuple[dict[str, str], object]] = []

    def recorded(*args: Any, **kwargs: Any) -> RecoveredParameters:
        starts.append((dict(args[7]), parameters._SEARCH.nested))  # pyright: ignore[reportPrivateUsage]
        return refine(*args, **kwargs)

    monkeypatch.setattr(parameters, "_refine", recorded)
    recovered = recover_parameters(application, segments, effort=effort)
    assert recovered.complete
    assert len(starts) == 1
    values, looking = starts[0]
    assert (values[_ON], values[_KIND], values[_MODE]) == ("1", "1", "1")
    assert looking is False
    assert getattr(parameters._SEARCH, "nested", None) is None  # pyright: ignore[reportPrivateUsage]


def test_a_search_cancelled_at_once_ends_with_the_values_read() -> None:
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    recovered = recover_parameters(application, segments, cancel=lambda: True)
    assert recovered.limited
    assert _ON not in recovered.values
    assert getattr(parameters._SEARCH, "nested", None) is None  # pyright: ignore[reportPrivateUsage]


def _unread(
    application: Application,
    segments: dict[str, bytes],
    values: dict[str, str],
    read: dict[str, tuple[str | None, str]],
) -> dict[str, str]:
    """The values :func:`parameters._unread_hidden` leaves of a result with ``values``, when the
    inference the search started from took ``read`` (setting -> value before, value taken)."""
    parameters._SEARCH.read_further = read  # pyright: ignore[reportPrivateUsage]
    try:
        result = parameters._unread_hidden(  # pyright: ignore[reportPrivateUsage]
            application,
            segments,
            None,
            None,
            set(),
            {},
            RecoveredParameters(values=values, unknown=[]),
            None,
        )
    finally:
        parameters._SEARCH.read_further = None  # pyright: ignore[reportPrivateUsage]
    return result.values


def test_a_value_read_further_out_that_the_result_hides_goes_back() -> None:
    # The extension is off in the result: the mode taken from a marker is hidden, and it
    # keeps what it had before (here no value); the value of the extension stays.
    application = _application()
    segments = _device(application)
    values = {_ON: "0", _KIND: "1", _MODE: "1"}
    read: dict[str, tuple[str | None, str]] = {_KIND: ("0", "1"), _MODE: (None, "1")}
    assert _unread(application, segments, values, read) == {_ON: "0", _KIND: "0"}


def test_a_value_read_further_out_stays_where_it_is_shown_or_changed() -> None:
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    shown = {_ON: "1", _KIND: "1", _MODE: "1"}
    read: dict[str, tuple[str | None, str]] = {
        _ON: (None, "1"),
        _KIND: (None, "1"),
        _MODE: (None, "1"),
    }
    assert _unread(application, segments, shown, read) == shown
    # Hidden, but the search changed it after the reading: no value of the reading.
    hidden = {_ON: "0", _MODE: "0"}
    assert _unread(application, _device(application), hidden, read) == hidden


def _start_inference(
    application: Application, segments: dict[str, bytes]
) -> tuple[dict[str, str], dict[str, tuple[str | None, str]], object]:
    """What the inference a search starts from takes, what it read further out and whether it
    still looks further out at its end."""
    ui = application.dynamic_ui()
    assert ui is not None
    fixed = parameters._fixed_values(application, ui)  # pyright: ignore[reportPrivateUsage]
    read: dict[str, tuple[str | None, str]] = {}
    parameters._SEARCH.nested, parameters._SEARCH.read_further = True, read  # pyright: ignore[reportPrivateUsage]
    try:
        _values, _unknown, inferred = parameters._infer_all(  # pyright: ignore[reportPrivateUsage]
            application, segments, None, None, set(), {}, fixed, {}, set()
        )
        return inferred, read, parameters._SEARCH.nested  # pyright: ignore[reportPrivateUsage]
    finally:
        parameters._SEARCH.nested, parameters._SEARCH.read_further = None, None  # pyright: ignore[reportPrivateUsage]


def test_a_value_read_further_out_is_kept_where_the_device_fits_it() -> None:
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    inferred, read, looking = _start_inference(application, segments)
    assert (inferred[_ON], inferred[_KIND], inferred[_MODE]) == ("1", "1", "1")
    assert _ON in read
    assert looking is True


def test_a_value_read_further_out_that_fits_worse_is_taken_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The markers can fit a branch by chance where other settings are stored: a reading the
    # device fits worse once decoded is taken back, and the inference looks no further out.
    application = _application()
    segments = _device(application, (_ON, "1"), (_KIND, "1"), (_MODE, "1"))
    fits = iter([(0, 1, 0, 0), (0, 2, 0, 0)])
    monkeypatch.setattr(parameters, "_fit", lambda *_args: next(fits))  # pyright: ignore[reportUnknownLambdaType]
    inferred, read, looking = _start_inference(application, segments)
    assert read == {}
    assert looking is False
    assert inferred.get(_MODE) != "1"
