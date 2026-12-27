"""Which Siemens Generic Plug-in description belongs to which catalog application."""

from __future__ import annotations

import pytest

from xknxeditor.app.plugin_providers.siemens_generic import describes_application


@pytest.mark.parametrize(
    ("application", "description"),
    [
        ("M-0001_A-9837-11-449E", "id-0001_9837_11"),
        # The plug-in's own spellings of the name.
        ("M-0001_A-9837-11-449E", "0001983711"),
        ("m-0001_a-9837-11-449e", "ID-0001_9837_11"),
        # An OEM's application with the description renamed to the OEM ...
        ("M-0083_A-9822-02-DAD4-O0001", "id-0083_9822_02"),
        # ... or left as the original manufacturer's, as in products converted from old
        # product databases.
        ("M-00A7_A-9823-02-A36E-O0001", "id-0001_9823_02"),
        ("M-014F_A-9820-03-F481-O0001", "id-0001_9820_03"),
    ],
)
def test_description_of_the_application(application: str, description: str) -> None:
    assert describes_application(application, description)


@pytest.mark.parametrize(
    ("application", "description"),
    [
        # Another number, version or manufacturer.
        ("M-0001_A-9837-11-449E", "id-0001_9837_12"),
        ("M-0001_A-9837-11-449E", "id-0001_9838_11"),
        ("M-0001_A-9837-11-449E", "id-0083_9837_11"),
        # The original manufacturer only counts for an OEM's application.
        ("M-00A7_A-9823-02-A36E", "id-0001_9823_02"),
        ("M-00A7_A-9823-02-A36E-O0001", "id-0083_9823_02"),
        ("M-00A7_A-9823-02-A36E-O0001", "id-0001_9823_03"),
        # Not an application id.
        ("M-0001_H-9837-11", "id-0001_9837_11"),
        ("", "id-0001_9837_11"),
    ],
)
def test_description_of_another_application(application: str, description: str) -> None:
    assert not describes_application(application, description)
