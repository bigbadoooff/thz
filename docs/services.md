# Services

All services are under **Developer tools → Actions** with their fields.
With more than one heat pump, most services take the `entry_id` of the one
they act on.

| Service | Does | Details |
|---|---|---|
| `thz.refresh_block` | Re-reads one register block now | [below](#thzrefresh_block) |
| `thz.read_raw_register` | Reads a raw register and returns the hex dump | [Raw register](read-raw-register-service.md) |
| `thz.scan_raw_registers` | Reads many raw registers by pattern or range | [below](#raw-register-research) |
| `thz.watch_raw_registers_changes` | Watches raw registers for changes for a while | [below](#raw-register-research) |
| `thz.set_diverter_valve` | Moves the 3-way diverter valve by hand | [below](#thzset_diverter_valve) |
| `thz.clear_value` | Clears a time or schedule entity to "unset" | [below](#thzclear_value) |
| `thz.backup_parameters` | Saves every writable parameter to a file | [below](#parameter-backup) |
| `thz.restore_parameters` | Writes a saved backup back to the heat pump | [below](#parameter-backup) |
| `thz.list_parameter_backups` | Lists the saved backups | [below](#parameter-backup) |
| `thz.probe_fault_memory` | Reads the fault memory | [Fault memory](fault-memory.md) |
| `thz.acknowledge_faults` | Marks the stored faults as seen (Home Assistant only) | [Fault memory](fault-memory.md) |
| `thz.clear_fault_memory` | Clears the heat pump's fault memory | [Fault memory](fault-memory.md) |

## `thz.refresh_block`

Forces an immediate re-read of a block without waiting for the next poll
interval. Accepts any block name form (`"FB"`, `"pxxFB"`, `"0xFB"`).
Returns `{success, block}`.

```yaml
service: thz.refresh_block
data:
  block: "FB"
```

## Raw register research

`thz.read_raw_register` reads any raw register block and returns the hex
dump, for firmware research and debugging; it accepts the same block name
forms as `thz.refresh_block`. See
[read-raw-register-service.md](read-raw-register-service.md).

`thz.scan_raw_registers` reads several registers, by a 6-character pattern
with `X` wildcards (`"0A0XXX"` reads 0A0000 to 0A0FFF) or a start/end range,
and returns every register that answers. `thz.watch_raw_registers_changes`
first finds the registers that answer and then watches only those for value
changes for the given time.

## `thz.set_diverter_valve`

Manual control of the 3-way diverter valve motor. Both `heating` and `dhw`
directions are guarded by the `diverterValve` status bit in `pxxF2`, read
from the heat pump right before the move — the command is refused if the
heat pump is currently pressurising the opposite circuit, or if `pxxF2`
cannot be read. After 3 seconds the motor is automatically stopped and the
stop is verified by reading back both motor registers.

```yaml
service: thz.set_diverter_valve
data:
  position: "dhw"   # heating | dhw | off
```

⚠️ Only use this service if you have a manually-controlled 3-way valve and
understand the risk of incorrect actuation.

## `thz.clear_value`

Clears a time or schedule start/end entity back to the device's own "unset"
state, as clearing the slot at the heat pump's menu does. `time.set_value`
cannot do this, since it needs a real time.

## `thz.set_schedule_slot` and `thz.clear_schedule_slot`

A program slot's start and end share one register. `time.set_value` and
`thz.clear_value` change only the targeted half and keep the other as read
from the device. To create an unset slot that way, the first write would
leave a half-set slot (a time plus "unset"), and the heat pump can refuse
it: on an LWZ 403 SOL with firmware 4.39, writes into an unset slot were
rejected with "register cannot be written over this interface".

`thz.set_schedule_slot` writes both times in one device write, as FHEM's
"7prog" set does. Target the start or the end entity of the slot:

```yaml
action: thz.set_schedule_slot
target:
  entity_id: time.thz_192_0_2_10_hc1_program_monday_2_start
data:
  start: "13:00:00"
  end: "15:00:00"   # 00:00 is stored as 24:00, end of day
```

`thz.clear_schedule_slot` clears both times of the slot in one write.
Targeting a time that is not a schedule slot raises an error.

The individual weekday registers are the ones the firmware runs. The
Mo-Fr, Sa-So and Mo-So groups are entry shortcuts of the device's menu:
the menu copies them into the days, but a write over the interface does
not, so set the individual days.

## Parameter backup

- `thz.backup_parameters` saves the current value of every writable
  parameter (heating curves, schedules, hot water settings and the other
  number, switch, select and time registers) to a timestamped JSON file in
  `config/thz_backups/`, with an optional `label` in the file name. The
  folder is inside the Home Assistant config directory, so Home Assistant's
  own backups include it.
- `thz.list_parameter_backups` lists the backups, newest first, with their
  creation time and parameter count.
- `thz.restore_parameters` writes a backup back to the heat pump (the newest
  one if no `filename` is given). Each parameter is written with the
  current register map; parameters that no longer exist are skipped and
  reported. `dry_run` shows what would be written without writing, `only`
  restricts it to some parameters. A backup from another firmware is
  refused unless `allow_other_firmware` is on, since parameters of the same
  name can mean something else there.

See [automations.md](automations.md#weekly-parameter-backup) for a weekly
backup.
