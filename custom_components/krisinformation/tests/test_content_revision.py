"""Verify the comparison used for news and notice automation events."""

from __future__ import annotations

import re

import pytest

from custom_components.krisinformation.content_revision import content_revision
from custom_components.krisinformation.models import NewsItem, NoticeItem


@pytest.mark.parametrize("model", [NewsItem, NoticeItem])
def test_equivalent_metadata_and_order_do_not_change_revision(model) -> None:
    """Keep the revision stable across API formats and editorial reordering."""
    areas = [
        {"Type": "County", "Description": "Stockholms län"},
        {"Type": "County", "Description": "Skåne län"},
    ]
    links = [
        {"Text": "Advice", "Url": "https://example.org/advice"},
        {"Text": "Map", "Url": "https://example.org/map"},
    ]
    original = model.from_api(
        {
            "ContentId": 10,
            "BodyText": "<p>Samling &amp; genomgång.</p>",
            "Updated": "2026-12-11T09:00:00+01:00",
            "ChangedDate": "2026-12-11T09:00:00+01:00",
            "Area": areas,
            "Links": links,
        }
    )
    reordered = model.from_api(
        {
            "contentId": 10,
            "bodyText": "Samling & genomgång.",
            "updated": "2026-12-11T08:00:00Z",
            "changedDate": "2026-12-11T08:00:00Z",
            "area": [areas[1], areas[0], areas[1]],
            "links": links[::-1],
            "layout": {"icon": "notices_information", "backgroundColor": "#FFFFFF"},
            "imageLink": "https://example.org/thumbnail.jpg",
            "push": True,
            "sortOrder": 4,
        }
    )
    revision = content_revision(original)
    assert re.fullmatch(r"[a-f0-9]{64}", revision)
    assert content_revision(reordered) == revision


@pytest.mark.parametrize("model", [NewsItem, NoticeItem])
@pytest.mark.parametrize(
    "change",
    [
        {"headline": "New headline"},
        {"preamble": "Advice"},
        {"bodyText": "Updated instructions"},
        {"area": [{"type": "County", "description": "Skåne län"}]},
        {"links": [{"text": "Map", "url": "https://example.org/map"}]},
    ],
)
def test_visible_content_changes_revision(model, change) -> None:
    """Detect changed advice even when the provider timestamp stays the same."""
    original = {"contentId": 10, "headline": "Information"}
    assert content_revision(model.from_api(original)) != content_revision(
        model.from_api({**original, **change})
    )


@pytest.mark.parametrize(
    ("model", "change"),
    [
        (NewsItem, {"pushMessage": "Instructions"}),
        (NewsItem, {"isTest": True}),
        (NewsItem, {"senderName": "Another authority"}),
        (NewsItem, {"web": "https://example.org/source"}),
        (NewsItem, {"language": "en"}),
        (NoticeItem, {"mobileBody": "Mobile instructions"}),
        (NoticeItem, {"noticeType": 2}),
        (NoticeItem, {"videoUrl": "https://example.org/video"}),
        (NoticeItem, {"imageCaption": "Affected area"}),
    ],
)
def test_source_specific_content_changes_revision(model, change) -> None:
    original = {"contentId": 10, "headline": "Information"}
    assert content_revision(model.from_api(original)) != content_revision(
        model.from_api({**original, **change})
    )


def test_smhi_warning_class_is_more_than_visual_layout() -> None:
    """A change in warning class must survive presentation-only filtering."""

    def revision(icon: str) -> str:
        return content_revision(
            NoticeItem.from_api({"id": "warning", "layout": {"icon": icon}})
        )

    assert revision("warning_SMHI_class_1") == revision("warning_smhi_class_1")
    assert revision("warning_SMHI_class_1") != revision("warning_SMHI_class_2")
