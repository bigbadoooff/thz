# Use cases and example automations

The examples use entity IDs as a new installation without an alias creates
them (`THZ 192.0.2.10` becomes `thz_192_0_2_10`). Look up your own IDs under
**Settings → Devices & Services → THZ** and replace them.

## Use cases

- **Monitoring.** Temperatures, operating states, runtime hours and (on
  4.39/5.39) energy values and COP sensors, for the energy dashboard or
  long-term statistics.
- **Fault alerts.** Get a notification as soon as the heat pump stores a new
  fault, instead of noticing it at the control panel days later.
- **Filter reminders.** Get told when the ventilation filters are due.
- **Hot water from surplus power.** Raise the hot water setpoint while a PV
  system exports power, and lower it again afterwards.
- **Ventilation on demand.** Start unscheduled ventilation at a high stage
  when the humidity in the bathroom rises (4.x/5.x).
- **Party.** Keep the house in day mode and the ventilation at the party
  stage for a few hours (4.x/5.x/7.x), since the heat pump's own party
  program can only be set at its display.
- **Keeping settings safe.** Back up all parameters before a service visit
  or a firmware update, and restore them afterwards.

## New fault: send a notification

The **Fault** event entity fires once for every record that appears in the
fault memory (firmware 4.x/5.x, `pxxD1` polled).

```yaml
automation:
  - alias: "Heat pump: new fault"
    triggers:
      - trigger: state
        entity_id: event.thz_192_0_2_10_fault
        not_from: unavailable
    conditions:
      - condition: state
        entity_id: event.thz_192_0_2_10_fault
        attribute: event_type
        state: fault
    actions:
      - action: notify.notify
        data:
          title: "Heat pump fault {{ trigger.to_state.attributes.fault_code }}"
          message: >
            {{ trigger.to_state.attributes.description }}
            ({{ trigger.to_state.attributes.date }}
            {{ trigger.to_state.attributes.time }})
```

The fault sensors ("Fault status", "New faults") keep showing unacknowledged
faults until you call `thz.acknowledge_faults`, for example from a dashboard
button.

## Filter change: add a to-do item

The **Filter change** event entity fires when the heat pump starts asking
for a filter change (`pxx0A0176` polled).

```yaml
automation:
  - alias: "Heat pump: filter change due"
    triggers:
      - trigger: state
        entity_id: event.thz_192_0_2_10_filter_change
        not_from: unavailable
    actions:
      - action: todo.add_item
        target:
          entity_id: todo.shopping_list
        data:
          item: >
            Heat pump: {{ state_attr(trigger.entity_id, 'event_type')
            | replace('filter_both', 'change both filters')
            | replace('filter_up', 'change the upper filter')
            | replace('filter_down', 'change the lower filter') }}
```

## Hot water from PV surplus

Raise the hot water setpoint while the grid export is high, lower it again
when it drops. Setting a temperature writes the setpoint that is in effect
(day, or night during setback).

```yaml
automation:
  - alias: "Hot water: use PV surplus"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.grid_export_power
        above: 2000
        for: "00:10:00"
        id: surplus
      - trigger: numeric_state
        entity_id: sensor.grid_export_power
        below: 500
        for: "00:10:00"
        id: normal
    actions:
      - action: water_heater.set_temperature
        target:
          entity_id: water_heater.thz_192_0_2_10_hot_water
        data:
          temperature: "{{ 55 if trigger.id == 'surplus' else 48 }}"
```

## Ventilation boost when the bathroom is humid

On firmware 4.x/5.x the fan starts *unscheduled ventilation*: 100 % runs at
stage 3 for the time set in `p43UnschedVent3`, then the time program takes
over again. Nothing has to be switched back.

```yaml
automation:
  - alias: "Ventilation: boost after a shower"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.bathroom_humidity
        above: 75
    actions:
      - action: fan.set_percentage
        target:
          entity_id: fan.thz_192_0_2_10_ventilation
        data:
          percentage: 100
```

## Party: day mode and party ventilation for a few hours

The heat pump's party program (party time in the display menu) cannot be set
over the serial interface: the controller refuses the write. This replaces
it with two settings the integration can write on every 4.x, 5.x and 7.x
firmware, and on unknown firmware, which uses the 4.39 maps:

- **Ventilation:** unscheduled ventilation at the heat pump's own party fan
  stage (*Fan Stage Party*, `p99FanStageParty`), with its run time set to
  the party length. The heat pump returns to its time program by itself
  when the time is up, even if Home Assistant is not running then.
- **Heating and hot water:** the operating mode switches to *Day mode* for
  the party and back to the previous mode afterwards. A timer helper does
  the switch back, so a restart of Home Assistant during the party does not
  lose it.

Firmware 2.x has no unscheduled ventilation; there only the operating mode
part works.

The run times of unscheduled ventilation (*Unscheduled Ventilation 1* to
*3*) and *Fan Stage Party* are advanced parameters and disabled by default.
Set **Entity visibility** to *Extended* (Settings → Devices & Services →
THZ → Configure), or enable these entities one by one. Without *Fan Stage
Party* the script uses stage 3.

Create two helpers first (Settings → Devices & Services → Helpers, or YAML):

```yaml
timer:
  thz_party:
    name: "Heat pump party"
    restore: true

input_text:
  thz_party_previous_mode:
    name: "Heat pump mode before the party"
```

The script starts a party; `hours` can be up to 16 (the heat pump stores
the run time in minutes, up to 1000). Starting it again during a party
extends it from now.

```yaml
script:
  thz_party:
    alias: "Heat pump: start party"
    fields:
      hours:
        description: "Length of the party in hours"
        default: 4
        selector:
          number:
            min: 0.25
            max: 16
            step: 0.25
            unit_of_measurement: h
    variables:
      minutes: "{{ (hours * 60) | round(0) | int }}"
      stage: >
        {{ [[states('number.thz_192_0_2_10_fan_stage_party') | int(3), 1] | max, 3] | min }}
    sequence:
      # Remember the mode, unless a party already runs and set day mode.
      - if:
          - condition: state
            entity_id: timer.thz_party
            state: idle
        then:
          - action: input_text.set_value
            target:
              entity_id: input_text.thz_party_previous_mode
            data:
              value: "{{ states('select.thz_192_0_2_10_operating_mode') }}"
      # Run time of the party stage, then start the ventilation at it.
      - action: number.set_value
        target:
          entity_id: "number.thz_192_0_2_10_unscheduled_ventilation_{{ stage }}"
        data:
          value: "{{ minutes }}"
      - action: fan.set_percentage
        target:
          entity_id: fan.thz_192_0_2_10_ventilation
        data:
          # The fan rounds up: 33 % is stage 1, 66 % stage 2, 100 % stage 3.
          percentage: "{{ 100 if stage == 3 else stage * 33 }}"
      - action: select.select_option
        target:
          entity_id: select.thz_192_0_2_10_operating_mode
        data:
          option: daymode
      - action: timer.start
        target:
          entity_id: timer.thz_party
        data:
          duration: "{{ minutes * 60 }}"
```

The automation switches the mode back when the timer runs out or is
cancelled (`timer.cancel` ends the party early; the ventilation then runs
until its own time is up):

```yaml
automation:
  - alias: "Heat pump: end party"
    triggers:
      - trigger: event
        event_type: timer.finished
        event_data:
          entity_id: timer.thz_party
      - trigger: event
        event_type: timer.cancelled
        event_data:
          entity_id: timer.thz_party
    actions:
      - action: select.select_option
        target:
          entity_id: select.thz_192_0_2_10_operating_mode
        data:
          option: >
            {% set mode = states('input_text.thz_party_previous_mode') %}
            {{ mode if mode not in ['', 'unknown', 'unavailable', 'daymode']
               else 'automatic' }}
```

With the split into sub-devices on (the default for new installations), the
ventilation entities carry the sub-device in their IDs:
`fan.thz_192_0_2_10_ventilation_ventilation`,
`number.thz_192_0_2_10_ventilation_fan_stage_party` and
`number.thz_192_0_2_10_ventilation_unscheduled_ventilation_1` to `_3`.

## Weekly parameter backup

`thz.backup_parameters` writes all settings to a JSON file under
`<config>/thz_backups/`; `thz.restore_parameters` writes them back (try it
with `dry_run: true` first). A backup taken on another firmware (for example
before a firmware update) is only restored with `allow_other_firmware: true`,
because a parameter of the same name can have another range there.

```yaml
automation:
  - alias: "Heat pump: weekly backup"
    triggers:
      - trigger: time
        at: "03:30:00"
    conditions:
      - condition: time
        weekday: sun
    actions:
      - action: thz.backup_parameters
        data:
          label: weekly
```

## Show a setting right after changing it at the control panel

Settings are read once per write interval (1 hour by default). To see a
change made at the heat pump's control panel at once, refresh the entity:

```yaml
action: homeassistant.update_entity
target:
  entity_id: number.thz_192_0_2_10_dhw_temperature_day
```

For read-only values, `thz.refresh_block` re-reads a whole block, for
example `block: "FB"`.
