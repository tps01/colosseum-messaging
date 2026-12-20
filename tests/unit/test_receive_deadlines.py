"""Redis receive deadlines and simulated topic filters."""

from __future__ import annotations

import pytest
from colosseum_messaging.mqtt.client import MqttClientWrapper
from colosseum_messaging.redis.client import RedisClientWrapper
from colosseum_messaging.zmq.client import ZmqClientWrapper


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


class _PubSub:
    def __init__(self, clock: _Clock, messages: list[dict[str, object] | None]) -> None:
        self.clock = clock
        self.messages = list(messages)
        self.requested: list[float] = []

    def subscribe(self, _channel: str) -> None:
        return None

    def get_message(self, timeout: float) -> dict[str, object] | None:
        self.requested.append(timeout)
        if self.messages:
            item = self.messages.pop(0)
            if item is None:
                self.clock.now += timeout
            return item
        self.clock.now += timeout
        return None


def _redis(
    monkeypatch: pytest.MonkeyPatch,
    pubsub: _PubSub,
    *,
    subscribed: bool,
) -> RedisClientWrapper:
    monkeypatch.setattr("colosseum_messaging._receive.time.monotonic", pubsub.clock.monotonic)
    client = RedisClientWrapper.__new__(RedisClientWrapper)
    client._sim = False
    client._client = object()
    client._pubsub = pubsub if subscribed else None
    client._subscribed_channel = "events" if subscribed else None
    return client


def test_redis_receive_skips_subscription_acknowledgement(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    pubsub = _PubSub(
        clock,
        [{"type": "subscribe", "data": 1}, {"type": "message", "data": "ping"}],
    )

    class _Conn:
        def pubsub(self, *, ignore_subscribe_messages: bool = True) -> _PubSub:
            return pubsub

    monkeypatch.setattr("colosseum_messaging._receive.time.monotonic", clock.monotonic)
    client = RedisClientWrapper.__new__(RedisClientWrapper)
    client._sim = False
    client._client = _Conn()
    client._pubsub = None
    client._subscribed_channel = None
    message = client.receive("events", timeout=1.0)
    assert message == {"topic": "events", "payload": "ping"}
    assert pubsub.requested[0] == pytest.approx(1.0)


def test_redis_receive_empty_channel_uses_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    pubsub = _PubSub(clock, [])
    client = _redis(monkeypatch, pubsub, subscribed=True)
    with pytest.raises(TimeoutError, match="events"):
        client.receive("events", timeout=1.0)
    assert sum(pubsub.requested) == pytest.approx(1.0, abs=0.05)


def test_redis_receive_accepts_message_near_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()

    class _Late(_PubSub):
        def get_message(self, timeout: float) -> dict[str, object] | None:
            self.requested.append(timeout)
            if len(self.requested) == 1:
                self.clock.now += 0.85
                return None
            return {"type": "message", "data": "near"}

    pubsub = _Late(clock, [])
    client = _redis(monkeypatch, pubsub, subscribed=True)
    message = client.receive("events", timeout=1.0)
    assert message["payload"] == "near"
    assert pubsub.requested[0] == pytest.approx(1.0, abs=0.02)
    assert pubsub.requested[1] == pytest.approx(0.15, abs=0.02)


def test_redis_subscribe_failure_does_not_leave_stale_channel_cache() -> None:
    class _Pub:
        def __init__(self, fail_on: str | None = None) -> None:
            self.fail_on = fail_on
            self.subscribed: list[str] = []
            self.closed = False

        def subscribe(self, channel: str) -> None:
            if channel == self.fail_on:
                raise OSError("broker reset")
            self.subscribed.append(channel)

        def close(self) -> None:
            self.closed = True

    pubs = [_Pub(), _Pub(fail_on="new"), _Pub()]

    class _Conn:
        def pubsub(self, *, ignore_subscribe_messages: bool = True) -> _Pub:
            return pubs.pop(0)

    client = RedisClientWrapper.__new__(RedisClientWrapper)
    client._client = _Conn()
    client._pubsub = None
    client._subscribed_channel = None
    first = client._ensure_pubsub("old")
    with pytest.raises(OSError):
        client._ensure_pubsub("new")
    assert first.closed
    assert client._pubsub is None
    assert client._subscribed_channel is None
    restored = client._ensure_pubsub("old")
    assert restored.subscribed == ["old"]


def test_mqtt_sim_uses_configured_topic_when_override_is_omitted() -> None:
    client = MqttClientWrapper(
        {"host": "wanted.invalid", "port": 1883, "topic": "wanted/#", "driver": "sim"},
    )
    client.publish("unrelated/status", "nope")
    client.publish("wanted/status", "yes")
    message = client.receive(timeout=0.5)
    assert message == {"topic": "wanted/status", "payload": "yes"}


def test_mqtt_sim_times_out_when_nothing_matches_the_configured_topic() -> None:
    client = MqttClientWrapper(
        {"host": "empty.invalid", "port": 1883, "topic": "wanted/#", "driver": "sim"},
    )
    client.publish("unrelated/status", "nope")
    with pytest.raises(TimeoutError):
        client.receive(timeout=0.2)


def test_zmq_sim_skips_topics_outside_the_subscription() -> None:
    endpoint = "inproc://wanted-filter"
    pub = ZmqClientWrapper({"endpoint": endpoint, "socket": "pub", "driver": "sim"})
    sub = ZmqClientWrapper(
        {"endpoint": endpoint, "socket": "sub", "topic": "wanted", "driver": "sim"},
    )
    pub.send("nope", topic="unrelated")
    pub.send("yes", topic="wanted")
    assert sub.receive(timeout=0.5) == {"topic": "wanted", "payload": "yes"}


def test_zmq_sim_times_out_on_only_nonmatching_topics() -> None:
    endpoint = "inproc://wanted-empty"
    pub = ZmqClientWrapper({"endpoint": endpoint, "socket": "pub", "driver": "sim"})
    sub = ZmqClientWrapper(
        {"endpoint": endpoint, "socket": "sub", "topic": "wanted", "driver": "sim"},
    )
    pub.send("nope", topic="unrelated")
    with pytest.raises(TimeoutError):
        sub.receive(timeout=0.2)


def _mqtt_stub(paho) -> MqttClientWrapper:
    import queue

    client = MqttClientWrapper.__new__(MqttClientWrapper)
    client._sim = False
    client._topic = "old"
    client._mailbox_token = None
    client._client = paho  # type: ignore[assignment]
    client._incoming = queue.Queue()
    client._requested_topic = None
    client._subscribed_topic = None
    client._subscribe_generation = 0
    client._listen_pump = None  # type: ignore[assignment]
    client._send_pump = None  # type: ignore[assignment]
    return client


def test_mqtt_subscribe_failure_clears_cached_unsubscribed_topic() -> None:
    import paho.mqtt.client as mqtt

    class _FakePaho:
        def __init__(self, *, error_on: set[str] | None = None, raise_on: set[str] | None = None) -> None:
            self.calls: list[tuple[str, str]] = []
            self.error_on = error_on or set()
            self.raise_on = raise_on or set()

        def subscribe(self, topic: str) -> tuple[int, int]:
            self.calls.append(("subscribe", topic))
            if topic in self.raise_on:
                raise OSError("broker reset")
            rc = mqtt.MQTT_ERR_NO_CONN if topic in self.error_on else mqtt.MQTT_ERR_SUCCESS
            return (rc, len(self.calls))

        def unsubscribe(self, topic: str) -> tuple[int, int]:
            self.calls.append(("unsubscribe", topic))
            return (mqtt.MQTT_ERR_SUCCESS, len(self.calls))

    for mode in ("error_code", "exception"):
        paho = _FakePaho(
            error_on={"new"} if mode == "error_code" else None,
            raise_on={"new"} if mode == "exception" else None,
        )
        client = _mqtt_stub(paho)

        client._ensure_subscribed("old")
        assert client._subscribed_topic == "old"
        assert client._requested_topic == "old"

        with pytest.raises((RuntimeError, OSError)):
            client._ensure_subscribed("new")
        assert client._subscribed_topic is None

        client._incoming.put(("old", "ok"))
        assert client._receive(timeout=0.2, topic="old") == {"topic": "old", "payload": "ok"}
        assert paho.calls == [
            ("subscribe", "old"),
            ("unsubscribe", "old"),
            ("subscribe", "new"),
            ("subscribe", "old"),
        ]


def test_mqtt_clean_reconnect_restores_requested_subscription() -> None:
    import paho.mqtt.client as mqtt

    class _FakePaho:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []
            self.broker_subs: set[str] = set()

        def subscribe(self, topic: str) -> tuple[int, int]:
            self.calls.append(("subscribe", topic))
            self.broker_subs.add(topic)
            return (mqtt.MQTT_ERR_SUCCESS, len(self.calls))

        def unsubscribe(self, topic: str) -> tuple[int, int]:
            self.calls.append(("unsubscribe", topic))
            self.broker_subs.discard(topic)
            return (mqtt.MQTT_ERR_SUCCESS, len(self.calls))

    class _Flags:
        session_present = False

    paho = _FakePaho()
    client = _mqtt_stub(paho)
    client._ensure_subscribed("events/#")
    assert paho.broker_subs == {"events/#"}

    # Broker drops subscriptions on a clean reconnect while Colosseum still
    # remembers the requested filter.
    paho.broker_subs.clear()
    client._on_disconnect(paho, None, None, None, None)
    assert client._subscribed_topic is None
    assert client._requested_topic == "events/#"

    client._on_connect(paho, None, _Flags(), mqtt.MQTT_ERR_SUCCESS, None)
    assert client._subscribed_topic == "events/#"
    assert paho.broker_subs == {"events/#"}

    client._incoming.put(("events/1", "alive"))
    assert client._receive(timeout=0.2, topic="events/#") == {
        "topic": "events/1",
        "payload": "alive",
    }
    # Already restored; receive must not emit a second SUBSCRIBE.
    assert paho.calls == [("subscribe", "events/#"), ("subscribe", "events/#")]


def test_mqtt_reconnect_callback_yields_to_newer_topic_switch() -> None:
    import paho.mqtt.client as mqtt

    class _FakePaho:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []
            self.broker_subs: set[str] = set()
            self._on_subscribe = None

        def subscribe(self, topic: str) -> tuple[int, int]:
            self.calls.append(("subscribe", topic))
            self.broker_subs.add(topic)
            if self._on_subscribe is not None:
                self._on_subscribe(topic)
            return (mqtt.MQTT_ERR_SUCCESS, len(self.calls))

        def unsubscribe(self, topic: str) -> tuple[int, int]:
            self.calls.append(("unsubscribe", topic))
            self.broker_subs.discard(topic)
            return (mqtt.MQTT_ERR_SUCCESS, len(self.calls))

    class _Flags:
        session_present = False

    paho = _FakePaho()
    client = _mqtt_stub(paho)
    client._ensure_subscribed("old")

    def switch_during_resubscribe(topic: str) -> None:
        if topic == "old":
            client._ensure_subscribed("new")

    paho.broker_subs.clear()
    client._subscribed_topic = None
    paho._on_subscribe = switch_during_resubscribe
    client._on_connect(paho, None, _Flags(), mqtt.MQTT_ERR_SUCCESS, None)

    assert client._requested_topic == "new"
    assert client._subscribed_topic == "new"
    assert paho.broker_subs == {"new"}
    assert ("unsubscribe", "old") in paho.calls
