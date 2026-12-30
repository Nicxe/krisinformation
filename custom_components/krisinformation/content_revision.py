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


class ContentEdits(Generic[_Item]):
    """Confirm older edits on the next successful snapshot, in memory only."""

    def __init__(self) -> None:
        self._scope: str | None = None
        self._accepted: dict[str, _Item] = {}
        self._pending: dict[str, str] = {}

    def prepare(
        self, items: tuple[_Item, ...], scope: str
    ) -> tuple[tuple[_Item, ...], Callable[[], None]]:
        """Stage a selection without affecting an entry that may replace this one."""
        accepted = {}
        pending = {}
        for item in items:
            key = item.identifier
            prior = self._accepted.get(key) if self._scope == scope else None
            accepted[key] = item
            if prior is None or set(item.areas) != set(prior.areas):
                continue
            # Never keep a previously visible item through a filter change.
            if (
                isinstance(item, NoticeItem)
                and item.is_smhi_weather_warning != prior.is_smhi_weather_warning
            ):
                continue
            if isinstance(item, NewsItem) and item.is_test != prior.is_test:
                continue
            timestamp = _edit_time(item)
            previous = _edit_time(prior)
            if timestamp is None or previous is None or timestamp >= previous:
                continue
            revision = content_revision(item)
            if revision == content_revision(prior):
                continue
            # Confirmation follows the editorial revision, even if a provider
            # adjusts metadata while both timestamps are still older.
            if self._pending.get(key) != revision:
                pending[key] = revision
                accepted[key] = prior

        def commit() -> None:
            self._scope = scope
            self._accepted = accepted
            self._pending = pending

        if pending:
            items = tuple(
                sorted(
                    accepted.values(), key=lambda row: row.sort_datetime, reverse=True
                )
            )
        return items, commit
