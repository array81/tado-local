"""Services for Tado Local """

from __future__ import annotations

import logging
import aiohttp

from homeassistant.core import  HomeAssistant, ServiceCall

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_RESUME_ALL_SCHEDULES = "resume_all_schedules"
SERVICE_TURN_OFF_ALL_ZONES = "turn_off_all_zones"


async def async_setup_services(hass: HomeAssistant) -> None:
    """Set up the services for Tado Local.

    The services are registered once and act on every configured TadoLocal
    server (one per Internet Bridge), so "all zones" really means all zones.
    """
    if hass.services.has_service(DOMAIN, SERVICE_RESUME_ALL_SCHEDULES):
        return

    async def _async_send_all_zones_update(heating_enabled: bool, persistent: bool):
        params = {
            "heating_enabled": "true" if heating_enabled else "false",
            "persistant": "true" if persistent else "false",
        }

        async with aiohttp.ClientSession() as session:
            for data in list(hass.data.get(DOMAIN, {}).values()):
                url = f"{data['base_url']}/zones/set"
                try:
                    async with session.post(url, params=params) as response:
                        if response.status != 200:
                            _LOGGER.error("Errore update Tado: %s", await response.text())
                except Exception as err:
                    _LOGGER.error("Errore connessione update: %s", err)

        for data in list(hass.data.get(DOMAIN, {}).values()):
            await data["coordinator"].async_request_refresh()

    async def handle_resume_schedules(call: ServiceCall) -> None:
        """Service to resume all schedules."""
        persistent = call.data.get("persistent", False)
        _LOGGER.debug("Service call: resume_all_schedules(persistent=%s)", persistent)
        await _async_send_all_zones_update(True, persistent)

    async def handle_turn_off_all(call: ServiceCall) -> None:
        """Service to turn off all zones."""
        persistent = call.data.get("persistent", False)
        _LOGGER.debug("Service call: turn_off_all_zones(persistent=%s)", persistent)
        await _async_send_all_zones_update(False, persistent)

    hass.services.async_register(
        DOMAIN, SERVICE_RESUME_ALL_SCHEDULES, handle_resume_schedules
    )
    hass.services.async_register(
        DOMAIN, SERVICE_TURN_OFF_ALL_ZONES, handle_turn_off_all
    )

async def async_unload_services(hass: HomeAssistant) -> None:
    """Unload Tado Local services."""
    hass.services.async_remove(DOMAIN, SERVICE_RESUME_ALL_SCHEDULES)
    hass.services.async_remove(DOMAIN, SERVICE_TURN_OFF_ALL_ZONES)
