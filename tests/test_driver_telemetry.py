import json
from pathlib import Path

import pytest

from driver_autoterm.protocol import MSG_INIT, MSG_SERIAL, MSG_SETTINGS, MSG_STATUS, MSG_VERSION

SCHEMA = Path(__file__).resolve().parents[2] / "hub" / "schema" / "heater.schema.json"


def test_connect_sync_order_is_init_then_settings_then_telemetry(make_rig):
    rig = make_rig()
    rig.poll()
    order = [m for m, _ in rig.heater.received]
    assert order[:5] == [MSG_INIT, MSG_SERIAL, MSG_VERSION, MSG_SETTINGS, MSG_STATUS]


def test_init_can_be_turned_off(make_rig):
    rig = make_rig(send_init=False)
    rig.poll()
    assert [m for m, _ in rig.heater.received][:2] == [MSG_SETTINGS, MSG_STATUS]


def test_publishes_identity_and_idle_telemetry(rig):
    assert rig.value("driver") == "autoterm"
    assert rig.value("name") == "Heater"
    assert rig.value("commands_enabled") is True
    assert rig.value("phase") == "off"
    assert rig.value("status_code") == "0.1"
    assert rig.value("error_code") == 0
    assert rig.value("internal_temperature_c") == 19
    assert rig.value("voltage_v") == 13.4
    assert rig.value("heater_temperature_c") == 21
    assert rig.value("external_temperature_c") is None  # 0x7F sentinel -> empty retained
    assert rig.value("ventilating") is None


def test_settings_come_from_the_heater_not_from_defaults(rig):
    assert (rig.value("mode"), rig.value("setpoint_c"), rig.value("power_level")) == (
        "power",
        16,
        8,
    )


def test_empty_name_is_not_published(make_rig):
    rig = make_rig(name="")
    assert "renewvan/entity/heater/air2d/name" not in rig.pub.retained


@pytest.mark.parametrize(
    "code,phase",
    [
        ((0, 1), "off"),
        ((0, 0), "off"),
        ((1, 0), "starting"),
        ((1, 1), "starting"),
        ((2, 0), "starting"),
        ((2, 1), "starting"),
        ((2, 2), "starting"),
        ((2, 6), "starting"),
        ((2, 3), "starting"),
        ((2, 4), "warming_up"),
        ((3, 0), "running"),
        ((3, 35), "running"),
        ((3, 4), "standby"),
        ((3, 5), "standby"),
        ((4, 0), "shutting_down"),
    ],
)
def test_phase_mapping(rig, code, phase):
    rig.set_status(*code)
    rig.poll()
    assert rig.value("phase") == phase
    assert rig.value("status_code") == f"{code[0]}.{code[1]}"
    assert rig.value("ventilating") == (True if code == (3, 35) else None)


def test_captured_cycle_never_publishes_off_between_start_and_shutdown(rig):
    seen = []
    for code in [
        (0, 1),
        (1, 0),
        (1, 1),
        (2, 0),
        (2, 1),
        (2, 2),
        (2, 6),
        (2, 3),
        (2, 4),
        (3, 0),
        (4, 0),
        (0, 1),
    ]:
        rig.set_status(*code)
        rig.poll()
        seen.append(rig.value("phase"))
    assert seen == ["off"] + ["starting"] * 7 + ["warming_up", "running", "shutting_down", "off"]


@pytest.mark.parametrize("code", [(9, 9), (4, 7), (2, 5), (3, 1)])
def test_unknown_code_has_empty_phase_raw_code_and_one_warning(rig, warnings, code):
    rig.set_status(*code)
    rig.poll(3)
    raw = f"{code[0]}.{code[1]}"
    assert rig.value("phase") is None and rig.value("status_code") == raw
    assert sum(raw in w for w in warnings()) == 1


def test_unknown_code_refuses_start_and_accepts_stop(rig):
    rig.set_status(9, 9)
    rig.poll()
    rig.command("set", True)
    rig.poll()
    assert rig.frames(0x01) == []
    rig.command("set", False)
    rig.poll()
    assert len(rig.frames(0x03)) >= 1


@pytest.mark.parametrize(
    "major,minor,phase", [(3, 0, "running"), (2, 4, "warming_up"), (0, 1, "off")]
)
def test_error_code_does_not_change_phase(rig, major, minor, phase):
    rig.set_status(major, minor, error=30)
    rig.poll()
    assert rig.value("phase") == phase and rig.value("error_code") == 30


def test_scaling(rig):
    h = rig.heater
    h.status, h.internal, h.external = [3, 0], 0xFB, 22  # internal -5 C
    h.heater_kelvin, h.fan_byte, h.pump_centihz, h.voltage_byte = 348, 70, 185, 132
    rig.poll()
    assert rig.value("internal_temperature_c") == -5
    assert rig.value("external_temperature_c") == 22
    assert rig.value("heater_temperature_c") == 75
    assert rig.value("fan_rpm") == 4200
    assert rig.value("fuel_pump_hz") == 1.85
    assert rig.value("voltage_v") == 13.2


def test_heater_temperature_and_pump_are_16_bit(rig):
    # Above 238 C the old `byte 8 - 15` wrapped; above 2.55 Hz the old single pump byte did.
    rig.heater.status, rig.heater.heater_kelvin, rig.heater.pump_centihz = [3, 0], 0x01F5, 0x0140
    rig.poll()
    assert rig.value("heater_temperature_c") == 228
    assert rig.value("fuel_pump_hz") == 3.2


def test_heater_temperature_outside_the_schema_is_absent(rig):
    rig.heater.heater_kelvin = 0xFFFF
    rig.poll()
    assert rig.value("heater_temperature_c") is None


def test_ten_byte_status_publishes_air_4d_telemetry(make_rig):
    rig = make_rig()
    rig.heater.status_payload_len10 = True
    rig.poll()
    assert rig.value("phase") == "off" and rig.value("internal_temperature_c") == 19
    assert rig.value("heater_temperature_c") == 21
    assert rig.value("fan_rpm") is None and rig.value("fuel_pump_hz") is None


def test_ten_byte_status_refuses_ventilate(make_rig, warnings):
    rig = make_rig()
    rig.heater.status_payload_len10 = True
    rig.poll()
    rig.command("ventilating/set", True)
    rig.poll()
    assert rig.frames(0x23) == []
    assert any("fan-only frame is not known" in w for w in warnings())


def test_heater_firmware_is_logged_once(make_rig, caplog):
    import logging

    caplog.set_level(logging.INFO)
    rig = make_rig(send_init=False)
    rig.poll(3)
    lines = [r.getMessage() for r in caplog.records if "Heater firmware" in r.getMessage()]
    assert lines == ["Heater firmware 2.1.3.4 (black box 3); 19 status frame (AIR 2D family)"]
    assert len(rig.frames(0x06)) == 1


@pytest.mark.parametrize(
    "error,name",
    [
        (0, None),
        (13, "No ignition after two start attempts"),
        (30, "No connection to the control panel"),
        (99, None),
    ],
)
def test_error_name(rig, error, name):
    rig.set_status(0, 1, error=error)
    rig.poll()
    assert rig.value("error_code") == error and rig.value("error_name") == name


@pytest.mark.parametrize(
    "state,phase", [(8, "running"), (6, "standby"), (5, "shutting_down"), (0, None)]
)
def test_unknown_code_shows_the_state_byte_phase_but_keeps_commands_gated(rig, state, phase):
    rig.set_status(3, 9)
    rig.heater.state_byte = state
    rig.poll()
    assert rig.value("phase") == phase and rig.value("status_code") == "3.9"
    rig.command("set", True)
    rig.poll()
    assert rig.frames(0x01) == []


def test_live_fields_cleared_after_stale_after_s(rig):
    rig.heater.silent = True
    rig.poll(4)
    assert rig.value("phase") == "off"  # still within 5 s of the last good status
    rig.poll(2)
    for name in ("phase", "status_code", "voltage_v", "mode", "setpoint_c"):
        assert rig.value(name) is None
    assert rig.value("commands_enabled") is True  # identity survives


def test_recovers_and_resyncs_after_silence(rig):
    rig.heater.silent = True
    rig.poll(7)
    rig.heater.silent = False
    rig.heater.received.clear()
    rig.poll()
    assert [m for m, _ in rig.heater.received][:5] == [
        MSG_INIT,
        MSG_SERIAL,
        MSG_VERSION,
        MSG_SETTINGS,
        MSG_STATUS,
    ]
    assert rig.value("phase") == "off"


@pytest.mark.parametrize("code,wait_mode", [((3, 35), 0), ((3, 5), 1), ((3, 0), 2)])
def test_published_values_validate_against_the_hub_schema(rig, code, wait_mode):
    jsonschema = pytest.importorskip("jsonschema")
    if not SCHEMA.exists():
        pytest.skip("hub repo not checked out beside driver-autoterm")
    rig.heater.settings = bytes([1, 0, 1, 16, wait_mode, 8])
    rig.set_status(*code)
    rig.poll(5)
    entity = {
        n: rig.value(n)
        for n in (
            "driver",
            "name",
            "phase",
            "status_code",
            "error_code",
            "error_name",
            "internal_temperature_c",
            "heater_temperature_c",
            "external_temperature_c",
            "voltage_v",
            "fan_rpm",
            "fuel_pump_hz",
            "ventilating",
            "mode",
            "setpoint_c",
            "power_level",
            "thermostat",
            "commands_enabled",
        )
        if rig.value(n) is not None
    }
    jsonschema.validate(entity, json.loads(SCHEMA.read_text()))
