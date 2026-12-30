"""Regressions for Krisinformation's camelCase API responses (issue #99).

The news snapshot was fetched from the public v3/news endpoint on 2026-11-17.
CamelCase notice responses below are synthetic variants of the legacy fixtures.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.krisinformation.api import (
    KrisinformationApiClient,
    KrisinformationApiResponseError,
)
from custom_components.krisinformation.const import (
    DOMAIN,
    EVENT_REMOVED_NEWS,
    EVENT_REMOVED_NOTICE,
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
    PRODUCTION_BASE_URL,
)
from custom_components.krisinformation.helpers import (
    content_matches_geography,
    news_unique_id,
    notices_unique_id,
)
from custom_components.krisinformation.models import NewsItem, NoticeLayout

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from .conftest import load_fixture

_SOURCE_URLS = {
    "news": KRISINFORMATION_NEWS_URL,
    "notices": KRISINFORMATION_NOTICES_URL,
}


def _camelcase(value: Any) -> Any:
    """Build synthetic camelCase variants, including nested API objects."""
    if isinstance(value, dict):
        return {
            key[0].lower() + key[1:]: _camelcase(item) for key, item in value.items()
        }
    if isinstance(value, list):
        return [_camelcase(item) for item in value]
    return value


def _entry(location: str = "Hela Sverige", **options: Any) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"Krisinformation ({location})",
        data={"name": "Krisinformation", "municipality": location},
        options={
            "language": "sv-SE",
            "api_environment": "production",
            "include_news": True,
            "include_notices": True,
            "include_smhi_weather_warnings": True,
            "news_days": 7,
            "max_items": 10,
            "include_national": True,
            "include_unlocated": True,
            **options,
        },
        version=5,
    )


def _mock_sources(
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news: list[dict[str, Any]],
    notices: list[dict[str, Any]],
) -> None:
    for url, payload in (
        (PRODUCTION_BASE_URL, empty_response),
        (KRISINFORMATION_NEWS_URL, news),
        (KRISINFORMATION_NOTICES_URL, notices),
    ):
        aioclient_mock.get(url, json=payload)


def _state(hass: HomeAssistant, entry: MockConfigEntry, source: str) -> State:
    unique_id = news_unique_id if source == "news" else notices_unique_id
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, unique_id(entry.entry_id)
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def test_real_camelcase_news_reaches_sensor(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
) -> None:
    """Keep the real SE-Alert article, its national area, links, and timestamps."""
    response = load_fixture("krisinformation_news_camelcase.json")
    entry = _entry(include_unlocated=False)
    _mock_sources(aioclient_mock, empty_response, response, [])
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = _state(hass, entry, "news")
    assert state.state == "1"
    item = state.attributes["latest"]
    assert state.attributes["items"] == [item]
    assert item["identifier"] == "1277"
    assert item["content_id"] == 1277
    assert item["headline"] == "Test av nytt varningssystem 7 december"
    assert item["body_text"].startswith("Vid testet ger telefonen ifrån sig")
    assert item["updated"] == "2026-11-17T10:37:43+01:00"
    assert item["published"] == "2026-11-17T09:41:26+01:00"
    assert item["areas"] == [{"type": "Country", "description": "Sverige"}]
    assert item["links"] == response[0]["links"]
    assert item["web_url"] == response[0]["web"]
    assert item["push"] is False
    assert item["is_test"] is False


@pytest.mark.parametrize("camelcase", [False, True], ids=["legacy", "camelcase"])
async def test_content_formats_preserve_county_and_smhi_filters(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    camelcase: bool,
) -> None:
    """Retain local content and nested metadata while filtering SMHI notices."""
    news = deepcopy(news_response)
    notices = deepcopy(notices_response)
    news[1]["Area"] = deepcopy(notices[1]["Area"])
    notices[0]["Area"] = deepcopy(notices[1]["Area"])
    notices[0]["Layout"]["Icon"] = "warning_SMHI_class_2"
    other_county_notice = deepcopy(notices[1])
    other_county_notice["Id"] = "notice-other-county"
    other_county_notice["Area"] = deepcopy(news[0]["Area"])
    notices.append(other_county_notice)
    if camelcase:
        news, notices = _camelcase(news), _camelcase(notices)
    entry = _entry(
        "Göteborg",
        include_national=False,
        include_unlocated=False,
        include_smhi_weather_warnings=False,
    )
    _mock_sources(aioclient_mock, empty_response, news, notices)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    news_state = _state(hass, entry, "news")
    notices_state = _state(hass, entry, "notices")
    assert news_state.state == notices_state.state == "1"
    news_item = news_state.attributes["latest"]
    notice_item = notices_state.attributes["latest"]
    assert news_item["identifier"] == "news-newer"
    assert news_item["headline"] == "Nyare & viktig nyhet"
    assert news_item["links"] == [
        {"text": "Läs mer", "url": "https://example.com/news"}
    ]
    assert notice_item["identifier"] == "notice-newer"
    assert notice_item["areas"] == [
        {"type": "County", "description": "Västra Götalands län"}
    ]
    assert notice_item["mobile_body"] == "Håll dig uppdaterad."
    assert notice_item["changed"] == "2026-08-21T14:00:00+02:00"
    assert notice_item["layout"] == {
        "background_color": "#FFCF00",
        "icon": "notices_announcement",
        "right_aligned_icon": True,
    }
    assert notice_item["links"] == [
        {"text": "Ansvarig myndighet", "url": "https://example.com/notice"}
    ]
    assert notice_item["is_smhi_weather_warning"] is False
    assert notice_item["sort_order"] == 0


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_empty_content_response_is_valid(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, source: str
) -> None:
    """An empty upstream list remains a successful empty collection."""
    aioclient_mock.get(_SOURCE_URLS[source], json=[])
    client = KrisinformationApiClient(async_get_clientsession(hass))

    assert await getattr(client, f"async_get_{source}")(language="sv-SE") == ()


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize(
    "include_valid_item", [False, True], ids=["invalid", "partial"]
)
async def test_missing_identity_is_an_api_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    include_valid_item: bool,
) -> None:
    """Never silently discard unknown content as if no information existed."""
    payload = [{"headline": "Missing identity"}]
    if include_valid_item:
        payload.insert(0, {"contentId": 1, "headline": "Valid article"})
    aioclient_mock.get(_SOURCE_URLS[source], json=payload)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    with pytest.raises(KrisinformationApiResponseError):
        await getattr(client, f"async_get_{source}")(language="sv-SE")


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_invalid_content_is_unavailable_instead_of_zero(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    source: str,
) -> None:
    """Expose an invalid source as unavailable while the other source stays valid."""
    entry = _entry()
    payloads = {"news": [], "notices": []}
    payloads[source] = [{"headline": "Missing identity"}]
    _mock_sources(aioclient_mock, empty_response, **payloads)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _state(hass, entry, source).state == "unavailable"
    other_source = "notices" if source == "news" else "news"
    assert _state(hass, entry, other_source).state == "0"


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_invalid_refresh_preserves_items_without_removal_events(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    empty_response: dict[str, Any],
    news_response: list[dict[str, Any]],
    notices_response: list[dict[str, Any]],
    source: str,
) -> None:
    """A malformed refresh keeps the last snapshot and never invents removals."""
    entry = _entry()
    _mock_sources(aioclient_mock, empty_response, news_response, notices_response)
    removed_events = []
    event_type = EVENT_REMOVED_NEWS if source == "news" else EVENT_REMOVED_NOTICE
    hass.bus.async_listen(event_type, removed_events.append)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    original_items = _state(hass, entry, source).attributes["items"]
    assert len(original_items) == 2
    coordinator = getattr(entry.runtime_data, f"{source}_coordinator")
    aioclient_mock.clear_requests()
    aioclient_mock.get(_SOURCE_URLS[source], json=[{"headline": "Missing identity"}])

    await coordinator.async_request_refresh()
    await hass.async_block_till_done()

    state = _state(hass, entry, source)
    assert state.state == "unavailable"
    assert [item.as_dict() for item in coordinator.data] == original_items
    assert removed_events == []

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        _SOURCE_URLS[source],
        json=news_response if source == "news" else notices_response,
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    restored_state = _state(hass, entry, source)
    assert restored_state.state == "2"
    assert restored_state.attributes["items"] == original_items
    assert removed_events == []


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("camelcase", [False, True], ids=["legacy", "camelcase"])
async def test_content_id_zero_is_a_valid_identity_fallback(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    camelcase: bool,
) -> None:
    """Keep ContentId fallback in both formats without dropping a falsey value."""
    payload = [{"ContentId": 0, "Headline": "Content ID only"}]
    if camelcase:
        payload = _camelcase(payload)
    aioclient_mock.get(_SOURCE_URLS[source], json=payload)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    items = await getattr(client, f"async_get_{source}")(language="sv-SE")

    assert len(items) == 1
    assert items[0].identifier == "0"
    assert items[0].headline == "Content ID only"


@pytest.mark.parametrize(
    "source,field",
    [("news", "Updated"), ("news", "Published"), ("notices", "ChangedDate")],
)
@pytest.mark.parametrize("reverse", [False, True], ids=["old-first", "new-first"])
async def test_duplicate_content_uses_latest_revision_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    field: str,
    reverse: bool,
) -> None:
    """Compare instants across offsets, including when only ContentId identifies a row."""
    earlier = load_fixture(f"krisinformation_{source}.json")[0]
    if field == "Published":
        earlier["Updated"] = None
    earlier[field] = "2026-08-21T12:00:00+02:00"
    latest = _camelcase({**earlier, field: "2026-08-21T10:01:00Z", "Headline": "Ny"})
    zero = {"ContentId": 0, field: "2026-08-21T09:00:00Z", "Headline": "Äldre"}
    newer_zero = _camelcase(
        {**zero, field: "2026-08-21T09:30:00Z", "Headline": "Ny noll"}
    )
    payload = [earlier, zero, latest, newer_zero, deepcopy(latest)]
    if reverse:
        payload.reverse()
    aioclient_mock.get(_SOURCE_URLS[source], json=payload)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    items = await getattr(client, f"async_get_{source}")(language="sv-SE")

    expected_id = earlier["Identifier" if source == "news" else "Id"]
    assert [(item.identifier, item.headline) for item in items] == [
        (expected_id, "Ny"),
        ("0", "Ny noll"),
    ]


@pytest.mark.parametrize("source", ["news", "notices"])
async def test_identical_undated_content_counts_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, source: str
) -> None:
    """A missing timestamp does not make identical items ambiguous."""
    item = {"ContentId": 0, "Headline": "Samma text"}
    aioclient_mock.get(_SOURCE_URLS[source], json=[item, deepcopy(item)])
    client = KrisinformationApiClient(async_get_clientsession(hass))
    (result,) = await getattr(client, f"async_get_{source}")(language="sv-SE")
    assert result.identifier == "0"


@pytest.mark.parametrize(
    "source,field", [("news", "Updated"), ("notices", "ChangedDate")]
)
@pytest.mark.parametrize("conflict", ["same-instant", "one-undated", "both-undated"])
async def test_ambiguous_revision_rejects_entire_collection(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    field: str,
    conflict: str,
) -> None:
    """A partial result or an arbitrary tie-break could hide a changed warning."""
    valid = load_fixture(f"krisinformation_{source}.json")[0]
    first = {"ContentId": 0, "Headline": "Första texten"}
    second = {"ContentId": 0, "Headline": "Annan text"}
    if conflict != "both-undated":
        first[field] = "2026-08-21T12:00:00+02:00"
    if conflict == "same-instant":
        second[field] = "2026-08-21T10:00:00Z"
    client = KrisinformationApiClient(async_get_clientsession(hass))
    for pair in ((first, second), (second, first)):
        aioclient_mock.clear_requests()
        aioclient_mock.get(_SOURCE_URLS[source], json=[valid, *pair])
        with pytest.raises(KrisinformationApiResponseError):
            await getattr(client, f"async_get_{source}")(language="sv-SE")


@pytest.mark.parametrize("camelcase", [False, True], ids=["legacy", "camelcase"])
@pytest.mark.parametrize("include_test", [False, True])
async def test_news_test_flags_are_checked_locally(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    camelcase: bool,
    include_test: bool,
) -> None:
    """Apply the requested filter even when the API returns all test articles."""
    payload = [
        {"Identifier": "ordinary"},
        {"Identifier": "public-bool", "IsTest": False},
        {"Identifier": "public-text", "IsTest": "false"},
        {"Identifier": "test-bool", "IsTest": True},
        {"Identifier": "test-text", "IsTest": "true"},
    ]
    aioclient_mock.get(
        KRISINFORMATION_NEWS_URL, json=_camelcase(payload) if camelcase else payload
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    items = await client.async_get_news(language="sv-SE", include_test=include_test)
    expected = {"ordinary": False, "public-bool": False, "public-text": False}
    if include_test:
        expected.update({"test-bool": True, "test-text": True})
    assert {item.identifier for item in items} == expected.keys()
    assert all(item.is_test is expected[item.identifier] for item in items)


async def test_news_snapshot_identities_belong_to_one_valid_response(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Keep only observation IDs for tests, with no cross-request state."""
    client = KrisinformationApiClient(async_get_clientsession(hass))
    public = {"Identifier": "public"}
    exercise = {"Identifier": "exercise", "IsTest": True, "Headline": "Test message"}
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[public, exercise, exercise])
    snapshot = await client.async_get_news_snapshot(language="sv-SE")
    assert snapshot.unfiltered_ids == frozenset({"public", "exercise"})
    assert [item.identifier for item in snapshot.items] == ["public"]
    assert "Test message" not in repr(snapshot)
    assert aioclient_mock.call_count == 1
    assert aioclient_mock.mock_calls[0][1].query["includeTest"] == "false"

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        KRISINFORMATION_NEWS_URL, json=[public, {**public, "IsTest": True}]
    )
    with pytest.raises(KrisinformationApiResponseError):
        await client.async_get_news_snapshot(language="sv-SE")

    aioclient_mock.clear_requests()
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[])
    empty = await client.async_get_news_snapshot(language="sv-SE")
    assert not empty.items and not empty.unfiltered_ids
    assert snapshot.unfiltered_ids == frozenset({"public", "exercise"})


@pytest.mark.parametrize("field", ["IsTest", "isTest"])
@pytest.mark.parametrize("value", [None, 0, {}, "unknown"])
async def test_malformed_test_flag_rejects_news(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    field: str,
    value: object,
) -> None:
    """Do not promote a malformed test flag to an ordinary public article."""
    payload = [{"Identifier": "public"}, {"Identifier": "unknown", field: value}]
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=payload)
    client = KrisinformationApiClient(async_get_clientsession(hass))
    for include_test in (False, True):
        with pytest.raises(KrisinformationApiResponseError):
            await client.async_get_news(language="sv-SE", include_test=include_test)


@pytest.mark.parametrize("include_test", [False, True])
async def test_mixed_test_and_public_revisions_are_always_ambiguous(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    include_test: bool,
) -> None:
    """Check identity conflicts before filtering tests or selecting a newer row."""
    public = load_fixture("krisinformation_news.json")[0]
    test = _camelcase({**public, "Updated": "2026-08-21T10:00:00Z", "IsTest": "true"})
    client = KrisinformationApiClient(async_get_clientsession(hass))
    for pair in ((public, test), (test, public)):
        aioclient_mock.clear_requests()
        aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=list(pair))
        with pytest.raises(KrisinformationApiResponseError):
            await client.async_get_news(language="sv-SE", include_test=include_test)


def test_camelcase_falsey_values_do_not_fall_back_to_legacy_fields() -> None:
    """Prefer present camelCase keys even when their values are falsey."""
    item = NewsItem.from_api(
        {
            "identifier": None,
            "Identifier": "legacy-id",
            "contentId": 0,
            "ContentId": 7,
            "headline": "",
            "Headline": "Legacy headline",
            "push": False,
            "Push": True,
        }
    )
    assert item.identifier == "0"
    assert item.headline == ""
    assert item.push is False
    layout = NoticeLayout.from_api(
        {"rightAlignedIcon": False, "RightAlignedIcon": True}
    )
    assert layout.right_aligned_icon is False


@pytest.mark.parametrize("source,key", [("news", "Identifier"), ("notices", "Id")])
@pytest.mark.parametrize("camelcase", [False, True])
@pytest.mark.parametrize(
    "field,bad",
    [
        ("primary", True),
        ("primary", ["abc"]),
        ("primary", {"value": "abc"}),
        ("primary", 12.5),
        ("primary", "   "),
        ("ContentId", False),
        ("ContentId", [1]),
        ("ContentId", 1.5),
        ("ContentId", "1.5"),
        ("Area", {}),
        ("Area", "Stockholm"),
        ("Area", [{}]),
        ("Area", [None]),
        ("Area", [{"Type": "County", "Description": " "}]),
        ("Area", [{"Type": "County", "Description": None}]),
        ("Area", [{"Type": "County", "Description": ["Sverige"]}]),
        ("Area", [{"Type": True, "Description": "Sverige"}]),
    ],
)
async def test_invalid_identity_or_area_rejects_complete_response(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    key: str,
    camelcase: bool,
    field: str,
    bad: Any,
) -> None:
    """Invalid primary fields must never silently use the backup identity."""
    damaged = {key: "second", "ContentId": 2}
    damaged[key if field == "primary" else field] = bad
    payload = [{key: "first"}, damaged]
    aioclient_mock.get(
        _SOURCE_URLS[source], json=_camelcase(payload) if camelcase else payload
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    with pytest.raises(KrisinformationApiResponseError):
        await getattr(client, f"async_get_{source}")(language="sv-SE")


@pytest.mark.parametrize("source,key", [("news", "Identifier"), ("notices", "Id")])
@pytest.mark.parametrize("camelcase", [False, True])
async def test_valid_id_and_geography_variants(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    key: str,
    camelcase: bool,
) -> None:
    """Keep earlier and current payload forms without coercing malformed rows."""
    payload = [
        {key: None, "ContentId": 0, "Area": None},
        {key: "original", "Area": []},
        {key: "unlocated"},
        {key: "country", "Area": [{"Type": "Country", "Description": None}]},
        {key: "national", "Area": [{"Description": "Sverige"}]},
        {key: "numeric", "Area": [{"Type": 0, "Description": "Sverige"}]},
        {key: "local", "Area": [{"Type": "County", "Description": "Stockholms län"}]},
        {"ContentId": "71"},
        {key: 72},
    ]
    aioclient_mock.get(
        _SOURCE_URLS[source], json=_camelcase(payload) if camelcase else payload
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    items = await getattr(client, f"async_get_{source}")(language="sv-SE")
    by_id = {item.identifier: item for item in items}
    assert set(by_id) == {
        "0",
        "original",
        "unlocated",
        "country",
        "national",
        "numeric",
        "local",
        "71",
        "72",
    }
    for identifier in ("country", "national", "numeric"):
        areas = by_id[identifier].areas
        assert content_matches_geography(
            areas, "Stockholm", include_national=True, include_unlocated=False
        )
        assert not content_matches_geography(
            areas, "Stockholm", include_national=False, include_unlocated=True
        )
    for identifier in ("0", "unlocated", "original"):
        assert not by_id[identifier].areas
    assert by_id["numeric"].areas[0].type == "0"
    assert by_id["local"].areas[0].description == "Stockholms län"


@pytest.mark.parametrize(
    "source,field", [("news", "Updated"), ("notices", "ChangedDate")]
)
@pytest.mark.parametrize("camelcase", [False, True])
async def test_optional_edit_times_preserve_legacy_display(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    source: str,
    field: str,
    camelcase: bool,
) -> None:
    """Missing dates and supported times without an offset remain valid."""
    rows = [
        {"ContentId": 1},
        {"ContentId": 2, field: None},
        {"ContentId": 3, field: ""},
        {"ContentId": 4, field: "2026-12-01T10:00:00"},
    ]
    aioclient_mock.get(
        _SOURCE_URLS[source], json=_camelcase(rows) if camelcase else rows
    )
    client = KrisinformationApiClient(async_get_clientsession(hass))
    items = await getattr(client, f"async_get_{source}")(language="sv-SE")
    key = "updated" if source == "news" else "changed"
    assert {item.identifier: item.as_dict()[key] for item in items} == {
        "1": None,
        "2": None,
        "3": None,
        "4": "2026-12-01T10:00:00+00:00",
    }
