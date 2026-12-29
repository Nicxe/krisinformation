"""Short-lived, per-entry SR revision boundaries, separate from event state."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
_STORE_ERRORS = (
    HomeAssistantError,
    OSError,
    TypeError,
    ValueError,
    KeyError,
    NotImplementedError,
)


def _valid(record: dict) -> bool:
    def timestamp(value):
        return (
            type(value) in (float, int)
            and -1e12 < value < 1e12
            and math.isfinite(value)
        )

    return (
        isinstance(record, dict)
        and isinstance(record.get("id"), str)
        and record.get("kind") in ("Alert", "Update", "Cancel")
        and timestamp(record.get("sent"))
        and timestamp(record.get("until"))
        and "expires" in record
        and (
            record["expires"] is None
            if record["kind"] == "Cancel"
            else timestamp(record["expires"])
        )
        and isinstance(record.get("replaced"), list)
        and all(isinstance(item, str) for item in record["replaced"])
    )


class RevisionHistory:
    """Keep only revision ids and deadlines. Do not persist text or event baselines."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, environment: str, area: str
    ) -> None:
        self.store = Store(
            hass, 1, f"{DOMAIN}.{entry_id}.vma_revisions", atomic_writes=True
        )
        self._scope = hashlib.sha256(f"{environment}:{area}".encode()).hexdigest()
        self.records: dict[str, dict] = {}
        self._saved: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._writable = False
        self._failed = False

    async def async_load(self) -> None:
        try:
            data = await self.store.async_load()
            if data is not None:
                if not isinstance(data, dict) or not all(
                    isinstance(group, dict)
                    and all(_valid(row) for row in group.values())
                    for group in data.values()
                ):
                    raise ValueError
                self._saved = data
                self.records = dict(data.get(self._scope, {}))
            self._writable = True
        except _STORE_ERRORS:
            _LOGGER.warning("Cannot read VMA revision history, using memory only")

    async def async_save(self) -> None:
        if not self._writable:
            return
        async with self._lock:
            now = dt_util.utcnow().timestamp()
            groups = {**self._saved, self._scope: self.records.copy()}
            for key, group in list(groups.items()):
                active = {k: v for k, v in group.items() if v["until"] > now}
                if active:
                    groups[key] = active
                else:
                    del groups[key]
            if groups == self._saved and not self._failed:
                return
            try:
                await self.store.async_save(groups)
                if await self.store.async_load() != groups:
                    raise OSError
            except _STORE_ERRORS:
                if not self._failed:
                    _LOGGER.warning(
                        "Cannot save VMA revision history, retrying on next update"
                    )
                self._failed = True
                return
            if self._failed:
                _LOGGER.info("VMA revision history storage recovered")
            self._failed = False
            self._saved = groups

    async def async_close(self) -> None:
        self._writable = False
        async with self._lock:
            pass
