"""Autoterm 0xAA frame, CRC16-Modbus and payload codecs. Pure, no I/O.

Frame: AA <device> <payload_len> 00 <msg> <payload> <crc_hi> <crc_lo>, the CRC
covering everything before it. Requests use device 0x03, replies 0x04 (init and
unblock acks use 0x00).
"""

from __future__ import annotations

from dataclasses import dataclass

START = 0xAA
DEVICE_REQUEST = 0x03

MSG_START = 0x01
MSG_SETTINGS = 0x02
MSG_STOP = 0x03
MSG_SERIAL = 0x04
MSG_VERSION = 0x06
MSG_UNBLOCK = 0x0D
MSG_STATUS = 0x0F
MSG_INIT = 0x1C
MSG_VENTILATE = 0x23

# Status payload length tells the heater family apart. 19 bytes: AIR 2D / Planar 2D (this Driver's
# heater). 10 bytes: AIR 4D / Planar 44D, from third-party captures (PhilippF1992/ha-autoterm-usb,
# 2026-09) and never seen here; it carries bytes 0-9 of the 2D layout and no fan or pump fields.
STATUS_LEN = 19
STATUS_LEN_SHORT = 10
EXTERNAL_ABSENT = 0x7F
KELVIN_OFFSET = 273

# Status byte 9: a coarse state beside the major.minor code (node-red-contrib-autoterm's reading).
# Bench on our AIR 2D, 2026-11-30: 0 in 0.1; 1 in 1.0 and 2.0-2.4; 6 in 1.1 and 3.5; 4 in 3.0;
# 5 in 3.4 and 4.0 (both purges); 8 in our 3.35 capture. Used only to display the phase of a
# major.minor code the Driver has no entry for, never to gate a command. 0 (off) is deliberately
# absent: it is also the byte's value on any frame that leaves it unset, so it cannot vouch for an
# unknown code.
COARSE_PHASES = {
    1: "starting",
    4: "running",
    5: "shutting_down",
    6: "standby",
    8: "running",
}

# Fault names for the codes Autoterm unified across Planar/AIR heaters in 2015, worded after the
# Planar repair manual (as quoted by Autoterm France, 2026-10) and the Autoterm Test profile for the
# AIR 2D (PLANAR-2MK). Wire byte equals the displayed code (30 confirmed on our heater). A code not
# listed is published with no name, never a guessed one.
ERROR_NAMES = {
    1: "Heat exchanger overheated",
    2: "Control unit overheated",
    4: "Control unit temperature sensor faulty",
    5: "Temperature sensor or flame indicator faulty",
    6: "Control unit temperature sensor faulty",
    7: "Overheat sensor open circuit",
    8: "Flame went out during operation",
    9: "Glow plug faulty",
    10: "Fan does not reach its speed",
    12: "Supply voltage too high",
    13: "No ignition after two start attempts",
    15: "Supply voltage too low",
    16: "Not cooled down within the purge time",
    17: "Fuel pump faulty",
    20: "No connection to the control panel",
    27: "Fan does not turn",
    28: "Fan speed not regulated",
    29: "Flame went out too often",
    30: "No connection to the control panel",
    33: "Heater locked",
    78: "Flame went out during operation",
}

# Mode byte on the wire; controller_temperature (2) is never published or sent.
MODE_BY_CODE = {1: "heater_temperature", 3: "external_temperature", 4: "power"}
CODE_BY_MODE = {name: code for code, name in MODE_BY_CODE.items()}

# wait_mode byte (bench-verified on an AIR 2D, 2026-11-13 and 2026-11-30): 1 stops the burner above
# the setpoint (3.4 then 3.5) with the fan still blowing about 2400 rpm (felt at the outlet), and
# re-ignites when the temperature drops: the panel's Heat + ventilation, published as `thermostat`
# true for contract reasons. 2 keeps burning and turns the fuel down. 3 also kept burning at minimum
# (0.8 Hz, 2700 rpm) for 8 minutes 3 C above the setpoint, so it is not a fan-off pause. 0 is "keep
# the current value" on a write, like 0 in any byte.
WAIT_MODE_THERMOSTAT_ON = 0x01
WAIT_MODE_THERMOSTAT_OFF = 0x02


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


@dataclass(frozen=True)
class Frame:
    device: int
    msg: int
    payload: bytes = b""


def build_frame(msg: int, payload: bytes = b"", device: int = DEVICE_REQUEST) -> bytes:
    body = bytes([START, device, len(payload), 0x00, msg]) + payload
    crc = crc16_modbus(body)
    return body + bytes([crc >> 8, crc & 0xFF])


class FrameParser:
    """Reassembles frames from arbitrary chunks; on a bad frame drops one byte and rescans."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf.extend(data)
        frames: list[Frame] = []
        while True:
            start = self._buf.find(START)
            if start < 0:
                self._buf.clear()
                return frames
            del self._buf[:start]
            if len(self._buf) < 5:
                return frames
            total = self._buf[2] + 7
            if len(self._buf) < total:
                return frames
            raw = bytes(self._buf[:total])
            crc = crc16_modbus(raw[:-2])
            if self._buf[3] == 0x00 and raw[-2:] == bytes([crc >> 8, crc & 0xFF]):
                frames.append(Frame(device=raw[1], msg=raw[4], payload=raw[5:-2]))
                del self._buf[:total]
            else:
                del self._buf[:1]


@dataclass(frozen=True)
class Status:
    major: int
    minor: int
    error_code: int
    internal_temperature_c: int
    external_temperature_c: int | None
    voltage_v: float
    heater_temperature_c: int | None
    fan_rpm: int | None
    fuel_pump_hz: float | None
    state: int = 0  # status byte 9, see COARSE_PHASES

    @property
    def status_code(self) -> str:
        return f"{self.major}.{self.minor}"

    @property
    def error_name(self) -> str | None:
        return ERROR_NAMES.get(self.error_code)


def _signed(byte: int) -> int:
    return byte - 256 if byte > 127 else byte


def _u16(payload: bytes, at: int) -> int:
    return (payload[at] << 8) | payload[at + 1]


def _heater_temperature(payload: bytes) -> int | None:
    """Bytes 7-8: the heat exchanger sensor in kelvin, big-endian (the vendor's AIR 2D profile and
    two other decoders). Bench 2026-11-30: equal to the internal sensor when cold, 161 C at power 9,
    back down through the purge. The older `byte 8 - 15` wraps above about 238 C. Outside the
    schema's -55..240 it is a misread, published as absent."""
    celsius = _u16(payload, 7) - KELVIN_OFFSET
    return celsius if -55 <= celsius <= 240 else None


def parse_status(payload: bytes) -> Status | None:
    """Decode a 19-byte (AIR 2D) or 10-byte (AIR 4D, untested here) status; other lengths are None.

    The fuel pump is bytes 13-14, big-endian, in hundredths of a hertz: the vendor's AIR 2D
    profile reads it so (the old single byte 14 is its low byte, equal below 2.56 Hz). Bench
    2026-11-30: 15-16 equalled 13-14 on every poll, ramps included, and power 9 peaked at 1.5 Hz.
    Fan: byte 11 is commanded (drops at once on a change or stop), byte 12 measured (follows).
    """
    if len(payload) not in (STATUS_LEN, STATUS_LEN_SHORT):
        return None
    full = len(payload) == STATUS_LEN
    return Status(
        major=payload[0],
        minor=payload[1],
        error_code=payload[2],
        internal_temperature_c=_signed(payload[3]),
        external_temperature_c=(None if payload[4] == EXTERNAL_ABSENT else _signed(payload[4])),
        voltage_v=round(payload[6] / 10, 1),
        heater_temperature_c=_heater_temperature(payload),
        fan_rpm=payload[12] * 60 if full else None,
        fuel_pump_hz=round(_u16(payload, 13) / 100, 2) if full else None,
        state=payload[9],
    )


def parse_version(payload: bytes) -> str | None:
    """The 0x06 reply: four version bytes and the black-box version, "2.1.3.5 (black box 3)"."""
    if len(payload) != 5:
        return None
    return ".".join(str(b) for b in payload[:4]) + f" (black box {payload[4]})"


@dataclass(frozen=True)
class Settings:
    """The 6-byte 0x02 payload. Mode, setpoint, power level and `wait_mode` (the Thermostat switch)
    are understood; the work-time bytes are kept as read so a write never undoes what was picked on
    the panel. The heater stores any byte value it is sent, so a read-back proves only storage.
    Running in a temperature mode, it rewrites `power_level` with the level it burns at."""

    mode_code: int
    setpoint_c: int
    power_level: int
    use_work_time: int = 0x01
    work_time: int = 0x00
    wait_mode: int = 0x00

    @property
    def mode(self) -> str | None:
        return MODE_BY_CODE.get(self.mode_code)

    @property
    def thermostat(self) -> bool | None:
        """True for wait_mode 1, False for 2, None for anything else (0 is a never-set heater)."""
        return {WAIT_MODE_THERMOSTAT_ON: True, WAIT_MODE_THERMOSTAT_OFF: False}.get(self.wait_mode)


def parse_settings(payload: bytes) -> Settings | None:
    if len(payload) != 6:
        return None
    return Settings(
        mode_code=payload[2],
        setpoint_c=payload[3],
        power_level=payload[5],
        use_work_time=payload[0],
        work_time=payload[1],
        wait_mode=payload[4],
    )


def encode_settings(settings: Settings) -> bytes:
    """The payload as read back, with only mode, setpoint and power level changed by the caller."""
    return bytes(
        [
            settings.use_work_time,
            settings.work_time,
            settings.mode_code,
            settings.setpoint_c,
            settings.wait_mode,
            settings.power_level,
        ]
    )
