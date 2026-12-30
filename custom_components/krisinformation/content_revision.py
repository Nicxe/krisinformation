"""Stable content revisions for Krisinformation lifecycle events."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import hashlib
import json
from typing import Generic, TypeVar

from .models import NewsItem, NoticeItem

_Item = TypeVar("_Item", NewsItem, NoticeItem)


def content_revision(item: NewsItem | NoticeItem) -> str:
    """Compare editorial content independently of IDs, timestamps and presentation.

    The tracker already keys each item by source and identifier. Keep this explicit
    field selection versioned with the tracker when changing comparison semantics.
    """
    content = {
        "headline": item.headline,
        "preamble": item.preamble,
        "body_text": item.body_text,
        "areas": sorted(
            {(area.type.casefold(), area.description) for area in item.areas}
        ),
        "links": sorted({(link.text, link.url) for link in item.links}),
    }
    if isinstance(item, NewsItem):
        content.update(
            push_message=item.push_message,
            web_url=item.web_url,
            language=(item.language or "").casefold(),
            sender_name=item.sender_name,
            is_test=item.is_test,
        )
    else:
        # SMHI embeds the warning class in its icon identifier.
        warning = item.layout.icon if item.is_smhi_weather_warning else None
        content.update(
            notice_type=item.notice_type,
            mobile_body=item.mobile_body,
            image_caption=item.image_caption,
            video_caption=item.video_caption,
            video_url=item.video_url,
            youtube_id=item.youtube_id,
            smhi_warning=(warning or "").casefold(),
        )
    payload = json.dumps(
        content, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _edit_time(item: NewsItem | NoticeItem) -> datetime | None:
    """Only explicit edit times with a supplied time zone are comparable."""
    value = item.updated if isinstance(item, NewsItem) else item.changed
    return value if value is not None and value.tzinfo is not None else None


def _filter_areas(item: NewsItem | NoticeItem) -> set[tuple[str, str]]:
    """Match the case-insensitive geography filter without changing stored hashes."""
    return {(area.type.casefold(), area.description.casefold()) for area in item.areas}


class ContentEdits(Generic[_Item]):
    """Confirm older edits on the next successful snapshot, in memory only."""

    def __init__(self) -> None:
        self._scope: str | None = None
        self._accepted: dict[str, _Item] = {}
        self._pending: dict[str, str] = {}
        self._edit_times: dict[str, datetime] = {}

    def prepare(
        self, items: tuple[_Item, ...], scope: str
    ) -> tuple[tuple[_Item, ...], Callable[[], None]]:
        """Stage a selection without affecting an entry that may replace this one."""
        accepted = {}
        pending = {}
        edit_times = {}
        reorder = False
        for item in items:
            key = item.identifier
            prior = self._accepted.get(key) if self._scope == scope else None
            accepted[key] = item
            timestamp = _edit_time(item)
            if timestamp is not None:
                edit_times[key] = timestamp
            if prior is None or _filter_areas(item) != _filter_areas(prior):
                continue
            # Never keep a previously visible item through a filter change.
            if (
                isinstance(item, NoticeItem)
                and item.is_smhi_weather_warning != prior.is_smhi_weather_warning
            ):
                continue
            if isinstance(item, NewsItem) and item.is_test != prior.is_test:
                continue
            previous = self._edit_times.get(key)
            if previous is None or (timestamp is not None and timestamp >= previous):
                continue
            revision = content_revision(item)
            if revision == content_revision(prior):
                # Accept fresh presentation fields without letting an earlier
                # or missing date weaken the evidence for this revision.
                edit_times[key] = previous
                reorder = True
                continue
            if timestamp is None:
                continue
            # Confirmation follows the editorial revision, even if a provider
            # adjusts metadata while both timestamps are still older.
            if self._pending.get(key) != revision:
                pending[key] = revision
                accepted[key] = prior
                edit_times[key] = previous

        def commit() -> None:
            self._scope = scope
            self._accepted = accepted
            self._pending = pending
            self._edit_times = edit_times

        if pending or reorder:
            items = tuple(
                sorted(
                    accepted.values(),
                    key=lambda row: edit_times.get(row.identifier, row.sort_datetime),
                    reverse=True,
                )
            )
        return items, commit
