"""Stable content revisions for Krisinformation lifecycle events."""

from __future__ import annotations

import hashlib
import json

from .models import NewsItem, NoticeItem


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
