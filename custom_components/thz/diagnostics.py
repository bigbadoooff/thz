"""Diagnostics support for THZ integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_DEVICE_IDENTIFIER
from .runtime_data import loaded_runtime_data

# Keys to redact from diagnostics to protect user privacy
TO_REDACT = {
    "host",
    "device",
    "unique_id",
    "serial",
    "alias",
    "area",
    CONF_DEVICE_IDENTIFIER,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry.

    This provides useful information for troubleshooting issues with the
    THZ integration without exposing sensitive data like IP addresses or
    serial numbers.
    """
    entry_data = loaded_runtime_data(config_entry)
    device = entry_data.device if entry_data else None
    coordinators = entry_data.coordinators if entry_data else {}

    # Collect basic device information
    # _firmware_version rather than the firmware_version property, which
    # raises while the version is unknown.
    device_info = {
        "firmware_version": getattr(device, "_firmware_version", None) or "unknown",
        "connection_type": getattr(device, "connection", None) or "unknown",
        "initialized": getattr(device, "_initialized", False),
    }

    # Collect coordinator information (without sensitive data)
    coordinator_info = {}
    for block_name, coordinator in coordinators.items():
        # Only TimestampDataUpdateCoordinator records the time of the last
        # successful update; the plain DataUpdateCoordinator used here does
        # not have the attribute at all.
        last_update_time = None
        success_time = getattr(coordinator, "last_update_success_time", None)
        if success_time:
            last_update_time = str(success_time)

        update_interval = None
        if coordinator.update_interval:
            update_interval = str(coordinator.update_interval)

        coordinator_info[block_name] = {
            "last_update_success": coordinator.last_update_success,
            "last_update_time": last_update_time,
            "update_interval": update_interval,
            "data_length": len(coordinator.data) if coordinator.data else 0,
        }

    # Collect register information (counts only, no data)
    register_manager = entry_data.register_manager if entry_data else None
    write_manager = entry_data.write_manager if entry_data else None

    register_counts: dict[str, Any] = {}
    if register_manager:
        all_registers = register_manager.get_all_registers()
        register_counts["read_blocks"] = len(all_registers)
        total_sensors = sum(len(entries) for entries in all_registers.values())
        register_counts["read_sensors"] = total_sensors

    if write_manager:
        params = write_manager.params()
        register_counts["write_entities"] = len(params)

        # Count by type
        type_counts: dict[str, int] = {}
        for param in params.values():
            type_counts[param.type] = type_counts.get(param.type, 0) + 1
        register_counts["write_entity_types"] = type_counts

    # Build diagnostics data
    diagnostics_data = {
        "config_entry": {
            # The title embeds the host / serial device path, e.g.
            # "THZ (ip: 192.168.1.5)", i.e. the very values redacted below.
            "title": REDACTED,
            "version": config_entry.version,
            "data": async_redact_data(config_entry.data, TO_REDACT),
        },
        "device": device_info,
        "coordinators": coordinator_info,
        "registers": register_counts,
    }

    # Add raw block hex dumps from all coordinator data
    raw_block_data = {}
    for block_name, coordinator in coordinators.items():
        if coordinator.data:
            raw_block_data[block_name] = {
                "hex": coordinator.data.hex(),
                "length": len(coordinator.data),
            }
        else:
            raw_block_data[block_name] = {"hex": None, "length": 0}

    diagnostics_data["raw_blocks"] = raw_block_data

    # Configured and detected unit (W / kW) of the pxxFB power readings.
    power_units = entry_data.power_units if entry_data else None
    if power_units is not None:
        diagnostics_data["power_units"] = power_units.diagnostics()

    return diagnostics_data
