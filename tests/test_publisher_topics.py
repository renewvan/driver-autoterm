"""Topics by kind (hub ADR 0039): Driver info/health under renewvan/driver/autoterm/, the heater
and its Commands under renewvan/entity/heater/<id>/."""

from unittest.mock import patch

from driver_autoterm.publisher import HEALTH_TOPIC, INFO_TOPIC, Publisher
from tests.test_publisher import CONFIG


def test_driver_topics_use_driver_key():
    assert INFO_TOPIC == "renewvan/driver/autoterm/info"
    assert HEALTH_TOPIC == "renewvan/driver/autoterm/health"


def test_last_will_marks_the_driver_offline_on_the_new_health_topic():
    with patch("driver_autoterm.publisher.mqtt.Client") as client_cls:
        Publisher(CONFIG, info="{}")
    client_cls.return_value.will_set.assert_called_once_with(
        "renewvan/driver/autoterm/health", payload="offline", qos=1, retain=True
    )


def test_state_and_commands_live_under_entity_heater(rig):
    assert rig.pub.retained["renewvan/entity/heater/air2d/driver"] == '"autoterm"'
    assert "renewvan/entity/heater/air2d/phase" in rig.pub.retained
    assert all(t.startswith("renewvan/entity/heater/air2d/") for t in rig.pub.retained)
    assert rig.pub.subscriptions, "commands_enabled rig subscribes its Commands"
    assert all(
        t.startswith("renewvan/entity/heater/air2d/") and t.endswith("/set")
        for t in rig.pub.subscriptions
    )
    assert not any(t.startswith("renewvan/heater/") for t in rig.pub.subscriptions)
