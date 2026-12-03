"""The party example of docs/automations.md against a real Home Assistant.

The YAML blocks are taken from the document as they are, with the entity IDs
of an installation without the sub-device split, on firmware 4.39 (the maps
every 4.x/5.x/7.x profile and unknown firmware build on), on each of them.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import re

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.thz.const import (
    CONF_ENTITY_VISIBILITY,
    CONF_SPLIT_DEVICES,
    ENTITY_VISIBILITY_EXTENDED,
)
from custom_components.thz.parameter_poller import SUBSCRIBE_DELAY

from .common import setup_entry

DOC = Path(__file__).parents[1] / "docs" / "automations.md"
OPMODE = "0A0112"
FAN_STAGE_PARTY = "0A0570"
START_VENT = "0A05DD"
UNSCHED_VENT_2 = "0A0573"
# pOpMode values (FHEM's %OpMode).
AUTOMATIC = bytes.fromhex("0B00")
DAYMODE = bytes.fromhex("0300")


def _party_config() -> dict:
    """Return the helpers, script and automation of the party section."""
    text = DOC.read_text(encoding="utf-8")
    section = text.split("## Party:", 1)[1].split("\n## ", 1)[0]
    config: dict = {}
    for block in re.findall(r"```yaml\n(.*?)```", section, flags=re.DOTALL):
        config.update(parse_yaml(block))
    return config


# 4.19-7.59, and 4.38 for unknown firmware (falls back to the 4.39 maps).
@pytest.mark.parametrize("firmware", [419, 439, 509, 539, 709, 759, 438])
async def test_party_example(
    hass: HomeAssistant, fake_device, freezer, firmware: int
) -> None:
    fake_device.firmware = firmware
    fake_device.initial_registers = {
        bytes.fromhex(OPMODE): AUTOMATIC,
        bytes.fromhex(FAN_STAGE_PARTY): bytes.fromhex("0002"),
    }
    # As the document asks: advanced parameters enabled.
    await setup_entry(
        hass,
        **{
            CONF_SPLIT_DEVICES: False,
            CONF_ENTITY_VISIBILITY: ENTITY_VISIBILITY_EXTENDED,
        },
    )
    # The poller reads the subscribed registers shortly after setup.
    freezer.tick(SUBSCRIBE_DELAY + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    config = _party_config()
    assert set(config) == {"timer", "input_text", "script", "automation"}
    for domain, domain_config in config.items():
        assert await async_setup_component(hass, domain, {domain: domain_config})
    await hass.async_block_till_done()
    assert hass.states.get("select.thz_192_0_2_10_operating_mode").state == (
        "automatic"
    )
    assert hass.states.get("number.thz_192_0_2_10_fan_stage_party").state == "2.0"

    await hass.services.async_call("script", "thz_party", {"hours": 2.5}, blocking=True)
    await hass.async_block_till_done()

    device = fake_device.instances[-1]
    # Stage 2 (the party fan stage) for 150 minutes, then day mode.
    assert device.sets_for(UNSCHED_VENT_2) == [(150).to_bytes(2, "big")]
    assert device.sets_for(START_VENT) == [bytes.fromhex("0002")]
    assert device.sets_for(OPMODE) == [DAYMODE]
    assert hass.states.get("input_text.thz_party_previous_mode").state == ("automatic")
    assert hass.states.get("timer.thz_party").state == "active"

    # Starting it again during the party keeps the mode from before it.
    await hass.services.async_call("script", "thz_party", {"hours": 3}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_text.thz_party_previous_mode").state == ("automatic")

    freezer.tick(timedelta(hours=3, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("timer.thz_party").state == "idle"
    assert device.sets_for(OPMODE)[-1] == AUTOMATIC
    assert hass.states.get("select.thz_192_0_2_10_operating_mode").state == (
        "automatic"
    )
