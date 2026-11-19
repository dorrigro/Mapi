"""Casa conectada: núcleo próprio + Home Assistant + descoberta na rede local.

Uma entidade que existe no núcleo deste PC (`homecore.py`) é controlada por ele,
sem servidor nenhum. As demais vão para o Home Assistant, se ele estiver
configurado (ele fala com Zigbee, Z-Wave, Wi-Fi, Matter, MQTT…). O Infinite
também descobre aparelhos que anunciam via SSDP/UPnP e pontes Hue.

Fechaduras e alarmes têm ferramenta própria (nível 3: aprovação + código).
"""

from __future__ import annotations

import os
import socket
import time
from typing import Any

import httpx

from .tools import Tool, ToolContext, ToolError, _schema, _str, _truncate

MEDIA_ACTIONS = {"play", "pause", "next", "previous", "volume", "mute", "source"}
SIMPLE_ACTIONS = {"on", "off", "toggle"}
COVER_ACTIONS = {"open", "close", "stop"}
SECURE_ACTIONS = {"lock", "unlock", "arm_home", "arm_away", "arm_night", "disarm"}


def _settings(cfg) -> tuple[str, str]:
    section = cfg.integrations.get("home_assistant", {})
    url = str(section.get("url", "")).rstrip("/")
    token = str(section.get("token") or "") or os.environ.get(
        section.get("token_env", "MAPI_HA_TOKEN"), ""
    )
    return url, token


def _client(cfg) -> tuple[str, dict[str, str]]:
    url, token = _settings(cfg)
    if not url or not token:
        raise ToolError(
            "Home Assistant não configurado: preencha [integrations.home_assistant].url "
            "e defina MAPI_HA_TOKEN no ambiente"
        )
    return url, {"Authorization": f"Bearer {token}"}


def _call(cfg, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    url, headers = _client(cfg)
    try:
        response = httpx.request(method, f"{url}{path}", headers=headers, json=payload, timeout=25)
        response.raise_for_status()
        return response.json() if response.content else {}
    except httpx.HTTPError as exc:
        raise ToolError(f"Home Assistant falhou: {exc}") from None


def _local_core(ctx: ToolContext):
    """O núcleo da casa deste PC (`homecore.py`), ou None se não der para abrir."""
    try:
        from .homecore import core_for

        return core_for(ctx)
    except Exception:  # noqa: BLE001 — sem núcleo local, segue só com o Home Assistant
        return None


def _ha_configured(cfg) -> bool:
    url, token = _settings(cfg)
    return bool(url and token)


def home_list(args: dict[str, Any], ctx: ToolContext) -> str:
    domain = str(args.get("domain", "")).strip().lower()
    query = str(args.get("query", "")).strip().lower()
    core = _local_core(ctx)
    local: list[str] = []
    if core is not None:
        from .hometools import line_for

        local = [line_for(core, state.entity_id) for state in core.listing(domain, query)]
    if not _ha_configured(ctx.config):
        if not local:
            return "nenhuma entidade encontrada na casa deste PC. Crie uma com: adicione o aparelho luz da sala."
        return _truncate(f"Casa deste PC, {len(local)} entidade(s):\n" + "\n".join(local))
    states = _call(ctx.config, "GET", "/api/states")
    lines: list[str] = []
    for item in states:
        entity = str(item.get("entity_id", ""))
        attributes = item.get("attributes") or {}
        name = str(attributes.get("friendly_name") or entity)
        if domain and not entity.startswith(f"{domain}."):
            continue
        if query and query not in entity.lower() and query not in name.lower():
            continue
        lines.append(f"- {entity} · {name} · {item.get('state')}")
    if not lines and not local:
        return "nenhuma entidade encontrada"
    header = f"Home Assistant, {len(lines)} entidade(s):"
    text = header + "\n" + "\n".join(sorted(lines))
    if local:
        text += f"\nCasa deste PC, {len(local)} entidade(s):\n" + "\n".join(local)
    return _truncate(text)


def _missing(entity: str) -> ToolError:
    return ToolError(
        f"não existe {entity} na casa deste PC e o Home Assistant não está configurado. "
        "Crie o aparelho com: adicione o aparelho luz da sala."
    )


def _service_for(domain: str, action: str) -> tuple[str, dict[str, Any]]:
    if action in SIMPLE_ACTIONS:
        return f"turn_{action}", {}
    if action in COVER_ACTIONS:
        return {
            "open": "open_cover",
            "close": "close_cover",
            "stop": "stop_cover",
        }[action], {}
    if action in MEDIA_ACTIONS:
        return {
            "play": "media_play",
            "pause": "media_pause",
            "next": "media_next_track",
            "previous": "media_previous_track",
            "mute": "volume_mute",
            "volume": "volume_set",
            "source": "select_source",
        }[action], {}
    raise ToolError(f"ação '{action}' não suportada para {domain}")


def home_set(args: dict[str, Any], ctx: ToolContext) -> str:
    entity = str(args.get("entity_id", "")).strip()
    if "." not in entity:
        raise ToolError("entity_id inválido (ex.: light.sala)")
    domain, _object = entity.split(".", 1)
    if domain in {"lock", "alarm_control_panel"}:
        raise ToolError("fechadura/alarme usam a ferramenta home_secure (nível 3)")
    action = str(args.get("action", "")).strip().lower()
    core = _local_core(ctx)
    if core is not None and core.get(entity) is not None:
        from .hometools import local_set

        return local_set(core, entity, action, args)
    if not _ha_configured(ctx.config):
        raise _missing(entity)
    service, payload = _service_for(domain, action)
    payload["entity_id"] = entity

    if action == "volume":
        volume = float(args.get("value") or 0.5)
        payload["volume_level"] = max(0.0, min(volume, 1.0))
    elif action == "source":
        source = str(args.get("value", "")).strip()
        if not source:
            raise ToolError("informe a fonte em value")
        payload["source"] = source
    elif action == "mute":
        payload["is_volume_muted"] = bool(args.get("value", True))
    elif domain == "climate" and action in {"on", "off"}:
        service = "turn_on" if action == "on" else "turn_off"
    elif domain == "light" and args.get("brightness_pct") is not None:
        pct = max(0, min(int(args["brightness_pct"]), 100))
        payload["brightness_pct"] = pct
    elif domain == "climate" and args.get("temperature") is not None:
        service = "set_temperature"
        payload["temperature"] = float(args["temperature"])

    _call(ctx.config, "POST", f"/api/services/{domain}/{service}", payload)
    return f"{entity}: {action} executado"


def home_secure(args: dict[str, Any], ctx: ToolContext) -> str:
    entity = str(args.get("entity_id", "")).strip()
    if "." not in entity:
        raise ToolError("entity_id inválido (ex.: lock.porta)")
    domain = entity.split(".", 1)[0]
    action = str(args.get("action", "")).strip().lower()
    if domain == "lock":
        if action not in {"lock", "unlock"}:
            raise ToolError("para lock use lock ou unlock")
        service = action
    elif domain == "alarm_control_panel":
        if action not in SECURE_ACTIONS:
            raise ToolError("ação inválida para alarme")
        service = action
    elif domain == "cover":
        if action not in COVER_ACTIONS:
            raise ToolError("ação inválida para portão")
        service = {"open": "open_cover", "close": "close_cover", "stop": "stop_cover"}[action]
    else:
        raise ToolError("home_secure serve para lock, alarm_control_panel ou cover de portão")
    core = _local_core(ctx)
    if core is not None and core.get(entity) is not None:
        from .hometools import local_secure

        return local_secure(core, entity, action)
    if not _ha_configured(ctx.config):
        raise _missing(entity)
    _call(ctx.config, "POST", f"/api/services/{domain}/{service}", {"entity_id": entity})
    return f"{entity}: {action} executado (aprovado com código)"


def _ssdp(timeout: float = 2.5) -> list[str]:
    message = "\r\n".join(
        [
            "M-SEARCH * HTTP/1.1",
            "HOST: 239.255.255.250:1900",
            'MAN: "ssdp:discover"',
            "MX: 2",
            "ST: ssdp:all",
            "",
            "",
        ]
    ).encode("ascii")
    found: dict[str, str] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.5)
        sock.sendto(message, ("239.255.255.250", 1900))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, address = sock.recvfrom(65535)
            except socket.timeout:
                continue
            text = data.decode("utf-8", errors="replace")
            headers: dict[str, str] = {}
            for line in text.splitlines()[1:]:
                if ":" in line:
                    key, value = line.split(":", 1)
                    headers[key.strip().lower()] = value.strip()
            usn = headers.get("usn") or headers.get("st") or address[0]
            if usn in found:
                continue
            label = headers.get("server") or headers.get("st") or "dispositivo"
            location = headers.get("location", "")
            found[usn] = f"{address[0]} · {label}" + (f" · {location}" if location else "")
    finally:
        sock.close()
    return list(found.values())


def _hue_bridges() -> list[str]:
    try:
        response = httpx.get("https://discovery.meethue.com", timeout=8)
        if response.status_code >= 400:
            return []
        return [
            f"Hue Bridge {item.get('id', '?')[:8]} · {item.get('internalipaddress', '?')}"
            for item in response.json()
        ]
    except (httpx.HTTPError, ValueError):
        return []


def home_discover(args: dict[str, Any], ctx: ToolContext) -> str:
    lines = ["descoberta na rede local:"]
    try:
        devices = _ssdp()
    except OSError as exc:
        devices = []
        lines.append(f"- SSDP indisponível: {exc}")
    if devices:
        lines.append(f"- {len(devices)} aparelho(s) SSDP/UPnP:")
        lines.extend(f"  - {item}" for item in devices[:25])
    else:
        lines.append("- SSDP: nenhum anúncio recebido (firewall ou rede isolada)")
    bridges = _hue_bridges()
    if bridges:
        lines.append("- pontes Hue:")
        lines.extend(f"  - {item}" for item in bridges)
    url, token = _settings(ctx.config)
    lines.append(f"- Home Assistant: {'configurado' if url and token else 'não configurado'}")
    lines.append(
        "Para controlar TV, luz, fechadura e alarme de forma uniforme, conecte os aparelhos "
        "ao Home Assistant e informe a URL + token no config."
    )
    return "\n".join(lines)


def build_smarthome_tools() -> list[Tool]:
    return [
        Tool(
            "home_list",
            "Lista entidades do Home Assistant (luzes, TVs, tomadas, sensores, fechaduras, alarmes).",
            _schema(
                {"domain": _str("filtro: light, media_player, lock…"), "query": _str("busca por nome")},
                [],
            ),
            home_list,
            group="home",
        ),
        Tool(
            "home_set",
            "Controla luz, tomada, TV/media player, climatização ou cortina pelo Home Assistant.",
            _schema(
                {
                    "entity_id": _str("ex.: light.sala, media_player.tv"),
                    "action": _str("on | off | toggle | play | pause | next | previous | volume | mute | source | open | close | stop"),
                    "value": _str("fonte ou volume (0..1)"),
                    "brightness_pct": {"type": "integer", "description": "brilho 0..100"},
                    "temperature": {"type": "number", "description": "temperatura desejada"},
                },
                ["entity_id", "action"],
            ),
            home_set,
            group="home",
        ),
        Tool(
            "home_secure",
            "Abre/fecha fechadura, arma/desarma alarme ou abre portão. Nível 3: aprovação + código.",
            _schema(
                {
                    "entity_id": _str("ex.: lock.porta, alarm_control_panel.casa, cover.portao"),
                    "action": _str("lock | unlock | arm_home | arm_away | arm_night | disarm | open | close"),
                },
                ["entity_id", "action"],
            ),
            home_secure,
            group="home",
        ),
        Tool(
            "home_discover",
            "Descobre na rede local aparelhos que anunciam SSDP/UPnP e pontes Philips Hue, além de "
            "checar se o Home Assistant está configurado.",
            _schema({}, []),
            home_discover,
            group="home",
        ),
    ]
