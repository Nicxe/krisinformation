"""Exercise the queued automation contract using Home Assistant itself."""

from homeassistant.core import Event, HomeAssistant
from homeassistant.setup import async_setup_component

from .cap import VmaFeed, snapshot


async def test_two_incidents_reach_queued_automation(
    hass: HomeAssistant, vma_feed: VmaFeed, cap_alert: dict
) -> None:
    """Replace the example notification with a local counting event."""
    events: list[Event] = []
    hass.bus.async_listen("example_received", events.append)
    await vma_feed.start(snapshot())
    automation = {
        "alias": "Example queued VMA",
        "mode": "queued",
        "triggers": [
            {
                "trigger": "event",
                "event_type": "krisinformation_new_alert",
                "event_data": {
                    "environment": "production",
                    "confirmed": True,
                    "config_entry_id": vma_feed.entry.entry_id,
                },
            }
        ],
        "actions": [
            {
                "event": "example_received",
                "event_data": {"incident": "{{ trigger.event.data.incident_id }}"},
            }
        ],
    }
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    await hass.async_block_till_done()
    other = {**cap_alert, "identifier": "b", "incidents": "incident-b"}
    await vma_feed.poll(snapshot(cap_alert, other))
    assert sorted(e.data["incident"] for e in events) == ["incident-a", "incident-b"]
    hass.bus.async_fire(
        "krisinformation_new_alert",
        {**vma_feed.events[0].data, "config_entry_id": "another"},
    )
    await hass.async_block_till_done()
    assert len(events) == 2
