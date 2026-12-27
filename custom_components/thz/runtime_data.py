"""Per-entry runtime state of the THZ integration.

Stored as ``entry.runtime_data`` by ``async_setup_entry`` and read by the
platforms, the services and diagnostics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import ENTITY_ID_STYLE_DEFAULT, ENTITY_VISIBILITY_DEFAULT

if TYPE_CHECKING:
    from .advisor_coordinator import AdvisorCoordinator
    from .fault_state import THZFaultTracker
    from .parameter_poller import ParameterPoller
    from .power_unit import PowerUnitDetector
    from .register_maps.register_map_manager import (
        RegisterMapManager,
        RegisterMapManagerWrite,
    )
    from .thz_device import THZDevice

# A block coordinator's data: the block's bytes, None if the block is missing.
BlockCoordinator: TypeAlias = DataUpdateCoordinator[bytes | None]


@dataclass
class THZRuntimeData:
    """Runtime state of one config entry (one heat pump)."""

    device: THZDevice
    # Device registry identifier of the heat pump ("ip-<host>" / "usb-<dev>").
    device_id: str
    write_manager: RegisterMapManagerWrite
    register_manager: RegisterMapManager
    # Polls the registers of the number, select, switch and time entities.
    poller: ParameterPoller
    # Block coordinators by block name ("pxxFB").
    coordinators: dict[str, DataUpdateCoordinator[Any]] = field(default_factory=dict)
    # Polled blocks the firmware does not have (no entities are created).
    unsupported_blocks: set[str] = field(default_factory=set)
    entity_id_style: str = ENTITY_ID_STYLE_DEFAULT
    entity_visibility: str = ENTITY_VISIBILITY_DEFAULT
    entity_id_prefix: str | None = None
    # Device registry id of the heat pump, the parent of the sub-devices.
    device_entry_id: str | None = None
    # Name of the configured area, suggested for the sub-devices.
    area_name: str | None = None
    # Set up by the platforms: fault memory tracking.
    fault_tracker: THZFaultTracker | None = None
    fault_source: DataUpdateCoordinator[Any] | None = None
    # Set up when the firmware has the heating relative power: calibrates
    # the advisor's controller model and runs the advisor.
    advisor: AdvisorCoordinator | None = None
    # Unit (W or kW) of the pxxFB power readings; None without such fields.
    power_units: PowerUnitDetector | None = None

    def polled_coordinator(self, block: str) -> DataUpdateCoordinator[Any] | None:
        """Return the coordinator of a polled block the firmware has.

        None for a block that is not polled or that the firmware does not
        have (it never delivers data, so no entity should show it).
        """
        if block in self.unsupported_blocks:
            return None
        return self.coordinators.get(block)


THZConfigEntry = ConfigEntry[THZRuntimeData]


def loaded_runtime_data(entry: Any) -> THZRuntimeData | None:
    """Return the runtime data, or None for an entry that is not loaded."""
    data = getattr(entry, "runtime_data", None)
    return data if isinstance(data, THZRuntimeData) else None
