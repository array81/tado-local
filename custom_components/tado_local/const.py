"""Costanti per l'integrazione Tado Local."""

DOMAIN = "tado_local"

CONF_IP_ADDRESS = "ip_address"
CONF_PORT = "port"
CONF_UPDATE_INTERVAL = "update_interval"

DEFAULT_UPDATE_INTERVAL = 30
DEFAULT_PORT = 4407

PLATFORMS = ["climate", "sensor", "binary_sensor", "text"]

# Uniformiamo il produttore per far apparire il logo Tado ufficiale
MANUFACTURER = "Tado"
MASTER_DEVICE = "internet_bridge"

# Mappa per abbellire i nomi dei modelli
MODEL_MAP = {
    "internet_bridge": "Internet Bridge",
    "thermostat": "Smart Thermostat",
    "smart_ac_control": "Smart AC Control",
    "radiator_valve": "Radiator Thermostat",
    "extension_kit": "Extension Kit",
    "zone_control": "Zone Control" # Nome logico per le zone
}

def format_model(raw_model):
    """Formatta il nome del modello (es. smart_ac_control -> Smart AC Control)."""
    if not raw_model:
        return "Unknown Device"
    # Cerca nella mappa, altrimenti sostituisce _ con spazi e mette le maiuscole
    return MODEL_MAP.get(raw_model, raw_model.replace("_", " ").title())

# -----------------------------------------------------------------------------
# Multi-bridge support
# -----------------------------------------------------------------------------
# Every config entry talks to one TadoLocal server, and every TadoLocal server
# talks to exactly one tado Internet Bridge. Zone and device IDs are local to a
# TadoLocal server (they start at 1 on every server), so two servers produce
# the same IDs. To let several entries coexist, all unique IDs and device
# identifiers are prefixed with a per-entry namespace: the serial number of the
# Internet Bridge (falls back to the config entry ID if no bridge is reported).

LEGACY_ENTRY_UNIQUE_ID = "tado_local_server"
LEGACY_UNIQUE_ID_PREFIX = "tado_local_"


def unique_id(namespace: str, legacy_unique_id: str) -> str:
    """Return the namespaced unique ID for an entity."""
    return f"{namespace}_{legacy_unique_id}"


def zone_identifier(namespace: str, zone_id) -> tuple[str, str]:
    """Return the device registry identifier of a zone device."""
    return (DOMAIN, f"{namespace}_zone_{zone_id}")


def device_identifier(namespace: str, device_id) -> tuple[str, str]:
    """Return the device registry identifier of a physical device."""
    return (DOMAIN, f"{namespace}_device_{device_id}")


def bridge_serial(devices: list) -> str | None:
    """Return the serial number of the Internet Bridge, if reported."""
    for device in devices or []:
        if device.get("device_type") == MASTER_DEVICE and device.get("serial_number"):
            return device["serial_number"]
    return None
