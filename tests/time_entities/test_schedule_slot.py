"""Tests for the ``thz.set_schedule_slot`` / ``thz.clear_schedule_slot`` services.

A schedule slot's start and end share one register. ``time.set_value`` and
``thz.clear_value`` change one byte and keep the other, so creating or
clearing a whole slot passes through a half-set slot. These services write
both bytes in one device write, as FHEM's "7prog" set does.
"""

from datetime import time
from unittest.mock import MagicMock

import pytest

from tests.helpers import RegisterDevice, write_param


def _make_schedule_entity(device, time_type):
    from custom_components.thz.time import THZScheduleTime

    entity = THZScheduleTime(
        name=f"Test Schedule {time_type.title()}",
        base_name="programHC1_Mo_1",
        entry=write_param({"command": "0B1411"}),
        device=device,
        device_id="test_device",
        time_type=time_type,
    )
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    return entity


class TestSetScheduleSlot:
    """THZScheduleTime.async_set_schedule_slot() writes both bytes at once."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("time_type", ["start", "end"])
    async def test_writes_start_and_end_in_one_write(self, time_type):
        """An unset slot becomes a real one in a single write, from either half."""
        device = RegisterDevice(bytes([0x80, 0x80]))
        entity = _make_schedule_entity(device, time_type)

        await entity.async_set_schedule_slot(time(13, 0), time(15, 0))

        assert device.writes == [(bytes.fromhex("0B1411"), bytes([52, 60]))]

    @pytest.mark.asyncio
    async def test_end_midnight_is_end_of_day(self):
        """An end of 00:00 is stored as 24:00 (96), a start of 00:00 as 0."""
        device = RegisterDevice(bytes([0x80, 0x80]))
        entity = _make_schedule_entity(device, "start")

        await entity.async_set_schedule_slot(time(0, 0), time(0, 0))

        assert device.writes == [(bytes.fromhex("0B1411"), bytes([0, 96]))]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("time_type", "expected"), [("start", time(22, 0)), ("end", time(6, 0))]
    )
    async def test_native_value_is_own_half(self, time_type, expected):
        """Each entity shows its own half of the slot after the write."""
        device = RegisterDevice(bytes([10, 20]))
        entity = _make_schedule_entity(device, time_type)

        await entity.async_set_schedule_slot(time(22, 0), time(6, 0))

        assert entity.native_value == expected
        entity.async_write_ha_state.assert_called_once()


class TestClearScheduleSlot:
    """THZScheduleTime.async_clear_schedule_slot() clears both bytes at once."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("time_type", ["start", "end"])
    async def test_clears_both_bytes_in_one_write(self, time_type):
        """Both halves become the 0x80 sentinel together."""
        device = RegisterDevice(bytes([52, 60]))
        entity = _make_schedule_entity(device, time_type)

        await entity.async_clear_schedule_slot()

        assert device.writes == [(bytes.fromhex("0B1411"), bytes([0x80, 0x80]))]
        assert entity.native_value is None
        entity.async_write_ha_state.assert_called_once()


class TestNotAScheduleSlot:
    """A plain THZTime refuses the slot services."""

    @staticmethod
    def _make_time_entity():
        from custom_components.thz.time import THZTime

        device = RegisterDevice(bytes([10, 0]))
        entity = THZTime(
            name="Test Time",
            entry=write_param({"command": "0B0005"}),
            device=device,
            device_id="test_device",
        )
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()
        return entity, device

    @pytest.mark.asyncio
    async def test_set_schedule_slot_raises(self):
        from homeassistant.exceptions import ServiceValidationError

        entity, device = self._make_time_entity()

        with pytest.raises(ServiceValidationError):
            await entity.async_set_schedule_slot(time(13, 0), time(15, 0))
        assert device.writes == []

    @pytest.mark.asyncio
    async def test_clear_schedule_slot_raises(self):
        from homeassistant.exceptions import ServiceValidationError

        entity, device = self._make_time_entity()

        with pytest.raises(ServiceValidationError):
            await entity.async_clear_schedule_slot()
        assert device.writes == []
