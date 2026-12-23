"""Tests for async_setup_entry, async_unload_entry, and related helpers.

DataUpdateCoordinator is mocked in conftest.py as the bare `MagicMock` class,
which cannot be spec'd against another Mock (our `hass` fixture) — so these
tests patch `custom_components.thz.DataUpdateCoordinator` with a factory that
returns a fully-controllable fake coordinator instance.
"""

from contextlib import ExitStack, contextmanager
from datetime import datetime
import struct
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import custom_components.thz as thz_module
from tests.helpers import make_runtime_data


def _fake_coordinator(data=b"\x00" * 20):
    coordinator = MagicMock()
    coordinator.data = data
    coordinator.async_config_entry_first_refresh = AsyncMock()
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


def _fake_device(firmware="539", blocks=None):
    device = MagicMock()
    device.async_initialize = AsyncMock()
    device.firmware_version = firmware
    device.available_reading_blocks = blocks if blocks is not None else ["pxxFB"]
    device.write_register_map_manager = MagicMock()
    device.register_map_manager = MagicMock()
    device.register_map_manager.get_paired_blocks.return_value = {}
    device.register_map_manager.get_daily_blocks.return_value = frozenset()
    device.unique_id = "thz-unique-1"
    device.close = MagicMock()
    return device


def _default_dev_reg():
    return MagicMock(async_get_or_create=MagicMock(return_value=MagicMock(id="dev1")))


@contextmanager
def _patched_setup(device=None, coordinator_factory=None, dev_reg=None):
    """Patch the collaborators async_setup_entry needs, DRYing up the tests below.

    Always patches device_registry.async_get, entity_registry.async_get, and
    entity_registry.async_entries_for_config_entry with sensible defaults.
    THZDevice and DataUpdateCoordinator are only patched when a device /
    coordinator_factory is supplied. Yields the THZDevice patch object (so
    callers can assert on its call args) or None if device wasn't given.
    """
    with ExitStack() as stack:
        thz_device_mock = None
        if device is not None:
            thz_device_mock = stack.enter_context(
                patch.object(thz_module, "THZDevice", return_value=device)
            )
        if coordinator_factory is not None:
            stack.enter_context(
                patch.object(
                    thz_module,
                    "DataUpdateCoordinator",
                    side_effect=coordinator_factory,
                )
            )
        stack.enter_context(
            patch.object(
                thz_module.dr, "async_get", return_value=dev_reg or _default_dev_reg()
            )
        )
        stack.enter_context(
            patch.object(
                thz_module,
                "Store",
                return_value=MagicMock(async_load=AsyncMock(return_value=None)),
            )
        )
        stack.enter_context(
            patch.object(
                thz_module.er, "async_get", return_value=MagicMock(entities={})
            )
        )
        stack.enter_context(
            patch.object(
                thz_module.er, "async_entries_for_config_entry", return_value=[]
            )
        )
        yield thz_device_mock


def _mock_hass():
    hass = MagicMock()
    hass.services = MagicMock()
    hass.services.has_service = MagicMock(return_value=False)
    hass.services.async_register = MagicMock()
    hass.services.async_remove = MagicMock()
    hass.config_entries = MagicMock()
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_entries = MagicMock(return_value=[])
    hass.async_add_executor_job = AsyncMock()
    return hass


def _mock_config_entry(entry_id="entry1", **data_overrides):
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.as_dict = MagicMock(return_value={})
    entry.runtime_data = None
    data = {
        "connection_type": "usb",
        "device": "/dev/ttyUSB0",
    }
    data.update(data_overrides)
    # Set by the config flow or async_migrate_entry.
    data.setdefault(
        "device_identifier",
        f"{data['connection_type']}-{data.get('host') or data.get('device')}",
    )
    entry.data = data
    return entry


class TestAsyncSetupEntry:
    """Tests for async_setup_entry."""

    @pytest.mark.asyncio
    async def test_coordinators_get_the_config_entry(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        created = []

        def factory(*args, **kwargs):
            created.append(kwargs)
            return _fake_coordinator()

        with _patched_setup(device=_fake_device(), coordinator_factory=factory):
            await thz_module.async_setup_entry(hass, entry)

        assert created
        assert all(kwargs["config_entry"] is entry for kwargs in created)

    @pytest.mark.asyncio
    async def test_power_units_watch_the_pxxfb_polls(self):
        from custom_components.thz.register_maps.register_map_manager import (
            RegisterMapManager,
        )

        hass = _mock_hass()
        entry = _mock_config_entry(power_unit_pel="kw")
        device = _fake_device()
        device.register_map_manager = RegisterMapManager("539")
        coordinator = _fake_coordinator()

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: coordinator
        ):
            await thz_module.async_setup_entry(hass, entry)

        power_units = entry.runtime_data.power_units
        assert power_units.unit("actualPower_Pel") == "kw"
        assert power_units.unit("actualPower_Qc") == "auto"
        listener = coordinator.async_add_listener.call_args.args[0]
        coordinator.data = bytes(47) + struct.pack(">f", 2000.0) + bytes(30)
        for _ in range(3):
            listener()
        assert power_units.unit("actualPower_Qc") == "w"

    @pytest.mark.asyncio
    async def test_no_power_units_without_power_fields(self):
        hass = _mock_hass()
        entry = _mock_config_entry()

        with _patched_setup(
            device=_fake_device(),
            coordinator_factory=lambda *a, **kw: _fake_coordinator(),
        ):
            await thz_module.async_setup_entry(hass, entry)

        assert entry.runtime_data.power_units is None

    @pytest.mark.asyncio
    async def test_usb_setup_success(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device()

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: _fake_coordinator()
        ) as mock_cls:
            result = await thz_module.async_setup_entry(hass, entry)

        assert result is True
        mock_cls.assert_called_once_with(
            connection="usb",
            port="/dev/ttyUSB0",
            firmware_override="auto",
            cooling_hardware="auto",
        )
        stored = entry.runtime_data
        assert stored.device is device
        assert "pxxFB" in stored.coordinators
        hass.config_entries.async_forward_entry_setups.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_ip_setup_success(self):
        hass = _mock_hass()
        entry = _mock_config_entry(
            connection_type="ip", host="10.0.0.5", port=2323, device=None
        )
        device = _fake_device()

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: _fake_coordinator()
        ) as mock_cls:
            result = await thz_module.async_setup_entry(hass, entry)

        assert result is True
        mock_cls.assert_called_once_with(
            connection="ip",
            host="10.0.0.5",
            tcp_port=2323,
            firmware_override="auto",
            cooling_hardware="auto",
        )

    @pytest.mark.asyncio
    async def test_cooling_hardware_setting_reaches_the_device(self):
        hass = _mock_hass()
        entry = _mock_config_entry(cooling_hardware="absent")

        with _patched_setup(
            device=_fake_device(),
            coordinator_factory=lambda *a, **kw: _fake_coordinator(),
        ) as mock_cls:
            await thz_module.async_setup_entry(hass, entry)

        assert mock_cls.call_args.kwargs["cooling_hardware"] == "absent"

    @pytest.mark.asyncio
    async def test_invalid_connection_type_raises(self):
        hass = _mock_hass()
        entry = _mock_config_entry(connection_type="bluetooth")

        with _patched_setup():
            with pytest.raises(ValueError, match="Invalid connection type"):
                await thz_module.async_setup_entry(hass, entry)

    @pytest.mark.asyncio
    async def test_device_init_oserror_raises_config_entry_not_ready(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device()
        device.async_initialize = AsyncMock(side_effect=OSError("no port"))

        with _patched_setup(device=device):
            with pytest.raises(thz_module.ConfigEntryNotReady):
                await thz_module.async_setup_entry(hass, entry)

    @pytest.mark.asyncio
    async def test_missing_register_maps_close_device_and_retry(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device()
        device.write_register_map_manager = None

        with _patched_setup(device=device):
            with pytest.raises(thz_module.ConfigEntryNotReady):
                await thz_module.async_setup_entry(hass, entry)

        # Home Assistant runs the on-unload callbacks of a failed setup.
        entry.async_on_unload.assert_any_call(device.close)
        assert entry.runtime_data is None

    @pytest.mark.asyncio
    async def test_no_refresh_intervals_uses_defaults_from_available_blocks(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device(blocks=["pxxFB", "pxxF2"])

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: _fake_coordinator()
        ):
            await thz_module.async_setup_entry(hass, entry)

        stored = entry.runtime_data
        assert set(stored.coordinators) == {"pxxFB", "pxxF2"}

    @pytest.mark.asyncio
    async def test_all_blocks_deselected_polls_nothing(self):
        # Reconfigure with every read block deselected stores {}; that must
        # not fall back to polling every available block.
        hass = _mock_hass()
        entry = _mock_config_entry(refresh_intervals={})
        device = _fake_device(blocks=["pxxFB", "pxxF2"])
        factory = MagicMock(side_effect=lambda *a, **kw: _fake_coordinator())

        with _patched_setup(device=device, coordinator_factory=factory):
            await thz_module.async_setup_entry(hass, entry)

        assert entry.runtime_data.coordinators == {}
        factory.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_refresh_intervals_and_no_available_blocks_creates_none(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device(blocks=[])

        with _patched_setup(device=device):
            await thz_module.async_setup_entry(hass, entry)

        stored = entry.runtime_data
        assert stored.coordinators == {}

    @pytest.mark.asyncio
    async def test_transient_block_failure_keeps_coordinator(self):
        # A read error at startup is not "unsupported": the block keeps its
        # coordinator (and entities) and recovers on the next poll.
        hass = _mock_hass()
        entry = _mock_config_entry(refresh_intervals={"pxxFB": 300, "pxxF2": 300})
        device = _fake_device()

        failing_coordinator = _fake_coordinator(data=None)
        failing_coordinator.async_config_entry_first_refresh = AsyncMock(
            side_effect=thz_module.ConfigEntryNotReady("block failed")
        )
        coordinators = iter([failing_coordinator, _fake_coordinator()])

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: next(coordinators)
        ):
            await thz_module.async_setup_entry(hass, entry)

        stored = entry.runtime_data
        assert stored.coordinators["pxxFB"] is failing_coordinator
        assert "pxxFB" not in stored.unsupported_blocks

    @pytest.mark.parametrize(
        ("link_ok", "level"), [(True, "WARNING"), (False, "DEBUG")]
    )
    @pytest.mark.asyncio
    async def test_startup_block_failure_warns_only_while_connected(
        self, caplog, link_ok, level
    ):
        import logging

        # While the heat pump does not answer, THZDevice already said so.
        caplog.set_level(logging.DEBUG, logger=thz_module._LOGGER.name)
        hass = _mock_hass()
        entry = _mock_config_entry(refresh_intervals={"pxxFB": 300, "pxxF2": 300})
        device = _fake_device()
        device.link_ok = link_ok
        failing_coordinator = _fake_coordinator(data=None)
        failing_coordinator.async_config_entry_first_refresh = AsyncMock(
            side_effect=thz_module.ConfigEntryNotReady("block failed")
        )
        coordinators = iter([failing_coordinator, _fake_coordinator()])

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: next(coordinators)
        ):
            await thz_module.async_setup_entry(hass, entry)

        assert [
            r.levelname
            for r in caplog.records
            if "could not be read at startup" in r.getMessage()
        ] == [level]

    @pytest.mark.asyncio
    async def test_all_blocks_failing_retries_whole_entry(self):
        hass = _mock_hass()
        entry = _mock_config_entry(refresh_intervals={"pxxFB": 300, "pxxF2": 300})
        device = _fake_device()

        def _failing(*a, **kw):
            coordinator = _fake_coordinator(data=None)
            coordinator.async_config_entry_first_refresh = AsyncMock(
                side_effect=thz_module.ConfigEntryNotReady("timeout")
            )
            return coordinator

        with _patched_setup(device=device, coordinator_factory=_failing):
            with pytest.raises(thz_module.ConfigEntryNotReady):
                await thz_module.async_setup_entry(hass, entry)

        entry.async_on_unload.assert_any_call(device.close)
        hass.config_entries.async_forward_entry_setups.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_block_with_none_data_marked_unsupported(self):
        hass = _mock_hass()
        entry = _mock_config_entry(refresh_intervals={"pxxFB": 300})
        device = _fake_device()
        coordinator = _fake_coordinator(data=None)

        with _patched_setup(
            device=device, coordinator_factory=lambda *a, **kw: coordinator
        ):
            await thz_module.async_setup_entry(hass, entry)

        stored = entry.runtime_data
        assert "pxxFB" in stored.unsupported_blocks
        assert "pxxFB" in stored.coordinators  # still stored, just unsupported

    @pytest.mark.asyncio
    async def test_area_and_alias_passed_to_device_registry(self):
        hass = _mock_hass()
        entry = _mock_config_entry(alias="Basement THZ", area="Basement")
        device = _fake_device()
        dev_reg = _default_dev_reg()

        with (
            _patched_setup(
                device=device,
                coordinator_factory=lambda *a, **kw: _fake_coordinator(),
                dev_reg=dev_reg,
            ),
            patch.object(thz_module, "area_name", return_value="Basement") as name,
        ):
            await thz_module.async_setup_entry(hass, entry)

        name.assert_called_with(hass, entry.data)
        _, kwargs = dev_reg.async_get_or_create.call_args
        assert kwargs["name"] == "Basement THZ"
        assert kwargs["suggested_area"] == "Basement"
        assert entry.runtime_data.area_name == "Basement"

    @pytest.mark.asyncio
    async def test_log_level_left_to_home_assistant(self):
        import logging

        hass = _mock_hass()
        entry = _mock_config_entry(log_level="error")  # left by an old version
        device = _fake_device(blocks=[])
        thz_module._LOGGER.setLevel(logging.DEBUG)  # e.g. from `logger:` config
        try:
            with _patched_setup(device=device):
                await thz_module.async_setup_entry(hass, entry)

            assert thz_module._LOGGER.level == logging.DEBUG
        finally:
            thz_module._LOGGER.setLevel(logging.NOTSET)


class TestAsyncUnloadEntry:
    @pytest.mark.asyncio
    async def test_unload_keeps_services_when_last_entry(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device()
        entry.runtime_data = make_runtime_data(device=device)
        hass.config_entries.async_entries = MagicMock(return_value=[])

        result = await thz_module.async_unload_entry(hass, entry)

        assert result is True
        # Services are registered in async_setup and outlive every entry.
        hass.services.async_remove.assert_not_called()

    @pytest.mark.asyncio
    async def test_unload_keeps_services_with_remaining_entries(self):
        hass = _mock_hass()
        entry = _mock_config_entry("entry1")
        other_entry = MagicMock(entry_id="entry2")
        device = _fake_device()
        entry.runtime_data = make_runtime_data(device=device)
        hass.config_entries.async_entries = MagicMock(return_value=[other_entry])

        result = await thz_module.async_unload_entry(hass, entry)

        assert result is True
        hass.services.async_remove.assert_not_called()

    @pytest.mark.asyncio
    async def test_unload_platform_failure_leaves_data_untouched(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        device = _fake_device()
        entry.runtime_data = make_runtime_data(device=device)
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)

        result = await thz_module.async_unload_entry(hass, entry)

        assert result is False
        assert entry.runtime_data.device is device
        device.close.assert_not_called()

    @pytest.mark.asyncio
    async def test_unload_missing_entry_data_is_safe(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        entry.runtime_data = None

        result = await thz_module.async_unload_entry(hass, entry)

        assert result is True
        hass.async_add_executor_job.assert_not_awaited()


class TestAsyncRemoveConfigEntryDevice:
    @pytest.mark.asyncio
    async def test_always_returns_true(self):
        hass = _mock_hass()
        result = await thz_module.async_remove_config_entry_device(
            hass, MagicMock(), MagicMock()
        )
        assert result is True


class TestAsyncRemoveEntry:
    @pytest.mark.asyncio
    async def test_removes_all_entities_for_entry(self):
        hass = _mock_hass()
        entry = _mock_config_entry()
        entity1 = MagicMock(entity_id="sensor.thz_a")
        entity2 = MagicMock(entity_id="sensor.thz_b")

        with (
            patch.object(
                thz_module.er, "async_get", return_value=MagicMock()
            ) as mock_get,
            patch.object(
                thz_module.er,
                "async_entries_for_config_entry",
                return_value=[entity1, entity2],
            ),
            patch.object(thz_module, "Store") as store_cls,
        ):
            store_cls.return_value.async_remove = AsyncMock()
            await thz_module.async_remove_entry(hass, entry)

        mock_get.return_value.async_remove.assert_any_call("sensor.thz_a")
        mock_get.return_value.async_remove.assert_any_call("sensor.thz_b")
        # The daily energy counter state and the detected power units of the
        # entry are deleted.
        keys = [call.args[2] for call in store_cls.call_args_list]
        assert keys == ["thz.daily_energy.entry1", "thz.power_unit.entry1"]
        assert store_cls.return_value.async_remove.await_count == 2


class TestCleanupOrphanedEntities:
    @pytest.mark.asyncio
    async def test_removes_orphaned_thz_entities(self):
        hass = _mock_hass()
        orphaned = MagicMock(
            platform="thz", config_entry_id=None, entity_id="sensor.orphan"
        )
        owned = MagicMock(
            platform="thz", config_entry_id="entry1", entity_id="sensor.owned"
        )
        other_domain = MagicMock(
            platform="other", config_entry_id=None, entity_id="light.x"
        )

        ent_reg = MagicMock()
        ent_reg.entities = {
            "sensor.orphan": orphaned,
            "sensor.owned": owned,
            "light.x": other_domain,
        }
        ent_reg.async_remove = MagicMock()

        with patch.object(thz_module.er, "async_get", return_value=ent_reg):
            await thz_module._async_cleanup_orphaned_entities(hass)

        ent_reg.async_remove.assert_called_once_with("sensor.orphan")

    @pytest.mark.asyncio
    async def test_no_orphans_is_noop(self):
        hass = _mock_hass()
        ent_reg = MagicMock()
        ent_reg.entities = {}
        ent_reg.async_remove = MagicMock()

        with patch.object(thz_module.er, "async_get", return_value=ent_reg):
            await thz_module._async_cleanup_orphaned_entities(hass)

        ent_reg.async_remove.assert_not_called()


class TestAsyncUpdateBlock:
    @pytest.mark.asyncio
    async def test_reads_single_block(self):
        hass = _mock_hass()
        device = MagicMock()
        device.async_execute = AsyncMock(return_value=b"\x01\x02\x03\x04")

        result = await thz_module._async_update_block(hass, device, "pxxFB")

        assert result == b"\x01\x02\x03\x04"

    @pytest.mark.asyncio
    async def test_paired_block_combines_values(self):
        hass = _mock_hass()
        device = MagicMock()
        # cmd2 (low) result: 8 bytes, low value at offset 4:6 = 100
        cmd2_result = bytearray(8)
        cmd2_result[4:6] = (100).to_bytes(2, "big", signed=True)
        # cmd3 (high) result: high value at offset 4:6 = 2
        cmd3_result = bytearray(8)
        cmd3_result[4:6] = (2).to_bytes(2, "big", signed=True)

        device.async_execute = AsyncMock(
            side_effect=[bytes(cmd2_result), bytes(cmd3_result)]
        )

        result = await thz_module._async_update_block(
            hass, device, "pxx0A091A", paired_blocks={"pxx0A091A": "pxx0A091C"}
        )

        combined = int.from_bytes(result[4:8], "big", signed=True)
        assert combined == 2 * 1000 + 100

    @pytest.mark.asyncio
    async def test_daily_block_is_corrected(self):
        """The Wh part kept at the midnight reset is subtracted."""
        from custom_components.thz.daily_energy import DailyEnergyCorrector

        def reading(low, high):
            cmd2 = bytearray(8)
            cmd2[4:6] = low.to_bytes(2, "big", signed=True)
            cmd3 = bytearray(8)
            cmd3[4:6] = high.to_bytes(2, "big", signed=True)
            return [bytes(cmd2), bytes(cmd3)]

        device = MagicMock()
        device.async_execute = AsyncMock(
            side_effect=reading(359, 1) + reading(359, 0) + reading(500, 0)
        )
        corrector = DailyEnergyCorrector(MagicMock(), frozenset({"pxx0A091A"}))
        paired = {"pxx0A091A": "pxx0A091B"}

        values = []
        with patch.object(
            thz_module.dt_util, "now", return_value=datetime(2026, 9, 26, 23, 50)
        ):
            for _ in range(3):
                result = await thz_module._async_update_block(
                    _mock_hass(), device, "pxx0A091A", paired, corrector
                )
                values.append(int.from_bytes(result[4:8], "big", signed=True))

        assert values == [1359, 0, 141]

    @pytest.mark.asyncio
    async def test_unsupported_register_returns_none(self):
        from custom_components.thz.exceptions import THZNotSupportedError

        hass = _mock_hass()
        device = MagicMock()
        device.async_execute = AsyncMock(side_effect=THZNotSupportedError("no"))

        result = await thz_module._async_update_block(hass, device, "pxxFB")

        assert result is None

    @pytest.mark.asyncio
    async def test_other_error_raises_update_failed(self):
        hass = _mock_hass()
        device = MagicMock()
        device.async_execute = AsyncMock(side_effect=RuntimeError("boom"))

        with pytest.raises(thz_module.UpdateFailed):
            await thz_module._async_update_block(hass, device, "pxxFB")


class TestAsyncMigrateEntry:
    """Entries of version 1.1 get the device identifier stored."""

    @staticmethod
    def _entry(version, minor_version, **data):
        entry = MagicMock(version=version, minor_version=minor_version)
        entry.data = {"connection_type": "ip", "host": "192.0.2.1", **data}
        return entry

    @pytest.fixture(autouse=True)
    def _migrate_entries(self):
        with patch.object(
            thz_module.er, "async_migrate_entries", new_callable=AsyncMock
        ) as migrate:
            yield migrate

    @pytest.mark.asyncio
    async def test_stores_the_identifier_of_the_connection(self):
        hass = _mock_hass()
        entry = self._entry(1, 1)

        assert await thz_module.async_migrate_entry(hass, entry)

        hass.config_entries.async_update_entry.assert_called_once_with(
            entry,
            data={**entry.data, "device_identifier": "ip-192.0.2.1"},
            minor_version=4,
        )

    @pytest.mark.asyncio
    async def test_drops_the_old_log_level(self):
        hass = _mock_hass()
        entry = self._entry(1, 2, device_identifier="ip-192.0.2.1", log_level="debug")

        assert await thz_module.async_migrate_entry(hass, entry)

        hass.config_entries.async_update_entry.assert_called_once_with(
            entry,
            data={
                "connection_type": "ip",
                "host": "192.0.2.1",
                "device_identifier": "ip-192.0.2.1",
            },
            minor_version=4,
        )

    @pytest.mark.asyncio
    async def test_current_entry_is_left_alone(self):
        hass = _mock_hass()
        assert await thz_module.async_migrate_entry(hass, self._entry(1, 4))
        hass.config_entries.async_update_entry.assert_not_called()

    @pytest.mark.asyncio
    async def test_scopes_the_unique_ids_by_the_heat_pump(self, _migrate_entries):
        hass = _mock_hass()
        entry = self._entry(1, 3, device_identifier="ip-192.0.2.1")

        assert await thz_module.async_migrate_entry(hass, entry)

        scope = _migrate_entries.await_args.args[2]
        assert scope(MagicMock(unique_id="thz_set_0a0105_p01")) == {
            "new_unique_id": "thz_ip-192.0.2.1_set_0a0105_p01"
        }
        assert scope(MagicMock(unique_id="thz_ip-192.0.2.1_fan_ventilation")) is None
        assert scope(MagicMock(unique_id="other")) is None

    @pytest.mark.asyncio
    async def test_newer_entry_is_refused(self):
        assert not await thz_module.async_migrate_entry(_mock_hass(), self._entry(2, 1))


class TestPolledCoordinator:
    def test_unsupported_and_unpolled_blocks_have_none(self):
        polled = MagicMock()
        data = make_runtime_data(
            coordinators={"pxxFB": polled, "pxxF3": MagicMock()},
            unsupported_blocks={"pxxF3"},
        )
        assert data.polled_coordinator("pxxFB") is polled
        assert data.polled_coordinator("pxxF3") is None
        assert data.polled_coordinator("pxxF4") is None
