"""Validation for complete Sveriges Radio VMA v3 snapshots."""

from __future__ import annotations

from datetime import UTC, datetime
import re
from typing import Any

_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-5][0-9])"
)


class InvalidFeed(ValueError):
    """The snapshot cannot safely replace the last successful one."""


def parse_time(value: Any) -> datetime:
    """Compare only timestamps with explicit offsets."""
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise InvalidFeed("Missing or invalid timestamp")
    try:
        return datetime.fromisoformat(value.upper()).astimezone(UTC)
    except (ValueError, OverflowError):
        raise InvalidFeed("Invalid timestamp") from None


def _text(record: dict, key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InvalidFeed(f"Missing or invalid {key}")
    return value


def _objects(value: Any, key: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise InvalidFeed(f"Invalid {key} list")
    return value


def _optional_text(record: dict, *keys: str) -> None:
    for key in keys:
        if record.get(key) is not None and not isinstance(record[key], str):
            raise InvalidFeed(f"Invalid {key}")


def _validate_info(info: dict) -> None:
    for key in (
        "language",
        "event",
        "urgency",
        "severity",
        "certainty",
        "senderName",
        "description",
    ):
        _text(info, key)
    parse_time(info.get("expires"))
    for key in ("effective", "onset"):
        if info.get(key) is not None:
            parse_time(info[key])
    _optional_text(info, "headline", "instruction", "web", "contact")
    for key in ("category", "responseType"):
        value = info.get(key)
        if key == "responseType" and value is None:
            continue
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise InvalidFeed(f"Invalid {key}")
    if "area" not in info:
        raise InvalidFeed("Missing area")
    if info["area"] is not None:
        for area in _objects(info["area"], "area"):
            _text(area, "areaDesc")
            for code in _objects(area.get("geocode"), "geocode"):
                _text(code, "valueName")
                _text(code, "value")
    if info.get("parameters") is not None:
        for param in _objects(info["parameters"], "parameters"):
            _text(param, "valueName")
            _text(param, "value")
    if info.get("resource") is not None:
        _objects(info["resource"], "resource")


def _validate_message(message: dict) -> None:
    for key in ("identifier", "sender", "incidents"):
        _text(message, key)
    parse_time(message.get("sent"))
    _optional_text(message, "references", "note")
    if _text(message, "status") not in {
        "Actual",
        "Exercise",
        "System",
        "Test",
        "Draft",
    }:
        raise InvalidFeed("Unknown CAP status")
    if _text(message, "scope") not in {"Public", "Private", "Restricted"}:
        raise InvalidFeed("Unknown CAP scope")
    kind = _text(message, "msgType")
    if kind not in {"Alert", "Update", "Cancel", "Ack", "Error"}:
        raise InvalidFeed("Unknown CAP message type")
    info = message.get("info")
    if info is None and kind in {"Cancel", "Ack", "Error"}:
        return
    blocks = _objects(info, "info")
    if not blocks and kind in {"Alert", "Update"}:
        raise InvalidFeed("Missing alert information")
    for block in blocks:
        _validate_info(block)


def validate_feed(payload: Any, previous: datetime | None) -> datetime:
    """Check all records before computing changes, including other languages."""
    if not isinstance(payload, dict):
        raise InvalidFeed("Expected a VMA feed object")
    timestamp = parse_time(payload.get("timestamp"))
    if previous is not None and timestamp < previous:
        raise InvalidFeed("VMA snapshot predates the last successful one")
    for alert in _objects(payload.get("alerts"), "alerts"):
        _validate_message(alert)
    return timestamp
