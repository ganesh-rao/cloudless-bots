"""Shared status coordinator for Cloudless Bots entities."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import CloudlessBotsApi
from .const import DOMAIN, SCAN_INTERVAL_SECONDS


class CloudlessBotsCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, api: CloudlessBotsApi) -> None:
        super().__init__(
            hass,
            logger=logging.getLogger(__name__),
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.api = api
        self.catalog: dict[str, Any] = {}

    async def _async_update_data(self) -> dict[str, Any]:
        if not self.catalog:
            self.catalog = await self.hass.async_add_executor_job(self.api.catalog)
        return await self.hass.async_add_executor_job(self.api.status)
