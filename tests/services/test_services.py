"""Tests for the service handlers registered by async_setup_services.

read_raw_register is already covered by services/test_read_raw_register.py.
This file covers scan_raw_registers, watch_raw_registers_changes,
refresh_block, and set_diverter_valve. backup_parameters, restore_parameters,
and list_parameter_backups are covered by services/test_backup_restore.py.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest

from custom_components.thz.const import DOMAIN
from custom_components.thz.exceptions import THZProtocolError
from custom_components.thz.services import async_setup_services
from tests.helpers import FakeRegisterManager, as_runtime_data


def _mock_hass():
    """Build a mock hass whose config_entries.async_entries() reflects hass.data.

    Production code resolves per-entry state via config_entry.runtime_data
    (looked up through hass.config_entries.async_entries(DOMAIN)) rather than
    hass.data. Tests still populate hass.data[DOMAIN]["entry_id"] = {...} as a
    convenient fixture shape; this adapter turns those entries into fake
    ConfigEntry mocks with a matching .runtime_data on each lookup.
    """
    hass = MagicMock()
    hass.data = {DOMAIN: {}}
    hass.services = MagicMock()
    hass.services.has_service = MagicMock(return_value=False)
    hass.services.async_register = MagicMock()
    hass.services.async_remove = MagicMock()
    hass.services.async_call = AsyncMock()
    hass.async_add_executor_job = AsyncMock()
    hass.config = MagicMock()
    hass.config.config_dir = "/config"

    def _fake_async_entries(domain):
        entries = []
        for entry_id, runtime_data in hass.data.get(domain, {}).items():
            entry = MagicMock()
            entry.entry_id = entry_id
            entry.runtime_data = as_runtime_data(runtime_data)
            entries.append(entry)
        return entries

    hass.config_entries = MagicMock()
    hass.config_entries.async_entries = MagicMock(side_effect=_fake_async_entries)
    return hass


def _handler_for(hass, service_name: str):
    for call in hass.services.async_register.call_args_list:
        if call[0][0] == DOMAIN and call[0][1] == service_name:
            return call[0][2]
    raise AssertionError(f"Service '{service_name}' was not registered")


def _mock_device():
    device = MagicMock()
    device.async_execute = AsyncMock()
    return device


class TestServiceRegistration:
    @pytest.mark.asyncio
    async def test_all_services_registered(self):
        hass = _mock_hass()
        async_setup_services(hass)

        registered = {
            call[0][1] for call in hass.services.async_register.call_args_list
        }
        assert registered == {
            "read_raw_register",
            "scan_raw_registers",
            "watch_raw_registers_changes",
            "refresh_block",
            "set_diverter_valve",
            "backup_parameters",
            "restore_parameters",
            "list_parameter_backups",
            "probe_fault_memory",
            "acknowledge_faults",
            "clear_fault_memory",
        }


class TestScanRawRegisters:
    @pytest.mark.asyncio
    async def test_max_results_must_be_positive(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "0A017X", "max_results": 0}
        with pytest.raises(ServiceValidationError, match="max_results"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_requires_pattern_xor_range(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {}
        with pytest.raises(ServiceValidationError, match="pattern"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_invalid_pattern_returns_error(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "ZZZZZZ"}
        with pytest.raises(ServiceValidationError):
            await handler(call)

    @pytest.mark.asyncio
    async def test_no_device_returns_error(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "0A0176"}
        with pytest.raises(HomeAssistantError, match="No THZ device is loaded"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_successful_scan_with_pattern(self):
        from custom_components.thz import notify

        create = notify.persistent_notification.async_create
        create.reset_mock()
        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(return_value=bytes.fromhex("0100" + "1234"))
        hass.data[DOMAIN]["entry1"] = {"device": device}

        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "0A0176", "decode_values": True}
        result = await handler(call)

        assert result["success"] is True
        assert result["summary"]["scanned"] == 1
        assert result["summary"]["success_count"] == 1
        assert result["results"][0]["success"] is True
        assert "decoded" in result["results"][0]
        create.assert_called_once()

    @pytest.mark.asyncio
    async def test_scan_without_notification_when_option_off(self):
        from custom_components.thz import notify
        from custom_components.thz.const import CONF_RAW_REGISTER_NOTIFICATIONS

        create = notify.persistent_notification.async_create
        create.reset_mock()
        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(return_value=bytes.fromhex("0100" + "1234"))
        hass.data[DOMAIN]["entry1"] = {"device": device}
        build = hass.config_entries.async_entries.side_effect

        def _with_options(domain):
            entries = build(domain)
            for entry in entries:
                entry.options = {CONF_RAW_REGISTER_NOTIFICATIONS: False}
            return entries

        hass.config_entries.async_entries.side_effect = _with_options

        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "0A0176"}
        result = await handler(call)

        assert result["summary"]["success_count"] == 1
        create.assert_not_called()

    @pytest.mark.asyncio
    async def test_scan_with_range_and_errors_included(self):
        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(side_effect=THZProtocolError("boom"))
        hass.data[DOMAIN]["entry1"] = {"device": device}

        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {
            "start": "0A0000",
            "end": "0A0001",
            "include_errors": True,
            "max_results": 1,
        }
        result = await handler(call)

        assert result["success"] is True
        assert result["summary"]["error_count"] == 1
        assert result["results"][0]["success"] is False

    @pytest.mark.asyncio
    async def test_multiple_entries_without_entry_id_errors(self):
        hass = _mock_hass()
        hass.data[DOMAIN]["entry1"] = {"device": _mock_device()}
        hass.data[DOMAIN]["entry2"] = {"device": _mock_device()}

        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "0A0176"}
        with pytest.raises(ServiceValidationError, match="Multiple"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_unknown_entry_id_errors(self):
        hass = _mock_hass()
        hass.data[DOMAIN]["entry1"] = {"device": _mock_device()}

        async_setup_services(hass)
        handler = _handler_for(hass, "scan_raw_registers")

        call = MagicMock()
        call.data = {"pattern": "0A0176", "entry_id": "nope"}
        with pytest.raises(ServiceValidationError, match="nope"):
            await handler(call)


class TestWatchRawRegistersChanges:
    @pytest.mark.asyncio
    async def test_nothing_readable_returns_at_once(self):
        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(side_effect=THZProtocolError("gone"))
        hass.data[DOMAIN]["entry1"] = {"device": device}
        async_setup_services(hass)
        handler = _handler_for(hass, "watch_raw_registers_changes")
        call = MagicMock()
        call.data = {
            "pattern": "0A0176",
            "duration_seconds": 600,
            "interval_seconds": 0,
        }

        result = await asyncio.wait_for(handler(call), timeout=5)

        assert result["summary"]["valid_count"] == 0
        assert result["summary"]["iterations"] == 0

    @pytest.mark.asyncio
    async def test_duration_must_be_at_least_one(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "watch_raw_registers_changes")

        call = MagicMock()
        call.data = {"pattern": "0A0176", "duration_seconds": 0}
        with pytest.raises(ServiceValidationError, match="duration_seconds"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_interval_must_be_non_negative(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "watch_raw_registers_changes")

        call = MagicMock()
        call.data = {
            "pattern": "0A0176",
            "duration_seconds": 1,
            "interval_seconds": -1,
        }
        with pytest.raises(ServiceValidationError, match="interval_seconds"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_no_device_returns_error(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "watch_raw_registers_changes")

        call = MagicMock()
        call.data = {"pattern": "0A0176", "duration_seconds": 1}
        with pytest.raises(HomeAssistantError, match="No THZ device is loaded"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_detects_a_change_across_iterations(self):
        hass = _mock_hass()
        device = _mock_device()
        # First read (pre-scan validation) then repeated reads inside the
        # watch loop: return a changed value on the second read onward.
        answers = iter([bytes.fromhex("01000000")])
        device.async_execute = AsyncMock(
            side_effect=lambda *_args: next(answers, bytes.fromhex("01000001"))
        )
        hass.data[DOMAIN]["entry1"] = {"device": device}

        async_setup_services(hass)
        handler = _handler_for(hass, "watch_raw_registers_changes")

        call = MagicMock()
        call.data = {
            "pattern": "0A0176",
            "duration_seconds": 1,
            "interval_seconds": 0,
        }
        result = await handler(call)

        assert result["success"] is True
        assert result["summary"]["valid_count"] == 1
        assert result["summary"]["changes_detected"] >= 1


class TestRefreshBlockService:
    @pytest.mark.asyncio
    async def test_missing_block_param_errors(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "refresh_block")

        call = MagicMock()
        call.data = {"block": ""}
        with pytest.raises(ServiceValidationError, match="required"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_found_returns_success(self):
        hass = _mock_hass()
        coordinator = MagicMock()
        coordinator.async_request_refresh = AsyncMock()
        hass.data[DOMAIN]["entry1"] = {"coordinators": {"pxxFB": coordinator}}

        async_setup_services(hass)
        handler = _handler_for(hass, "refresh_block")

        call = MagicMock()
        call.data = {"block": "FB"}
        result = await handler(call)

        assert result["success"] is True
        assert result["block"] == "pxxFB"

    @pytest.mark.asyncio
    async def test_not_found_returns_error(self):
        hass = _mock_hass()
        hass.data[DOMAIN]["entry1"] = {"coordinators": {}}

        async_setup_services(hass)
        handler = _handler_for(hass, "refresh_block")

        call = MagicMock()
        call.data = {"block": "FB"}
        with pytest.raises(ServiceValidationError, match="pxxFB"):
            await handler(call)


class TestSetDiverterValveService:
    @staticmethod
    def _coordinator(data: bytes, fresh: bytes | None = None, success=True):
        """A pxxF2 coordinator whose refresh loads ``fresh`` (else ``data``)."""
        coord = MagicMock()
        coord.data = data
        coord.last_update_success = True

        async def _refresh():
            coord.data = data if fresh is None else fresh
            coord.last_update_success = success

        coord.async_refresh = AsyncMock(side_effect=_refresh)
        return coord

    @pytest.mark.asyncio
    async def test_no_entries_returns_error(self):
        hass = _mock_hass()
        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "off"}
        with pytest.raises(HomeAssistantError, match="No THZ device is loaded"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_multiple_entries_without_entry_id_errors(self):
        hass = _mock_hass()
        hass.data[DOMAIN]["entry1"] = {"device": _mock_device(), "coordinators": {}}
        hass.data[DOMAIN]["entry2"] = {"device": _mock_device(), "coordinators": {}}

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "off"}
        with pytest.raises(ServiceValidationError, match="Multiple"):
            await handler(call)

    @pytest.mark.asyncio
    async def test_off_position_stops_and_confirms(self):
        hass = _mock_hass()
        device = _mock_device()
        # _stop_and_verify reads heating then dhw motor state; both report OFF.
        device.async_execute = AsyncMock(
            side_effect=[
                None,  # write heating off
                None,  # write dhw off
                bytes.fromhex("0000"),  # read heating state
                bytes.fromhex("0000"),  # read dhw state
            ]
        )
        hass.data[DOMAIN]["entry1"] = {"device": device, "coordinators": {}}

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "off"}
        result = await handler(call)

        assert result["success"] is True
        assert result["position"] == "off"

    @pytest.mark.asyncio
    async def test_dhw_refused_when_heating_active(self):
        hass = _mock_hass()
        device = _mock_device()
        # diverterValve bit clear (byte index 5, bit 3) -> heating circuit active
        cooling_coord = self._coordinator(bytes(12))
        hass.data[DOMAIN]["entry1"] = {
            "device": device,
            "coordinators": {"pxxF2": cooling_coord},
        }

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "dhw"}
        with pytest.raises(HomeAssistantError, match="refused"):
            await handler(call)
        device.async_execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_check_uses_a_fresh_read_of_the_block(self):
        hass = _mock_hass()
        device = _mock_device()
        # Polled data says DHW (bit set), the fresh read says heating.
        dhw = bytearray(12)
        dhw[11] = 0x04  # diverterValve: byte 11, bit 2 on 4.39
        coordinator = self._coordinator(bytes(dhw), fresh=bytes(12))
        hass.data[DOMAIN]["entry1"] = {
            "device": device,
            "coordinators": {"pxxF2": coordinator},
        }

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "dhw"}
        with pytest.raises(HomeAssistantError, match="refused"):
            await handler(call)
        coordinator.async_refresh.assert_awaited_once()
        device.async_execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_failed_read_of_the_block_refuses(self):
        hass = _mock_hass()
        device = _mock_device()
        hass.data[DOMAIN]["entry1"] = {
            "device": device,
            "coordinators": {"pxxF2": self._coordinator(bytes(12), success=False)},
        }

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "heating"}
        with pytest.raises(HomeAssistantError, match="could not be read"):
            await handler(call)
        device.async_execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_device_error_during_move_returns_error(self):
        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(side_effect=ConnectionError("lost"))
        hass.data[DOMAIN]["entry1"] = {"device": device, "coordinators": {}}

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "off"}
        with pytest.raises(
            HomeAssistantError, match="Error sending diverter valve command"
        ):
            await handler(call)

    @pytest.mark.asyncio
    async def test_cancel_while_motor_runs_still_stops_both_motors(self):
        from custom_components.thz.services import diverter as services_module

        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(return_value=None)
        hass.data[DOMAIN]["entry1"] = {
            "device": device,
            # diverterValve bit clear -> heating active -> "heating" allowed
            "coordinators": {"pxxF2": self._coordinator(bytes(12))},
        }

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "heating"}
        with (
            patch.object(
                services_module.asyncio,
                "sleep",
                AsyncMock(side_effect=asyncio.CancelledError),
            ),
            pytest.raises(asyncio.CancelledError),
        ):
            await handler(call)

        writes = [c.args[1:] for c in device.async_execute.await_args_list]
        assert writes[0] == (bytes.fromhex("0A0653"), bytes.fromhex("0001"))
        assert (bytes.fromhex("0A0653"), bytes.fromhex("0000")) in writes[1:]
        assert (bytes.fromhex("0A0652"), bytes.fromhex("0000")) in writes[1:]

    @pytest.mark.asyncio
    async def test_failed_stop_write_still_stops_other_motor(self):
        hass = _mock_hass()
        device = _mock_device()
        calls = []

        async def _execute(_fn, command, value, *rest):
            calls.append((command, value))
            if (command, value) == (bytes.fromhex("0A0653"), bytes.fromhex("0000")):
                raise ConnectionError("lost")

        device.async_execute = AsyncMock(side_effect=_execute)
        hass.data[DOMAIN]["entry1"] = {"device": device, "coordinators": {}}

        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "off"}
        with pytest.raises(HomeAssistantError):
            await handler(call)

        assert (bytes.fromhex("0A0652"), bytes.fromhex("0000")) in calls

    @pytest.mark.asyncio
    async def test_heating_refused_while_the_valve_points_to_dhw(self):
        hass = _mock_hass()
        device = _mock_device()
        dhw = bytearray(12)
        dhw[11] = 0x04  # diverterValve: byte 11, bit 2 on 4.39
        hass.data[DOMAIN]["entry1"] = {
            "device": device,
            "coordinators": {"pxxF2": self._coordinator(bytes(dhw))},
        }
        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "heating"}
        with pytest.raises(HomeAssistantError) as err:
            await handler(call)
        assert err.value.translation_key == "diverter_in_dhw"
        device.async_execute.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("coordinators", "key"),
        [
            ({}, "diverter_block_not_polled"),
            ("short", "diverter_data_short"),
        ],
    )
    async def test_an_undeterminable_valve_refuses(self, coordinators, key):
        hass = _mock_hass()
        device = _mock_device()
        if coordinators == "short":
            coordinators = {"pxxF2": self._coordinator(bytes(4))}
        hass.data[DOMAIN]["entry1"] = {"device": device, "coordinators": coordinators}
        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "dhw"}
        with pytest.raises(HomeAssistantError) as err:
            await handler(call)
        assert err.value.translation_key == key
        device.async_execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_motor_still_running_is_stopped_again(self):
        hass = _mock_hass()
        device = _mock_device()
        device.async_execute = AsyncMock(
            side_effect=[
                None,  # write heating off
                None,  # write dhw off
                bytes.fromhex("0001"),  # heating motor still on
                bytes.fromhex("0000"),
                None,  # stop heating again
                None,  # stop dhw again
            ]
        )
        hass.data[DOMAIN]["entry1"] = {"device": device, "coordinators": {}}
        async_setup_services(hass)
        handler = _handler_for(hass, "set_diverter_valve")

        call = MagicMock()
        call.data = {"position": "off"}
        result = await handler(call)

        assert result["confirmed_off"] is False
        assert device.async_execute.await_count == 6


class TestDiverterBitPosition:
    """The diverterValve flag is located through the firmware's register map."""

    def test_every_firmware_map_has_the_flag(self):
        from custom_components.thz.register_maps.register_map_manager import (
            RegisterMapManager,
        )
        from custom_components.thz.services.diverter import _diverter_bit_position

        for firmware in ("206", "214", "419", "439", "509", "539", "709"):
            assert _diverter_bit_position(RegisterMapManager(firmware)) == (11, 2)

    def test_even_nibble_is_the_high_nibble(self):
        from custom_components.thz.services.diverter import _diverter_bit_position

        manager = FakeRegisterManager({"pxxF2": [("diverterValve:", 22, 1, "bit1", 1)]})
        assert _diverter_bit_position(manager) == (11, 5)

    def test_missing_flag_is_reported(self):
        from custom_components.thz.services.diverter import _diverter_bit_position

        assert _diverter_bit_position(FakeRegisterManager({})) is None
