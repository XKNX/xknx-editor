"""The comparison's read of a Generic Plug-in device's parameter memory, on a stub device.

The application and the description are the small, made-up documents of the vendor tests: no
manufacturer product data is used.
"""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from packages.vendor.tests.siemens_generic_download_support import (
    DESCRIPTION_ID,
    application_xml,
    description_xml,
)
from xknxeditor.app.plugin_providers.siemens_generic import PROVIDER, sources
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.siemens_generic.configuration import default_config


def _device(version: tuple[int, int, int], **description: str) -> Any:
    app = parse_application_xml(application_xml(version), "M-0001")[0]
    xml = description_xml(**description)
    device = SimpleNamespace(
        app=app,
        plugin_baggage=lambda ref: xml if ref == DESCRIPTION_ID else None,
        binary_data=[],
        order_number="",
        native_error="",
    )
    blob = default_config(sources(cast(Any, device)).description)
    device.binary_data = [SimpleNamespace(name="BLOB_STRING", data=blob)]
    return device


@pytest.mark.parametrize(
    ("version", "segment", "expected"),
    [
        # The parameter memory at its addresses.
        ((2, 0, 37), None, (0x5000, 25, None)),
        # A plug-in of version 1 stores an image of the whole address space, but the device
        # is read from the memory base on all the same.
        ((1, 2, 16), None, (0x5000, 25, None)),
        # Relative to the application's segment (object 4).
        (
            (2, 0, 36),
            '<CodeSegment Id="s" Address="0x1000" AllocLength="8192"'
            ' UseRelDownloadSubThisOffset="0"/>',
            (0x1000, 25, 4),
        ),
    ],
)
def test_the_memory_read_follows_the_plug_in_s_download(version, segment, expected):
    device = _device(version, **({"segment": segment} if segment else {}))
    assert sources(device).description.plugin_version == version
    request = OperationsService._generic_memory_request(cast(Any, None), device)
    assert (request.address, request.size, request.object_index) == expected


def _oem_device(described: str) -> Any:
    """A device of an OEM's application (its own manufacturer, "-O" with the original's)
    whose description names the application ``described``."""
    application = (
        application_xml((2, 0, 36))
        .replace(b"M-0001_A-9821-01-0000", b"M-000B_A-9821-01-0000-O0001")
        .replace(b'RefId="M-0001"', b'RefId="M-000B"')
    )
    app = parse_application_xml(application, "M-000B")[0]
    xml = description_xml().replace(b'Id="id-0001_9821_01"', described.encode())
    return SimpleNamespace(
        app=app, plugin_baggage=lambda ref: xml if ref == DESCRIPTION_ID else None
    )


def test_an_oem_application_is_described_as_the_oem_s_own():
    found = sources(_oem_device('Id="id-000B_9821_01"'))
    assert found.description.id == "id-000B_9821_01"
    assert found.description.plugin_version == (2, 0, 36)
    # The description left as the original manufacturer's (products converted from old
    # product databases): the plug-in takes the file by the OEM's name and never compares
    # the name inside, so it is the application's too.
    found = sources(_oem_device('Id="id-0001_9821_01"'))
    assert found.description.id == "id-0001_9821_01"
    # A third manufacturer's is another application's.
    with pytest.raises(ValueError, match="another catalog application"):
        sources(_oem_device('Id="id-0083_9821_01"'))


@pytest.mark.parametrize(
    ("said", "dpt"),
    [
        ("", "DPST-5-1"),
        (' DatapointType=""', ""),
        (' DatapointType="DPST-1-1"', "DPST-1-1"),
    ],
)
def test_an_object_has_the_type_of_its_reference_also_when_that_is_empty(said, dpt):
    """The catalog's application gives the types; an empty one of a reference is none."""
    ref, base = b"M-0001_A-9821-01-0000_O-0_R-1", b'Priority="Low"/>'
    parameter = b"M-0001_A-9821-01-0000_P-1"
    application = (
        application_xml()
        .replace(base, b'Priority="Low" DatapointType="DPST-5-1"/>')
        .replace(
            b'<ComObjectRef Id="%s"' % ref,
            b'<ComObjectRef Id="%s"%s' % (ref, said.encode()),
        )
        .replace(
            b"</Static></ApplicationProgram>",
            b'</Static><Dynamic><ChannelIndependentBlock><choose ParamRefId="%s_R-1">'
            b'<when test="1"><ComObjectRefRef RefId="%s"/></when></choose>'
            b"</ChannelIndependentBlock></Dynamic></ApplicationProgram>"
            % (parameter, ref),
        )
    )
    device = _device((2, 0, 36))
    device.app = parse_application_xml(application, "M-0001")[0]
    blob = device.binary_data[0].data
    assert [o.dpt for o in PROVIDER.decode(device, blob).objects] == [dpt]
