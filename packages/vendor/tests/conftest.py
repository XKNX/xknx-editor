"""Shared by the tests of the vendor package."""

import importlib

import pytest


@pytest.fixture
def own_layouts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The layouts and plans of touch panels are kept per application id for the whole process, and
    the synthetic panels of other tests have some of the same ids."""
    # The package has a function of the module's name.
    layouts = importlib.import_module("xknxeditor.vendor.smarttouch.layout")
    monkeypatch.setattr(layouts, "_LAYOUTS", {})
    monkeypatch.setattr("xknxeditor.vendor.smarttouch.recover._PLANS", {})
