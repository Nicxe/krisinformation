"""Compatibility checks for current and legacy Krisinformation v3 collections.

The camelCase notice fixture is synthetic. The news snapshot is unchanged on disk.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.krisinformation.api import (
    KrisinformationApiClient,
    KrisinformationApiResponseError,
)
from custom_components.krisinformation.const import (
    KRISINFORMATION_NEWS_URL,
    KRISINFORMATION_NOTICES_URL,
)

from .conftest import load_fixture


async def test_camelcase_notices_preserve_optional_metadata_and_offsets(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Keep both notices when optional objects are null and offsets differ."""
    payload = load_fixture("krisinformation_notices_camelcase.json")
    aioclient_mock.get(KRISINFORMATION_NOTICES_URL, json=payload)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    newest, local = await client.async_get_notices(language="sv-SE")

    assert newest.identifier == "notice-unlocated"
    assert newest.as_dict()["areas"] == []
    assert newest.as_dict()["links"] == []
    assert newest.layout.icon is None
    assert local.identifier == "notice-local"
    assert local.content_id == 901
    assert local.body_text == "Samling & genomgång."
    assert local.mobile_body == "Läs programmet."
    assert local.areas[0].description == "Västra Götalands län"
    assert local.layout.icon == "notices_information"
    assert local.as_dict()["links"] == payload[0]["links"]
    assert local.image_url is None and local.video_url is None


@pytest.mark.parametrize("current", [False, True], ids=["legacy", "camelcase"])
async def test_news_keeps_identity_and_publication_when_update_is_null(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, current: bool
) -> None:
    """Optional fields and additional editorial metadata must not hide an article."""
    if current:
        article = load_fixture("krisinformation_news_camelcase.json")[0]
        article.update(updated=None, imageLink=None, isPinned=True, bodyLinks=[])
        expected_id = "1277"
        published = article["published"]
        link = article["links"][0]["url"]
    else:
        article = load_fixture("krisinformation_news.json")[1]
        article.update(Updated=None, ImageLink=None)
        expected_id = "news-newer"
        published = article["Published"]
        link = article["Links"][0]["Url"]
    aioclient_mock.get(KRISINFORMATION_NEWS_URL, json=[article])
    client = KrisinformationApiClient(async_get_clientsession(hass))

    (item,) = await client.async_get_news(language="sv-SE")

    assert item.identifier == expected_id
    assert item.image_url is None
    assert item.updated is None
    assert item.as_dict()["published"] == published
    assert item.sort_datetime == item.published
    assert item.links[0].url == link


@pytest.mark.parametrize("source", ["news", "notices"])
@pytest.mark.parametrize("suffix", ["", "_camelcase"], ids=["legacy", "camelcase"])
async def test_null_collection_member_invalidates_whole_response(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, source: str, suffix: str
) -> None:
    """Never silently publish a partial collection after malformed upstream data."""
    payload = load_fixture(f"krisinformation_{source}{suffix}.json")
    payload.append(None)
    url = KRISINFORMATION_NEWS_URL if source == "news" else KRISINFORMATION_NOTICES_URL
    aioclient_mock.get(url, json=payload)
    client = KrisinformationApiClient(async_get_clientsession(hass))

    with pytest.raises(KrisinformationApiResponseError):
        await getattr(client, f"async_get_{source}")(language="sv-SE")
    assert aioclient_mock.call_count == 1
