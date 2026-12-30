"""Validation for complete Sveriges Radio VMA v3 snapshots."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import re
from typing import Any

_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-5][0-9])"
)


class InvalidFeed(ValueError):
    """The snapshot cannot safely replace the last successful one."""


class FutureReplacement(InvalidFeed):
    """The snapshot is incomplete, but a validated Update can outlive a Cancel."""

    def __init__(self, deferred: dict[str, dict]) -> None:
        super().__init__("Only a future replacement of an active VMA is present")
        self.deferred = deferred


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


def _validate_info(info: dict, sent: datetime) -> None:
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
    expires = parse_time(info.get("expires"))
    # CAP 1.2 section 3.2.2 defaults an omitted effective time to sent.
    start = parse_time(info["effective"]) if info.get("effective") is not None else sent
    if start > expires:
        raise InvalidFeed("VMA validity starts after expiry")
    # Onset describes the expected event, which can occur after this notice.
    if info.get("onset") is not None:
        parse_time(info["onset"])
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
    sent = parse_time(message.get("sent"))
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
        _validate_info(block, sent)


_HEADER_FIELDS = (
    "sender",
    "msgType",
    "status",
    "scope",
    "incidents",
    "references",
    "note",
)
_INFO_FIELDS = (
    "category",
    "event",
    "responseType",
    "urgency",
    "severity",
    "certainty",
    "headline",
    "description",
    "instruction",
    "contact",
    "senderName",
    "parameters",
    "web",
    "area",
    "resource",
)


def _info_values(block: dict) -> tuple:
    """Compare fields used by the integration, not unknown API extensions."""
    return tuple(block.get(key) for key in _INFO_FIELDS) + tuple(
        parse_time(block[key]) if block.get(key) else None
        for key in ("expires", "effective", "onset")
    )


def snapshot_content(records: list[dict]) -> dict[str, tuple]:
    """Compare known CAP fields across all languages, independent of alert order."""
    return {
        record["identifier"]: (
            parse_time(record["sent"]),
            tuple(record.get(key) for key in _HEADER_FIELDS),
            # Language order matters when falling back to the first block.
            tuple((block["language"], _info_values(block)) for block in record["info"]),
        )
        for record in records
    }


def validate_feed(payload: Any, now: datetime) -> tuple[datetime, list[dict]]:
    """Check all records before computing changes, including other languages."""
    if not isinstance(payload, dict):
        raise InvalidFeed("Expected a VMA feed object")
    timestamp = parse_time(payload.get("timestamp"))
    if timestamp - now > timedelta(minutes=1):
        raise InvalidFeed("VMA snapshot is too far ahead of the local clock")
    duplicated: set[str] = set()
    unique: dict[str, dict] = {}
    languages: dict[str, dict[str, dict]] = {}
    for alert in _objects(payload.get("alerts"), "alerts"):
        _validate_message(alert)
        key = alert["identifier"]
        original = unique.setdefault(key, alert)
        if original is not alert:
            duplicated.add(key)
        if original is not alert and (
            any(alert.get(k) != original.get(k) for k in _HEADER_FIELDS)
            or parse_time(alert["sent"]) != parse_time(original["sent"])
        ):
            raise InvalidFeed("Conflicting VMA identifiers")
        blocks = languages.setdefault(key, {})
        for block in alert.get("info") or ():
            first = blocks.setdefault(block["language"], block)
            if first is not block and _info_values(first) != _info_values(block):
                raise InvalidFeed("Conflicting VMA language blocks")
    # Keep the original fallback language order for a single CAP message.
    records = []
    for key, alert in unique.items():
        blocks = languages[key]
        order = sorted(blocks) if key in duplicated else blocks
        records.append({**alert, "info": [blocks[lang] for lang in order]})
    # Keep SR's actual time so a small clock lead cannot hide a later regression.
    return timestamp, records


def multilingual_expiries(records: list[dict]) -> dict[str, float]:
    """Keep the longest validated expiry separate from the displayed language."""
    return {
        record["identifier"]: max(
            parse_time(block["expires"]).timestamp() for block in record["info"]
        )
        for record in records
        if record["msgType"] in {"Alert", "Update"} and len(record["info"]) > 1
    }


def continuing_fallbacks(
    records: list[dict],
    previous: dict[str, dict],
    statuses: frozenset[str],
    now: datetime,
) -> dict[str, dict]:
    """Keep only previously selected fallbacks still valid in this response."""
    if not previous:
        return {}
    continuing = {}
    for record in records:
        if record["status"] not in statuses or record["scope"] != "Public":
            continue
        for incident in record["incidents"].split():
            prior = previous.get(incident)
            if (
                not prior
                or record["identifier"] != prior["identifier"]
                or record["msgType"] != prior["msgType"]
                or parse_time(record["sent"]) != parse_time(prior["sent"])
            ):
                continue
            for block in record["info"]:
                if block["language"] != prior["info"]["language"]:
                    continue
                start = block.get("effective") or block.get("onset")
                if (not start or parse_time(start) <= now) and now < parse_time(
                    block["expires"]
                ):
                    continuing[incident] = prior
                break
    return continuing


def _reference_ids(message: dict) -> set[str]:
    """Read CAP sender,identifier,sent triples and legacy bare identifiers."""
    result = set()
    for reference in (message.get("references") or "").split():
        fields = reference.split(",")
        result.add(fields[1] if len(fields) == 3 else fields[0])
    return result


def resolve_incidents(
    messages: list[dict],
    statuses: frozenset[str],
    now: datetime,
    history: dict[str, dict],
    repeated_cancels: set[str],
    *,
    future: dict[str, dict],
    previous: dict[str, dict] | None,
    retention: dict[str, float] | None = None,
) -> dict[str, dict]:
    """Select one effective revision per incident before checking expiry.

    A single CAP revision can cover several incidents. A later message can
    update just one of them. A reference never widens the stated incident list.
    """

    def retention_expiry(message: dict) -> float:
        if retention and message["identifier"] in retention:
            return retention[message["identifier"]]
        return parse_time(message["info"]["expires"]).timestamp()

    revisions: dict[str, list[dict]] = {}
    pending_replacements: set[str] = set()
    deferred: list[dict] = []
    for message in messages:
        if (
            message["status"] not in statuses
            or message["scope"] != "Public"
            or message["msgType"] not in {"Alert", "Update", "Cancel"}
        ):
            continue
        kind = message["msgType"]
        if parse_time(message["sent"]) > now:
            if kind in {"Update", "Cancel"}:
                pending_replacements.update(message["incidents"].split())
            if kind != "Cancel":
                deferred.append(message)
            continue
        info = message["info"]
        start = info["effective"] or info["onset"]
        if kind != "Cancel" and start and parse_time(start) > now:
            if kind == "Update":
                pending_replacements.update(message["incidents"].split())
            deferred.append(message)
            continue
        for incident in sorted(set(message["incidents"].split())):
            revisions.setdefault(incident, []).append(message)

    selected = {}
    # Work on a copy: one inconsistent incident invalidates the entire poll.
    next_history = {k: v for k, v in history.items() if v["until"] > now.timestamp()}
    # An early replacement alone is not evidence that the prior warning
    # disappeared. After reload only the unexpired boundary is available.
    active_replacements: set[str] = set()
    for incident in pending_replacements:
        prior = next_history.get(incident)
        if (
            prior
            and prior["expires"] is not None
            and prior["expires"] > now.timestamp()
            and (previous is None or incident in previous)
        ):
            active_replacements.add(incident)
    # A shared Update may replace two active incidents even if the response
    # retains only one original. Both need protection if a Cancel follows.
    incomplete = bool(active_replacements.difference(revisions))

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
        sent = parse_time(latest["sent"]).timestamp()
        identifier = latest["identifier"]
        kind = latest["msgType"]
        until = max(
            (retention_expiry(m) for m in candidates if m["msgType"] != "Cancel"),
            default=0,
        )
        prior = next_history.get(incident)
        if prior:
            same_time = sent == prior["sent"]
            same = same_time and identifier == prior["id"] and kind == prior["kind"]
            if same and kind == "Cancel":
                repeated_cancels.add(incident)
            if sent < prior["sent"] or (
                same_time
                and not same
                and (
                    prior["kind"] == "Cancel"
                    or identifier in prior["replaced"]
                    or (kind != "Cancel" and prior["id"] not in referenced)
                )
            ):
                if prior["expires"] is not None and prior["expires"] > now.timestamp():
                    raise InvalidFeed(
                        "Only an older revision of an active VMA is present"
                    )
                # A superseded alert can first arrive after its cancellation.
                # Retain this boundary without mutating the committed history
                # if a later incident invalidates the response.
                if until > prior["until"]:
                    next_history[incident] = {**prior, "until": until}
                continue
        # A short-lived update or a cancellation can replace a longer-lived
        # alert. Keep the boundary through that original expiry, even across gaps.
        expires = (
            None
            if kind == "Cancel"
            else parse_time(latest["info"]["expires"]).timestamp()
        )
        replaced = set(referenced)
        if prior:
            until = max(until, prior["until"])
            if same_time:
                replaced.update(prior["replaced"])
                if not same:
                    replaced.add(prior["id"])
        if not prior or not same:
            until = max(until, now.timestamp() + 86400)
        next_history[incident] = {
            "id": identifier,
            "kind": kind,
            "sent": sent,
            "expires": expires,
            "until": until,
            "replaced": sorted(replaced),
        }
        selected[incident] = {**latest, "incident_id": incident}

    # A future warning and its cancellation may arrive in either order,
    # with a gap in between. Neither expiry nor presence makes it active.
    pending = {
        key: row for key, row in future.items() if row["until"] > now.timestamp()
    }
    for message in deferred:
        incidents = set(message["incidents"].split())
        # A shared replacement also covers temporarily hidden incidents.
        # Ignore unrelated messages in a rejected response.
        if incomplete and (
            message["msgType"] != "Update" or incidents.isdisjoint(active_replacements)
        ):
            continue
        sent = parse_time(message["sent"]).timestamp()
        until = retention_expiry(message)
        if until <= now.timestamp():
            continue
        for incident in incidents:
            # Incident tokens cannot contain whitespace. Equal send times
            # have the same retention cutoff, so keep only the longest one.
            key = f"{incident} {sent}"
            if key not in pending or until > pending[key]["until"]:
                pending[key] = {
                    "id": message["identifier"],
                    "kind": message["msgType"],
                    "sent": sent,
                    "expires": until,
                    "until": until,
                    "replaced": [],
                }
    compacted: dict[str, dict] = {}
    longest: dict[str, float] = {}
    for key, row in sorted(pending.items(), key=lambda item: item[1]["sent"]):
        incident = key.partition(" ")[0]
        prior = next_history.get(incident)
        # A rejected poll cannot consume a cutoff from an earlier valid one.
        if not incomplete and prior and row["sent"] <= prior["sent"]:
            if row["until"] > prior["until"]:
                next_history[incident] = {**prior, "until": row["until"]}
        elif incident not in longest or row["until"] > longest[incident]:
            # An earlier send with a longer lifetime already covers this
            # cutoff for every possible future cancellation.
            longest[incident] = row["until"]
            compacted[key] = row
    if incomplete:
        raise FutureReplacement(compacted)
    future.clear()
    future.update(compacted)
    history.clear()
    history.update(next_history)
    return selected


def expired(message: dict, now: datetime) -> bool:
    """Only non-cancellation messages have a required end time."""
    return (
        message["msgType"] != "Cancel" and parse_time(message["info"]["expires"]) <= now
    )
