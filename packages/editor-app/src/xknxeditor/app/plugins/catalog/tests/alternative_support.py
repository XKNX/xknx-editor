from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import httpx
import pytest

from xknxeditor.app.plugins.catalog import alternative as alt


def index(data: bytes = b"product") -> dict:
    return {
        "schema": 1,
        "count": 2,
        "generatedAt": "2026-11-05T10:00:00+00:00",
        "entries": [
            {
                "id": "one",
                "manufacturer": "MDT",
                "manufacturerId": "0083",
                "name": "Dimmer",
                "orderNumbers": ["AKD-0401.02"],
                "fileName": "dimmer.knxprod",
                "fileType": "knxprod",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "updated": "2026-10-31",
                "download_url": "/api/download?path=dimmer.knxprod",
                "programs": [
                    {
                        "key": "M-0083_A-1234-03-ABCD",
                        "displayKey": "0083 1234 03 [0701]",
                        "name": "Dimming 4-fold",
                        "manufacturer": "MDT",
                        "manufacturerId": "0083",
                        "applicationNumber": "1234",
                        "version": "03",
                        "maskVersion": "0701",
                        "orderNumbers": ["AKD-0201.02"],
                        "productNames": ["Dimmer four channels"],
                    }
                ],
            },
            {"id": "legacy", "fileType": "pdf"},
        ],
    }


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    monkeypatch.setattr(alt.time, "sleep", lambda _seconds: None)


def client(
    tmp_path: Path, handler, *, credentials: bool = True
) -> alt.AlternativeCatalogClient:
    return alt.AlternativeCatalogClient(
        tmp_path,
        settings=alt.AlternativeSettings(
            "https://catalog.example",
            "user" if credentials else "",
            "secret" if credentials else "",
        ),
        transport=httpx.MockTransport(handler),
    )


def vd_entry(data: bytes = b"database", key: str = "M-0083_A-1234-03-ABCD") -> dict:
    """An entry of an older tool's product database holding the program ``key``."""
    program = copy.deepcopy(index()["entries"][0]["programs"][0])
    program["key"] = key
    return {
        **copy.deepcopy(index()["entries"][0]),
        "id": "old",
        "name": "Dimmer (older tools)",
        "fileName": "dimmer.vd5",
        "fileType": "vd5",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "download_url": "/api/download?path=dimmer.vd5",
        "programs": [program],
    }


def large_index(count: int = 1205) -> dict:
    raw = index()
    template = raw["entries"][0]
    raw["entries"] = [
        {
            **template,
            "id": f"product-{i}",
            "name": f"Product {i}\nSecond line" if i % 2 else f"Product {i}",
            "manufacturer": "MDT\nControls" if i % 2 else "MDT",
        }
        for i in range(count)
    ]
    raw["count"] = count
    return raw
