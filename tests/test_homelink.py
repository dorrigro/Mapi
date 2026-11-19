from __future__ import annotations

import socket
import struct
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.homelink import (  # noqa: E402
    CONNACK,
    CONNECT,
    PUBLISH,
    SUBACK,
    SUBSCRIBE,
    HueBridge,
    HueError,
    MqttLink,
    hue_state,
    packet,
    parse_publish,
    payload_state,
    publish_packet,
    read_packet,
    topic_matches,
)


class FakeBroker:
    """Broker mínimo: aceita um cliente, responde CONNECT/SUBSCRIBE e repassa PUBLISH aos assinantes."""

    def __init__(self, refuse_code: int = 0, echo: bool = False):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.port = self.server.getsockname()[1]
        self.refuse_code = refuse_code
        self.echo = echo  # imita um Tasmota: cmnd/x/POWER volta como stat/x/POWER
        self.received: list[tuple[str, bytes]] = []
        self.subscriptions: list[str] = []
        self.connect_body = b""
        self.subscribed = threading.Event()
        self.client: socket.socket | None = None
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        conn, _ = self.server.accept()
        self.client = conn
        try:
            while True:
                kind, flags, body = read_packet(conn)
                if kind == CONNECT:
                    self.connect_body = body
                    conn.sendall(packet(CONNACK, bytes([0, self.refuse_code])))
                elif kind == SUBSCRIBE:
                    pid = body[:2]
                    rest = body[2:]
                    while rest:
                        size = struct.unpack("!H", rest[:2])[0]
                        self.subscriptions.append(rest[2:2 + size].decode())
                        rest = rest[3 + size:]
                    conn.sendall(packet(SUBACK, pid + b"\x00"))
                    self.subscribed.set()
                elif kind == PUBLISH:
                    topic, payload = parse_publish(flags, body)
                    self.received.append((topic, payload))
                    if self.echo and topic.startswith("cmnd/"):
                        self.push("stat/" + topic[len("cmnd/"):], payload)
        except Exception:  # noqa: BLE001 — fim do teste fecha o socket
            pass

    def push(self, topic: str, payload: bytes) -> None:
        assert self.client is not None
        self.client.sendall(publish_packet(topic, payload))

    def close(self) -> None:
        if self.client:
            self.client.close()
        self.server.close()


class MqttProtocolTests(unittest.TestCase):
    def test_topic_filters(self):
        self.assertTrue(topic_matches("stat/+/POWER", "stat/sala/POWER"))
        self.assertTrue(topic_matches("zigbee2mqtt/#", "zigbee2mqtt/quarto/luz"))
        self.assertFalse(topic_matches("stat/+/POWER", "stat/sala/RESULT"))
        self.assertFalse(topic_matches("a/b", "a/b/c"))

    def test_publish_round_trip_keeps_long_payload(self):
        raw = publish_packet("casa/sala", b"x" * 300)
        left, right = socket.socketpair()
        left.sendall(raw)
        kind, flags, body = read_packet(right)
        left.close()
        right.close()
        self.assertEqual(kind, PUBLISH)
        self.assertEqual(parse_publish(flags, body), ("casa/sala", b"x" * 300))

    def test_payload_state_understands_tasmota_and_zigbee2mqtt(self):
        self.assertEqual(payload_state(b"ON"), "on")
        self.assertEqual(payload_state(b'{"POWER":"OFF"}'), "off")
        self.assertEqual(payload_state(b'{"state":"ON","brightness":120}'), "on")
        self.assertEqual(payload_state(b"ligado", on="ligado", off="desligado"), "on")
        self.assertIsNone(payload_state(b'{"temperature": 22}'))

    def test_link_connects_subscribes_publishes_and_receives(self):
        broker = FakeBroker()
        link = MqttLink("127.0.0.1", broker.port, username="casa", password="segredo", keepalive=5)
        got: list[tuple[str, bytes]] = []
        link.subscribe("stat/sala/POWER", lambda topic, payload: got.append((topic, payload)))
        link.start()
        try:
            self.assertTrue(link.wait_connected(5))
            self.assertTrue(broker.subscribed.wait(5))
            self.assertIn(b"casa", broker.connect_body)
            self.assertEqual(broker.subscriptions, ["stat/sala/POWER"])
            link.publish("cmnd/sala/POWER", "ON")
            broker.push("stat/sala/POWER", b"ON")
            for _ in range(100):
                if got and broker.received:
                    break
                threading.Event().wait(0.05)
            self.assertEqual(broker.received, [("cmnd/sala/POWER", b"ON")])
            self.assertEqual(got, [("stat/sala/POWER", b"ON")])
        finally:
            link.stop()
            broker.close()

    def test_refused_login_is_reported(self):
        broker = FakeBroker(refuse_code=4)
        link = MqttLink("127.0.0.1", broker.port)
        link.start()
        try:
            for _ in range(100):
                if link.last_error:
                    break
                threading.Event().wait(0.05)
            self.assertFalse(link.connected)
            self.assertIn("senha", link.last_error)
        finally:
            link.stop()
            broker.close()


class _Response:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class FakeHueClient:
    def __init__(self):
        self.pressed = False
        self.puts: list[tuple[str, dict]] = []

    def post(self, url, json=None):
        if not self.pressed:
            return _Response([{"error": {"type": 101, "description": "link button not pressed"}}])
        return _Response([{"success": {"username": "abc123"}}])

    def get(self, url):
        return _Response({
            "1": {"name": "Sala", "state": {"on": True, "bri": 254, "reachable": True}},
            "2": {"name": "Quarto", "state": {"on": False, "reachable": False}},
        })

    def put(self, url, json=None):
        self.puts.append((url, json))
        return _Response([{"success": {}}])


class HueTests(unittest.TestCase):
    def test_pair_needs_the_button_then_controls_lights(self):
        client = FakeHueClient()
        bridge = HueBridge("192.168.0.20", client=client)
        with self.assertRaises(HueError) as caught:
            bridge.pair()
        self.assertIn("botão", str(caught.exception))
        client.pressed = True
        self.assertEqual(bridge.pair(), "abc123")
        lights = bridge.lights()
        self.assertEqual(hue_state(lights["1"]), ("on", {"brightness_pct": 100}))
        self.assertEqual(hue_state(lights["2"])[0], "unavailable")
        bridge.set_light("1", True, 50)
        self.assertEqual(client.puts[-1], ("http://192.168.0.20/api/abc123/lights/1/state", {"on": True, "bri": 127}))


class CoreLinkTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        from mapi.homecore import HomeCore

        self.core = HomeCore(Path(tempfile.mkdtemp()) / "casa.db")

    def test_mqtt_device_state_comes_from_the_device(self):
        broker = FakeBroker(echo=True)
        link = MqttLink("127.0.0.1", broker.port, keepalive=5)
        self.core.attach_mqtt(link)
        link.start()
        try:
            self.assertTrue(link.wait_connected(5))
            state = self.core.add_entity("luz da sala", "light", "mqtt",
                                         {"command_topic": "cmnd/sala/POWER", "state_topic": "stat/sala/POWER"})
            self.assertEqual(state.state, "unknown")
            self.assertTrue(broker.subscribed.wait(5))
            self.core.call("light.turn_on", "light.sala", origin="teste")
            now = self.core.states["light.sala"]
            self.assertEqual(now.state, "on")
            self.assertFalse(now.attributes["assumed_state"])
            self.assertIn(("cmnd/sala/POWER", b"ON"), broker.received)
            broker.push("stat/sala/POWER", b"OFF")  # alguém apertou o interruptor
            for _ in range(100):
                if self.core.states["light.sala"].state == "off":
                    break
                threading.Event().wait(0.05)
            self.assertEqual(self.core.states["light.sala"].state, "off")
        finally:
            link.stop()
            broker.close()

    def test_mqtt_without_confirmation_reports_it(self):
        from mapi import homecore
        from mapi.homecore import HomeError

        broker = FakeBroker(echo=False)
        link = MqttLink("127.0.0.1", broker.port, keepalive=5)
        self.core.attach_mqtt(link)
        link.start()
        old = homecore.MQTT_CONFIRM_SECONDS
        homecore.MQTT_CONFIRM_SECONDS = 0.3
        try:
            self.assertTrue(link.wait_connected(5))
            plug = self.core.add_entity("tomada do escritório", "switch", "mqtt",
                                        {"command_topic": "cmnd/esc/POWER", "state_topic": "stat/esc/POWER"})
            with self.assertRaises(HomeError) as caught:
                self.core.call("switch.turn_on", plug.entity_id)
            self.assertIn("não confirmou", str(caught.exception))
        finally:
            homecore.MQTT_CONFIRM_SECONDS = old
            link.stop()
            broker.close()

    def test_mqtt_without_broker_is_a_clear_error(self):
        from mapi.homecore import HomeError

        fan = self.core.add_entity("ventilador", "fan", "mqtt", {"command_topic": "cmnd/vent/POWER"})
        with self.assertRaises(HomeError) as caught:
            self.core.call("fan.turn_on", fan.entity_id)
        self.assertIn("[home.mqtt]", str(caught.exception))

    def test_hue_import_and_control(self):
        client = FakeHueClient()
        self.core.attach_hue(HueBridge("192.168.0.20", "abc123", client=client))
        created = self.core.import_hue()
        names = sorted(state.name for state in created)
        self.assertEqual(names, ["luz Quarto", "luz Sala"])
        sala = next(state for state in created if state.name == "luz Sala")
        self.assertEqual(self.core.states[sala.entity_id].state, "on")
        quarto = next(state for state in created if state.name == "luz Quarto")
        self.assertEqual(self.core.states[quarto.entity_id].state, "unavailable")
        self.core.call("light.turn_off", sala.entity_id)
        self.assertEqual(client.puts[-1][1], {"on": False})
        self.assertEqual(sala.entity_id, "light.sala")
        self.assertEqual(self.core.find("luz da sala").entity_id, "light.sala")
        self.assertEqual(self.core.import_hue(), [])  # não duplica


class ToolPhraseTests(unittest.TestCase):
    def test_phrases_reach_the_new_tools(self):
        from mapi.nlu import NLU

        nlu = NLU()
        got = nlu.parse("adicione o aparelho luz da sala por mqtt no tópico cmnd/sala/POWER")
        self.assertEqual(got.intent, "home_add")
        self.assertEqual(got.args.get("command_topic"), "cmnd/sala/POWER")
        got = nlu.parse("conecte a ponte hue 192.168.0.20")
        self.assertEqual((got.intent, got.args), ("hue_pair", {"host": "192.168.0.20"}))

    def test_tasmota_command_topic_implies_state_topic(self):
        from mapi.hometools import _mqtt_topics

        self.assertEqual(_mqtt_topics({"command_topic": "cmnd/sala/POWER"})["state_topic"], "stat/sala/POWER")
        self.assertEqual(_mqtt_topics({"command_topic": "zigbee2mqtt/sala/set"})["state_topic"], "zigbee2mqtt/sala")


if __name__ == "__main__":
    unittest.main()
