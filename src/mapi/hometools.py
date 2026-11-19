"""Ferramentas do núcleo da casa (`homecore.py`): aparelhos, cenas, automações e histórico.

O controle em si (`home_set`, `home_secure`, `home_list`) continua em
`smarthome.py`, que escolhe entre este núcleo e um Home Assistant configurado.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .homecore import SECURE_DOMAINS, HomeCore, HomeError, core_for, describe

HUE_ACCOUNT = "hue.json"  # host e usuário da ponte, ao lado de casa.db
from .tools import Tool, ToolContext, ToolError, _schema, _str, _truncate

KIND_LABEL = {
    "virtual": "virtual (só o estado; não fala com aparelho)",
    "http": "http (liga e desliga por URL na rede local)",
    "mqtt": "mqtt (tópico de comando/estado no broker)",
    "hue": "hue (luz da ponte Philips Hue local)",
    "pc": "sensor deste PC",
    "automation": "automação",
}


def _core(ctx: ToolContext) -> HomeCore:
    try:
        return core_for(ctx)
    except HomeError as exc:
        raise ToolError(str(exc)) from None


def _guard(function):
    def wrapped(args: dict[str, Any], ctx: ToolContext) -> str:
        try:
            return function(args, ctx)
        except HomeError as exc:
            raise ToolError(str(exc)) from None

    wrapped.__name__ = function.__name__
    return wrapped


def _local(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).astimezone().strftime("%d/%m %H:%M:%S")
    except ValueError:
        return stamp


def line_for(core: HomeCore, entity_id: str) -> str:
    state = core.states[entity_id]
    kind = core.kinds.get(entity_id, "virtual")
    unit = str(state.attributes.get("unit_of_measurement") or "")
    extra = "".join(
        f" · {label} {state.attributes[key]}" for key, label in (("brightness_pct", "brilho"), ("temperature", "temp."))
        if key in state.attributes
    )
    return f"- {entity_id} · {state.name} · {state.state}{unit}{extra} · {kind}"


def _mqtt_topics(args: dict[str, Any]) -> dict[str, str]:
    """Tópicos MQTT do pedido. Só o tópico de comando no estilo Tasmota já deduz o de estado."""
    command = str(args.get("command_topic") or "").strip()
    state = str(args.get("state_topic") or "").strip()
    if command and not state and args.get("guess_state", True):
        if command.startswith("cmnd/"):
            state = "stat/" + command[len("cmnd/"):]
        elif command.endswith("/set"):
            state = command[: -len("/set")]
    return {
        "command_topic": command, "state_topic": state,
        "payload_on": str(args.get("payload_on") or "").strip(),
        "payload_off": str(args.get("payload_off") or "").strip(),
    }


@_guard
def home_add(args: dict[str, Any], ctx: ToolContext) -> str:
    core = _core(ctx)
    on_url, off_url = str(args.get("on_url") or "").strip(), str(args.get("off_url") or "").strip()
    topics = _mqtt_topics(args)
    if topics["command_topic"] or topics["state_topic"]:
        kind, config = "mqtt", topics
    elif on_url or off_url:
        kind, config = "http", {"on_url": on_url, "off_url": off_url}
    else:
        kind, config = "virtual", {}
    state = core.add_entity(str(args.get("name") or ""), str(args.get("domain") or ""), kind, config)
    if kind == "mqtt":
        saved = core.configs[state.entity_id]
        parts = [f"comando em {saved['command_topic']}"] if saved.get("command_topic") else []
        if saved.get("state_topic"):
            parts.append(f"estado lido de {saved['state_topic']} (o aparelho confirma)")
        else:
            parts.append("sem tópico de estado (estado presumido)")
        link = "" if core.mqtt is not None else " MQTT ainda não configurado: preencha [home.mqtt] host no mapi.toml."
        note = "MQTT: " + "; ".join(parts) + "." + link
    elif kind == "http":
        note = "Ele liga e desliga pelas URLs que você passou."
    else:
        note = (
            "É virtual: guardo e mostro o estado, mas não falo com um aparelho de verdade. "
            "Para controlar um aparelho, passe as URLs de ligar e desligar ou o tópico MQTT."
        )
    return f"Aparelho criado: {state.entity_id} ({state.name}), estado {state.state}. {note}"


@_guard
def hue_pair(args: dict[str, Any], ctx: ToolContext) -> str:
    """Pareia a ponte Hue (botão apertado) e importa as luzes dela."""
    from .homelink import HueBridge, HueError, save_hue_account

    core = _core(ctx)
    host = str(args.get("host") or "").strip()
    if not host:
        from .smarthome import _hue_bridges

        found = [line.rsplit("·", 1)[-1].strip() for line in _hue_bridges()]
        found = [item for item in found if item and item != "?"]
        if not found:
            raise ToolError("não achei ponte Hue; diga o IP dela (ex.: pareie a ponte hue 192.168.0.20)")
        host = found[0]
    bridge = HueBridge(host)
    try:
        bridge.pair()
        save_hue_account(core.path.parent / HUE_ACCOUNT, bridge.host, bridge.username)
        core.attach_hue(bridge)
        created = core.import_hue()
    except HueError as exc:
        raise ToolError(str(exc)) from None
    except Exception as exc:  # noqa: BLE001 — ponte fora do ar
        raise ToolError(f"a ponte Hue em {host} não respondeu ({type(exc).__name__})") from None
    lines = [f"Ponte Hue {bridge.host} pareada. {len(created)} luz(es) nova(s):"]
    lines += [line_for(core, state.entity_id) for state in created]
    return "\n".join(lines)


@_guard
def home_remove(args: dict[str, Any], ctx: ToolContext) -> str:
    core = _core(ctx)
    wanted = str(args.get("entity_id") or args.get("name") or "").strip()
    state = core.find(wanted)
    if state is None:
        raise ToolError(f"não achei o aparelho {wanted!r}")
    used = [
        item["name"] for item in core.automations.values()
        if state.entity_id in str(item["spec"])
    ]
    core.remove_entity(state.entity_id)
    warn = f" Atenção: ainda é citado em {len(used)} automação(ões): {', '.join(used)}." if used else ""
    return f"Aparelho removido: {state.entity_id} ({state.name}).{warn}"


@_guard
def home_history(args: dict[str, Any], ctx: ToolContext) -> str:
    core = _core(ctx)
    wanted = str(args.get("entity_id") or args.get("name") or "").strip()
    state = core.find(wanted)
    if state is None:
        raise ToolError(f"não achei {wanted!r} na casa deste PC")
    rows = core.history(state.entity_id, min(int(args.get("limit") or 15), 100))
    head = f"{state.name} ({state.entity_id}): agora {state.state}, desde {_local(state.last_changed)}."
    if not rows:
        return head + " Sem mudanças registradas."
    lines = [head, "Mudanças (mais recente primeiro):"]
    lines += [f"- {_local(stamp)} → {value}" + (f" · por {origin}" if origin else "") for stamp, value, origin in rows]
    return "\n".join(lines)


@_guard
def scene_save(args: dict[str, Any], ctx: ToolContext) -> str:
    core = _core(ctx)
    slug, states = core.save_scene(str(args.get("name") or ""))
    parts = [f"{core.states[entity].name} = {value['state']}" for entity, value in states.items()]
    return f"Cena «{args.get('name')}» salva (scene.{slug}) com o estado atual de {len(states)} aparelho(s): " + "; ".join(parts)


@_guard
def scene_activate(args: dict[str, Any], ctx: ToolContext) -> str:
    return _core(ctx).activate_scene(str(args.get("name") or ""), "usuário").capitalize() + "."


@_guard
def scene_list(args: dict[str, Any], ctx: ToolContext) -> str:
    scenes = _core(ctx).scenes()
    if not scenes:
        return "Nenhuma cena salva. Deixe os aparelhos como quer e diga: salve a cena cinema."
    lines = [f"{len(scenes)} cena(s):"]
    for slug, name, states in scenes:
        lines.append(f"- {name} (scene.{slug}): " + ", ".join(f"{entity}={value['state']}" for entity, value in states.items()))
    return "\n".join(lines)


@_guard
def automation_create(args: dict[str, Any], ctx: ToolContext) -> str:
    core = _core(ctx)
    rule = str(args.get("rule") or "").strip()
    if not rule:
        raise ToolError("diga a regra: quando X, faça Y")
    item = core.add_automation(rule, str(args.get("name") or ""))
    running = "" if getattr(ctx, "home", None) is not None else (
        " Ela só dispara com o Infinite aberto (REPL, painel, HUD, voz ou hub)."
    )
    return (
        f"Automação criada e ligada: automation.{item['slug']}.\n"
        f"{describe(item['spec'], core)}\n"
        f"Modo single: não dispara de novo enquanto está rodando.{running}"
    )


@_guard
def automation_list(args: dict[str, Any], ctx: ToolContext) -> str:
    core = _core(ctx)
    if not core.automations:
        return "Nenhuma automação. Exemplo: quando a luz da sala ligar, desligue a luz da cozinha."
    lines = [f"{len(core.automations)} automação(ões):"]
    for slug, item in core.automations.items():
        state = core.states[f"automation.{slug}"]
        last = state.attributes.get("last_triggered")
        lines.append(
            f"- {item['name']} · {'ligada' if state.state == 'on' else 'desligada'} · "
            f"{describe(item['spec'], core)} · último disparo: {_local(last) if last else 'nunca'}"
        )
    return _truncate("\n".join(lines))


@_guard
def automation_set(args: dict[str, Any], ctx: ToolContext) -> str:
    enabled = args.get("enabled", True)
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() not in {"false", "0", "nao", "não", "off", "desligada"}
    return _core(ctx).enable_automation(str(args.get("name") or ""), bool(enabled)).capitalize() + "."


@_guard
def automation_remove(args: dict[str, Any], ctx: ToolContext) -> str:
    return _core(ctx).remove_automation(str(args.get("name") or "")).capitalize() + "."


# ------------------------------------------- controle usado por smarthome.py

_SIMPLE = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}
_COVER = {"open": "open_cover", "close": "close_cover", "on": "open_cover", "off": "close_cover"}


def local_set(core: HomeCore, entity_id: str, action: str, args: dict[str, Any]) -> str:
    """`home_set` sobre uma entidade deste núcleo."""
    state = core.states[entity_id]
    domain = state.domain
    if domain in SECURE_DOMAINS:
        raise ToolError("fechadura/alarme usam a ferramenta home_secure (nível 3)")
    data: dict[str, Any] = {}
    if domain == "cover":
        service = _COVER.get(action)
    else:
        service = _SIMPLE.get(action)
        if args.get("brightness_pct") is not None and domain == "light":
            data["brightness_pct"] = max(0, min(int(args["brightness_pct"]), 100))
        if args.get("temperature") is not None and domain == "climate":
            data["temperature"] = float(args["temperature"])
    if service is None:
        raise ToolError(f"na casa deste PC, {state.name} aceita ligar, desligar e alternar (ação pedida: {action})")
    try:
        return core.call(f"{domain}.{service}", entity_id, data, "usuário")
    except HomeError as exc:
        raise ToolError(str(exc)) from None


def local_secure(core: HomeCore, entity_id: str, action: str) -> str:
    state = core.states[entity_id]
    service = {"open": "open_cover", "close": "close_cover"}.get(action, action) if state.domain == "cover" else action
    try:
        return core.call(f"{state.domain}.{service}", entity_id, {}, "usuário") + " (aprovado com código)"
    except HomeError as exc:
        raise ToolError(str(exc)) from None


def build_home_tools() -> list[Tool]:
    name = _str("nome ou entity_id (ex.: luz da sala, light.sala)")
    return [
        Tool(
            "home_add",
            "Cria um aparelho na casa deste PC: virtual (só estado), http (liga/desliga por URL local) "
            "ou mqtt (tópico de comando e de estado num broker; ex.: cmnd/sala/POWER).",
            _schema(
                {
                    "name": _str("nome falado, ex.: luz da sala"),
                    "domain": _str("opcional: light, switch, fan, cover, media_player, climate, lock, sensor"),
                    "on_url": _str("opcional: URL que liga (http://… na rede local)"),
                    "off_url": _str("opcional: URL que desliga"),
                    "command_topic": _str("opcional: tópico MQTT de comando (cmnd/sala/POWER, zigbee2mqtt/sala/set)"),
                    "state_topic": _str("opcional: tópico MQTT de estado; deduzido do de comando no estilo Tasmota/Z2M"),
                    "payload_on": _str("opcional: o que mandar para ligar (padrão ON)"),
                    "payload_off": _str("opcional: o que mandar para desligar (padrão OFF)"),
                },
                ["name"],
            ),
            home_add,
            group="home",
        ),
        Tool("home_remove", "Remove um aparelho criado na casa deste PC.", _schema({"name": name}, ["name"]),
             home_remove, group="home"),
        Tool("home_history", "Histórico de mudanças de estado de um aparelho ou sensor da casa deste PC.",
             _schema({"name": name}, ["name"]), home_history, group="home"),
        Tool("scene_save", "Salva uma cena com o estado atual dos aparelhos da casa deste PC.",
             _schema({"name": _str("nome da cena, ex.: cinema")}, ["name"]), scene_save, group="home"),
        Tool("scene_activate", "Ativa uma cena: leva os aparelhos aos estados guardados nela.",
             _schema({"name": _str("nome da cena")}, ["name"]), scene_activate, group="home"),
        Tool("scene_list", "Lista as cenas salvas.", _schema({}, []), scene_list, group="home"),
        Tool(
            "automation_create",
            "Cria uma automação (gatilho, condição, ação) que roda sozinha enquanto o Infinite está aberto. "
            "Ex.: quando a luz da sala ligar, desligue a luz da cozinha · todo dia às 22:00, ative a cena noite.",
            _schema({"rule": _str("quando X, faça Y"), "name": _str("opcional: nome da automação")}, ["rule"]),
            automation_create,
            group="home",
        ),
        Tool("automation_list", "Lista as automações da casa deste PC.", _schema({}, []), automation_list, group="home"),
        Tool(
            "automation_set",
            "Liga ou desliga uma automação sem apagá-la.",
            _schema({"name": _str("nome da automação"), "enabled": {"type": "boolean", "default": True}}, ["name"]),
            automation_set,
            group="home",
        ),
        Tool("automation_remove", "Apaga uma automação.", _schema({"name": _str("nome da automação")}, ["name"]),
             automation_remove, group="home"),
        Tool(
            "hue_pair",
            "Pareia a ponte Philips Hue da rede local (aperte o botão dela antes) e importa as luzes.",
            _schema({"host": _str("opcional: IP da ponte; sem ele, procuro a ponte")}, []),
            hue_pair,
            group="home",
        ),
    ]
