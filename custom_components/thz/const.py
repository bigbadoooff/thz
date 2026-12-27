"""Constants for the THZ integration.

This module defines configuration keys, default values, and protocol-specific
byte markers used for communication with THZ devices.

Constants:
    DOMAIN: The domain name for the THZ integration.
    SERIAL_PORT: Default serial port for USB connection.
    TIMEOUT: Default timeout value for communication.
    DATALINKESCAPE: Byte value for Data Link Escape (DLE) in protocol.
    STARTOFTEXT: Byte value for Start of Text (STX) in protocol.
    ENDOFTEXT: Byte value for End of Text (ETX) in protocol.
    CONF_CONNECTION_TYPE: Configuration key for connection type.
    CONNECTION_USB: Value representing USB connection type.
    CONNECTION_IP: Value representing IP connection type.
    DEFAULT_BAUDRATE: Default baud rate for serial communication.
    DEFAULT_PORT: Default port for IP connection.
    DEFAULT_UPDATE_INTERVAL: Default update interval in seconds.
    DEFAULT_WRITE_INTERVAL: Default update interval for write entities in seconds.
"""

DOMAIN = "thz"
SERIAL_PORT = "/dev/ttyUSB0"
TIMEOUT = 1
DATALINKESCAPE = b"\x10"  # Data Link Escape
STARTOFTEXT = b"\x02"  # Start of Text
NAK = b"\x15"  # Negative acknowledge
ENDOFTEXT = b"\x03"  # End of Text
CONF_CONNECTION_TYPE = "connection_type"
CONNECTION_USB = "usb"
CONNECTION_IP = "ip"
DEFAULT_BAUDRATE = 115200
DEFAULT_PORT = 2323
DEFAULT_UPDATE_INTERVAL = 600  # in seconds
DEFAULT_WRITE_INTERVAL = 3600  # seconds; write entities (number/switch/select/time)

# Firmware profile override (config-flow "firmware_override" field).
# "auto" keeps whatever firmware string the device itself reports; any other
# value here is a FHEM-style profile key from register_map_manager's
# FIRMWARE_MAPS, forced regardless of what the device reports. Useful when
# auto-detection lands on an unlisted firmware string (e.g. an LWZ 403
# reporting "438" instead of "439"), or when a user wants a specific profile
# such as the technician variant independent of the raw detected value.
CONF_FIRMWARE_OVERRIDE = "firmware_override"
FIRMWARE_OVERRIDE_AUTO = "auto"
FIRMWARE_PROFILE_LABELS: dict[str, str] = {
    FIRMWARE_OVERRIDE_AUTO: "Auto-detect",
    "206": "2.06",
    "214": "2.14",
    "214j": "2.14j",
    "419": "4.19",
    "439": "4.39",
    "439technician": "4.39 Technician",
    "539": "5.39",
    "539technician": "5.39 Technician",
}

# Cooling hardware (reconfigure "cooling_hardware" field). "auto" lets
# THZDevice probe for active cooling on 5.x+ firmware; "present" and
# "absent" skip the probe and force the answer, for devices it misjudges.
CONF_COOLING_HARDWARE = "cooling_hardware"
COOLING_HARDWARE_AUTO = "auto"
COOLING_HARDWARE_PRESENT = "present"
COOLING_HARDWARE_ABSENT = "absent"
COOLING_HARDWARE_LABELS: dict[str, str] = {
    COOLING_HARDWARE_AUTO: "Auto-detect",
    COOLING_HARDWARE_PRESENT: "Present",
    COOLING_HARDWARE_ABSENT: "Absent",
}

# Unit of the pxxFB power readings (reconfigure "power_unit_qc" and
# "power_unit_pel" fields). "auto" detects it from the readings (see
# power_unit.py); "w" and "kw" force it, for devices the detection misjudges.
CONF_POWER_UNIT_QC = "power_unit_qc"
CONF_POWER_UNIT_PEL = "power_unit_pel"
POWER_UNIT_AUTO = "auto"
POWER_UNIT_W = "w"
POWER_UNIT_KW = "kw"
POWER_UNIT_LABELS: dict[str, str] = {
    POWER_UNIT_AUTO: "Auto-detect",
    POWER_UNIT_W: "W",
    POWER_UNIT_KW: "kW",
}
# Reconfigure field of each pxxFB power reading.
POWER_UNIT_OPTIONS: dict[str, str] = {
    "actualPower_Qc": CONF_POWER_UNIT_QC,
    "actualPower_Pel": CONF_POWER_UNIT_PEL,
}

# Entity ID naming style (config-flow "entity_id_style" field).
# "default" keeps this integration's own descriptive entity_id slugs
# (unchanged behaviour). "fhem" instead derives the entity_id from the RAW
# internal register-map/parameter name -- which, for the large majority of
# entries, IS already FHEM's own 00_THZ.pm field name or Stiebel Eltron's
# official parameter number (e.g. "dhwPump", "collectorTemp",
# "p01RoomTempDayHC1") since this integration was ported from those same
# tables -- run through a simple camelCase->snake_case slug (see
# entity_id_style.py). This is purely cosmetic: it only ever changes HA's
# *suggested* entity_id for a BRAND NEW entity (via _attr_suggested_object_id)
# and never touches unique_id or the displayed friendly name, so switching it
# does not rename or break any entity that already exists in the registry.
# Intended to make dashboards/automations ported from FHEM easier to read
# for FHEM users migrating to this integration.
CONF_ENTITY_ID_STYLE = "entity_id_style"
ENTITY_ID_STYLE_DEFAULT = "default"
ENTITY_ID_STYLE_FHEM = "fhem"
ENTITY_ID_STYLE_LABELS: dict[str, str] = {
    ENTITY_ID_STYLE_DEFAULT: "Default (descriptive)",
    ENTITY_ID_STYLE_FHEM: (
        "FHEM/technical (matches 00_THZ.pm field names & Stiebel parameter numbers)"
    ),
}

# Entity visibility tier (config-flow "entity_visibility" field).
# Controls how many entities are enabled-by-default at creation time, to
# avoid the tedium of enabling dozens of individually-disabled entities by
# hand. Three tiers, from fewest to most entities enabled:
#   "default"  - hides HC2 entities, schedule/program entities, and advanced
#                technical parameters (p13+, hysteresis, gradient, booster
#                timing, etc.) -- this integration's long-standing behaviour.
#   "extended" - enables everything EXCEPT schedule/program entities (there
#                are ~120+ of these per firmware, one per day-of-week/slot
#                combination, which is what makes them "lengthy").
#   "all"      - enables every entity, including schedules.
# Selectable at initial setup and, unlike entity_id_style/firmware_override,
# ALSO retroactively reconciles the entity registry when changed later via
# Reconfigure (see __init__.py's _async_apply_entity_visibility_tier) --
# entities the integration disabled for the old tier get re-enabled (or
# newly disabled) to match the new one. An entity a user has
# manually toggled by hand is left alone either way.
CONF_ENTITY_VISIBILITY = "entity_visibility"

# Options-flow setting: post the results of the raw register services
# (read_raw_register, scan_raw_registers) as persistent notifications. The
# services return their results either way; callers that use the response,
# such as dashboard cards, can turn the notifications off.
CONF_RAW_REGISTER_NOTIFICATIONS = "raw_register_notifications"
DEFAULT_RAW_REGISTER_NOTIFICATIONS = True
ENTITY_VISIBILITY_DEFAULT = "default"
ENTITY_VISIBILITY_EXTENDED = "extended"
ENTITY_VISIBILITY_ALL = "all"
ENTITY_VISIBILITY_LABELS: dict[str, str] = {
    ENTITY_VISIBILITY_DEFAULT: "Default (hide schedules and advanced parameters)",
    ENTITY_VISIBILITY_EXTENDED: "Extended (enable everything except schedules)",
    ENTITY_VISIBILITY_ALL: "All (enable all parameters)",
}

# Independent of the entity_visibility tier above: Heating Circuit 2 (HC2)
# entities are only relevant to installs with a second heating circuit, so
# they default to hidden regardless of tier, and are only shown when this
# is explicitly enabled.
CONF_ENABLE_HC2 = "enable_hc2"

# __init__.py's own bookkeeping in entry.data, recording the tier/HC2 state
# last applied to the entity registry. Not user-facing settings: a reload
# listener comparing entry.data for a reconfigure (e.g. advisor_coordinator.py)
# must ignore these, since applying them is part of every setup, not a
# reconfigure.
DATA_ENTITY_VISIBILITY_APPLIED = "_entity_visibility_applied"
DATA_ENTITY_HC2_APPLIED = "_entity_hc2_applied"

# Group entities into functional sub-devices (heating circuits, hot water,
# ventilation, compressor, solar, cooling) linked to the heat pump; see
# devices.py. Entries without the key keep the single device.
CONF_SPLIT_DEVICES = "split_devices"
DEFAULT_SPLIT_DEVICES_NEW_ENTRY = True

# The heat pump's device registry identifier ("ip-<host>" / "usb-<device>"
# of the connection the entry was created with). Stored once, so a changed
# host or serial device keeps the device, its sub-devices and the unique
# ids derived from it.
CONF_DEVICE_IDENTIFIER = "device_identifier"

# Write register offsets and lengths
# These values are used when reading/writing individual parameters
WRITE_REGISTER_OFFSET = 4  # Byte offset in response for parameter value
WRITE_REGISTER_LENGTH = 2  # Number of bytes for most write parameters

# Time conversion constants
TIME_VALUE_UNSET = 0x80  # Sentinel value (128) indicating "no time" is set

# Human-readable labels for register block names.
# Used as fallback labels in the config flow and for documentation purposes.
BLOCK_LABELS: dict[str, str] = {
    # All firmware versions
    "pxxFB": "Temperatures & Status",
    "pxxF2": "Heat Request & Operating Mode",
    "pxxF3": "DHW Status",
    "pxxF4": "Heating Circuit Status",
    "pxxF5": "Heating Circuit 2 Status",
    "pxxFC": "Date & Time",
    "pxxFD": "Firmware Date",
    "pxxFE": "Hardware/Software Version",
    "pxx0A0176": "Operating Status & Ventilation",
    # Firmware 2.06
    "pxx01": "Fan Stage Airflows",
    "pxx03": "Defrost & Booster Settings",
    "pxx04": "Defrost & Filter Thresholds",
    "pxx05": "Heating Curve Settings",
    "pxx06": "Hysteresis & Summer Mode",
    "pxx07": "DHW Settings",
    "pxx08": "Solar Settings",
    "pxx09": "Operating Hours",
    "pxx0A": "Pump Cycle Settings",
    "pxx0B": "Heating Circuit Schedule",
    "pxx0C": "DHW Schedule",
    "pxxD1": "Fault Log",
    "pxx0D": "Ventilation Schedule",
    "pxx0E": "Setback Settings",
    "pxx0F": "Absence Program",
    "pxx10": "Dry Heat Settings",
    "pxx16": "Solar Circuit",
    "pxx17": "Setpoint Temperatures",
    "pxxE8": "Fan Status & Air Flow",
    "pxxEE": "Operating Mode & Programs",
    "pxxF6": "Fan Stage & Error Log",
    # Firmware 4.39 energy sensors
    "pxx0A0924": "Boost DHW Total Energy",
    "pxx0A0928": "Boost HC Total Energy",
    "pxx0A03AE": "Heat Recovery Daily",
    "pxx0A03B0": "Heat Recovery Total",
    "pxx0A092A": "Heat DHW Daily",
    "pxx0A092C": "Heat DHW Total",
    "pxx0A092E": "Heat HC Daily",
    "pxx0A0930": "Heat HC Total",
    "pxx0A091A": "Electricity DHW Daily",
    "pxx0A091C": "Electricity DHW Total",
    "pxx0A091E": "Electricity HC Daily",
    "pxx0A0920": "Electricity HC Total",
    # Firmware 5.39
    "pxx0A033B": "Flow Rate",
    "pxx0A064F": "Humidity Masking Time",
    "pxx0A0650": "Humidity Threshold",
    "pxx0A069A": "Heating Relative Power",
    "pxx0A069B": "Compressor Relative Power",
    "pxx0A069C": "Compressor Speed (Unlimited)",
    "pxx0A069D": "Compressor Speed (Limited)",
    "pxx0A06A4": "Output Reduction",
    "pxx0A06A5": "Output Increase",
    "pxx0A09D1": "Humidity Protection",
    "pxx0A09D2": "Humidity Setpoint (Min)",
    "pxx0A09D3": "Humidity Setpoint (Max)",
    "pxx0A0648": "Cooling HC Total",
    "pxx0B0264": "Dew Point HC1",
    "pxx0C0264": "Dew Point HC2",
    "pxx0C0011": "Room temperature HC2",
}


# Write entity groups: maps a group identifier to a human-readable label.
# Entity keys are matched to groups using WRITE_GROUP_PATTERNS (case-insensitive
# substring matches).
WRITE_GROUP_LABELS: dict[str, str] = {
    "heating_hc1": "Heating Circuit 1",
    "heating_hc2": "Heating Circuit 2",
    "dhw": "Domestic Hot Water",
    "fan": "Fan / Ventilation",
    "solar": "Solar",
    "cooling": "Cooling",
    "programs": "Programs / Schedules",
    "clock": "Clock / Time",
    "advanced": "Advanced Parameters",
}

# Patterns to assign write entity keys to groups.
# Each entry is (group_id, list_of_prefixes_or_substrings).
# Keys are matched case-insensitively.  First match wins.
WRITE_GROUP_PATTERNS: list[tuple[str, list[str]]] = [
    ("programs", ["program"]),
    ("clock", ["pClock", "sTimedate", "pHolidayBegin", "pHolidayEnd"]),
    ("cooling", ["p75passive", "p99Cooling"]),
    ("solar", ["p80EnableSolar", "p83DHWsetSolar", "pSolar"]),
    ("heating_hc2", ["HC2"]),
    (
        "dhw",
        [
            "DHW",
            "p04DHW",
            "p05DHW",
            "p06DHW",
            "p11DHW",
            "p32Hyst",
            "p33Booster",
            "p34Booster",
            "p35Pasteuris",
            "p36DHW",
            "p89DHWeco",
            "p99DHW",
            "pDHW",
        ],
    ),
    ("fan", ["Fan", "p43Unsched", "p44Unsched", "p45Unsched", "p46Unsched", "pFan"]),
    (
        "heating_hc1",
        [
            "HC1",
            "p01Room",
            "p02Room",
            "p03Room",
            "p13Gradient",
            "p14LowEnd",
            "p15Room",
            "p19Flow",
            "pHeat",
        ],
    ),
    ("advanced", []),  # Catch-all for remaining entities
]


def get_write_group_for_key(key: str) -> str:
    """Determine which write group a write entity key belongs to.

    Args:
        key: The write entity key (e.g. "p01RoomTempDayHC1").

    Returns:
        The group identifier string.
    """
    for group_id, patterns in WRITE_GROUP_PATTERNS:
        for pattern in patterns:
            if pattern.lower() in key.lower():
                return group_id
    return "advanced"


# Ventilation settings that the p13+ rule would class as advanced, but that
# users set day-to-day: the run time of unscheduled ventilation per stage,
# its start, and the party fan stage (lower-case parameter names).
ALWAYS_SHOWN_PARAMETERS: frozenset[str] = frozenset(
    {
        "p43unschedvent3",
        "p44unschedvent2",
        "p45unschedvent1",
        "p46unschedvent0",
        "p99startunschedvent",
        "p99fanstageparty",
    }
)


def _classify_hidden_category(entity_name: str) -> str | None:
    """Classify entity_name into a hiding category, or None if never hidden.

    Three categories, matched in this order:
        "hc2" - Heating Circuit 2 entities, including HC2-specific schedule
            entities (e.g. "programHC2_Mo_0"). Checked before "schedule" so
            that HC2 program/time-plan entities are classified as "hc2", not
            "schedule" -- they are gated purely by the independent enable_hc2
            option, regardless of the entity_visibility tier, since most
            installs only have one heating circuit.
        "schedule" - remaining time plan/program entities (there are ~120+ of
            these per firmware -- one per day-of-week/time-slot combination
            -- which is what makes them "lengthy").
        "advanced" - advanced technical parameters (p13 and above, plus
            keyword-matched settings like hysteresis, gradient, booster
            timing, etc.) that most users don't need to see or adjust
            day-to-day.

    Args:
        entity_name: The name of the entity to classify.

    Returns:
        "hc2", "schedule", "advanced", or None if the entity is never hidden.
    """
    name_lower = entity_name.lower()

    # HC2-related entities, including HC2 schedules -- checked first so these
    # are gated purely by enable_hc2, independent of the entity_visibility
    # tier (see docstring above).
    if "hc2" in name_lower:
        return "hc2"

    # Time plan/program entities
    if "program" in name_lower:
        return "schedule"

    if name_lower in ALWAYS_SHOWN_PARAMETERS:
        return None

    # Advanced technical parameters: p13-p99 which are technical settings
    # that most users don't need to adjust
    if name_lower.startswith("p") and len(name_lower) > 2:
        # Check if it starts with p followed by digits
        # Extract all consecutive digits after 'p'
        digit_str = ""
        for char in name_lower[1:]:
            if char.isdigit():
                digit_str += char
            else:
                break

        if digit_str:
            param_num = int(digit_str)
            # p13 and above (gradient, hysteresis, etc.)
            if param_num >= 13:
                return "advanced"

    # Specific advanced/technical sensors not caught by the p13+ rule above
    advanced_keywords = [
        "gradient",
        "lowend",
        "roominfluence",
        "flowproportion",
        "hyst",  # Hysteresis settings
        "integral",
        "booster",
        "pasteurisation",
        "asymmetry",
        "vaporization",  # Solar collector stagnation delay
    ]

    for keyword in advanced_keywords:
        if keyword in name_lower:
            return "advanced"

    return None


def should_hide_entity_by_default(entity_name: str) -> bool:
    """Determine if an entity should be hidden under the "default" visibility tier.

    Kept for backward compatibility (equivalent to
    ``should_hide_entity(entity_name, ENTITY_VISIBILITY_DEFAULT)`` with
    ``enable_hc2=False``). Entities are hidden if they:
    - Are related to HC2 (heating circuit 2)
    - Are time plan/program schedules
    - Are advanced technical parameters that most users don't need

    Args:
        entity_name: The name of the entity to check.

    Returns:
        True if the entity should be hidden by default, False otherwise.
    """
    return _classify_hidden_category(entity_name) is not None


def should_hide_entity(
    entity_name: str,
    visibility: str = ENTITY_VISIBILITY_DEFAULT,
    enable_hc2: bool = False,
) -> bool:
    """Determine if an entity should be hidden given the current settings.

    Args:
        entity_name: The name of the entity to check.
        visibility: One of the ``ENTITY_VISIBILITY_*`` values. Any
            unrecognized value is treated as ``ENTITY_VISIBILITY_DEFAULT``.
            Governs the "schedule" and "advanced" categories only.
        enable_hc2: Independent of ``visibility`` -- whether Heating Circuit 2
            entities should be shown. Defaults to hidden (False), since most
            installs only have one heating circuit.

    Returns:
        True if the entity should be hidden under these settings, False
        otherwise.
    """
    category = _classify_hidden_category(entity_name)
    if category is None:
        return False
    if category == "hc2":
        return not enable_hc2
    if visibility == ENTITY_VISIBILITY_ALL:
        return False
    if visibility == ENTITY_VISIBILITY_EXTENDED:
        return category == "schedule"
    # "default" (or any unrecognized value) hides both remaining categories.
    return True
