"""More tests for the THZ config flow.

Covers the async_step_* methods of THZConfigFlow that are not already
exercised by setup/test_config_flow_ports.py:

- async_step_user (show form / route to setup_ip / route to setup_usb)
- async_step_setup_ip (show form, validation errors, success)
- _is_valid_ip_or_hostname
- async_step_setup_usb (show form, success)
- async_step_detect_blocks (success for usb/ip, error abort)
- async_step_refresh_blocks (show form, create entry)
- async_step_reconfigure (missing/invalid entry id, show form, process input)
- reconfigure_schema (usb/ip branches, refresh interval prefill)
"""

import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.thz.const import DOMAIN
from custom_components.thz.exceptions import THZProtocolError
from tests.helpers import make_runtime_data

# ---------------------------------------------------------------------------
# Module-level setup, mirroring tests/setup/test_config_flow_ports.py's approach:
# provide a real base class (with the async_show_form/async_abort/
# async_create_entry methods THZConfigFlow relies on) in place of the
# MagicMock `homeassistant.config_entries.ConfigFlow`, link submodule mocks
# that Python's `from package import submodule as x` machinery would
# otherwise fail to resolve through a MagicMock parent, then force a fresh
# import of config_flow.py bound to this file's own fakes.
# ---------------------------------------------------------------------------


class _FakeConfigFlowMeta(type):
    """Metaclass that silently swallows class-keyword arguments like domain=."""

    def __new__(mcs, name, bases, namespace, **_kwargs):
        return super().__new__(mcs, name, bases, namespace)


class AbortFlow(Exception):
    """Stand-in for homeassistant.data_entry_flow.AbortFlow.

    Real HA's FlowManager catches this and converts it to the abort result;
    our fakes call the steps directly, so tests that need to observe a
    duplicate-unique_id abort should catch this and inspect `.result`.
    """

    def __init__(self, result):
        super().__init__(result)
        self.result = result


class _FakeConfigFlow(metaclass=_FakeConfigFlowMeta):
    """Stand-in base class for config_entries.ConfigFlow.

    Implements just enough of the real API surface (async_show_form,
    async_abort, async_create_entry, async_set_unique_id,
    _abort_if_unique_id_configured) for THZConfigFlow's steps to run and
    return inspectable results.
    """

    context: dict = {}
    unique_id: str | None = None

    def async_show_form(
        self, *, step_id, data_schema=None, errors=None, description_placeholders=None
    ):
        return {
            "type": "form",
            "step_id": step_id,
            "data_schema": data_schema,
            "errors": errors,
            "description_placeholders": description_placeholders,
        }

    def async_abort(self, *, reason):
        return {"type": "abort", "reason": reason}

    def async_create_entry(self, *, title, data):
        return {"type": "create_entry", "title": title, "data": data}

    async def async_set_unique_id(self, unique_id):
        self.unique_id = unique_id
        return None

    def async_update_reload_and_abort(self, entry, *, unique_id, data, reason):
        self.hass.config_entries.async_update_entry(
            entry, unique_id=unique_id, data=data
        )
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason=reason)

    def async_update_and_abort(self, entry, *, unique_id, data, reason):
        # Unlike async_update_reload_and_abort: no reload. Used when the
        # entry's own update listener owns that (see advisor_coordinator.py).
        self.hass.config_entries.async_update_entry(
            entry, unique_id=unique_id, data=data
        )
        return self.async_abort(reason=reason)

    def _abort_if_unique_id_configured(self):
        entries = self.hass.config_entries.async_entries(DOMAIN)
        for entry in entries:
            if getattr(entry, "unique_id", None) == self.unique_id:
                raise AbortFlow(self.async_abort(reason="already_configured"))


_ha_mock = sys.modules.get("homeassistant")
if _ha_mock is not None:
    _ha_mock.config_entries.ConfigFlow = _FakeConfigFlow
    _ha_mock.config_entries.ConfigFlowResult = MagicMock()

# Link serial mock attribute chain (see setup/test_config_flow_ports.py for why).
_serial_mock = sys.modules.get("serial")
_serial_tools_mock = sys.modules.get("serial.tools")
_serial_lp_mock = sys.modules.get("serial.tools.list_ports")
if _serial_mock is not None and _serial_tools_mock is not None:
    _serial_mock.tools = _serial_tools_mock
if _serial_tools_mock is not None and _serial_lp_mock is not None:
    _serial_tools_mock.list_ports = _serial_lp_mock

# Evict any cached (possibly differently-based) import of config_flow so it's
# re-imported fresh, bound to this file's fakes.
for _key in list(sys.modules):
    if "config_flow" in _key and "thz" in _key:
        del sys.modules[_key]


import custom_components.thz.config_flow as config_flow_module  # noqa: E402
from custom_components.thz.config_flow import THZConfigFlow  # noqa: E402
from custom_components.thz.const import (  # noqa: E402
    CONNECTION_IP,
    CONNECTION_USB,
    DEFAULT_BAUDRATE,
)

# These come from the mocked homeassistant.const module, so they're
# MagicMock objects (not the real strings "host"/"port"/"device") -- but
# they're *consistent* MagicMock objects, so using the same references the
# module itself uses lets test dicts round-trip correctly through get()/[]
# lookups keyed by these objects.
CONF_DEVICE = config_flow_module.CONF_DEVICE
CONF_HOST = config_flow_module.CONF_HOST
CONF_PORT = config_flow_module.CONF_PORT


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class FakeHass:
    """Minimal hass stand-in providing async_add_executor_job."""

    def __init__(self):
        self.config_entries = MagicMock()
        self.config_entries.async_entries = MagicMock(return_value=[])

    async def async_add_executor_job(self, func, *args):
        return func(*args)


@pytest.fixture
def flow():
    """A THZConfigFlow instance with a fresh FakeHass and empty context."""
    f = THZConfigFlow()
    f.hass = FakeHass()
    f.context = {}
    return f


def _no_serial_ports():
    """Context manager patching comports() to return no ports (fallback list)."""
    return patch("serial.tools.list_ports.comports", return_value=[])


# ---------------------------------------------------------------------------
# async_step_user
# ---------------------------------------------------------------------------


class TestAsyncStepUser:
    @pytest.mark.asyncio
    async def test_show_form(self, flow):
        result = await flow.async_step_user()
        assert result["type"] == "form"
        assert result["step_id"] == "user"

    @pytest.mark.asyncio
    async def test_routes_to_setup_ip(self, flow):
        result = await flow.async_step_user({"connection_type": CONNECTION_IP})
        # setup_ip with no further input just shows its own form.
        assert result["step_id"] == "setup_ip"

    @pytest.mark.asyncio
    async def test_routes_to_setup_usb(self, flow):
        with _no_serial_ports():
            result = await flow.async_step_user({"connection_type": CONNECTION_USB})
        assert result["step_id"] == "setup_usb"


# ---------------------------------------------------------------------------
# async_step_setup_ip
# ---------------------------------------------------------------------------


class TestAsyncStepSetupIp:
    @pytest.mark.asyncio
    async def test_show_form(self, flow):
        result = await flow.async_step_setup_ip()
        assert result["type"] == "form"
        assert result["step_id"] == "setup_ip"
        assert result["errors"] == {}

    @pytest.mark.asyncio
    async def test_missing_host_error(self, flow):
        result = await flow.async_step_setup_ip(
            {CONF_HOST: "", CONF_PORT: 2323, "connection_type": CONNECTION_IP}
        )
        assert result["step_id"] == "setup_ip"
        assert result["errors"][CONF_HOST] == "invalid_host"

    @pytest.mark.asyncio
    async def test_invalid_host_error(self, flow):
        result = await flow.async_step_setup_ip(
            {
                CONF_HOST: "not a valid host!!",
                CONF_PORT: 2323,
                "connection_type": CONNECTION_IP,
            }
        )
        assert result["errors"][CONF_HOST] == "invalid_host"

    @pytest.mark.asyncio
    async def test_invalid_port_none(self, flow):
        result = await flow.async_step_setup_ip(
            {CONF_HOST: "10.0.0.5", CONF_PORT: None, "connection_type": CONNECTION_IP}
        )
        assert result["errors"][CONF_PORT] == "invalid_port"

    @pytest.mark.asyncio
    async def test_invalid_port_out_of_range(self, flow):
        result = await flow.async_step_setup_ip(
            {CONF_HOST: "10.0.0.5", CONF_PORT: 70000, "connection_type": CONNECTION_IP}
        )
        assert result["errors"][CONF_PORT] == "invalid_port"

    @pytest.mark.asyncio
    async def test_valid_input_proceeds_to_detect_blocks(self, flow):
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock()
        mock_device.firmware_version = "133"
        mock_device.available_reading_blocks = ["p01", "p02"]

        with patch.object(config_flow_module, "THZDevice", return_value=mock_device):
            result = await flow.async_step_setup_ip(
                {
                    CONF_HOST: "  10.0.0.5  ",
                    CONF_PORT: 2323,
                    "connection_type": CONNECTION_IP,
                }
            )

        # Host should have been stripped and stored.
        assert flow.connection_data[CONF_HOST] == "10.0.0.5"
        # detect_blocks succeeded and moved on to select_groups' form.
        assert result["step_id"] == "select_groups"
        assert flow.blocks == ["p01", "p02"]
        assert flow.connection_data["firmware"] == "133"


class TestIsValidIpOrHostname:
    @pytest.mark.parametrize(
        "host,expected",
        [
            ("192.168.1.1", True),
            ("::1", True),
            ("myhost.local", True),
            ("my-host-01", True),
            ("not a valid host!!", False),
            ("", False),
        ],
    )
    def test_validation(self, host, expected):
        assert THZConfigFlow._is_valid_ip_or_hostname(host) is expected


# ---------------------------------------------------------------------------
# async_step_setup_usb
# ---------------------------------------------------------------------------


class TestAsyncStepSetupUsb:
    @pytest.mark.asyncio
    async def test_show_form(self, flow):
        with _no_serial_ports():
            result = await flow.async_step_setup_usb()
        assert result["type"] == "form"
        assert result["step_id"] == "setup_usb"

    @pytest.mark.asyncio
    async def test_valid_input_proceeds_to_detect_blocks(self, flow):
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock()
        mock_device.firmware_version = "426"
        mock_device.available_reading_blocks = ["p01"]

        with patch.object(config_flow_module, "THZDevice", return_value=mock_device):
            result = await flow.async_step_setup_usb(
                {
                    CONF_DEVICE: "/dev/ttyUSB0",
                    "connection_type": CONNECTION_USB,
                    "Baudrate": DEFAULT_BAUDRATE,
                }
            )

        assert flow.connection_data[CONF_DEVICE] == "/dev/ttyUSB0"
        assert result["step_id"] == "select_groups"


# ---------------------------------------------------------------------------
# async_step_detect_blocks
# ---------------------------------------------------------------------------


class TestAsyncStepDetectBlocks:
    @pytest.mark.asyncio
    async def test_usb_success(self, flow):
        flow.connection_data = {
            "connection_type": "usb",
            CONF_DEVICE: "/dev/ttyUSB0",
        }
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock()
        mock_device.firmware_version = "319"
        mock_device.available_reading_blocks = ["p01", "p02", "p03"]

        with patch.object(
            config_flow_module, "THZDevice", return_value=mock_device
        ) as mock_cls:
            result = await flow.async_step_detect_blocks()

        mock_cls.assert_called_once_with(
            connection="usb", port="/dev/ttyUSB0", baudrate=DEFAULT_BAUDRATE
        )
        assert result["step_id"] == "select_groups"
        assert flow.blocks == ["p01", "p02", "p03"]
        mock_device.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_ip_success(self, flow):
        flow.connection_data = {
            "connection_type": "ip",
            CONF_HOST: "10.0.0.5",
            CONF_PORT: 2323,
        }
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock()
        mock_device.firmware_version = "426"
        mock_device.available_reading_blocks = ["p01"]

        with patch.object(
            config_flow_module, "THZDevice", return_value=mock_device
        ) as mock_cls:
            result = await flow.async_step_detect_blocks()

        mock_cls.assert_called_once_with(
            connection="ip",
            host="10.0.0.5",
            tcp_port=2323,
            baudrate=DEFAULT_BAUDRATE,
        )
        assert result["step_id"] == "select_groups"

    @pytest.mark.asyncio
    async def test_unique_id_is_the_connection(self, flow):
        flow.connection_data = {
            "connection_type": "usb",
            CONF_DEVICE: "/dev/ttyUSB0",
        }
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock()
        mock_device.firmware_version = "319"
        mock_device.available_reading_blocks = ["p01"]

        with patch.object(config_flow_module, "THZDevice", return_value=mock_device):
            await flow.async_step_detect_blocks()

        assert flow.unique_id == "usb-/dev/ttyUSB0"

    @pytest.mark.asyncio
    async def test_aborts_when_unique_id_already_configured(self, flow):
        flow.connection_data = {
            "connection_type": "usb",
            CONF_DEVICE: "/dev/ttyUSB0",
        }
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock()
        mock_device.firmware_version = "319"
        mock_device.available_reading_blocks = ["p01"]
        existing_entry = MagicMock(unique_id="usb-/dev/ttyUSB0")
        flow.hass.config_entries.async_entries = MagicMock(
            return_value=[existing_entry]
        )

        with patch.object(
            config_flow_module, "THZDevice", return_value=mock_device
        ) as device_class:
            with pytest.raises(AbortFlow) as exc_info:
                await flow.async_step_detect_blocks()

        assert exc_info.value.result["reason"] == "already_configured"
        # The port of a heat pump that is already set up is never opened.
        device_class.assert_not_called()
        mock_device.async_initialize.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_oserror_aborts(self, flow):
        flow.connection_data = {
            "connection_type": "usb",
            CONF_DEVICE: "/dev/ttyUSB0",
        }
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock(side_effect=OSError("boom"))

        with patch.object(config_flow_module, "THZDevice", return_value=mock_device):
            result = await flow.async_step_detect_blocks()

        assert result == {"type": "abort", "reason": "cannot_detect_blocks"}
        mock_device.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_runtimeerror_aborts(self, flow):
        flow.connection_data = {
            "connection_type": "ip",
            CONF_HOST: "10.0.0.5",
        }
        mock_device = MagicMock()
        mock_device.async_initialize = AsyncMock(
            side_effect=THZProtocolError("firmware unknown")
        )

        with patch.object(config_flow_module, "THZDevice", return_value=mock_device):
            result = await flow.async_step_detect_blocks()

        assert result == {"type": "abort", "reason": "cannot_detect_blocks"}


# ---------------------------------------------------------------------------
# async_step_refresh_blocks
# ---------------------------------------------------------------------------


class TestAsyncStepRefreshBlocks:
    @pytest.mark.asyncio
    async def test_show_form(self, flow):
        flow.blocks = ["p01", "p02"]
        result = await flow.async_step_refresh_blocks()
        assert result["type"] == "form"
        assert result["step_id"] == "refresh_blocks"
        assert not result.get("description_placeholders")

    @pytest.mark.asyncio
    async def test_create_entry_ip(self, flow):
        flow.blocks = ["p01", "p02"]
        flow.connection_data = {
            "connection_type": "ip",
            "host": "10.0.0.5",
            "firmware": "133",
        }
        result = await flow.async_step_refresh_blocks(
            {"refresh_p01": 60, "refresh_p02": 120, "write_interval": 900}
        )
        assert result["type"] == "create_entry"
        assert result["title"] == "THZ (ip: 10.0.0.5)"
        assert result["data"]["refresh_intervals"] == {"p01": 60, "p02": 120}
        assert result["data"]["write_interval"] == 900

    @pytest.mark.asyncio
    async def test_create_entry_usb_uses_default_write_interval(self, flow):
        flow.blocks = ["p01"]
        flow.connection_data = {
            "connection_type": "usb",
            "device": "/dev/ttyUSB0",
        }
        result = await flow.async_step_refresh_blocks({"refresh_p01": 30})
        assert result["type"] == "create_entry"
        assert result["title"] == "THZ (usb: /dev/ttyUSB0)"
        from custom_components.thz.const import DEFAULT_WRITE_INTERVAL

        assert result["data"]["write_interval"] == DEFAULT_WRITE_INTERVAL


# ---------------------------------------------------------------------------
# async_step_reconfigure
# ---------------------------------------------------------------------------


class TestAsyncStepReconfigure:
    @pytest.mark.asyncio
    async def test_missing_entry_id_aborts(self, flow):
        flow.context = {}
        result = await flow.async_step_reconfigure()
        assert result == {"type": "abort", "reason": "missing_entry_id"}

    @pytest.mark.asyncio
    async def test_invalid_entry_id_aborts(self, flow):
        flow.context = {"entry_id": "abc123"}
        flow.hass.config_entries.async_get_entry.return_value = None
        result = await flow.async_step_reconfigure()
        assert result == {"type": "abort", "reason": "invalid_entry_id"}

    @pytest.mark.asyncio
    async def test_show_form_prefills_usb(self, flow):
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock()
        entry.data = {
            "connection_type": CONNECTION_USB,
            CONF_DEVICE: "/dev/ttyUSB0",
            "Baudrate": DEFAULT_BAUDRATE,
            "refresh_intervals": {"p01": 300},
        }
        flow.hass.config_entries.async_get_entry.return_value = entry

        with (
            _no_serial_ports(),
        ):
            result = await flow.async_step_reconfigure()

        assert result["type"] == "form"
        assert result["step_id"] == "reconfigure"

    @pytest.mark.asyncio
    async def test_show_form_prefills_ip(self, flow):
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock()
        entry.data = {
            "connection_type": CONNECTION_IP,
            CONF_HOST: "10.0.0.5",
            CONF_PORT: 2323,
            "refresh_intervals": {"p01": 300, "p02": 600},
            "write_interval": 1800,
        }
        flow.hass.config_entries.async_get_entry.return_value = entry

        result = await flow.async_step_reconfigure()

        assert result["type"] == "form"
        assert result["step_id"] == "reconfigure"

    @pytest.mark.asyncio
    async def test_process_user_input_updates_entry_and_reloads(self, flow):
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock()
        entry.entry_id = "abc123"
        entry.runtime_data.advisor = None  # no update listener -> flow reloads
        entry.data = {
            "connection_type": CONNECTION_IP,
            CONF_HOST: "10.0.0.5",
            CONF_PORT: 2323,
            "refresh_intervals": {"p01": 300},
        }
        flow.hass.config_entries.async_get_entry.return_value = entry
        flow.hass.config_entries.async_reload = AsyncMock()

        result = await flow.async_step_reconfigure(
            {"refresh_p01": 500, "read_p01": True, "alias": "Basement THZ"}
        )

        assert result == {"type": "abort", "reason": "reconfigured"}
        flow.hass.config_entries.async_update_entry.assert_called_once()
        _, kwargs = flow.hass.config_entries.async_update_entry.call_args
        assert kwargs["data"]["refresh_intervals"] == {"p01": 500}
        assert kwargs["data"]["alias"] == "Basement THZ"
        # refresh_p01 key itself must not leak into the merged data.
        assert "refresh_p01" not in kwargs["data"]
        flow.hass.config_entries.async_schedule_reload.assert_called_once_with("abc123")
        assert kwargs["unique_id"] == "ip-10.0.0.5"

    @pytest.mark.asyncio
    async def test_with_an_advisor_updates_the_entry_without_reloading(self, flow):
        """Issue #284: the advisor's update listener owns the reload instead.

        Calling async_update_reload_and_abort here too, on an entry that
        also has an update listener, is what newer Home Assistant warns
        about (and will refuse from 2026.12).
        """
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock()
        entry.entry_id = "abc123"
        entry.runtime_data.advisor = MagicMock()  # has an update listener
        entry.data = {
            "connection_type": CONNECTION_IP,
            CONF_HOST: "10.0.0.5",
            CONF_PORT: 2323,
            "refresh_intervals": {"p01": 300},
        }
        flow.hass.config_entries.async_get_entry.return_value = entry

        result = await flow.async_step_reconfigure(
            {"refresh_p01": 500, "read_p01": True}
        )

        assert result == {"type": "abort", "reason": "reconfigured"}
        flow.hass.config_entries.async_update_entry.assert_called_once()
        _, kwargs = flow.hass.config_entries.async_update_entry.call_args
        assert kwargs["data"]["refresh_intervals"] == {"p01": 500}
        # Not this flow's job when the entry has an advisor -- see above.
        flow.hass.config_entries.async_schedule_reload.assert_not_called()

    @pytest.mark.asyncio
    async def test_changed_host_updates_the_unique_id(self, flow):
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock(entry_id="abc123", unique_id="ip-10.0.0.5")
        entry.runtime_data.advisor = None
        entry.data = {"connection_type": CONNECTION_IP, CONF_HOST: "10.0.0.5"}
        flow.hass.config_entries.async_get_entry.return_value = entry
        flow.hass.config_entries.async_entries.return_value = [entry]

        result = await flow.async_step_reconfigure({CONF_HOST: "10.0.0.9"})

        assert result == {"type": "abort", "reason": "reconfigured"}
        _, kwargs = flow.hass.config_entries.async_update_entry.call_args
        assert kwargs["unique_id"] == "ip-10.0.0.9"

    @pytest.mark.asyncio
    async def test_host_of_another_entry_is_refused(self, flow):
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock(entry_id="abc123", unique_id="ip-10.0.0.5")
        entry.data = {"connection_type": CONNECTION_IP, CONF_HOST: "10.0.0.5"}
        other = MagicMock(entry_id="other", unique_id="ip-10.0.0.9")
        flow.hass.config_entries.async_get_entry.return_value = entry
        flow.hass.config_entries.async_entries.return_value = [entry, other]

        result = await flow.async_step_reconfigure({CONF_HOST: "10.0.0.9"})

        assert result == {"type": "abort", "reason": "already_configured"}
        flow.hass.config_entries.async_update_entry.assert_not_called()

    @pytest.mark.asyncio
    async def test_process_user_input_without_refresh_keys(self, flow):
        """No refresh_* keys submitted -> refresh_intervals left untouched."""
        flow.context = {"entry_id": "abc123"}
        entry = MagicMock()
        entry.entry_id = "abc123"
        entry.runtime_data.advisor = None
        entry.data = {
            "connection_type": CONNECTION_USB,
            CONF_DEVICE: "/dev/ttyUSB0",
            "refresh_intervals": {"p01": 300},
        }
        flow.hass.config_entries.async_get_entry.return_value = entry
        flow.hass.config_entries.async_reload = AsyncMock()

        result = await flow.async_step_reconfigure(
            {"read_p01": True, "alias": "New alias"}
        )

        assert result == {"type": "abort", "reason": "reconfigured"}
        _, kwargs = flow.hass.config_entries.async_update_entry.call_args
        # Untouched: still the original value from entry.data (p01 stays selected).
        assert kwargs["data"]["refresh_intervals"] == {"p01": 300}
        assert kwargs["data"]["alias"] == "New alias"


# ---------------------------------------------------------------------------
# reconfigure_schema (direct unit tests)
# ---------------------------------------------------------------------------


class TestReconfigureSchema:
    @pytest.mark.asyncio
    async def test_usb_branch_builds_device_and_baudrate_fields(self, flow):
        with (
            _no_serial_ports(),
            patch.object(config_flow_module.vol, "Required") as mock_required,
        ):
            await flow.reconfigure_schema(
                {"connection_type": CONNECTION_USB, CONF_DEVICE: "/dev/ttyUSB0"}
            )

        required_args = [c.args for c in mock_required.call_args_list]
        assert any(CONF_DEVICE in args for args in required_args)
        assert any("Baudrate" in args for args in required_args)

    @pytest.mark.asyncio
    async def test_ip_branch_builds_host_and_port_fields(self, flow):
        with (
            patch.object(config_flow_module.vol, "Required") as mock_required,
        ):
            await flow.reconfigure_schema(
                {"connection_type": CONNECTION_IP, CONF_HOST: "10.0.0.5"}
            )

        required_args = [c.args for c in mock_required.call_args_list]
        assert any(CONF_HOST in args for args in required_args)
        assert any(CONF_PORT in args for args in required_args)

    @pytest.mark.asyncio
    async def test_cooling_hardware_field_keeps_the_stored_choice(self, flow):
        with (
            _no_serial_ports(),
            patch.object(config_flow_module.vol, "Optional") as mock_optional,
        ):
            await flow.reconfigure_schema(
                {
                    "connection_type": CONNECTION_USB,
                    CONF_DEVICE: "/dev/ttyUSB0",
                    "cooling_hardware": "present",
                }
            )

        calls = [c for c in mock_optional.call_args_list if c.args]
        cooling = [c for c in calls if c.args[0] == "cooling_hardware"]
        assert len(cooling) == 1
        assert cooling[0].kwargs["default"] == "present"

    @pytest.mark.asyncio
    async def test_power_unit_fields_keep_the_stored_choice(self, flow):
        with (
            _no_serial_ports(),
            patch.object(config_flow_module.vol, "Optional") as mock_optional,
        ):
            await flow.reconfigure_schema(
                {
                    "connection_type": CONNECTION_USB,
                    CONF_DEVICE: "/dev/ttyUSB0",
                    "power_unit_pel": "kw",
                }
            )

        defaults = {
            c.args[0]: c.kwargs.get("default")
            for c in mock_optional.call_args_list
            if c.args
        }
        assert defaults["power_unit_qc"] == "auto"
        assert defaults["power_unit_pel"] == "kw"

    @pytest.mark.asyncio
    async def test_defaults_none_falls_back_to_empty_dict(self, flow):
        with (
            _no_serial_ports(),
        ):
            schema = await flow.reconfigure_schema(None)
        # vol.Schema is globally mocked to always return the same object;
        # just verify the call succeeded and produced *something*.
        assert schema is not None

    @pytest.mark.asyncio
    async def test_refresh_intervals_and_write_interval_fields_built(self, flow):
        with (
            _no_serial_ports(),
            patch.object(config_flow_module.vol, "Optional") as mock_optional,
        ):
            await flow.reconfigure_schema(
                {
                    "connection_type": CONNECTION_USB,
                    CONF_DEVICE: "/dev/ttyUSB0",
                    "refresh_intervals": {"p01": 111, "p02": 222},
                    "write_interval": 999,
                }
            )

        optional_calls = mock_optional.call_args_list
        optional_names = [c.args[0] for c in optional_calls if c.args]
        assert "refresh_p01" in optional_names
        assert "refresh_p02" in optional_names
        assert "write_interval" in optional_names
        assert "alias" in optional_names
        assert "area" in optional_names


class TestAvailableReadBlocks:
    """Reconfigure offers the firmware's blocks, loaded or not."""

    def test_loaded_entry_uses_its_register_maps(self):
        entry = MagicMock()
        entry.runtime_data = make_runtime_data(register_manager=MagicMock())
        entry.runtime_data.register_manager.get_all_registers.return_value = {
            "pxxFB": [],
            "pxxF3": [],
        }
        assert config_flow_module._available_read_blocks(entry) == ["pxxFB", "pxxF3"]

    def test_unloaded_entry_uses_the_stored_firmware(self):
        entry = MagicMock(spec=["data"])
        entry.data = {"firmware": "439", "refresh_intervals": {}}
        blocks = config_flow_module._available_read_blocks(entry)
        assert "pxxFB" in blocks and "pxxF3" in blocks

    def test_forced_profile_wins_over_the_stored_firmware(self):
        entry = MagicMock(spec=["data"])
        entry.data = {
            "firmware": "439",
            "firmware_override": "206",
            "refresh_intervals": {},
        }
        assert "pxx17" in config_flow_module._available_read_blocks(entry)

    def test_nothing_known_offers_nothing_extra(self):
        entry = MagicMock(spec=["data"])
        entry.data = {}
        assert config_flow_module._available_read_blocks(entry) == []

    def test_unloaded_entry_leaves_out_the_cooling_blocks(self):
        entry = MagicMock(spec=["data"])
        entry.data = {"firmware": "539", "refresh_intervals": {}}
        blocks = config_flow_module._available_read_blocks(entry)
        assert "pxxFB" in blocks
        assert "pxx0A0648" not in blocks

    def test_unloaded_entry_with_cooling_present_offers_the_cooling_blocks(self):
        entry = MagicMock(spec=["data"])
        entry.data = {
            "firmware": "539",
            "cooling_hardware": "present",
            "refresh_intervals": {},
        }
        assert "pxx0A0648" in config_flow_module._available_read_blocks(entry)

    def test_unloaded_entry_without_intervals_offers_nothing_extra(self):
        entry = MagicMock(spec=["data"])
        entry.data = {"firmware": "539"}
        assert config_flow_module._available_read_blocks(entry) == []


class TestReconfigureBlockSelection:
    """Saving Reconfigure never drops polled blocks by accident."""

    def test_form_without_block_checkboxes_keeps_the_selection(self):
        data = {"selected_read_blocks": ["pxxFB"], "alias": "old"}
        updated = config_flow_module.merge_reconfigure_input(data, {"alias": "new"})
        assert updated["selected_read_blocks"] == ["pxxFB"]
        assert "refresh_intervals" not in updated


def test_config_flow_offers_the_options_flow():
    class _Flow:
        pass

    with patch.object(config_flow_module, "THZOptionsFlow", _Flow):
        flow = THZConfigFlow.async_get_options_flow(MagicMock())
    assert isinstance(flow, _Flow)
