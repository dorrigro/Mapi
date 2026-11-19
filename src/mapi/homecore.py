"""Núcleo da casa do Infinite, no mesmo papel do núcleo do Home Assistant.

Evidência pública (documentação do Home Assistant, lida em 2026-11-16; não é o
código dele, não é engenharia reversa e não é um clone):

* Arquitetura do núcleo — barramento de eventos: "Tells everyone what just
  happened."; máquina de estados: "Holds the current state of every entity.";
  registro de ações: "Knows everything Home Assistant can do."; quando uma
  entidade grava um estado novo, "The state machine fires a `state_changed`
  event on the event bus." e a interface, o gravador e as automações reagem.
  Fonte: https://contributors.home-assistant.io/architecture/core/
* Objeto de estado — `entity_id` no formato `<domain>.<object_id>`; `state` em
  texto; `attributes`; `last_changed` ("Not updated when only the attributes
  change."), `last_updated` ("Not updated when neither the state nor the
  attributes changed.") e `last_reported` (muda mesmo sem nada mudar);
  `unavailable` = não dá para alcançar o aparelho; `unknown` = sem valor.
  Fonte: https://www.home-assistant.io/docs/configuration/state_object/
* Ação — `action: light.turn_on`, com `target` (`entity_id`…) e `data`.
  Fonte: https://www.home-assistant.io/docs/scripts/perform-actions/
* Automação — gatilho ("makes the automation start when something specific
  happens"), condição ("check whether something is true at that moment"; "If a
  condition is not met, the actions that come after it in the same sequence do
  not run.") e ação. "Each automation is also an entity", com estado on/off e
  `last_triggered`. "A trigger reacts at a specific moment, not while something
  is true." Modo padrão `single`: "Doesn't start a new run while the automation
  is running". Fontes: https://www.home-assistant.io/docs/automation/basics/
  https://www.home-assistant.io/docs/automation/trigger/
  https://www.home-assistant.io/docs/automation/modes/
* Cena — "Scenes capture the states you want certain entities to be."; guarda
  "the states that the entities should have, not the actions to get there";
  ativa com `scene.turn_on`; `scene.create` com `snapshot_entities` fotografa os
  estados atuais. Fonte: https://www.home-assistant.io/integrations/scene/
* API REST — `POST /api/states/<entity_id>` só muda o que é mostrado ("does not
  talk to the device"); para controlar, chama-se uma ação em
  `POST /api/services/<domain>/<service>`.
  Fonte: https://contributors.home-assistant.io/core/internals/rest-api/

Aqui não há servidor do Home Assistant, YAML, nem os milhares de integrações
dele. O que existe, neste PC e sem internet:

- máquina de estados, barramento de eventos e registro de ações em memória, com
  os estados, o histórico, as cenas e as automações gravados em `casa.db`;
- cinco fontes de entidade: `virtual` (só o estado, como um ajudante do HA),
  `http` (tomada/lâmpada com API local por URL: liga, desliga), `mqtt`
  (tópico de comando e, se houver, de estado num broker da rede local), `hue`
  (luz de uma ponte Philips Hue local, pareada pelo botão) e `pc` (sensores
  deste computador: CPU, RAM, bateria); os protocolos estão em `homelink.py`;
- automações com gatilho de estado, de limite numérico (só ao cruzar) e de
  horário; condição de estado; ações de ligar/desligar/alternar, cena e aviso;
  modo `single`;
- o freio continua fora daqui: criar uma automação pede autorização (ela vai
  agir sozinha depois), e automação nenhuma mexe em fechadura ou alarme.

`smarthome.py` continua falando com um Home Assistant de verdade quando ele está
configurado; as entidades deste núcleo aparecem ao lado das dele.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from .intents import _device, _slug, fold
from .sqlstore import Store

DB_NAME = "casa.db"
UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"
ON_OFF_DOMAINS = {"light", "switch", "fan", "media_player", "climate", "input_boolean"}
SECURE_DOMAINS = {"lock", "alarm_control_panel"}
HISTORY_KEEP = 5000
MAX_CHAIN = 5
DEVICE_KINDS = {"virtual", "http", "mqtt", "hue"}
MQTT_CONFIRM_SECONDS = 2.0  # espera o aparelho confirmar no tópico de estado

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    entity_id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, config TEXT NOT NULL,
    state TEXT NOT NULL, attributes TEXT NOT NULL, last_changed TEXT NOT NULL, last_updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY, entity_id TEXT NOT NULL, state TEXT NOT NULL, ts TEXT NOT NULL, origin TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scenes (slug TEXT PRIMARY KEY, name TEXT NOT NULL, states TEXT NOT NULL, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS automations (
    slug TEXT PRIMARY KEY, name TEXT NOT NULL, rule TEXT NOT NULL, spec TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, last_triggered TEXT NOT NULL DEFAULT '');
"""


class HomeError(RuntimeError):
    """Pedido que o núcleo da casa não pode cumprir (entidade inexistente, ação inválida…)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


@dataclass
class State:
    """Retrato de uma entidade num instante (o "state object" do Home Assistant)."""

    entity_id: str
    state: str = UNKNOWN
    attributes: dict[str, Any] = field(default_factory=dict)
    last_changed: str = ""
    last_updated: str = ""
    last_reported: str = ""

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def name(self) -> str:
        return str(self.attributes.get("friendly_name") or self.entity_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id, "state": self.state, "attributes": dict(self.attributes),
            "last_changed": self.last_changed, "last_updated": self.last_updated,
            "last_reported": self.last_reported,
        }


@dataclass
class Event:
    type: str
    data: dict[str, Any]
    time: str
    origin: str = ""


class EventBus:
    """"Tells everyone what just happened."""

    def __init__(self):
        self._listeners: dict[str, list[Callable[[Event], None]]] = {}
        self.recent: list[Event] = []

    def listen(self, event_type: str, listener: Callable[[Event], None]) -> None:
        self._listeners.setdefault(event_type, []).append(listener)

    def fire(self, event_type: str, data: dict[str, Any] | None = None, origin: str = "") -> Event:
        event = Event(event_type, dict(data or {}), _iso(_now()), origin)
        self.recent = (self.recent + [event])[-50:]
        for listener in list(self._listeners.get(event_type, [])) + list(self._listeners.get("*", [])):
            try:
                listener(event)
            except Exception as exc:  # noqa: BLE001 — um ouvinte que quebra não cala os outros
                self.recent.append(Event("listener_error", {"error": f"{type(exc).__name__}: {exc}"}, event.time))
        return event


def valid_entity_id(entity_id: str) -> bool:
    return bool(re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity_id or ""))


# ----------------------------------------------------------------- núcleo


class HomeCore:
    """Máquina de estados + barramento + registro de ações, com tudo gravado em `casa.db`."""

    _OPEN: dict[str, "HomeCore"] = {}

    def __init__(self, path: Path, http_get: Callable[[str], Any] | None = None):
        self.path = Path(path)
        self.store = Store(self.path, _SCHEMA)
        self.bus = EventBus()
        self.states: dict[str, State] = {}
        self.kinds: dict[str, str] = {}
        self.configs: dict[str, dict[str, Any]] = {}
        self.actions: dict[str, Callable[[State | None, dict[str, Any], str], None]] = {}
        self.automations: dict[str, dict[str, Any]] = {}
        self.on_notify: Callable[[str], None] | None = None
        self.mqtt: Any = None  # homelink.MqttLink, ligado por attach_mqtt
        self.hue: Any = None   # homelink.HueBridge, ligado por attach_hue
        self._mqtt_seen: dict[str, threading.Event] = {}
        self._http_get = http_get or (lambda url: httpx.get(url, timeout=6).raise_for_status())
        self._lock = threading.RLock()
        self._running: set[str] = set()
        self._fired_minute: dict[str, str] = {}
        self._register_actions()
        self._load()
        self.bus.listen("state_changed", self._on_state_changed)

    @classmethod
    def for_dir(cls, directory: Path) -> "HomeCore":
        path = Path(directory) / DB_NAME
        core = cls._OPEN.get(str(path))
        if core is None:
            core = cls(path)
            cls._OPEN[str(path)] = core
        return core

    def close(self) -> None:
        self._OPEN.pop(str(self.path), None)

    # ------------------------------------------------------- carregar
    def _load(self) -> None:
        for row in self.store.read(
            "SELECT entity_id, name, kind, config, state, attributes, last_changed, last_updated FROM entities"
        ):
            entity_id, name, kind, config, state, attributes, changed, updated = row
            attrs = json.loads(attributes or "{}")
            attrs.setdefault("friendly_name", name)
            self.states[entity_id] = State(entity_id, state, attrs, changed, updated, updated)
            self.kinds[entity_id] = kind
            self.configs[entity_id] = json.loads(config or "{}")
        for slug, name, rule, spec, enabled, last in self.store.read(
            "SELECT slug, name, rule, spec, enabled, last_triggered FROM automations"
        ):
            self._adopt_automation(slug, name, rule, json.loads(spec), bool(enabled), last)
        for entity_id, name, unit in (
            ("sensor.pc_cpu", "CPU do PC", "%"), ("sensor.pc_ram", "RAM do PC", "%"),
            ("sensor.pc_bateria", "Bateria do PC", "%"),
        ):
            if entity_id not in self.states:
                stamp = _iso(_now())
                self.states[entity_id] = State(
                    entity_id, UNKNOWN, {"friendly_name": name, "unit_of_measurement": unit}, stamp, stamp, stamp
                )
                self.kinds[entity_id] = "pc"
                self.configs[entity_id] = {}

    def _adopt_automation(self, slug: str, name: str, rule: str, spec: dict, enabled: bool, last: str) -> None:
        self.automations[slug] = {"slug": slug, "name": name, "rule": rule, "spec": spec}
        entity_id = f"automation.{slug}"
        stamp = _iso(_now())
        self.states[entity_id] = State(
            entity_id, "on" if enabled else "off",
            {"friendly_name": name, "last_triggered": last or None}, stamp, stamp, stamp,
        )
        self.kinds[entity_id] = "automation"
        self.configs[entity_id] = {}

    # ------------------------------------------------ máquina de estados
    def get(self, entity_id: str) -> State | None:
        return self.states.get(entity_id)

    def set_state(
        self, entity_id: str, state: Any, attributes: dict[str, Any] | None = None, origin: str = "", depth: int = 0
    ) -> State:
        """Grava o estado e, se algo mudou, dispara `state_changed` no barramento.

        `last_changed` só anda quando o valor do estado muda; `last_updated` anda
        quando o estado ou um atributo muda; `last_reported` anda sempre.
        """
        if not valid_entity_id(entity_id):
            raise HomeError(f"entity_id inválido: {entity_id!r} (use dominio.nome, ex.: light.sala)")
        value = str(state)
        with self._lock:
            old = self.states.get(entity_id)
            stamp = _iso(_now())
            attrs = dict(old.attributes) if old else {}
            attrs.update(attributes or {})
            if old is not None and old.state == value and old.attributes == attrs:
                old.last_reported = stamp
                return old
            new = State(
                entity_id, value, attrs,
                stamp if old is None or old.state != value else old.last_changed, stamp, stamp,
            )
            self.states[entity_id] = new
            self._persist(new, origin, changed=old is None or old.state != value)
        self.bus.fire(
            "state_changed",
            {"entity_id": entity_id, "old_state": old.as_dict() if old else None, "new_state": new.as_dict(),
             "depth": depth},
            origin,
        )
        return new

    def _persist(self, state: State, origin: str, changed: bool) -> None:
        kind = self.kinds.get(state.entity_id, "virtual")
        if kind == "automation":
            return
        statements = [(
            "INSERT INTO entities (entity_id, name, kind, config, state, attributes, last_changed, last_updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(entity_id) DO UPDATE SET state = excluded.state, "
            "attributes = excluded.attributes, last_changed = excluded.last_changed, last_updated = excluded.last_updated",
            (state.entity_id, state.name, kind, json.dumps(self.configs.get(state.entity_id, {})), state.state,
             json.dumps(state.attributes, ensure_ascii=False), state.last_changed, state.last_updated),
        )]
        if changed:
            statements.append((
                "INSERT INTO history (entity_id, state, ts, origin) VALUES (?, ?, ?, ?)",
                (state.entity_id, state.state, state.last_changed, origin),
            ))
            statements.append((
                "DELETE FROM history WHERE id NOT IN (SELECT id FROM history ORDER BY id DESC LIMIT ?)",
                (HISTORY_KEEP,),
            ))
        if kind != "pc" or changed:
            self.store.write(statements)

    def history(self, entity_id: str, limit: int = 20) -> list[tuple[str, str, str]]:
        rows = self.store.read(
            "SELECT ts, state, origin FROM history WHERE entity_id = ? ORDER BY id DESC LIMIT ?", (entity_id, limit)
        )
        return [(row[0], row[1], row[2]) for row in rows]

    # ------------------------------------------------------- entidades
    def add_entity(
        self, name: str, domain: str = "", kind: str = "virtual", config: dict[str, Any] | None = None,
        object_id: str = "",
    ) -> State:
        name = " ".join((name or "").split())
        if not name:
            raise HomeError("diga o nome do aparelho (ex.: luz da sala)")
        guess = _device(fold(name))
        domain = (domain or (guess[0] if guess else "switch")).strip().lower()
        object_id = object_id or (guess[1] if guess and guess[0] == domain else _slug(fold(name)))
        entity_id = f"{domain}.{object_id}"
        if not valid_entity_id(entity_id):
            raise HomeError(f"não consegui montar um entity_id com {name!r}")
        if entity_id in self.states:
            raise HomeError(f"{entity_id} já existe ({self.states[entity_id].name})")
        if kind not in DEVICE_KINDS:
            raise HomeError("tipo deve ser virtual, http, mqtt ou hue")
        config = {key: str(value).strip() for key, value in (config or {}).items() if value}
        if kind == "http":
            for key in ("on_url", "off_url"):
                if not re.match(r"^https?://", config.get(key, "")):
                    raise HomeError("aparelho http precisa de on_url e off_url (http://… na rede local)")
        if kind == "mqtt":
            for key in ("command_topic", "state_topic"):
                if any(mark in config.get(key, "") for mark in "+#"):
                    raise HomeError(f"{key} não pode ter curinga (+ ou #)")
            if not config.get("command_topic") and not config.get("state_topic"):
                raise HomeError("aparelho mqtt precisa de um tópico de comando, de estado ou dos dois")
        if kind == "hue" and not config.get("light_id"):
            raise HomeError("luz hue precisa do número da luz na ponte")
        self.kinds[entity_id] = kind
        self.configs[entity_id] = config
        initial = {"lock": "locked", "cover": "closed", "alarm_control_panel": "disarmed"}.get(domain, "off")
        # Só o aparelho que confirma o próprio estado deixa de ser "presumido".
        assumed = kind in {"virtual", "http"} or (kind == "mqtt" and not config.get("state_topic"))
        if kind == "mqtt" and config.get("state_topic"):
            initial = UNKNOWN
        state = self.set_state(entity_id, initial, {"friendly_name": name, "assumed_state": assumed}, "home_add")
        if kind == "mqtt":
            self._subscribe_mqtt(entity_id)
        return state

    def remove_entity(self, entity_id: str) -> None:
        if self.kinds.get(entity_id) not in DEVICE_KINDS:
            raise HomeError(f"{entity_id} não é um aparelho criado aqui")
        with self._lock:
            self.states.pop(entity_id, None)
            self.kinds.pop(entity_id, None)
            self.configs.pop(entity_id, None)
        self.store.write([("DELETE FROM entities WHERE entity_id = ?", (entity_id,))])
        self.bus.fire("entity_removed", {"entity_id": entity_id})

    def find(self, text: str, domains: set[str] | None = None) -> State | None:
        """Entidade pelo `entity_id`, pelo nome ou pelo jeito de falar ("luz da sala", "a ram")."""
        raw = (text or "").strip()
        if raw in self.states:
            return self.states[raw]
        folded = " ".join(fold(raw).split())
        folded = re.sub(r"^(?:a|o|as|os|da|do|de)\s+", "", folded)
        pool = [state for state in self.states.values() if not domains or state.domain in domains]
        for state in pool:
            if fold(state.name) == folded or state.entity_id.split(".", 1)[1] == _slug(folded):
                return state
        guess = _device(folded)
        if guess and f"{guess[0]}.{guess[1]}" in self.states:
            found = self.states[f"{guess[0]}.{guess[1]}"]
            return found if not domains or found.domain in domains else None
        hits = [state for state in pool if folded and (folded in fold(state.name) or fold(state.name) in folded)]
        return hits[0] if len(hits) == 1 else None

    def listing(self, domain: str = "", query: str = "") -> list[State]:
        query = fold(query or "")
        out = []
        for state in sorted(self.states.values(), key=lambda item: item.entity_id):
            if domain and state.domain != domain:
                continue
            if query and query not in state.entity_id and query not in fold(state.name):
                continue
            out.append(state)
        return out

    # ------------------------------------------------- registro de ações
    def _register_actions(self) -> None:
        for domain in ON_OFF_DOMAINS:
            self.actions[f"{domain}.turn_on"] = lambda state, data, origin: self._drive(state, "on", data, origin)
            self.actions[f"{domain}.turn_off"] = lambda state, data, origin: self._drive(state, "off", data, origin)
            self.actions[f"{domain}.toggle"] = lambda state, data, origin: self._drive(
                state, "off" if state.state == "on" else "on", data, origin
            )
        self.actions["cover.open_cover"] = lambda state, data, origin: self._drive(state, "open", data, origin)
        self.actions["cover.close_cover"] = lambda state, data, origin: self._drive(state, "closed", data, origin)
        self.actions["lock.lock"] = lambda state, data, origin: self._drive(state, "locked", data, origin)
        self.actions["lock.unlock"] = lambda state, data, origin: self._drive(state, "unlocked", data, origin)
        for service, value in (
            ("arm_home", "armed_home"), ("arm_away", "armed_away"), ("arm_night", "armed_night"), ("disarm", "disarmed"),
        ):
            self.actions[f"alarm_control_panel.{service}"] = (
                lambda state, data, origin, v=value: self._drive(state, v, data, origin)
            )

    def _drive(self, state: State, value: str, data: dict[str, Any], origin: str) -> None:
        """Manda o aparelho para o estado pedido e só então grava o estado novo."""
        kind = self.kinds.get(state.entity_id, "virtual")
        if kind == "pc":
            raise HomeError(f"{state.entity_id} é um sensor: só leio, não controlo")
        if kind == "http":
            url = self.configs[state.entity_id].get("on_url" if value in {"on", "open", "unlocked"} else "off_url", "")
            try:
                self._http_get(url)
            except Exception as exc:  # noqa: BLE001 — aparelho fora do ar: o estado vira indisponível
                self.set_state(state.entity_id, UNAVAILABLE, None, origin, data.get("__depth", 0))
                raise HomeError(f"{state.name} não respondeu ({type(exc).__name__}); marquei como indisponível") from None
        if kind == "mqtt" and self._drive_mqtt(state, value):
            return  # o próprio aparelho já gravou o estado pelo tópico de estado
        if kind == "hue":
            self._drive_hue(state, value, data, origin)
        extra = {key: data[key] for key in ("brightness_pct", "temperature", "volume_level") if key in data}
        self.set_state(state.entity_id, value, extra or None, origin, data.get("__depth", 0))

    # ----------------------------------------------------------- MQTT
    def attach_mqtt(self, link: Any) -> None:
        """Liga um `homelink.MqttLink` e assina o tópico de estado de cada aparelho mqtt."""
        self.mqtt = link
        for entity_id, kind in list(self.kinds.items()):
            if kind == "mqtt":
                self._subscribe_mqtt(entity_id)

    def _subscribe_mqtt(self, entity_id: str) -> None:
        topic = self.configs.get(entity_id, {}).get("state_topic")
        if not topic or self.mqtt is None:
            return
        from .homelink import payload_state

        def on_message(_topic: str, payload: bytes) -> None:
            if self.kinds.get(entity_id) != "mqtt":
                return
            config = self.configs[entity_id]
            value = payload_state(payload, config.get("payload_on", "ON"), config.get("payload_off", "OFF"))
            if value is not None:
                self.set_state(entity_id, value, {"assumed_state": False}, "mqtt")
                seen = self._mqtt_seen.get(entity_id)
                if seen is not None:
                    seen.set()

        self.mqtt.subscribe(topic, on_message)

    def _drive_mqtt(self, state: State, value: str) -> bool:
        """Publica o comando. Devolve True quando o estado veio do próprio aparelho."""
        config = self.configs[state.entity_id]
        topic = config.get("command_topic")
        if not topic:
            raise HomeError(f"{state.name} só tem tópico de estado: é um sensor, só leio")
        if self.mqtt is None:
            raise HomeError("MQTT não está configurado: preencha [home.mqtt] host no mapi.toml")
        on = value in {"on", "open", "unlocked"}
        payload = config.get("payload_on", "ON") if on else config.get("payload_off", "OFF")
        seen = threading.Event()
        self._mqtt_seen[state.entity_id] = seen
        try:
            self.mqtt.publish(topic, payload)
        except Exception as exc:  # noqa: BLE001 — broker fora do ar
            self._mqtt_seen.pop(state.entity_id, None)
            raise HomeError(f"não consegui mandar para {state.name}: {exc}") from None
        # Sem tópico de estado não há retorno: grava o estado presumido. Na própria
        # thread do MQTT (automação disparada por mensagem) esperar travaria a leitura.
        if not config.get("state_topic") or threading.current_thread().name == "infinite-mqtt":
            self._mqtt_seen.pop(state.entity_id, None)
            return False
        confirmed = seen.wait(MQTT_CONFIRM_SECONDS)
        self._mqtt_seen.pop(state.entity_id, None)
        if not confirmed:
            raise HomeError(
                f"mandei {payload} para {state.name}, mas ele não confirmou em {MQTT_CONFIRM_SECONDS:.0f}s "
                f"no tópico {config['state_topic']}; o estado continua {self.states[state.entity_id].state}"
            )
        return True

    # ------------------------------------------------------------ Hue
    def attach_hue(self, bridge: Any) -> None:
        self.hue = bridge

    def _drive_hue(self, state: State, value: str, data: dict[str, Any], origin: str) -> None:
        if self.hue is None:
            raise HomeError("a ponte Hue não está pareada: diga 'pareie a ponte hue'")
        try:
            self.hue.set_light(self.configs[state.entity_id]["light_id"], value == "on", data.get("brightness_pct"))
        except Exception as exc:  # noqa: BLE001 — ponte fora do ar ou luz sem energia
            self.set_state(state.entity_id, UNAVAILABLE, None, origin, data.get("__depth", 0))
            raise HomeError(f"{state.name} não respondeu pela ponte Hue ({exc}); marquei como indisponível") from None

    def import_hue(self) -> list[State]:
        """Cria uma entidade `light.*` para cada luz da ponte que ainda não existe aqui."""
        if self.hue is None:
            raise HomeError("a ponte Hue não está pareada")
        known = {config.get("light_id") for eid, config in self.configs.items() if self.kinds.get(eid) == "hue"}
        created = []
        for light_id, light in self.hue.lights().items():
            if light_id in known:
                continue
            name = str(light.get("name") or f"hue {light_id}")
            label = name if fold(name).startswith(("luz", "lampada", "abajur")) else f"luz {name}"
            # "Sala" na ponte vira light.sala aqui: "acenda a luz da sala" já acha.
            object_id = _slug(fold(re.sub(r"^(?:luz|lampada|abajur)\s+(?:d[aoe]s?\s+)?", "", fold(name)))) or "hue"
            if f"light.{object_id}" in self.states:
                object_id = f"{object_id}_hue_{light_id}"
            created.append(self.add_entity(label, "light", "hue", {"light_id": light_id}, object_id))
        self.sync_hue()
        return created

    def sync_hue(self) -> None:
        """Lê o estado real das luzes da ponte (quem mexeu pelo app ou interruptor aparece aqui)."""
        if self.hue is None:
            return
        from .homelink import hue_state

        lights = self.hue.lights()
        for entity_id, config in list(self.configs.items()):
            if self.kinds.get(entity_id) != "hue":
                continue
            light = lights.get(config.get("light_id"))
            value, attrs = hue_state(light) if light else (UNAVAILABLE, {})
            self.set_state(entity_id, value, {**attrs, "assumed_state": False}, "hue")

    def call(
        self, action: str, entity_id: str = "", data: dict[str, Any] | None = None, origin: str = "", depth: int = 0
    ) -> str:
        """Executa `dominio.acao` (ex.: `light.turn_on`) sobre uma entidade."""
        data = {**(data or {}), "__depth": depth}
        if action == "scene.turn_on":
            return self.activate_scene(entity_id or str(data.get("name", "")), origin, depth)
        if action == "notify.notify":
            message = str(data.get("message") or "").strip() or "automação disparada"
            self.bus.fire("notify", {"message": message}, origin)
            if self.on_notify:
                self.on_notify(message)
            return f"aviso: {message}"
        if action in {"automation.turn_on", "automation.turn_off"}:
            return self.enable_automation(entity_id, action.endswith("turn_on"))
        handler = self.actions.get(action)
        if handler is None:
            raise HomeError(f"ação desconhecida: {action}")
        state = self.states.get(entity_id)
        if state is None:
            raise HomeError(f"não existe {entity_id or 'essa entidade'} na casa deste PC")
        if state.domain != action.split(".", 1)[0]:
            raise HomeError(f"{action} não serve para {entity_id}")
        handler(state, data, origin)
        self.bus.fire("call_service", {"action": action, "entity_id": entity_id}, origin)
        return f"{state.name}: {self.states[entity_id].state}"

    # ------------------------------------------------------------ cenas
    def save_scene(self, name: str, entity_ids: list[str] | None = None) -> tuple[str, dict[str, Any]]:
        """Fotografa os estados atuais (o `snapshot_entities` do `scene.create`)."""
        name = " ".join((name or "").split())
        if not name:
            raise HomeError("diga o nome da cena")
        chosen = entity_ids or [
            state.entity_id for state in self.states.values()
            if self.kinds.get(state.entity_id) in {"virtual", "http"} and state.domain not in SECURE_DOMAINS
        ]
        states: dict[str, Any] = {}
        for entity_id in chosen:
            state = self.states.get(entity_id)
            if state is None or state.domain in SECURE_DOMAINS or state.state in {UNAVAILABLE, UNKNOWN}:
                continue
            states[entity_id] = {"state": state.state, **{
                key: value for key, value in state.attributes.items() if key in {"brightness_pct", "temperature"}
            }}
        if not states:
            raise HomeError("não há aparelho com estado conhecido para guardar na cena")
        slug = _slug(fold(name))
        self.store.write([(
            "INSERT OR REPLACE INTO scenes (slug, name, states, ts) VALUES (?, ?, ?, ?)",
            (slug, name, json.dumps(states, ensure_ascii=False), _iso(_now())),
        )])
        return slug, states

    def scenes(self) -> list[tuple[str, str, dict[str, Any]]]:
        return [(row[0], row[1], json.loads(row[2])) for row in self.store.read("SELECT slug, name, states FROM scenes")]

    def activate_scene(self, name: str, origin: str = "", depth: int = 0) -> str:
        slug = _slug(fold(name.replace("scene.", "")))
        found = next((item for item in self.scenes() if item[0] == slug), None)
        if found is None:
            raise HomeError(f"não existe a cena {name!r}")
        done, failed = 0, []
        for entity_id, wanted in found[2].items():
            state = self.states.get(entity_id)
            if state is None:
                continue
            value = wanted["state"]
            action = {
                "on": "turn_on", "off": "turn_off", "open": "open_cover", "closed": "close_cover",
            }.get(value)
            if action is None:
                continue
            try:
                extra = {key: val for key, val in wanted.items() if key != "state"}
                self.call(f"{state.domain}.{action}", entity_id, extra, origin or f"scene.{slug}", depth)
                done += 1
            except HomeError as exc:
                failed.append(str(exc))
        tail = f"; {len(failed)} falharam: {'; '.join(failed)}" if failed else ""
        return f"cena {found[1]}: {done} aparelho(s) ajustado(s){tail}"

    # ------------------------------------------------------- automações
    def add_automation(self, rule: str, name: str = "") -> dict[str, Any]:
        spec = parse_rule(rule, self)
        name = " ".join((name or "").split()) or rule.strip()[:60]
        slug = _slug(fold(name))[:48] or "automacao"
        if slug in self.automations:
            raise HomeError(f"já existe uma automação chamada {name!r}")
        self.store.write([(
            "INSERT INTO automations (slug, name, rule, spec, enabled, last_triggered) VALUES (?, ?, ?, ?, 1, '')",
            (slug, name, rule.strip(), json.dumps(spec, ensure_ascii=False)),
        )])
        self._adopt_automation(slug, name, rule.strip(), spec, True, "")
        return self.automations[slug]

    def find_automation(self, text: str) -> str | None:
        raw = (text or "").replace("automation.", "").strip()
        slug = _slug(fold(raw))
        if slug in self.automations:
            return slug
        hits = [key for key, item in self.automations.items() if fold(raw) and fold(raw) in fold(item["name"])]
        return hits[0] if len(hits) == 1 else None

    def enable_automation(self, text: str, enabled: bool) -> str:
        slug = self.find_automation(text)
        if slug is None:
            raise HomeError(f"não achei a automação {text!r}")
        self.store.write([("UPDATE automations SET enabled = ? WHERE slug = ?", (int(enabled), slug))])
        self.set_state(f"automation.{slug}", "on" if enabled else "off", None, "automation")
        return f"automação {self.automations[slug]['name']}: {'ligada' if enabled else 'desligada'}"

    def remove_automation(self, text: str) -> str:
        slug = self.find_automation(text)
        if slug is None:
            raise HomeError(f"não achei a automação {text!r}")
        name = self.automations.pop(slug)["name"]
        self.states.pop(f"automation.{slug}", None)
        self.kinds.pop(f"automation.{slug}", None)
        self.store.write([("DELETE FROM automations WHERE slug = ?", (slug,))])
        return f"automação {name} apagada"

    def _conditions_met(self, spec: dict[str, Any]) -> bool:
        for condition in spec.get("conditions", []):
            state = self.states.get(condition["entity_id"])
            if state is None or state.state != condition["state"]:
                return False
        return True

    def run_automation(self, slug: str, depth: int = 0, check: bool = True) -> list[str]:
        """Roda as ações. Modo `single`: não começa de novo enquanto está rodando."""
        item = self.automations.get(slug)
        entity = self.states.get(f"automation.{slug}")
        if item is None or entity is None or (check and entity.state != "on"):
            return []
        if depth >= MAX_CHAIN:
            self.bus.fire("automation_skipped", {"slug": slug, "reason": "cadeia longa demais"})
            return []
        with self._lock:
            if slug in self._running:
                return []
            self._running.add(slug)
        results: list[str] = []
        try:
            if check and not self._conditions_met(item["spec"]):
                return []
            stamp = _iso(_now())
            entity.attributes["last_triggered"] = stamp
            self.store.write([("UPDATE automations SET last_triggered = ? WHERE slug = ?", (stamp, slug))])
            self.bus.fire("automation_triggered", {"slug": slug, "name": item["name"]})
            for step in item["spec"]["actions"]:
                domain = step["action"].split(".", 1)[0]
                if domain in SECURE_DOMAINS:
                    results.append("fechadura e alarme não entram em automação")
                    continue
                try:
                    results.append(self.call(
                        step["action"], step.get("entity_id", ""), step.get("data"), f"automation.{slug}", depth + 1
                    ))
                except HomeError as exc:
                    results.append(f"falhou: {exc}")
        finally:
            with self._lock:
                self._running.discard(slug)
        return results

    def _on_state_changed(self, event: Event) -> None:
        entity_id = event.data["entity_id"]
        old, new = event.data.get("old_state"), event.data["new_state"]
        for slug, item in list(self.automations.items()):
            trigger = item["spec"]["trigger"]
            if trigger.get("entity_id") != entity_id:
                continue
            if _trigger_fires(trigger, old, new):
                self.run_automation(slug, int(event.data.get("depth", 0)))

    def tick(self, now: datetime | None = None) -> list[str]:
        """Gatilhos de horário. Chamado pelo `HomeEngine`; dispara uma vez por minuto marcado."""
        now = now or datetime.now()
        minute = now.strftime("%Y-%m-%d %H:%M")
        fired = []
        for slug, item in list(self.automations.items()):
            trigger = item["spec"]["trigger"]
            if trigger["platform"] == "time" and trigger["at"] == now.strftime("%H:%M"):
                if self._fired_minute.get(slug) != minute:
                    self._fired_minute[slug] = minute
                    if self.run_automation(slug):
                        fired.append(slug)
        return fired

    def poll_pc(self) -> None:
        """Sensores deste computador viram estados (e podem disparar automações)."""
        from . import hud

        cpu, battery = hud._cpu_and_battery()
        readings = {
            "sensor.pc_cpu": cpu, "sensor.pc_ram": hud._memory_used(),
            "sensor.pc_bateria": float(re.sub(r"[^\d.]", "", battery)) if battery and re.search(r"\d", battery) else None,
        }
        for entity_id, value in readings.items():
            self.set_state(entity_id, UNKNOWN if value is None else f"{value:.0f}", None, "pc")


def _number(state: dict[str, Any] | None) -> float | None:
    try:
        return float(state["state"]) if state else None
    except (TypeError, ValueError):
        return None


def _trigger_fires(trigger: dict[str, Any], old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
    """"A trigger reacts at a specific moment, not while something is true."""
    if trigger["platform"] == "state":
        if old is not None and old["state"] == new["state"]:
            return False  # só atributo mudou
        return new["state"] == trigger["to"] and ("from" not in trigger or (old or {}).get("state") == trigger["from"])
    if trigger["platform"] == "numeric_state":
        value, before = _number(new), _number(old)
        if value is None:
            return False
        if "above" in trigger:
            return value > trigger["above"] and (before is None or before <= trigger["above"])
        return value < trigger["below"] and (before is None or before >= trigger["below"])
    return False


# ------------------------------------------------- regra em português → automação

_SPLIT = re.compile(r"\s*,\s*(?:entao\s+)?|\s+entao\s+")
_WHEN = re.compile(r"^(?:quando|sempre que|toda vez que|assim que|se)\s+")
_TIME = re.compile(r"^(?:tod[oa]s? (?:os |as )?dias? )?(?:as|a)\s+(\d{1,2})(?:(?:h|:)(\d{2})?)?(?:\s*(?:horas?|hrs?))?$")
_ABOVE = re.compile(r"^(?P<e>.+?)\s+(?:passar de|ficar acima de|for maior que|subir acima de|ultrapassar)\s+(?P<n>\d+(?:[.,]\d+)?)\s*%?$")
_BELOW = re.compile(r"^(?P<e>.+?)\s+(?:cair abaixo de|ficar abaixo de|for menor que|baixar de|descer abaixo de)\s+(?P<n>\d+(?:[.,]\d+)?)\s*%?$")
_STATE_WORDS = [
    (r"(?:for |ficar |estiver )?(?:ligad[oa]s?|aces[oa]s?)|ligar|acender", "on"),
    (r"(?:for |ficar |estiver )?(?:desligad[oa]s?|apagad[oa]s?)|desligar|apagar", "off"),
    (r"(?:for |ficar |estiver )?abert[oa]s?|abrir", "open"),
    (r"(?:for |ficar |estiver )?fechad[oa]s?|fechar", "closed"),
]
_CONDITION = re.compile(r"\s+(?:so |somente |apenas )?se\s+(?P<e>.+?)\s+estiver\s+(?P<s>\S+)$")
_VERBS = [
    (r"(?:lig|acend)\w*", "turn_on"), (r"(?:deslig|apag)\w*", "turn_off"), (r"(?:altern|invert)\w*", "toggle"),
    (r"abr\w*", "open_cover"), (r"fech\w*", "close_cover"),
]
_NOTIFY = re.compile(r"^(?:me\s+)?(?:avis\w*|notifi\w*|alert\w*)(?:\s+(?:que|de que|com)\s*:?)?\s*(?P<m>.*)$")
_SCENE = re.compile(r"^(?:ativ\w*|aplic\w*|lig\w*|use|usar)\s+(?:a\s+)?cena\s+(?P<n>.+)$")


def _state_word(text: str) -> str | None:
    return next((value for pattern, value in _STATE_WORDS if re.fullmatch(pattern, text)), None)


def _entity(core: HomeCore, text: str, what: str) -> State:
    found = core.find(text)
    if found is None:
        raise HomeError(f"não conheço {what} «{text.strip()}». Veja o que existe com: liste os aparelhos da casa")
    return found


def _parse_trigger(text: str, core: HomeCore) -> dict[str, Any]:
    match = _TIME.match(text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        if hour > 23 or minute > 59:
            raise HomeError("horário inválido")
        return {"platform": "time", "at": f"{hour:02d}:{minute:02d}"}
    body = _WHEN.sub("", text, count=1)
    for pattern, key in ((_ABOVE, "above"), (_BELOW, "below")):
        match = pattern.match(body)
        if match:
            state = _entity(core, match.group("e"), "o sensor")
            return {"platform": "numeric_state", "entity_id": state.entity_id,
                    key: float(match.group("n").replace(",", "."))}
    words = body.split()
    for size in (3, 2, 1):
        if len(words) > size:
            value = _state_word(" ".join(words[-size:]))
            if value:
                state = _entity(core, " ".join(words[:-size]), "o aparelho")
                return {"platform": "state", "entity_id": state.entity_id, "to": value}
    raise HomeError(
        "não entendi o gatilho. Exemplos: quando a luz da sala ligar · quando a ram passar de 90 · todo dia às 22:00"
    )


def _parse_action(text: str, core: HomeCore) -> dict[str, Any]:
    match = _SCENE.match(text)
    if match:
        return {"action": "scene.turn_on", "entity_id": _slug(match.group("n"))}
    match = _NOTIFY.match(text)
    if match:
        return {"action": "notify.notify", "data": {"message": match.group("m").strip()}}
    for pattern, service in _VERBS:
        match = re.match(rf"^{pattern}\s+(?P<e>.+)$", text)
        if match:
            state = _entity(core, match.group("e"), "o aparelho")
            if state.domain in SECURE_DOMAINS:
                raise HomeError("fechadura e alarme não entram em automação: essas ações pedem você, com código")
            if state.domain == "cover" and service in {"turn_on", "turn_off"}:
                service = "open_cover" if service == "turn_on" else "close_cover"
            return {"action": f"{state.domain}.{service}", "entity_id": state.entity_id}
    raise HomeError(f"não entendi a ação «{text}». Exemplos: ligue a luz da cozinha · ative a cena cinema · me avise")


def parse_rule(rule: str, core: HomeCore) -> dict[str, Any]:
    """"quando a luz da sala ligar, desligue a tv" → gatilho, condições e ações."""
    folded = " ".join(fold(rule or "").split()).strip(" .!")
    parts = [part for part in _SPLIT.split(folded, maxsplit=1) if part]
    if len(parts) != 2:
        raise HomeError("uma automação tem gatilho e ação separados por vírgula: quando X, faça Y")
    head, tail = parts
    conditions = []
    match = _CONDITION.search(head)
    if match:
        value = _state_word(match.group("s"))
        if value is None:
            raise HomeError(f"não entendi a condição «{match.group(0).strip()}»")
        conditions.append({"entity_id": _entity(core, match.group("e"), "o aparelho").entity_id, "state": value})
        head = head[:match.start()]
    trigger = _parse_trigger(head.strip(), core)
    if _NOTIFY.match(tail):
        # O texto do aviso pode ter "e" no meio; ele é uma ação só.
        actions = [_parse_action(tail, core)]
    else:
        actions = []
        verb = ""
        for part in (piece.strip() for piece in re.split(r"\s+e\s+", tail)):
            if not part:
                continue
            try:
                actions.append(_parse_action(part, core))
                verb = part.split()[0]
            except HomeError:
                # "ligue a luz da sala e a luz da cozinha": o segundo herda o verbo do primeiro.
                if not verb or _NOTIFY.match(verb):
                    raise
                actions.append(_parse_action(f"{verb} {part}", core))
    if not actions:
        raise HomeError("faltou a ação")
    return {"trigger": trigger, "conditions": conditions, "actions": actions, "mode": "single"}


def describe(spec: dict[str, Any], core: HomeCore) -> str:
    def label(entity_id: str) -> str:
        state = core.get(entity_id)
        return state.name if state else entity_id

    trigger = spec["trigger"]
    if trigger["platform"] == "time":
        when = f"todo dia às {trigger['at']}"
    elif trigger["platform"] == "state":
        when = f"quando {label(trigger['entity_id'])} passar para {trigger['to']}"
    else:
        key = "above" if "above" in trigger else "below"
        when = f"quando {label(trigger['entity_id'])} {'passar de' if key == 'above' else 'cair abaixo de'} {trigger[key]:g}"
    for condition in spec.get("conditions", []):
        when += f", se {label(condition['entity_id'])} estiver {condition['state']}"
    steps = []
    for step in spec["actions"]:
        if step["action"] == "notify.notify":
            steps.append(f"avisar «{step['data']['message'] or 'automação disparada'}»")
        elif step["action"] == "scene.turn_on":
            steps.append(f"ativar a cena {step['entity_id']}")
        else:
            steps.append(f"{step['action']} em {label(step['entity_id'])}")
    return f"{when} → {'; '.join(steps)}"


# ----------------------------------------------------------------- relógio


class HomeEngine:
    """Fio que faz o papel do relógio do núcleo: lê os sensores do PC e confere os horários."""

    def __init__(self, core: HomeCore, interval: float = 20.0):
        self.core = core
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def step(self) -> None:
        for read in (self.core.poll_pc, self.core.sync_hue):
            try:
                read()
            except Exception:  # noqa: BLE001 — sensor ou ponte que falha não para o relógio
                pass
        self.core.tick()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                self.step()
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=loop, daemon=True, name="infinite-casa")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def core_for(ctx: Any) -> HomeCore:
    """O núcleo desta conversa: o que o agente abriu, ou o da pasta de dados."""
    existing = getattr(ctx, "home", None)
    if existing is not None:
        return existing
    agent = getattr(ctx, "agent", None)
    directory = getattr(agent, "offline_dir", None) or getattr(ctx.config, "data_dir", None)
    if directory is None:
        raise HomeError("sem pasta de dados para a casa")
    return HomeCore.for_dir(Path(directory))
