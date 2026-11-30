import asyncio
import logging
import json
import aiohttp
import async_timeout
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.components.persistent_notification import async_create

from .services import async_setup_services, async_unload_services
from .const import (
    DOMAIN,
    CONF_IP_ADDRESS,
    CONF_PORT,
    CONF_UPDATE_INTERVAL,
    PLATFORMS,
    LEGACY_UNIQUE_ID_PREFIX,
    bridge_serial,
    device_identifier,
    unique_id,
    zone_identifier,
)

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Configura l'integrazione da una config entry."""
    
    # Legge dai dati iniziali o dalle opzioni modificate
    config = entry.options if entry.options else entry.data
    
    ip = config.get(CONF_IP_ADDRESS, entry.data.get(CONF_IP_ADDRESS))
    port = config.get(CONF_PORT, entry.data.get(CONF_PORT))
    interval = config.get(CONF_UPDATE_INTERVAL, entry.data.get(CONF_UPDATE_INTERVAL))
    
    base_url = f"http://{ip}:{port}"

    async def async_get_data():
        """Polling di backup: scarica dati completi (Zone + Device)."""
        async with aiohttp.ClientSession() as session:
            try:
                async with async_timeout.timeout(15):
                    # Zone
                    async with session.get(f"{base_url}/zones") as resp_zones:
                        if resp_zones.status != 200:
                            raise UpdateFailed(f"Errore API Zones: {resp_zones.status}")
                        zones_json = await resp_zones.json()

                    # Device
                    async with session.get(f"{base_url}/devices") as resp_devices:
                        if resp_devices.status != 200:
                            raise UpdateFailed(f"Errore API Devices: {resp_devices.status}")
                        devices_json = await resp_devices.json()

                    # Server status
                    async with session.get(f"{base_url}/status") as resp_status:
                        if resp_status.status != 200:
                            raise UpdateFailed(f"Errore API Status: {resp_status.status}")
                        status_info = await resp_status.json()

                        cloud_api = status_info.get("cloud_api", None)
                        if cloud_api:
                            if cloud_api.get("enabled", False):
                                if not cloud_api.get("authenticated", False):
                                    if cloud_api.get("authentication_required", False):
                                        _LOGGER.info(f"Cloud needs authentication: {cloud_api.get('message', '')}")
                                        if cloud_api.get('user_code'): 
                                            async_create(
                                                hass,
                                                f"{cloud_api.get('message', '')}\nUsercode: {cloud_api.get('user_code')}, Expires in: {cloud_api.get('auth_expires_in')} seconds.",
                                                title=f"Tado Local: Cloud Authentication Required ({base_url})",
                                                notification_id=f"tado_local_cloud_auth_{entry.entry_id}",
                                            )
                                        else:
                                            async_create(
                                                hass,
                                                "Look in TadoLocal Sever log for details.",
                                                title=f"Tado Local: Cloud Authentication Required ({base_url})",
                                                notification_id=f"tado_local_cloud_auth_{entry.entry_id}",
                                            )


                    zones_list = zones_json.get("zones", zones_json) if isinstance(zones_json, dict) else zones_json
                    devices_list = devices_json.get("devices", devices_json) if isinstance(devices_json, dict) else devices_json

                    return {
                        "zones": zones_list,
                        "devices": devices_list,
                        "status": status_info
                    }

            except Exception as err:
                raise UpdateFailed(f"Errore di connessione: {err}")

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name="tado_local_data",
        update_method=async_get_data,
        update_interval=timedelta(seconds=interval),
    )

    await coordinator.async_config_entry_first_refresh()

    # Namespace for unique IDs and device identifiers of this entry, so that
    # several TadoLocal servers (one per Internet Bridge) can be added.
    namespace = bridge_serial(coordinator.data.get("devices", [])) or entry.entry_id
    coordinator.namespace = namespace
    await _async_migrate_to_namespace(hass, entry, namespace)

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "base_url": base_url,
    }

    # Avviamo il background task per gli eventi SSE (Push)
    entry.async_create_background_task(
        hass, 
        sse_listener(hass, coordinator, base_url), 
        "tado_local_sse_listener"
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    
    # Listener per ricaricare se le opzioni cambiano
    entry.async_on_unload(entry.add_update_listener(update_listener))

    await async_setup_services(hass)

    return True


async def _async_migrate_to_namespace(hass: HomeAssistant, entry: ConfigEntry, namespace: str) -> None:
    """Move registry entries of this entry from the legacy IDs to namespaced IDs.

    Up to now unique IDs were built from the TadoLocal zone/device IDs only
    (e.g. "tado_local_zone_1"). This migration prefixes them with the bridge
    serial (e.g. "IB1234567890_tado_local_zone_1"). Entity IDs, names, areas,
    history and everything that references the entities stay unchanged.
    The migration is idempotent and only touches entries of this config entry.
    """
    ent_reg = er.async_get(hass)
    prefix = f"{namespace}_"

    @callback
    def _migrate_entity(entity_entry: er.RegistryEntry):
        old = entity_entry.unique_id
        if old.startswith(prefix) or not old.startswith(LEGACY_UNIQUE_ID_PREFIX):
            return None
        new = unique_id(namespace, old)
        if ent_reg.async_get_entity_id(entity_entry.domain, DOMAIN, new):
            _LOGGER.warning("Cannot migrate %s: unique ID %s already exists", entity_entry.entity_id, new)
            return None
        return {"new_unique_id": new}

    await er.async_migrate_entries(hass, entry.entry_id, _migrate_entity)

    dev_reg = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        new_identifiers = set()
        changed = False
        for ident in device.identifiers:
            # Legacy identifiers are 3-tuples: (DOMAIN, "zone"|"device", id)
            if len(ident) == 3 and ident[0] == DOMAIN and ident[1] in ("zone", "device"):
                kind, local_id = ident[1], ident[2]
                new_identifiers.add(
                    zone_identifier(namespace, local_id)
                    if kind == "zone"
                    else device_identifier(namespace, local_id)
                )
                changed = True
            else:
                new_identifiers.add(ident)
        if changed:
            dev_reg.async_update_device(device.id, new_identifiers=new_identifiers)

    if entry.unique_id != namespace and namespace != entry.entry_id:
        hass.config_entries.async_update_entry(entry, unique_id=namespace)

async def update_listener(hass: HomeAssistant, entry: ConfigEntry):
    """Ricarica l'integrazione quando le opzioni cambiano."""
    await hass.config_entries.async_reload(entry.entry_id)

async def sse_listener(hass: HomeAssistant, coordinator: DataUpdateCoordinator, base_url: str):
    """Ascolta lo stream SSE."""
    url = f"{base_url}/events"
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=None) as response:
                    async for line in response.content:
                        line_str = line.decode("utf-8").strip()
                        if line_str.startswith("data:"):
                            json_str = line_str[5:].strip()
                            try:
                                event_data = json.loads(json_str)
                                handle_event(coordinator, event_data)
                            except json.JSONDecodeError:
                                pass
        except Exception:
            await asyncio.sleep(10)

def handle_event(coordinator: DataUpdateCoordinator, event: dict):
    """Aggiorna i dati locali."""
    event_type = event.get("type")
    current_data = coordinator.data
    zones_list = current_data.get("zones", [])
    devices_list = current_data.get("devices", [])
    status_info = current_data.get("status", None)
    updated = False

    if event_type == "zone":
        zone_id = event.get("zone_id")
        new_state = event.get("state")
        if zone_id and new_state:
            for zone in zones_list:
                zid = zone.get("zone_id") or zone.get("id")
                if zid == zone_id:
                    zone["state"] = new_state
                    updated = True
                    break

    elif event_type == "device":
        device_id = event.get("device_id")
        new_state = event.get("state")
        if device_id and new_state:
            for device in devices_list:
                did = device.get("device_id") or device.get("id")
                if did == device_id:
                    device["state"] = new_state
                    updated = True
                    break

    if updated:
        coordinator.async_set_updated_data({
            "zones": zones_list,
            "devices": devices_list,
            "status": status_info
        })

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            await async_unload_services(hass)
    return unload_ok