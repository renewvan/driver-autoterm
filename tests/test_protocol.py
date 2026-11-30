from driver_autoterm.protocol import (
    FrameParser,
    build_frame,
    crc16_modbus,
    parse_status,
    parse_version,
)

# F1: a CRC-valid AIR 2D status frame for 3.35 (fan only); 3.35 is not yet bench-verified.
F1 = bytes.fromhex("aa0413000f0323001c7f0084012d08004646000000000062f369")
# F7: the stop request this Driver sends (0x03, empty payload), CRC-valid.
F7_STOP = bytes.fromhex("aa030000035d7c")
# F12: an AIR 4D 10-byte status (third-party layout): bytes 0-9 of the 2D frame, no fan or pump.
F12 = bytes.fromhex("aa040a000f00011e187f007c0142003421")


def test_builds_documented_request_frames():
    assert build_frame(0x03) == F7_STOP
    assert build_frame(0x23, bytes.fromhex("ffff08ff")) == bytes.fromhex("aa03040023ffff08ffe10b")


def test_crc_matches_real_capture():
    assert crc16_modbus(F1[:-2]).to_bytes(2, "big") == F1[-2:]


def test_parser_reassembles_split_reads_and_resyncs_after_garbage():
    parser = FrameParser()
    out = parser.feed(b"\x00\x13" + F1[:7]) + parser.feed(F1[7:15]) + parser.feed(F1[15:])
    assert len(out) == 1 and out[0].msg == 0x0F
    status = parse_status(out[0].payload)
    assert (status.status_code, status.voltage_v, status.fan_rpm) == ("3.35", 13.2, 4200)
    # Bytes 7-8 in kelvin: 0x012D = 301 K = 28 C, beside an internal 28 C on this cold heater.
    assert status.heater_temperature_c == 28 and status.external_temperature_c is None
    assert status.state == 8  # the coarse "cold ventilation" byte beside 3.35


def test_four_d_ten_byte_status_is_parsed_without_fan_or_pump():
    frames = FrameParser().feed(F12)
    status = parse_status(frames[0].payload)
    assert (status.status_code, status.error_code, status.internal_temperature_c) == ("0.1", 30, 24)
    assert status.voltage_v == 12.4 and status.heater_temperature_c == 49
    assert status.fan_rpm is None and status.fuel_pump_hz is None
    assert status.error_name == "No connection to the control panel"


def test_other_status_lengths_are_not_parsed():
    assert parse_status(bytes(18)) is None and parse_status(bytes(20)) is None


def test_version_reply_from_our_heater():
    assert parse_version(bytes.fromhex("0201030503")) == "2.1.3.5 (black box 3)"
    assert parse_version(b"\x02") is None
