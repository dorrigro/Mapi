"""Fontes de aparelho de verdade para o núcleo da casa: MQTT e ponte Philips Hue local.

MQTT — cliente próprio do protocolo 3.1.1 (OASIS, "MQTT Version 3.1.1", 2014),
só com o que o núcleo usa: CONNECT/CONNACK, PUBLISH com QoS 0, SUBSCRIBE/SUBACK,
PINGREQ/PINGRESP e DISCONNECT. Sem dependência nova. Fala com qualquer broker
(Mosquitto, o do Home Assistant, o do Zigbee2MQTT) e com aparelhos que usam os
tópicos de comando e estado ao estilo Tasmota (`cmnd/<nome>/POWER` →
`stat/<nome>/POWER`) ou Zigbee2MQTT (`zigbee2mqtt/<nome>/set` → `zigbee2mqtt/<nome>`).
Com tópico de estado, o estado gravado é o que o aparelho disse, não o presumido.

Hue — API local v1 da ponte (`http://<ponte>/api`): parear exige apertar o botão
da ponte e mandar `POST /api {"devicetype": …}`; depois `GET /api/<usuário>/lights`
lê as luzes e `PUT /api/<usuário>/lights/<id>/state` liga, desliga e ajusta o
brilho (1..254). Nada passa pela nuvem da Philips.
"""

from __future__ import annotations

import json
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx

# ------------------------------------------------------------------ MQTT

CONNECT, CONNACK, PUBLISH, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 8, 9, 12, 13, 14
_CONNACK_ERRORS = {
    1: "versão do protocolo recusada",
    2: "identificador do cliente recusado",
    3: "broker indisponível",
    4: "usuário ou senha errados",
    5: "não autorizado",
}


class MqttError(RuntimeError):
    pass


def _varint(length: int) -> bytes:
    out = bytearray()
    while True:
        byte, length = length % 128, length // 128
        out.append(byte | (0x80 if length else 0))
        if not length:
            return bytes(out)


def _text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def packet(kind: int, body: bytes, flags: int = 0) -> bytes:
    return bytes([(kind << 4) | flags]) + _varint(len(body)) + body


def connect_packet(client_id: str, keepalive: int, username: str = "", password: str = "") -> bytes:
    flags = 0x02  # sessão limpa
    payload = _text(client_id)
    if username:
        flags |= 0x80
        payload += _text(username)
        if password:
            flags |= 0x40
            payload += _text(password)
    return packet(CONNECT, _text("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive) + payload)


def publish_packet(topic: str, payload: bytes, retain: bool = False) -> bytes:
    return packet(PUBLISH, _text(topic) + payload, 0x01 if retain else 0)


def subscribe_packet(packet_id: int, topics: list[str]) -> bytes:
    body = struct.pack("!H", packet_id) + b"".join(_text(topic) + b"\x00" for topic in topics)
    return packet(SUBSCRIBE, body, 0x02)


def parse_publish(flags: int, body: bytes) -> tuple[str, bytes]:
    size = struct.unpack("!H", body[:2])[0]
    topic = body[2:2 + size].decode("utf-8", "replace")
    start = 2 + size + (2 if (flags >> 1) & 0x03 else 0)  # QoS > 0 traz o id do pacote
    return topic, body[start:]


def topic_matches(pattern: str, topic: str) -> bool:
    """Filtro MQTT: `+` vale um nível, `#` vale o resto."""
    want, got = pattern.split("/"), topic.split("/")
    for index, part in enumerate(want):
        if part == "#":
            return True
        if index >= len(got) or (part != "+" and part != got[index]):
            return False
    return len(want) == len(got)


def _read_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise MqttError("o broker fechou a conexão")
        data += chunk
    return data


def read_packet(sock: socket.socket) -> tuple[int, int, bytes]:
    first = _read_exact(sock, 1)[0]
    length, shift = 0, 0
    while True:
        byte = _read_exact(sock, 1)[0]
        length += (byte & 0x7F) << shift
        if not byte & 0x80:
            break
        shift += 7
        if shift > 21:
            raise MqttError("pacote MQTT malformado")
    return first >> 4, first & 0x0F, _read_exact(sock, length) if length else b""


class MqttLink:
    """Conexão viva com o broker: reconecta sozinha e reassina os tópicos."""

    def __init__(self, host: str, port: int = 1883, username: str = "", password: str = "",
                 client_id: str = "", keepalive: int = 30):
        self.host, self.port = host, int(port)
        self.username, self.password = username, password
        self.client_id = client_id or f"infinite-{socket.gethostname()}"[:23]
        self.keepalive = keepalive
        self.connected = False
        self.last_error = ""
        self._handlers: list[tuple[str, Callable[[str, bytes], None]]] = []
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._packet_id = 0

    # ----------------------------------------------------------- uso
    def subscribe(self, pattern: str, handler: Callable[[str, bytes], None]) -> None:
        self._handlers.append((pattern, handler))
        if self.connected:
            self._send(subscribe_packet(self._next_id(), [pattern]))

    def publish(self, topic: str, payload: str | bytes, retain: bool = False) -> None:
        if not self.connected:
            raise MqttError(f"sem conexão com o broker MQTT {self.host}:{self.port}"
                            + (f" ({self.last_error})" if self.last_error else ""))
        raw = payload.encode("utf-8") if isinstance(payload, str) else payload
        self._send(publish_packet(topic, raw, retain))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="infinite-mqtt")
        self._thread.start()

    def wait_connected(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.connected:
            time.sleep(0.05)
        return self.connected

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        if sock is not None:
            try:
                with self._send_lock:
                    sock.sendall(packet(DISCONNECT, b""))
            except OSError:
                pass
            sock.close()
        self.connected = False

    # ------------------------------------------------------- interno
    def _next_id(self) -> int:
        self._packet_id = self._packet_id % 65535 + 1
        return self._packet_id

    def _send(self, data: bytes) -> None:
        sock = self._sock
        if sock is None:
            raise MqttError("sem conexão com o broker MQTT")
        with self._send_lock:
            sock.sendall(data)

    def _session(self) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=8)
        self._sock = sock
        sock.sendall(connect_packet(self.client_id, self.keepalive, self.username, self.password))
        kind, _flags, body = read_packet(sock)
        if kind != CONNACK or len(body) < 2:
            raise MqttError("o broker não respondeu ao CONNECT")
        if body[1]:
            raise MqttError(_CONNACK_ERRORS.get(body[1], f"recusado (código {body[1]})"))
        self.connected, self.last_error = True, ""
        patterns = sorted({pattern for pattern, _ in self._handlers})
        if patterns:
            self._send(subscribe_packet(self._next_id(), patterns))
        sock.settimeout(max(1.0, self.keepalive / 2))
        while not self._stop.is_set():
            try:
                kind, flags, body = read_packet(sock)
            except socket.timeout:
                self._send(packet(PINGREQ, b""))
                continue
            if kind == PUBLISH:
                topic, payload = parse_publish(flags, body)
                for pattern, handler in list(self._handlers):
                    if topic_matches(pattern, topic):
                        try:
                            handler(topic, payload)
                        except Exception:  # noqa: BLE001 — um handler ruim não derruba a conexão
                            pass

    def _loop(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            try:
                self._session()
                delay = 1.0
            except (OSError, MqttError) as exc:
                self.last_error = str(exc) or type(exc).__name__
            finally:
                self.connected = False
                if self._sock is not None:
                    try:
                        self._sock.close()
                    except OSError:
                        pass
                    self._sock = None
            self._stop.wait(delay)
            delay = min(delay * 2, 60.0)


def payload_state(payload: bytes, on: str = "ON", off: str = "OFF") -> str | None:
    """Traduz o que o aparelho publicou para on/off (texto puro, Tasmota ou JSON do Zigbee2MQTT)."""
    text = payload.decode("utf-8", "replace").strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            return None
        for key in ("state", "POWER", "power", "State"):
            if key in data:
                text = str(data[key])
                break
        else:
            return None
    upper = text.upper()
    if upper in {on.upper(), "ON", "1", "TRUE"}:
        return "on"
    if upper in {off.upper(), "OFF", "0", "FALSE"}:
        return "off"
    return text[:64]


# ------------------------------------------------------------------- Hue

class HueError(RuntimeError):
    pass


class HueBridge:
    """Ponte Hue na rede local, pela API v1."""

    def __init__(self, host: str, username: str = "", client: Any = None):
        self.host = host.strip().removeprefix("http://").rstrip("/")
        self.username = username
        self.client = client or httpx.Client(timeout=6)

    def _url(self, path: str = "") -> str:
        return f"http://{self.host}/api{path}"

    @staticmethod
    def _check(data: Any) -> Any:
        if isinstance(data, list) and data and isinstance(data[0], dict) and "error" in data[0]:
            error = data[0]["error"]
            if error.get("type") == 101:
                raise HueError("aperte o botão redondo da ponte Hue e peça de novo em até 30 segundos")
            if error.get("type") == 1:
                raise HueError("a ponte Hue não reconhece este PC; pareie de novo")
            raise HueError(str(error.get("description") or error))
        return data

    def pair(self, devicetype: str = "infinite#pc") -> str:
        response = self.client.post(self._url(), json={"devicetype": devicetype[:40]})
        data = self._check(response.json())
        try:
            self.username = str(data[0]["success"]["username"])
        except (KeyError, IndexError, TypeError):
            raise HueError(f"resposta inesperada da ponte: {data!r}"[:200]) from None
        return self.username

    def lights(self) -> dict[str, dict[str, Any]]:
        if not self.username:
            raise HueError("a ponte Hue ainda não foi pareada")
        data = self._check(self.client.get(self._url(f"/{self.username}/lights")).json())
        if not isinstance(data, dict):
            raise HueError("resposta inesperada da ponte ao listar as luzes")
        return data

    def set_light(self, light_id: str, on: bool, brightness_pct: float | None = None) -> None:
        if not self.username:
            raise HueError("a ponte Hue ainda não foi pareada")
        body: dict[str, Any] = {"on": bool(on)}
        if on and brightness_pct is not None:
            body["bri"] = max(1, min(254, round(float(brightness_pct) * 254 / 100)))
        self._check(self.client.put(self._url(f"/{self.username}/lights/{light_id}/state"), json=body).json())


def hue_state(light: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Estado e atributos do núcleo a partir de uma luz da ponte."""
    raw = light.get("state") or {}
    if raw.get("reachable") is False:
        return "unavailable", {}
    attrs: dict[str, Any] = {}
    if "bri" in raw:
        attrs["brightness_pct"] = round(int(raw["bri"]) * 100 / 254)
    return ("on" if raw.get("on") else "off"), attrs


def load_hue_account(path: Path) -> dict[str, str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {"host": str(data.get("host") or ""), "username": str(data.get("username") or "")}
    except (OSError, ValueError):
        return {"host": "", "username": ""}


def save_hue_account(path: Path, host: str, username: str) -> None:
    Path(path).write_text(json.dumps({"host": host, "username": username}), encoding="utf-8")
