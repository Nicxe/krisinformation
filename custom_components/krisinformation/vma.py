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


class OlderSnapshot(InvalidFeed):
    """The provider returned an older snapshot than the one in use."""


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
        raise OlderSnapshot("VMA snapshot predates the last successful one")
    for alert in _objects(payload.get("alerts"), "alerts"):
        _validate_message(alert)
    return timestamp


def _reference_ids(message: dict) -> set[str]:
    """Read CAP sender,identifier,sent triples and legacy bare identifiers."""
    result = set()
    for reference in (message.get("references") or "").split():
        fields = reference.split(",")
        result.add(fields[1] if len(fields) == 3 else fields[0])
    return result


def resolve_incidents(
    messages: list[dict], statuses: frozenset[str], now: datetime
) -> dict[str, dict]:
    """Select one effective revision per incident before checking expiry.

    A single CAP revision can cover several incidents. A later message can
    update just one of them. A reference never widens the stated incident list.
    """
    revisions: dict[str, list[dict]] = {}
    for message in messages:
        if (
            message["status"] not in statuses
            or message["scope"] != "Public"
            or message["msgType"] not in {"Alert", "Update", "Cancel"}
            or parse_time(message["sent"]) > now
        ):
            continue
        info = message["info"]
        start = info["effective"] or info["onset"]
        if message["msgType"] != "Cancel" and start and parse_time(start) > now:
            continue
        for incident in sorted(set(message["incidents"].split())):
            revisions.setdefault(incident, []).append(message)

    selected = {}
    for incident, candidates in sorted(revisions.items()):
        referenced = {ref for item in candidates for ref in _reference_ids(item)}
        # A tie in sent time must resolve identically in either feed order.
        # Cancellation takes precedence, then the end of the reference chain.
        latest = max(
            candidates,
            key=lambda msg: (
                parse_time(msg["sent"]),
                msg["msgType"] == "Cancel",
                msg["identifier"] not in referenced,
                msg["msgType"] == "Update",
                msg["identifier"],
            ),
        )
        selected[incident] = {**latest, "incident_id": incident}
    return selected


def expired(message: dict, now: datetime) -> bool:
    """Only non-cancellation messages have a required end time."""
    return (
        message["msgType"] != "Cancel" and parse_time(message["info"]["expires"]) <= now
    )
