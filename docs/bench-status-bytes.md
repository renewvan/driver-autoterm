# Bench: raw status bytes during a burn, and `wait_mode` 3

Goal: settle what the 2026-11 third-party evidence changed but no one has seen on our heater:

1. `heater_temperature_c` from bytes 7-8 in kelvin (was `byte 8 - 15`) while burning;
2. `fuel_pump_hz` from bytes 13-14: which of 13-14 and 15-16 is commanded and which measured, and
   whether either passes 2.55 Hz at power 9;
3. the coarse state byte 9 in every phase (node-red-contrib-autoterm: 0 off, 1 starting, 4 running,
   5 shutting down, 6 thermostat standby, 8 cold ventilation);
4. whether `wait_mode` 3 is the panel's Thermostat (burner **and fan** stop at the target) while
   `wait_mode` 1 is Heat + ventilation (fan keeps blowing in 3.5).

**Someone stays at the heater for the whole session.** The dashboard's Stop is the abort. Cut the
heater's 12 V only when it is off (`0.1`), never while running or purging. After a stop wait 5-10 s
before the next start; after two failed starts in a row, stop for the day.

```bash
COMPOSE='docker compose -f /opt/renewvan/hub/docker-compose.yml --profile autoterm'
```

## Running the branch's Driver with debug logging

The deployed image does not log raw status bytes. Run this checkout's Driver in place of it, in the
same container setup (same device, broker account and `config.ini`), with `-d`. Every poll then logs
`status <19 bytes>` and every settings read `Settings (0x02) payload: <6 bytes>`. The dashboard keeps
working: it talks to whatever Driver publishes `renewvan/entity/heater/air2d`.

```bash
# from the driver-autoterm checkout; manifest.json must sit beside the module, as in the image
rsync -a --delete driver_autoterm/ renewvan:/tmp/driver_autoterm-bench/
scp manifest.json renewvan:/tmp/driver_autoterm-bench/manifest.json
ssh renewvan "$COMPOSE stop driver-autoterm"
ssh -t renewvan "$COMPOSE run --rm --no-deps \
  -v /tmp/driver_autoterm-bench:/app/driver_autoterm:ro \
  driver-autoterm --config /app/config.ini -d" | tee "status-bytes-$(date +%Y%m%d-%H%M).log"
```

Turn commands on from the dashboard's switch (it lasts until this Driver stops). Ctrl-C ends the
Driver; **stop the heater from the dashboard first**. Afterwards, put the deployed one back:

```bash
ssh renewvan "$COMPOSE start driver-autoterm"
```

## E1: idle baseline (heater off, `0.1`)

Let it log for 30 s. Expected: byte 9 = `00`; bytes 7-8 give a kelvin value within a few degrees of
`internal_temperature_c` (as in the 2026-11-30 read: `01 19` = 281 K = 8 C beside internal 8 C).

## E2: power 9 burn (pump rate high)

1. `mode` = `power`, `power_level` = 9, start.
2. Note the time of each phase change in the log. Stay at least 5 minutes in `3.0`.
3. Write down from the log, in `3.0`: bytes 7-8, 9, 11, 12, 13-14, 15-16.

Expected: bytes 7-8 rise to a burner temperature (above 100 C means the kelvin reading is right);
13-14 and/or 15-16 above `01 00` (2.56 Hz), which the old single-byte decode would have wrapped.

## E3: power 1 (pump rate low), then stop

1. `power_level` = 1 while running; wait 2 minutes; note the same bytes.
2. Stop. Log until `0.1`, noting byte 9 in `4.0`.

Commanded versus measured: the commanded pair should change in the poll of the level change, the
measured one follow it over a few seconds (and the fan bytes 11 and 12 the same way).

## E4: `wait_mode` 3

With the heater **off** (`0.1`), the Driver above running, and no other write pending:

1. From the dashboard pick Temperature mode (`heater_temperature`) and a setpoint a few degrees
   **below** the room.
2. Stop the bench Driver (Ctrl-C) and write `wait_mode` 3 with a read-modify-write of `0x02`:

   ```bash
   ssh renewvan "$COMPOSE run --rm --no-deps -T --entrypoint python driver-autoterm -" <<'EOF'
   from driver_autoterm.link import HeaterLink, open_serial
   from driver_autoterm.protocol import MSG_SETTINGS
   link = HeaterLink(open_serial("/dev/ttyAUTOTERM"), 1.0)
   before = link.transact(MSG_SETTINGS).payload
   after = bytes(before[:4]) + bytes([3]) + bytes(before[5:])
   print("before", before.hex(" "))
   link.transact(MSG_SETTINGS, after)
   print("after ", link.transact(MSG_SETTINGS).payload.hex(" "))
   EOF
   ```

   `after` must show `03` in the fifth byte and every other byte as `before`. If not, stop here.
3. Start the bench Driver again (it publishes `thermostat` empty for `wait_mode` 3; expected), then
   start the heater from the dashboard.
4. When it reaches the setpoint (3.4, then 3.5): **is air still blowing out of the outlet?** Note
   `fan_rpm`, byte 9 and the time.
5. Raise the setpoint above the room: does it re-ignite (`2.x`) without a start command?
6. Stop. Then put `wait_mode` back to what `before` showed (same snippet, `bytes([<old>])`), or pick
   Thermostat on or off from the dashboard (writes 1 or 2).

## Record

| Run | Status | Bytes 7-8 (C) | 9 | 11 / 12 | 13-14 | 15-16 | At the heater |
|---|---|---|---|---|---|---|---|
| E1 | 0.1 | | | | | | |
| E2 | 3.0 | | | | | | |
| E3 | 3.0 / 4.0 | | | | | | |
| E4 | 3.4 / 3.5 | | | | | | fan blowing? |

## What each result means

- Bytes 7-8 track the burner: keep the kelvin decode; move it out of the README's unverified list.
- Pump: the pair that steps with the command is commanded. If `fuel_pump_hz` (13-14) turns out to be
  the commanded one, decide in a hub PR whether the published value should be the measured pair.
- Byte 9: fill in the values seen per phase; the fallback in `COARSE_PHASES` keeps only those seen.
- `wait_mode` 3 stops the fan in 3.5 and 1 does not: 1 is Heat + ventilation and 3 is Thermostat.
  Renaming `thermostat` (or adding a value for 3) changes the hub contract: open a hub ADR first.

## Results, 2026-11-30 (AIR 2D, firmware 2.1.3.5)

| Run | Status | Bytes 7-8 (C) | 9 | 11 / 12 (rpm) | 13-14 | 15-16 | At the heater |
|---|---|---|---|---|---|---|---|
| E1 | 0.1 | 8 (internal 8) | 0 | 0 / 0 | 0 | 0 | |
| E2 | 1.0, 1.1, 2.0-2.4 | 5 to 143 | 1 (6 in 1.1) | 600-4200 | up to 1.5 Hz | = 13-14 | first ignition failed (2.6), second lit |
| E2 | 3.0, power 9 | 144 to 161 | 4 | 4200 / 4200 | 1.5 Hz | = 13-14 | |
| E3 | 3.0, power 1 | 160 | 4 | 11 leads, 12 follows | ramped down | = 13-14 | |
| E3 | 4.0 | 160 to 44 | 5 | 4200 | 0 | 0 | byte 17 (glow plug) about 60 for 1 min |
| E4 | `wait_mode` 3, 3.0 | 137 to 134 | 4 | 2700 at minimum | 0.8 Hz | = 13-14 | no pause in 8 min, 3 C above setpoint |
| E4 | `wait_mode` 1, 3.4 / 3.5 | 60 to 9 | 5 / 6 | 3000 / 2400 | 0 | 0 | **air blowing at the outlet** |
| E4 | stop from 3.5 | 9 | 0 | 0 / 2220 (spinning down) | 0 | 0 | straight to 0.1 |

Conclusions: the kelvin decode is right; 15-16 duplicates 13-14 at least up to 1.5 Hz; fan byte 11 is
commanded and 12 measured; `wait_mode` 1 is Heat + ventilation and 3 is not a fan-off Thermostat on
this firmware. The settings were put back to the session's start (`01 00 03 0a 01 02`).
