"""The MQTT session must be clean, so commands sent while the Driver was away are never replayed."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from driver_autoterm.config import MqttConfig
from driver_autoterm.publisher import HEARTBEAT_S, Publisher

CONFIG = MqttConfig(
    host="localhost",
    port=1883,
    username=None,
    password=None,
    client_id="driver-autoterm",
    reconnect_min_delay=1.0,
    reconnect_max_delay=30.0,
)


def test_session_is_clean_so_the_broker_never_queues_commands_for_an_offline_driver():
    with patch("driver_autoterm.publisher.mqtt.Client") as client_cls:
        Publisher(CONFIG, info="{}")
    assert client_cls.call_args.kwargs["clean_session"] is True


def test_every_connect_resubscribes_since_a_clean_session_keeps_no_subscriptions():
    with patch("driver_autoterm.publisher.mqtt.Client"):
        publisher = Publisher(CONFIG, info="{}")
    publisher.subscribe("renewvan/entity/heater/air2d/set", lambda payload: None)

    reconnected = MagicMock()
    publisher._on_connect(reconnected, None, {}, 0)

    reconnected.subscribe.assert_called_once_with("renewvan/entity/heater/air2d/set", qos=1)


def test_an_unchanged_value_is_skipped_until_the_heartbeat_or_a_reconnect():
    with patch("driver_autoterm.publisher.mqtt.Client"):
        publisher = Publisher(CONFIG, info="{}")
    topic = "renewvan/entity/heater/air2d/status"
    with patch("driver_autoterm.publisher.time.monotonic", return_value=0.0):
        for value in ("1", "1", "1", "2"):
            publisher.publish(topic, value)
    with patch("driver_autoterm.publisher.time.monotonic", return_value=HEARTBEAT_S):
        publisher.publish(topic, "2")
        publisher._on_connect(MagicMock(), None, {}, 0)
        publisher.publish(topic, "2")

    sent = [c.kwargs["payload"] for c in publisher._client.publish.call_args_list]
    assert sent == ["1", "2", "2", "2"]
