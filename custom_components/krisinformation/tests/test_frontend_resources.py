from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.const import CONF_ID, CONF_TYPE

from custom_components import krisinformation
from custom_components.krisinformation import frontend
from custom_components.krisinformation.const import (
    CARD_CANONICAL_BASE_URL,
    CARD_LEGACY_BASE_URL,
)


class _FakeResources:
    def __init__(self, items: list[dict] | None = None) -> None:
        self._items = list(items or [])
        self.loaded = False
        self.create_calls = 0
        self.update_calls = 0

    async def async_load(self) -> None:
        self.loaded = True

    def async_items(self) -> list[dict]:
        return list(self._items)

    async def async_create_item(self, data: dict) -> dict:
        self.create_calls += 1
        item = {
            CONF_ID: f"generated-{self.create_calls}",
            "url": data["url"],
            CONF_TYPE: data.get("res_type", "module"),
        }
        self._items.append(item)
        return item

    async def async_update_item(self, item_id: str, updates: dict) -> dict:
        self.update_calls += 1
        for item in self._items:
            if item[CONF_ID] == item_id:
                item["url"] = updates["url"]
                if "res_type" in updates:
                    item[CONF_TYPE] = updates["res_type"]
                return item
        raise KeyError(item_id)


@pytest.mark.asyncio
async def test_ensure_resource_creates_when_missing(hass) -> None:
    resources = _FakeResources()
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)

    ok = await frontend._async_ensure_card_resource(hass, "2.2.0-123")

    assert ok is True
    assert resources.create_calls == 1
    created = resources.async_items()[0]
    assert created[CONF_TYPE] == "module"
    assert created["url"] == f"{CARD_LEGACY_BASE_URL}?v=2.2.0-123"


@pytest.mark.asyncio
async def test_ensure_resource_updates_existing_canonical(hass) -> None:
    resources = _FakeResources(
        [
            {
                CONF_ID: "abc",
                CONF_TYPE: "module",
                "url": f"{CARD_CANONICAL_BASE_URL}?v=old",
            }
        ]
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)

    ok = await frontend._async_ensure_card_resource(hass, "2.2.0-456")

    assert ok is True
    assert resources.update_calls == 1
    assert resources.async_items()[0]["url"] == f"{CARD_LEGACY_BASE_URL}?v=2.2.0-456"


@pytest.mark.asyncio
async def test_ensure_resource_prefers_existing_local_over_canonical(hass) -> None:
    resources = _FakeResources(
        [
            {CONF_ID: "local", CONF_TYPE: "module", "url": CARD_LEGACY_BASE_URL},
            {CONF_ID: "canonical", CONF_TYPE: "module", "url": CARD_CANONICAL_BASE_URL},
        ]
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)

    ok = await frontend._async_ensure_card_resource(hass, "2.2.0-789")

    assert ok is True
    assert resources.update_calls == 1
    items = {item[CONF_ID]: item for item in resources.async_items()}
    assert items["local"]["url"] == f"{CARD_LEGACY_BASE_URL}?v=2.2.0-789"
    assert items["canonical"]["url"] == CARD_CANONICAL_BASE_URL


@pytest.mark.asyncio
async def test_ensure_resource_is_idempotent(hass) -> None:
    resources = _FakeResources(
        [
            {
                CONF_ID: "abc",
                CONF_TYPE: "module",
                "url": f"{CARD_LEGACY_BASE_URL}?v=stable",
            }
        ]
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)

    ok = await frontend._async_ensure_card_resource(hass, "stable")

    assert ok is True
    assert resources.create_calls == 0
    assert resources.update_calls == 0


@pytest.mark.asyncio
async def test_ensure_resource_migrates_canonical_to_local(hass) -> None:
    resources = _FakeResources(
        [
            {
                CONF_ID: "canonical",
                CONF_TYPE: "module",
                "url": f"{CARD_CANONICAL_BASE_URL}?v=old",
            }
        ]
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)

    ok = await frontend._async_ensure_card_resource(hass, "2.2.0-999")

    assert ok is True
    assert resources.update_calls == 1
    assert resources.async_items()[0]["url"] == f"{CARD_LEGACY_BASE_URL}?v=2.2.0-999"


@pytest.mark.asyncio
async def test_ensure_resource_falls_back_without_lovelace(hass) -> None:
    ok = await frontend._async_ensure_card_resource(hass, "fallback")

    assert ok is False


async def test_resource_preserves_unrelated_urls_and_parameters(hass, caplog) -> None:
    """Only update the selected local module. Leave manual copies alone."""
    other = [
        {
            CONF_ID: "external",
            CONF_TYPE: "module",
            "url": f"https://example.org{CARD_LEGACY_BASE_URL}",
        },
        {
            CONF_ID: "manual",
            CONF_TYPE: "module",
            "url": "/hacsfiles/krisinformation/other.js",
        },
        {CONF_ID: "malformed", CONF_TYPE: "module", "url": "https://[broken"},
        {
            CONF_ID: "copy",
            CONF_TYPE: "module",
            "url": f"{CARD_LEGACY_BASE_URL}?v=private",
        },
    ]
    resources = _FakeResources(
        [
            {
                CONF_ID: "integration",
                CONF_TYPE: "module",
                "url": f"{CARD_LEGACY_BASE_URL}?foo=1&foo=2&v=old#anchor",
            },
            *[dict(item) for item in other],
        ]
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)
    assert await frontend._async_ensure_card_resource(hass, "new")
    assert (
        resources.async_items()[0]["url"]
        == f"{CARD_LEGACY_BASE_URL}?foo=1&foo=2&v=new#anchor"
    )
    assert resources.async_items()[1:] == other
    assert resources.update_calls == 1
    assert resources.create_calls == 0
    assert "Multiple" in caplog.text
    assert "private" not in caplog.text


async def test_do_not_repurpose_unrelated_resource_type(hass) -> None:
    item = {CONF_ID: "style", CONF_TYPE: "css", "url": CARD_LEGACY_BASE_URL}
    resources = _FakeResources([item.copy()])
    hass.data[LOVELACE_DATA] = SimpleNamespace(resources=resources)
    assert not await frontend._async_ensure_card_resource(hass, "new")
    assert resources.async_items() == [item]
    assert resources.update_calls == 0
    assert resources.create_calls == 0


async def test_card_wait_does_not_delay_component_setup(hass, monkeypatch) -> None:
    """A slow optional resource must not sit in front of the first VMA request."""
    waiting = asyncio.Event()
    release = asyncio.Event()

    async def delayed_setup(_hass):
        waiting.set()
        await release.wait()

    monkeypatch.setattr(krisinformation, "async_setup_frontend", delayed_setup)
    setup = hass.async_create_task(krisinformation.async_setup(hass, {}))
    try:
        async with asyncio.timeout(5):
            await waiting.wait()
        assert setup.done() and setup.result() is True
    finally:
        release.set()
        await hass.async_block_till_done()
