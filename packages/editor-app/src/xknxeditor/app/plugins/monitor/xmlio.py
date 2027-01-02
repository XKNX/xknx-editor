"""Reading and writing recordings as CommunicationLog XML (namespace telegrams/01)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

from xknxeditor.app.plugins.monitor.frames import MESSAGE_CODE_NAMES
from xknxeditor.app.plugins.monitor.keys import record_without_key
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    Mode,
    MonitorRecord,
    RecordKind,
    datetime_to_ticks,
    match_acknowledgement,
    ticks_to_datetime,
)
from xknxeditor.namespaces.xml_text import clean_xml_text

NAMESPACE = "http://knx.org/xml/telegrams/01"
_TIMESTAMP = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$"
)


def format_timestamp(ticks: int) -> str:
    """UTC ISO-8601 with up to 7 fractional digits (trailing zeros dropped) and ``Z``."""
    seconds, fraction = divmod(ticks, TICKS_PER_SECOND)
    moment = ticks_to_datetime(seconds * TICKS_PER_SECOND)
    text = moment.strftime("%Y-%m-%dT%H:%M:%S")
    digits = f"{fraction:07d}".rstrip("0")
    if digits:
        text += f".{digits}"
    return text + "Z"


def parse_timestamp(text: str) -> int:
    """Ticks of an ``xs:dateTime``; one without a zone is taken as local time."""
    match = _TIMESTAMP.match(text.strip())
    if match is None:
        raise ValueError(f"invalid timestamp: {text!r}")
    year, month, day, hour, minute, second = (int(match[i]) for i in range(1, 7))
    fraction = (match[7] or "0")[:7].ljust(7, "0")
    zone = match[8]
    moment = datetime(year, month, day, hour, minute, second)
    if zone == "Z":
        moment = moment.replace(tzinfo=UTC)
    elif zone:
        sign = 1 if zone[0] == "+" else -1
        offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6]))
        moment = moment.replace(tzinfo=timezone(sign * offset))
    return datetime_to_ticks(moment) + int(fraction)


_HEAD = f'<?xml version="1.0" encoding="utf-8"?>\n<CommunicationLog xmlns="{NAMESPACE}"'


def export_xml(records: Iterable[MonitorRecord]) -> bytes:
    """The records as a CommunicationLog document, without the keys in their telegrams."""
    rows = [export_row(record_without_key(record)) for record in records]
    return b"".join(document([b"".join(rows)]))


def document(rows: Iterable[bytes]) -> list[bytes]:
    """The parts of a CommunicationLog document around ``rows`` (from :func:`export_row`, one or
    more in each item)."""
    content = [row for row in rows if row]
    if not content:
        return [f"{_HEAD} />\n".encode()]
    return [f"{_HEAD}>\n".encode(), *content, b"</CommunicationLog>\n"]


def export_row(record: MonitorRecord) -> bytes:
    """The line of ``record`` in a CommunicationLog document, complete with a key it holds; empty
    for a telegram without a frame."""
    kind = record.kind
    name = ("ConnectionName", record.connection_name)
    if kind is RecordKind.TELEGRAM:
        if not record.raw:
            return b""
        return _row(
            record,
            "Telegram",
            name,
            ("Service", MESSAGE_CODE_NAMES.get(record.raw[0]) or ""),
            ("FrameFormat", "CommonEmi"),
            ("RawData", record.raw.hex().upper()),
        )
    if kind is RecordKind.START:
        return _row(
            record,
            "RecordStart",
            name,
            ("Mode", record.mode.value),
            ("Host", record.host),
            ("ConnectionOptions", record.connection_options),
            ("ConnectorType", record.connector_type),
            ("MediumType", record.medium_type),
        )
    if kind is RecordKind.STOP:
        return _row(record, "RecordStop", name)
    if kind is RecordKind.COMMENT:
        return _row(record, "Comment", text=record.text)
    established = kind is RecordKind.CONNECTION_ESTABLISHED
    return _row(
        record, "Connection", name, ("State", "Established" if established else "Lost")
    )


def _row(
    record: MonitorRecord, tag: str, *attributes: tuple[str, str], text: str = ""
) -> bytes:
    """One element with the attributes that have a value."""
    values = "".join(
        [f' {name}="{_escape_attribute(value)}"' for name, value in attributes if value]
    )
    end = f">{_escape(text)}</{tag}>" if text else " />"
    return (
        f'  <{tag} Timestamp="{format_timestamp(record.ticks)}"{values}{end}\n'.encode()
    )


def _escape(text: str) -> str:
    text = clean_xml_text(text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_attribute(text: str) -> str:
    text = _escape(text).replace('"', "&quot;")
    return text.replace("\r", "&#13;").replace("\n", "&#10;").replace("\t", "&#09;")


@dataclass(frozen=True, slots=True)
class ImportResult:
    records: list[MonitorRecord]
    # Telegrams in a frame format other than cEMI, which are not shown.
    skipped: int


def import_xml(data: bytes) -> ImportResult:
    """Read a CommunicationLog document. Unknown elements are ignored; raises ``ValueError``
    when the document is not a CommunicationLog. The file has no field for the acknowledgement of
    a bus monitor frame: it is found again in the telegram after it, as while recording."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError) as err:  # LookupError: an unknown encoding
        raise ValueError(str(err)) from err
    if _local(root.tag) != "CommunicationLog":
        raise ValueError("not a CommunicationLog document")
    records: list[MonitorRecord] = []
    skipped = 0
    # The telegram of the last element, None when that was something else.
    last: MonitorRecord | None = None
    for element in root:
        previous, last = last, None
        tag = _local(element.tag)
        stamp = element.get("Timestamp")
        if stamp is None:
            continue
        try:
            ticks = parse_timestamp(stamp)
        except ValueError:
            continue
        name = element.get("ConnectionName", "")
        if tag == "Telegram":
            raw_hex = element.get("RawData", "")
            if element.get("FrameFormat", "CommonEmi") != "CommonEmi" or not raw_hex:
                skipped += 1
                continue
            try:
                raw = bytes.fromhex(raw_hex)
            except ValueError:
                skipped += 1
                continue
            last = MonitorRecord(
                kind=RecordKind.TELEGRAM, ticks=ticks, raw=raw, connection_name=name
            )
            match_acknowledgement(previous, last)
            records.append(last)
        elif tag == "RecordStart":
            try:
                mode = Mode(element.get("Mode", "Unknown"))
            except ValueError:
                mode = Mode.UNKNOWN
            records.append(
                MonitorRecord(
                    kind=RecordKind.START,
                    ticks=ticks,
                    connection_name=name,
                    mode=mode,
                    host=element.get("Host", ""),
                    connection_options=element.get("ConnectionOptions", ""),
                    connector_type=element.get("ConnectorType", ""),
                    medium_type=element.get("MediumType", ""),
                )
            )
        elif tag == "RecordStop":
            records.append(
                MonitorRecord(kind=RecordKind.STOP, ticks=ticks, connection_name=name)
            )
        elif tag == "Connection":
            state = element.get("State", "")
            kind = (
                RecordKind.CONNECTION_ESTABLISHED
                if state == "Established"
                else RecordKind.CONNECTION_LOST
            )
            records.append(MonitorRecord(kind=kind, ticks=ticks, connection_name=name))
        elif tag == "Comment":
            records.append(
                MonitorRecord(
                    kind=RecordKind.COMMENT, ticks=ticks, text=element.text or ""
                )
            )
    return ImportResult(records, skipped)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
