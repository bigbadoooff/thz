"""Unit detection for the pxxFB power readings (W or kW).

The heat pump sends ``actualPower_Qc`` and ``actualPower_Pel`` as floats,
in W on some devices and in kW on others, and the firmware does not tell
which: an LWZ 404 on 5.39 sends Qc in W and Pel in kW in the same frame
(issue #293), a THZ 504 on 7.59 with the same register map sends both in W
(issue #295). A single value does not decide it either: devices that send W
briefly report genuine values between 0 and 50 W when the compressor starts
or stops.

What does decide it:

- A device that sends kW never reports 50 or more: the compressor draws at
  most a few kW and no device delivers 50 kW of heat. Readings of 50 or
  more prove W. W is final once it is known.
- A device that sends W reports 230 W or more while the compressor runs,
  and its small values come alone, between 0 or a negative value and a
  running value. Several small positive readings in a row therefore mean
  kW. kW is given up again if readings of 50 or more follow.

Each field is detected on its own and the result is stored, so it survives
a restart. Until a field is detected its readings are passed on unscaled:
a few polls of "1.8 W" are harmless, a spike of 17 kW would stay in the
energy statistics. Negative readings are never scaled. A unit set in
Reconfigure replaces the detection for its field.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import logging
from typing import Any, Protocol

from .const import POWER_UNIT_AUTO, POWER_UNIT_KW, POWER_UNIT_W
from .value_codec import decode_raw_value

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# Detection changes rarely; a short delay is enough to batch the saves.
SAVE_DELAY = 5

# Readings at or above this are W; positive readings below it can be kW.
KW_LIMIT = 50.0
# Readings above this are not a power of a THZ / LWZ in W either: they come
# from a corrupted frame and are not taken as evidence.
W_LIMIT = 30000.0
# Readings in a row needed to decide a unit.
STREAK = 3

# The block and decode type of the power fields whose unit is detected.
POWER_BLOCK = "pxxFB"
POWER_DECODE_TYPE = "esp_mant_w"

# (byte_offset, byte_length, factor) of a power field in the pxxFB payload.
FieldLayout = tuple[int, int, float]


class PowerUnitStore(Protocol):
    """The subset of ``homeassistant.helpers.storage.Store`` used here."""

    async def async_load(self) -> Any:
        """Load the stored data."""

    def async_delay_save(self, data_func: Callable[[], Any], delay: float = 0) -> None:
        """Save the data returned by data_func after a delay."""


def power_fields(register_manager: Any) -> dict[str, FieldLayout]:
    """Return the layout of each power field of the register map, by name."""
    return {
        read_field.name: (
            read_field.byte_offset,
            read_field.byte_length,
            read_field.scale,
        )
        for read_field in register_manager.block_fields(POWER_BLOCK)
        if read_field.decode_type == POWER_DECODE_TYPE
    }


class PowerUnitDetector:
    """Detects and applies the unit of each pxxFB power field."""

    def __init__(
        self,
        store: PowerUnitStore,
        fields: Mapping[str, FieldLayout],
        overrides: Mapping[str, str] | None = None,
    ) -> None:
        """Initialize the detector.

        Args:
            store: Where the detected units are kept.
            fields: Layout of each power field, by field name.
            overrides: Unit set in Reconfigure ("auto", "w" or "kw"), by
                field name. A missing field is "auto".
        """
        self._store = store
        self._fields = dict(fields)
        self._overrides = {
            name: unit
            for name, unit in (overrides or {}).items()
            if name in self._fields and unit in (POWER_UNIT_W, POWER_UNIT_KW)
        }
        self._detected: dict[str, str] = {}
        self._small_streak: dict[str, int] = dict.fromkeys(self._fields, 0)
        self._large_streak: dict[str, int] = dict.fromkeys(self._fields, 0)

    @property
    def fields(self) -> tuple[str, ...]:
        """Names of the fields whose unit is handled here."""
        return tuple(self._fields)

    async def async_load(self) -> None:
        """Load the detected units from storage."""
        try:
            stored = await self._store.async_load()
        except (OSError, ValueError, TypeError) as err:
            _LOGGER.warning("Could not load the detected power units: %s", err)
            return
        if not isinstance(stored, dict):
            return
        for name, unit in stored.items():
            if name in self._fields and unit in (POWER_UNIT_W, POWER_UNIT_KW):
                self._detected[name] = unit
        # A unit set in Reconfigure drops what was detected for its field, so
        # switching back to auto detects it anew.
        if any(name in self._detected for name in self._overrides):
            for name in self._overrides:
                self._detected.pop(name, None)
            self._save()

    def unit(self, name: str) -> str:
        """Return the unit of a field: "w", "kw", or "auto" while unknown."""
        return self._overrides.get(name) or self._detected.get(name, POWER_UNIT_AUTO)

    def diagnostics(self) -> dict[str, dict[str, str]]:
        """Return the configured and the effective unit of each field."""
        return {
            name: {
                "configured": self._overrides.get(name, POWER_UNIT_AUTO),
                "effective": self.unit(name),
            }
            for name in self._fields
        }

    def scale(self, name: str, value: float) -> float:
        """Return a reading of a field in W."""
        if value > 0 and self.unit(name) == POWER_UNIT_KW:
            return round(value * 1000, 3)
        return value

    def observe(self, payload: bytes | None) -> None:
        """Take the power readings of a pxxFB payload as evidence."""
        if not payload:
            return
        for name, (offset, length, factor) in self._fields.items():
            if name in self._overrides or len(payload) < offset + length:
                continue
            try:
                value = decode_raw_value(
                    payload[offset : offset + length], "esp_mant", factor
                )
            except ValueError:
                continue
            if isinstance(value, (int, float)):
                self._observe_value(name, float(value))

    def _observe_value(self, name: str, value: float) -> None:
        detected = self._detected.get(name)
        if KW_LIMIT <= value <= W_LIMIT:
            self._small_streak[name] = 0
            self._large_streak[name] += 1
            if detected != POWER_UNIT_W and self._large_streak[name] >= STREAK:
                self._decide(name, POWER_UNIT_W, value)
            return
        self._large_streak[name] = 0
        if 0 < value < KW_LIMIT:
            self._small_streak[name] += 1
            if detected is None and self._small_streak[name] >= STREAK:
                self._decide(name, POWER_UNIT_KW, value)
            return
        self._small_streak[name] = 0

    def _decide(self, name: str, unit: str, value: float) -> None:
        self._detected[name] = unit
        _LOGGER.info(
            "%s is sent in %s (last reading %s)",
            name,
            "W" if unit == POWER_UNIT_W else "kW",
            value,
        )
        self._save()

    def _save(self) -> None:
        self._store.async_delay_save(lambda: dict(self._detected), SAVE_DELAY)
