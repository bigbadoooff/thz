# custom_components/thz/sensor.py
"""THZ Sensor Platform for Home Assistant.

This module provides the sensor platform for the THZ integration in Home Assistant.
It defines the setup routine for sensor entities, decoding logic for raw sensor
data, and a generic sensor entity class for representing THZ device sensors.

Key Components:
    - async_setup_entry: Asynchronous setup for THZ sensor entities.
    - decode_value: Utility function to decode raw bytes from the device.
    - normalize_entry: Helper to standardize sensor entry definitions.
    - THZGenericSensor: Entity class representing a generic THZ sensor.

The integration reads register mappings from the THZ device, decodes sensor
values according to their metadata, and exposes them as HA sensor entities.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from .advisor_sensor import async_setup_advisor_sensors
from .const import (
    DOMAIN,
    ENTITY_ID_STYLE_DEFAULT,
    ENTITY_VISIBILITY_DEFAULT,
    should_hide_entity,
    should_hide_entity_by_default,
)
from .cop_sensor import async_setup_cop_sensors
from .devices import assign_subdevices, thz_device_info
from .entity_id_style import resolve_suggested_object_id
from .fault_sensor import async_setup_fault_sensors
from .log_once import OncePerEpisode
from .power_unit import POWER_DECODE_TYPE, PowerUnitDetector
from .register_maps.register_map_manager import RegisterMapManager
from .runtime_data import BlockCoordinator, THZConfigEntry
from .value_codec import decode_raw_value
from .value_maps import (
    STATE_TRANSLATED_DECODE_TYPES,
    state_options,
    state_slug,
    to_state,
)

if TYPE_CHECKING:
    from ._typing_compat import AddConfigEntryEntitiesCallback

_LOGGER = logging.getLogger(__name__)

# The serial protocol only has a 1-byte checksum, so an occasional corrupted
# frame can slip through and decode to garbage (e.g. -3276.8 degC). Reporting
# None ("unknown") for one poll is far cheaper than a corrupted long-term
# statistics history; the next good poll reports the real value again.
_TEMPERATURE_RANGE = (-50.0, 100.0)

# Sensors that legitimately exceed the standard ceiling: a stagnating solar
# collector (pump stopped in full sun) reaches 150-200 degC, and the
# compressor hot gas line can run above 100 degC.
_WIDE_TEMPERATURE_RANGES: dict[str, tuple[float, float]] = {
    "collector_temp": (-50.0, 300.0),
    "solar_collector_temp": (-50.0, 300.0),
    "hotgas_temp": (-50.0, 200.0),
}

# The heat pump reports -60.0 degC for a temperature sensor that is not
# connected (raw -600, fda8). It reads as unknown without a warning.
_SENSOR_NOT_CONNECTED = -60.0

# Decode types marking a field that does not exist on this firmware. FHEM's
# own maps use "n.a." and (once, a typo kept for fidelity) "n.a" for fields
# whose nibble was repurposed; creating sensors for them only shows raw hex.
_SKIPPED_DECODE_TYPES = frozenset({"disabled", "n.a.", "n.a"})

# Read-only sensors backed by a DataUpdateCoordinator: no per-entity polling
# and no service actions, so updates are not limited.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: THZConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up THZ sensor entities from a config entry.

    This function initializes sensor entities for the THZ integration by
    retrieving register mappings, creating sensor metadata, and adding
    the entities to Home Assistant.

    Args:
        hass: The Home Assistant instance.
        config_entry: The configuration entry for this integration.
        async_add_entities: Callback to add entities to Home Assistant.

    Returns:
        None
    """
    entry_data = config_entry.runtime_data
    register_manager: RegisterMapManager = entry_data.register_manager
    coordinators = entry_data.coordinators
    device_id = entry_data.device_id
    unsupported_blocks: set[str] = entry_data.unsupported_blocks
    entity_id_style = entry_data.entity_id_style
    entity_visibility = entry_data.entity_visibility
    entity_id_prefix = entry_data.entity_id_prefix

    # Create sensors
    sensors = []
    seen_sensor_names = set()  # Track sensor names to avoid duplicates
    # Unique ids the skipped placeholder fields would have (see below).
    placeholder_ids: set[str] = set()
    for block, fields in register_manager.fields().items():
        # Get the coordinator for this block
        coordinator = coordinators.get(block)
        if coordinator is None:
            _LOGGER.debug("No coordinator found for block %s, skipping sensors", block)
            continue

        if block in unsupported_blocks:
            _LOGGER.debug(
                "Block %s is unsupported on this firmware, skipping entity creation",
                block,
            )
            continue

        block_hex = block.removeprefix("pxx")  # Remove "pxx" prefix
        block_bytes = bytes.fromhex(block_hex)
        for read_field in fields:
            # Skip fields that are disabled or absent on this firmware
            if read_field.decode_type in _SKIPPED_DECODE_TYPES:
                placeholder_ids.add(
                    sensor_unique_id(
                        device_id, block_bytes, read_field.byte_offset, read_field.name
                    )
                )
                continue

            # Bit flags are handled by the binary_sensor platform
            if read_field.is_bit:
                continue

            sensor_name = read_field.name

            # Skip duplicate sensor names - only create the first occurrence
            if sensor_name in seen_sensor_names:
                _LOGGER.debug(
                    "Skipping duplicate sensor '%s' in block %s (already created)",
                    sensor_name,
                    block,
                )
                continue

            seen_sensor_names.add(sensor_name)

            meta = read_field.meta
            entry = {
                "name": sensor_name,
                "offset": read_field.byte_offset,
                "length": read_field.byte_length,
                "decode": read_field.decode_type,
                "factor": read_field.factor,
                "unit": meta.get("unit"),
                "device_class": meta.get("device_class"),
                "state_class": meta.get("state_class"),
                "icon": meta.get("icon"),
                "translation_key": read_field.translation_key,
                "enabled_default": meta.get("enabled_default", True),
            }
            if read_field.nibble is not None:
                # Single-nibble value (e.g. Weekday) sharing its byte with the
                # neighbouring nibble.
                entry["nibble"] = read_field.nibble
            sensors.append(
                THZGenericSensor(
                    coordinator,
                    entry=entry,
                    block=block_bytes,
                    device_id=device_id,
                    entity_id_style=entity_id_style,
                    entity_visibility=entity_visibility,
                    entity_id_prefix=entity_id_prefix,
                    power_units=entry_data.power_units,
                )
            )
    assign_subdevices(sensors, config_entry)
    async_add_entities(sensors)
    _async_remove_placeholder_sensors(
        hass,
        config_entry,
        placeholder_ids - {sensor.unique_id for sensor in sensors},
    )

    # Set up COP sensors separately
    await async_setup_cop_sensors(hass, config_entry, async_add_entities)
    await async_setup_fault_sensors(hass, config_entry, async_add_entities)
    await async_setup_advisor_sensors(hass, config_entry, async_add_entities)


def sensor_unique_id(device_id: str, block: bytes, byte_offset: int, name: str) -> str:
    """Return the unique id of the sensor for a read-map field.

    ``block`` is formatted as its bytes repr (as Python prints the bytes of
    pxxFB, for example); changing that would change the unique id of every
    sensor.
    """
    name_slug = name.lower().replace(" ", "_")
    return f"thz_{device_id}_{block!r}_{byte_offset}_{name_slug}"


@callback
def _async_remove_placeholder_sensors(
    hass: HomeAssistant, config_entry: THZConfigEntry, unique_ids: set[str]
) -> None:
    """Remove registry entries of sensors for "n.a." placeholder fields.

    Fields the firmware does not have ("n.a."/"n.a" in the map) get no
    sensor. Entries that earlier versions registered for them would stay
    as "no longer provided"; they are removed, for this config entry only.
    """
    registry = er.async_get(hass)
    for unique_id in unique_ids:
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        if entity_id is None:
            continue
        registry_entry = registry.async_get(entity_id)
        if registry_entry is None or (
            registry_entry.config_entry_id != config_entry.entry_id
        ):
            continue
        registry.async_remove(entity_id)
        _LOGGER.info("Removed %s: the firmware has no such value", entity_id)


def decode_value(
    raw: bytes, decode_type: str, factor: float = 1.0
) -> int | float | bool | str:
    """Decode a raw byte value according to the specified decode type.

    This is a backward-compatible wrapper around :func:`value_codec.decode_raw_value`.

    Args:
        raw: The raw bytes to decode.
        decode_type: The type of decoding to apply. Supported types:
            - "hex2int": Signed integer divided by factor.
            - "hex": Unsigned integer divided by factor.
            - "bitX": Extracts bit number X (e.g., "bit3").
            - "nbitX": Negation of bit X (e.g., "nbit2").
            - "esp_mant": Big-endian IEEE-754 float divided by factor.
            - "esp_mant_w": "esp_mant" power, W or kW (see power_unit.py).
            - "hexdate": 2-byte unsigned int formatted as "DD.MM".
            - "clockdate": 3-byte date → "YYYY-MM-DD".
            - "somwinmode": Map lookup for summer/winter mode.
            - "weekday": Map lookup for day of week.
            - "faultmap": Big-endian unsigned int looked up in faultmap table.
            - "hex2time": Big-endian decimal-encoded time → "HH:MM".
            - "hex2error": 4-byte LSB-first bitmap → comma-separated fault list.
            - "turnhexdate"/"turnhex2time": Byte-swapped date/time, used for
              the firmware 4.39/5.39 fault log (see value_codec for details).
            - Any other: Returns hexadecimal representation.
        factor: The divisor for "hex2int", "hex" and "esp_mant" decoding.
            Defaults to 1.0.

    Returns:
        The decoded value (int, float, bool, or str).
    """
    return decode_raw_value(raw, decode_type, factor)


def normalize_entry(entry: tuple[Any, ...] | dict[str, Any]) -> dict[str, Any]:
    """Normalize a sensor entry to a standard dictionary format.

    This function accepts either a tuple or a dictionary representing a
    sensor entry. If a tuple is provided, it is unpacked into a dictionary
    with predefined keys. If a dictionary is provided, it is returned as-is.

    Args:
        entry: The sensor entry to normalize. If a tuple, it should contain
            (name, offset, length, decode, factor[, meta_dict]) where the
            optional 6th element is a dict with HA metadata keys: unit,
            device_class, state_class, icon, translation_key,
            enabled_default.

    Returns:
        A dictionary containing the normalized sensor entry.

    Raises:
        ValueError: If the entry is not a tuple or dictionary.
    """
    if isinstance(entry, tuple):
        name, offset, length, decode, factor = entry[:5]
        meta = entry[5] if len(entry) > 5 else {}
        return {
            "name": name.strip(),
            "offset": offset,
            "length": length,
            "decode": decode,
            "factor": factor,
            "unit": meta.get("unit"),
            "device_class": meta.get("device_class"),
            "state_class": meta.get("state_class"),
            "icon": meta.get("icon"),
            "translation_key": meta.get("translation_key"),
            "enabled_default": meta.get("enabled_default", True),
        }
    if isinstance(entry, dict):
        return entry

    raise ValueError("Unsupported sensor entry format.")


class THZGenericSensor(CoordinatorEntity[BlockCoordinator], SensorEntity):
    """Represents a generic sensor entity for the THZ integration.

    This class is responsible for managing the state and properties of a
    sensor associated with a THZ device. It uses a coordinator to poll data
    from the device at configurable intervals, then decodes the relevant
    bytes for this sensor.

    Attributes:
        _block: Block identifier associated with the sensor.
        _offset: Offset within the block for sensor data.
        _length: Length of the sensor data in bytes.
        _decode_type: Type used to decode the sensor data.
        _factor: Factor to apply to the decoded value.
        _entity_name: Internal name used for logging and unique_id.
        _unit: Unit of measurement for the sensor.
        _device_class: Device class for the sensor.
        _icon: Icon representing the sensor.

    Note:
        Translation is handled via _attr_translation_key when available.
        Setting _attr_name blocks translation, so we only set it when
        no translation is available.
    """

    # The name is the entity's part only; Home Assistant prefixes the device
    # name. Every entity has a translation key (checked in tests_ha).
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        entry: tuple[Any, ...] | dict[str, Any],
        block: bytes,
        device_id: str,
        entity_id_style: str = ENTITY_ID_STYLE_DEFAULT,
        entity_visibility: str = ENTITY_VISIBILITY_DEFAULT,
        entity_id_prefix: str | None = None,
        power_units: PowerUnitDetector | None = None,
    ) -> None:
        """Initialize a sensor instance with the provided configuration.

        Args:
            coordinator: The DataUpdateCoordinator for this sensor's block.
            entry: The configuration entry dict for the sensor.
            block: The block associated with the sensor.
            device_id: The unique device identifier.
            entity_id_style: "default" or "fhem" (see entity_id_style.py).
            entity_visibility: "default"/"extended"/"all" (see const.py's
                should_hide_entity()).
            entity_id_prefix: Optional device alias prefix for "fhem"-style
                entity_ids (see entity_id_style.py).
            power_units: Unit detection of the "esp_mant_w" power readings.

        Note:
            When translation_key is available, only _attr_translation_key is set.
            When no translation is available, _attr_name is set as fallback.
            This is required because setting _attr_name blocks HA's translation.
        """
        super().__init__(coordinator)

        e = normalize_entry(entry)
        self._block = block
        self._offset = e["offset"]
        self._length = e["length"]
        self._decode_type = e["decode"]
        self._factor = e["factor"]
        self._unit = e.get("unit")
        self._device_class = e.get("device_class")
        self._state_class = e.get("state_class")
        self._nibble = e.get("nibble")
        self._device_id = device_id
        self._power_units = (
            power_units if self._decode_type == POWER_DECODE_TYPE else None
        )
        self._implausible_logged = False
        self._not_connected_logged = False
        self._raw_hex: str | None = None
        # hex2error is a list of fault names, which an enum state cannot be;
        # the names are translated when the value is built instead.
        self._fault_texts: dict[str, str] = {}

        # Table-backed text values (weekday, season/operating mode, fault
        # codes) are enum sensors so their states are translated.
        self._translated_states = self._decode_type in STATE_TRANSLATED_DECODE_TYPES
        if self._translated_states:
            self._device_class = SensorDeviceClass.ENUM
            self._unit = None
            self._state_class = None
            self._attr_options = state_options(self._decode_type)

        # Store the name for later use in unique_id and visibility checks
        self._entity_name = e["name"]
        self._read_problem = OncePerEpisode(_LOGGER)

        # Handle translation: don't set _attr_name when translation_key exists
        # Setting _attr_name blocks HA's translation lookup
        translation_key = e.get("translation_key")
        if translation_key is not None:
            self._attr_translation_key = translation_key
            # Icon comes from icons.json (icon translations) instead of a
            # hardcoded value, per HA's icon-translations quality-scale rule.
            self._icon = None
        else:
            # No translation available: use name as fallback
            self._attr_name = e["name"]
            self._icon = e.get("icon")

        # Set default visibility based on entity naming conventions
        # Uses HA's standard _attr_ pattern - no explicit @property override.
        # See base_entity.py for rationale on avoiding @property overrides
        # for entity_registry_enabled_default.
        # A map entry can also be off by default on its own ("enabled_default":
        # False), e.g. a reading that is less reliable than another one for the
        # same quantity.
        self._attr_entity_registry_enabled_default = bool(
            e.get("enabled_default", True)
        ) and not should_hide_entity(self._entity_name, entity_visibility)

        # Entity-ID naming style: independent of translation_key/unique_id.
        # NOTE: Home Assistant has no "_attr_suggested_object_id" hook --
        # Entity.suggested_object_id is a read-only @property, never backed by
        # an "_attr_*" instance attribute. Setting self.entity_id directly
        # (before this entity is added to hass) is the actually-supported way
        # to seed a custom initial object_id -- see base_entity.py's
        # THZBaseEntity.__init__ for the full explanation.
        suggested_object_id = resolve_suggested_object_id(
            self._entity_name, entity_id_style, device_prefix=entity_id_prefix
        )
        if suggested_object_id:
            self.entity_id = f"sensor.{suggested_object_id}"

        # Advanced/technician-mode sensors (also hidden by default above)
        # are diagnostic information rather than primary readings.
        if should_hide_entity_by_default(self._entity_name):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> StateType | int | float | bool | str | None:
        """Return the native value of the sensor.

        Returns:
        -------
        StateType | int | float | bool | str | None
            The native value of the sensor.
        """
        if self.coordinator.data is None:
            return None

        try:
            payload = self.coordinator.data
            # Validate payload length before slicing
            if len(payload) < self._offset + self._length:
                self._read_problem.log(
                    logging.WARNING,
                    "Payload too short for sensor %s: "
                    "expected at least %d bytes, got %d",
                    self._entity_name,
                    self._offset + self._length,
                    len(payload),
                )
                return None
            raw_bytes = payload[self._offset : self._offset + self._length]
            if self._nibble == "high":
                raw_bytes = bytes([raw_bytes[0] >> 4])
            elif self._nibble == "low":
                raw_bytes = bytes([raw_bytes[0] & 0x0F])
            value = decode_value(raw_bytes, self._decode_type, self._factor)
            self._read_problem.resolved()
            if self._translated_states:
                self._raw_hex = raw_bytes.hex()
                return to_state(self._decode_type, value)
            if self._decode_type == "hex2error" and isinstance(value, str):
                return self._translate_fault_list(value)
            if self._power_units is not None and isinstance(value, float):
                value = self._power_units.scale(self._entity_name, value)
            return self._discard_implausible(value, raw_bytes)
        except (ValueError, IndexError, TypeError) as err:
            self._read_problem.log(
                logging.ERROR,
                "Error decoding sensor %s: %s",
                self._entity_name,
                err,
                exc_info=True,
            )
            return None

    async def async_added_to_hass(self) -> None:
        """Load the fault names in the configured language for list sensors."""
        await super().async_added_to_hass()
        if self._decode_type != "hex2error":
            return
        prefix = f"component.{DOMAIN}.entity.sensor.fault_latest.state."
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "entity", [DOMAIN]
        )
        self._fault_texts = {
            key[len(prefix) :]: text
            for key, text in translations.items()
            if key.startswith(prefix)
        }

    def _translate_fault_list(self, value: str) -> str:
        """Translate a ", "-joined list of fault names (unknown names stay)."""
        if not self._fault_texts:
            return value
        return ", ".join(
            self._fault_texts.get(state_slug(name), name) for name in value.split(", ")
        )

    def _discard_implausible(
        self, value: int | float | bool | str, raw_bytes: bytes
    ) -> int | float | bool | str | None:
        """Return None instead of a temperature outside its plausible range.

        Only numeric temperature sensors are checked. The value the heat pump
        reports for a sensor that is not connected is not logged as corrupt.
        The warning is logged once per episode (until a plausible value is
        read again) so a permanently faulty sensor does not flood the log on
        every poll.
        """
        if self._device_class != "temperature" or isinstance(value, (bool, str)):
            return value
        key = getattr(self, "_attr_translation_key", None)
        low, high = (
            _WIDE_TEMPERATURE_RANGES.get(key, _TEMPERATURE_RANGE)
            if isinstance(key, str)
            else _TEMPERATURE_RANGE
        )
        if low <= value <= high:
            self._implausible_logged = False
            self._not_connected_logged = False
            return value
        if value == _SENSOR_NOT_CONNECTED:
            if not self._not_connected_logged:
                self._not_connected_logged = True
                _LOGGER.debug("Sensor %s is not connected", self._entity_name)
            return None
        if not self._implausible_logged:
            self._implausible_logged = True
            _LOGGER.warning(
                "Sensor %s read an implausible value %s (outside %s..%s) from "
                "raw bytes %s; discarding it as a corrupted response",
                self._entity_name,
                value,
                low,
                high,
                raw_bytes.hex(),
            )
        return None

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the native unit of measurement for this sensor.

        This property provides the unit in which the sensor's value is
        measured natively, such as "°C" for temperature or "%" for humidity.

        Returns:
            The native unit of measurement, or None if not set.
        """
        return cast("str | None", self._unit)

    @property
    def device_class(self) -> SensorDeviceClass | None:
        """Return the device class of the sensor.

        Returns:
            The device class, or None if not set.
        """
        return cast("SensorDeviceClass | None", self._device_class)

    @property
    def state_class(self) -> SensorStateClass | None:
        """Return the state class of the sensor.

        Returns:
            The state class for long-term statistics, or None if not set.
        """
        return cast("SensorStateClass | None", self._state_class)

    @property
    def icon(self) -> str | None:
        """Return the icon to use in the frontend.

        Returns:
            The icon string, or None if no icon is set.
        """
        return self._icon

    @property
    def unique_id(self) -> str | None:
        """Return a unique identifier for the sensor entity.

        Returns:
            A string representing the unique ID of the sensor.
        """
        return sensor_unique_id(
            self._device_id, self._block, self._offset, self._entity_name
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes including register information.

        Returns:
            A dictionary containing register metadata for this sensor,
            visible as attributes in the Home Assistant UI.
        """
        attributes: dict[str, Any] = {
            "register_block": "pxx" + self._block.hex().upper(),
            "register_offset": self._offset,
            "register_length": self._length,
            "register_decode_type": self._decode_type,
            "register_factor": self._factor,
        }
        if self._translated_states and self._raw_hex is not None:
            # Lets a value missing from the table ("unknown") be identified.
            attributes["register_raw"] = self._raw_hex
        return attributes

    # Sub-device group, set by devices.assign_subdevices before the entity
    # is added; None links the entity to the heat pump itself.
    _subdevice: str | None = None
    _subdevice_device_name: str | None = None
    _subdevice_area: str | None = None
    _subdevice_via_device_id: str | None = None

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information to link this entity with the device."""
        return thz_device_info(
            self._device_id,
            self._subdevice,
            self._subdevice_device_name,
            self._subdevice_area,
            self._subdevice_via_device_id,
        )
