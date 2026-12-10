# driver-autoterm

Autoterm AIR 2D diesel heater driver for the Renewvan hub (serial UART to MQTT)

Native MQTT **Driver** for an Autoterm AIR 2D diesel heater. It reads the heater over a
9600 8N1 UART (`/dev/ttyAUTOTERM`), publishes the `heater` Entity
(`hub/schema/heater.schema.json`), and, only when `commands_enabled = true`, accepts seven command
topics under the safety rules of `hub/docs/adr/0021-writable-heater-and-its-command-safety-rules.md`.
There is no simulated backend; Demo mode covers the no-hardware case.

> **WARNING: `commands_enabled` is `false` by default for a reason.** The hub's broker accepts
> anonymous clients, so with commands on, anyone who can reach port 1883 can start and stop the
> heater. Keep the broker on the van's own network. A typo in the value stops the Driver at startup.

## Topics published

All under `renewvan/entity/heater/<id>/`, retained, JSON. Unknown is an empty retained payload.
The Driver's own `info` and `health` (`online`/`offline`, also the last will) are retained under
`renewvan/driver/autoterm/` (hub ADR 0039).

- Identity, once: `driver`, `name` (omitted when empty), `commands_enabled`.
- Live, every poll: `phase`, `status_code`, `error_code`, `error_name` (absent for 0 or a code not
  in the table, see below), `internal_temperature_c`, `heater_temperature_c` (bytes 7-8 in kelvin -
  273; absent outside -55..240), `external_temperature_c` (absent on the `0x7F` sentinel),
  `voltage_v`, `fan_rpm` (byte 12 x 60), `fuel_pump_hz` (bytes 13-14 / 100), `ventilating` (`true`
  only for status 3.35), and `mode`, `setpoint_c`, `power_level`, `thermostat` (read back from the
  heater, never cached).
- An unmapped status code publishes `phase` from the coarse state byte 9 (1 starting, 4 running,
  5 shutting down, 6 standby, 8 running), else no phase. It is display only: commands stay gated
  as for an unknown code.
- `error_name` follows the fault table Autoterm unified across Planar/AIR heaters in 2015 (Planar
  repair manual, Autoterm Test's AIR 2D profile): 13 no ignition, 15 low and 12 high voltage, 20 and
  30 no connection, 17 fuel pump, 27/28 fan, 33 locked, and the rest in `ERROR_NAMES`
  (`protocol.py`).
- `phase` is `standby` for status 3.4 (burner off, purging) and 3.5 (waiting): the Thermostat
  pause, after which the heater re-ignites by itself. A stop goes 4.0 (`shutting_down`) then 0.x.
- `thermostat` is `true` for `wait_mode` 1, `false` for 2 and absent for any other value (0 on a
  heater where it was never set). `true` is the panel's Heat + ventilation (bench 2026-11-30): the
  burner pauses above the setpoint (`standby`) while the fan keeps blowing. While running in a temperature mode the heater rewrites
  `power_level` with the level it is burning at.
- `runtime_s` is not published: no verified source byte.
- After `stale_after_s` without a valid status, all live fields are cleared.

## Commands

Unretained, strict JSON, under `renewvan/entity/heater/<id>/`: `set` (`true` start / `false` stop),
`mode/set` (`"heater_temperature"`, `"external_temperature"`, `"power"`), `setpoint_c/set` (integer
1-30), `power_level/set` (integer 0-9), `thermostat/set` (`true`/`false`: `wait_mode` 1 or 2; Thermostat is
a temperature mode that stops the burner above the setpoint instead of only turning it down).
`ventilating/set` (`true` starts fan-only from off at the read power level, `false` stops) is
bench-verified (2026-11-30). `clear_error/set` (`true` only) is **refused** (one WARNING, no frame
sent) while `[device] clear_error_frame` is empty, the default. Set to a frame captured from the
panel (`docs/bench-clear-error.md`), it sends that frame only from `off` with a non-zero
`error_code`, is confirmed by `error_code` 0, is retried once, and if the heater leaves `off`
instead it logs one ERROR and never resends it; start, settings and ventilate frames are refused at
load. The `0x0D` unblock is never sent on its own. Every command, stop included, is also rejected
earlier (WARNING, no frame) when
`commands_enabled` is false or the state is stale or not yet synced; while a stop is being
retried, every command but a repeated stop is rejected (`a stop is in progress`), so a settings
write can never silently abandon a stop the heater ignored. At most one command sends a frame
per poll: a command that sent one defers the rest of the queue, in order, to the next poll,
which reads the heater's answer first — a duplicate delivery can never send a second frame; the
`3.35`/`3.4` phases are bench-verified (2026-11-30).
off: it flips the switch for this run only and republishes `commands_enabled`; a restart returns to
`config.ini`. A rejected or unconfirmed command is logged at WARNING with the command and phase; there is
no reply topic. Stop is retried at most 3 times, 3 polls apart, then one ERROR, and is never gated
by phase. Confirmation is the retained field changing (settings: the commanded field in the next `0x02`
read). Settings writes are accepted in every phase except `shutting_down` and while ventilating,
`standby` included. Ventilation
is confirmed only by status `3.35`: if the heater answers `0x23` with any other start, one ERROR is
logged and the frame is not sent again. The Driver never stops or re-commands the heater on its own,
including after a restart.

Start, ventilate and every settings write read `0x02` fresh first (a failed read rejects the command)
and send back the whole payload with only the commanded field changed, so the bytes the Driver does
not understand (`use_work_time`, `work_time`, `wait_mode`) keep what was picked on the panel.

## Installing

The stable `/dev/ttyAUTOTERM` udev symlink and `dialout` membership are set up by the hub
bootstrap; see the hub docs (udev section) rather than a hand-written rule here.

Copy `config.ini.example` to `config.ini`, set `[mqtt] host`, and decide on `commands_enabled`.

### Heater models

| Model | `baud_rate` | Status frame | State |
|---|---|---|---|
| AIR 2D / Planar 2D | 9600 (default) | 19 bytes | the heater this Driver is verified on |
| AIR 4D / Planar 44D | 2400 (third-party report) | 10 bytes | telemetry decoded, never run here |
| AIR 8D / 9D | unknown | unknown | no public capture found |
| Flow 5D / Binar 5S (liquid) | 2400 | 18 bytes | not supported: other fields and commands |

The frame family is told by the status length; the Driver logs it with the heater's firmware once
at startup (`Heater firmware 2.1.3.5 (black box 3); 19 status frame (AIR 2D family)`, read-only
`0x06`). On a 10-byte heater `fan_rpm` and `fuel_pump_hz` are absent and `ventilating/set` is
refused (its fan-only frame is reported with a different payload). Start and settings writes use
the AIR 2D frames; one report says an AIR 4D wants the start sent twice, which the Driver does not
do, so a single start that the heater ignores is retried once and then logged. Treat an AIR 4D as
read-mostly until someone runs it with a human at the heater.

### A second heater

Run a second Driver process with its own config: a distinct `[device] id`, `[mqtt] client_id` and
`serial_device`. Two heaters never share one process or one failure.

## Unverified assumptions

Verified on a real AIR 2D (2026-11-02): the `0x0F` status poll, the `0x02` settings read, and one
full start-run-stop cycle with single frames (status codes `0.1`-`2.6`, `3.0`, `4.0`; error 0
throughout). Init is not needed, so `send_init` defaults off.

Verified on the same heater (2026-11-13, human present): `mode` (codes 1, 3 and 4), `setpoint_c` and
`power_level` writes read back with the heater off, and a setpoint change while running. Thermostat
is `wait_mode` 1: with the setpoint below the room the burner stopped within seconds (3.4, then 3.5,
fan on, no fuel), and raising the setpoint re-ignited it (2.0 to 2.4) with no start command.
`wait_mode` 2 kept burning and turned the fuel down. The heater stores any byte value written (mode
9, `wait_mode` 7) and treats 0 as "keep", so a read-back alone proves nothing about a value. Polling
stopped for a few minutes while it ran: it shut itself down with error 30 (no link) and kept that
error after cooling to 0.1.

Verified on the same heater (2026-11-30, human present, `docs/bench-status-bytes.md`; raw log kept
out of git): a power-9 burn, a drop to power 1 while running, a stop from `3.0`, and a
`heater_temperature` run with `wait_mode` 3 and then 1, ending with a stop from `3.5`.

- `heater_temperature_c` (bytes 7-8 in kelvin) equals the internal sensor when cold, reached 161 C at
  power 9 and fell through the purge.
- Fuel pump: bytes 15-16 equalled 13-14 on every poll, ramps included; power 9 peaked at 1.5 Hz.
- Fan: byte 11 is commanded (it drops at once on a level change or a stop), byte 12 measured.
- Coarse state byte 9: 0 in 0.1, 1 in 1.0 and 2.0-2.4, 6 in 1.1 and 3.5, 4 in 3.0, 5 in 3.4 and 4.0.
- Byte 17 is the glow plug (about 58 while it heats in 2.x and again during the shutdown purge, 0
  otherwise).
- `wait_mode` 1 is the panel's **Heat + ventilation**: in 3.5 the fan kept blowing (about 2400 rpm,
  felt at the outlet). `wait_mode` 3 is not a fan-off pause: it kept burning at minimum (0.8 Hz,
  2700 rpm) for 8 minutes with the heater's sensor 3 C above the setpoint. No fan-off Thermostat byte
  is known. `thermostat` keeps its name (a contract change otherwise) and means "burner pauses at
  the target, fan keeps running".
- `power_level` and `wait_mode` writes take effect while running.
- Stop from `standby`: 3.5 went straight to 0.1 (no 4.0).
- A cold start (5 C) failed its first ignition (2.2, 2.6) and lit on the second (2.3), as designed.

Verified on the same heater (2026-11-30, second session, human present):

- `ventilating/set`: the `0x23` frame went to 3.35 (byte 9 = 8), fan about 3000 rpm, no fuel pump or
  glow plug, cold air at the outlet; `false` went straight back to 0.1. While fan-only runs the
  heater reports its work-time bytes as `ff ff` and puts the stored `01 00` back by itself after.
- Early stop: a stop during 2.2, with the pump running, went to the 4.0 purge and 0.1 in 80 s.
- Regulation on the external probe: External mode, setpoint 20, probe at 8 C ran at full power; the
  probe warmed by hand to about 30 C paused it (3.4) at once.
- Stop from 3.4: switched to the 4.0 purge, then 0.1, error 0.
- Setpoint bounds: the heater stores 1 and 30; the Driver refuses 0 and 31 before sending.
- Error 30 on purpose: running, unpolled from the Driver, it shut itself down within about 8 minutes
  (0.1, error 30, status byte 10 = 8). A 12 V power cycle cleared it.

Still unverified; each is blocked or refused until a human-present bench check:

- the `0x0D` unblock (never sent on its own) and the `clear_error` frame (refused until
  `clear_error_frame` is set from a capture; procedure in `docs/bench-clear-error.md`). A remote
  `0x03` stop from `off` does not clear error 30 (2026-11-13);
- what a rejected frame looks like (none seen; the heater has no NACK);
- error byte versus displayed code (`0x1E` = 30 is High confidence from the manual, wire equals
  display is Medium; the vendor table names 20 and 30 both "no connection");
- which pump pair is commanded and which measured (equal in every poll seen), and the pump above
  2.56 Hz (not reached at power 9);
- whether any `wait_mode` is the Comfort Control's fan-off Thermostat ("shuts off the combustion
  process and ventilation", §3.3): 1 keeps the fan on, 2 and 3 keep burning (above). A longer
  `wait_mode` 3 run, or the PU-27's settings bytes (`docs/bench-pu27-settings.md`), may still find it.

## Finding the bytes of other modes

Heat + ventilation is `wait_mode` 1, offered as `thermostat` true. `wait_mode` 2 and 3 both keep
burning at the setpoint; a fan-off Thermostat byte is not known (see Unverified assumptions). Mode 2
(panel sensor) is stored but not exposed: it needs the panel's sensor.

The settings (`0x02`) are re-read every 5 polls, so a change made on the panel is published within
about 5 s. The reply is logged raw: `Heater settings changed: <old> -> <new>` at INFO whenever it
differs from the last read, and every payload at DEBUG (`-d`). Pick a mode on the panel with the
heater off and read the changed bytes, in the order `use_work_time, work_time, mode, setpoint,
wait_mode, power`. The driver only sends mode codes 1, 3 and 4.

A frame the panel sends (not a settings change) is seen with the read-only sniffer, run with the
Driver stopped: `python -m driver_autoterm.sniff --seconds 120`. It never writes, prints each frame
with the clock time, marks every frame that is not a routine poll, and ends with a count per
distinct frame. `docs/bench-clear-error.md` uses it to capture the panel clearing a fault.
The step-by-step session for the PU-27 panel (its Ventilation toggle, its By T modes and its run
time) is [`docs/bench-pu27-settings.md`](docs/bench-pu27-settings.md). The panel and the adapter are
never connected at the same time, and the panel is swapped only with the heater off.

## Development

```bash
git clone git@github.com:renewvan/driver-autoterm.git
cd driver-autoterm
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-test.txt
```

Keep conversion/decision logic in pure functions tested against fixture
values — no MQTT broker or real hardware required for any of it. Before
opening a PR: `pytest tests/ -v` must pass (same command CI runs), and any
change to a published field needs a matching
`hub/schema/heater.schema.json` update in a `hub` PR (per
`hub/docs/adr/0001-compose-services-via-pinned-images-not-git-submodules.md`,
the two repos are never coupled at build time, only at the schema-version
level).

## Configuration

`config.default.ini` ships every key with a default. Copy
`config.ini.example` to `config.ini` (gitignored) and override only what
differs.

## Running

```bash
pip install -r requirements.txt
python -m driver_autoterm.main --config config.ini
```

Install `driver_autoterm/systemd/driver-autoterm.service` to run at boot
(`Restart=on-failure`).

## Testing

```bash
pip install -r requirements.txt -r requirements-test.txt
pytest tests/ -v
```

## Releasing

Tagging a GitHub release builds and publishes
`ghcr.io/<owner>/driver-autoterm:<tag>`, which `hub`'s deployment compose file pins
by tag (never builds from source — see
`hub/docs/adr/0001-compose-services-via-pinned-images-not-git-submodules.md`).
