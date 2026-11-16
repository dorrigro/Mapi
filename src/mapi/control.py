"""O agente lê e muda configuração, instala pacotes e vê a internet — sem editar código."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
import time
from typing import Any

import httpx

from .config import (
    get_path,
    load_overlay,
    overlay_path,
    parse_value,
    refresh,
    save_overlay,
    set_path,
)
from .tools import Tool, ToolContext, ToolError, _schema, _str

EXTRAS = {
    "voice": "voice",
    "voz": "voice",
    "server": "server",
    "servidor": "server",
    "desktop": "desktop",
    "painel": "desktop",
    "docs": "docs",
    "documentos": "docs",
    "generation": "generation",
    "geracao": "generation",
    "pc": "pc",
    "archives": "archives",
    "vision": "vision",
    "visao": "vision",
}

_SECRET = re.compile(r"password|token|secret|api[_-]?key|credential", re.I)
_ALIASES = {
    "humor": "identity.humor",
    "tts_pitch": "voice.tts_pitch",
    "tts_rate": "voice.tts_rate",
    "tts_backend": "voice.tts_backend",
    "wake_word": "voice.wake_word",
    "max_results": "search.max_results",
    "search_provider": "search.provider",
}
_PKG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:==[A-Za-z0-9._+-]+)?$")
_HUB_LOCK = threading.Lock()


def _redact(key: str, value: Any) -> Any:
    if _SECRET.search(key) and value not in (None, "", False, True):
        return "(definido; use variável de ambiente, não o TOML)"
    if isinstance(value, dict):
        return {str(child): _redact(f"{key}.{child}", item) for child, item in value.items()}
    return value


def config_get(args: dict[str, Any], ctx: ToolContext) -> str:
    key = str(args.get("key") or "").strip().strip(".")
    tree = dict(ctx.config.raw)
    if key:
        value = get_path(tree, key)
        if value is None:
            raise ToolError(f"não achei a chave {key}")
        return f"{key} = {_redact(key, value)!r}"
    interesting = {
        name: _redact(name, tree.get(name))
        for name in ("identity", "directives", "voice", "search", "server", "approvals", "generation", "email")
        if name in tree
    }
    overlay = overlay_path(ctx.config.root, ctx.config.data_dir)
    lines = ["Configuração viva (mapa.toml + data/config.local.toml):"]
    for name, value in interesting.items():
        lines.append(f"[{name}] {value}")
    lines.append(f"overlay: {overlay} ({'existe' if overlay.exists() else 'ainda vazio'})")
    return "\n".join(lines)


def config_set(args: dict[str, Any], ctx: ToolContext) -> str:
    key = str(args.get("key") or "").strip().strip(".")
    key = _ALIASES.get(key, _ALIASES.get(key.lower(), key))
    if not key:
        raise ToolError("diga a chave (ex.: voice.tts_pitch)")
    if _SECRET.search(key):
        raise ToolError("segredo não entra no TOML: use variável de ambiente")
    value = parse_value(str(args.get("value", "")))
    if key in {"identity.personal_only", "directives.personal_only"} and value is False:
        raise ToolError("personal_only permanece ligado: este Infinite é só seu")
    path = overlay_path(ctx.config.root, ctx.config.data_dir)
    overlay = load_overlay(path)
    set_path(overlay, key, value)
    save_overlay(path, overlay)
    refresh(ctx.config)
    actual = get_path(ctx.config.raw, key)
    return f"gravei {key} = {actual!r} em {path.name} (sem mexer no código). Vale daqui pra frente."


def internet_status(args: dict[str, Any], ctx: ToolContext) -> str:
    probes = [
        ("1.1.1.1", "https://1.1.1.1", 3.0),
        ("busca", "https://duckduckgo.com", 5.0),
    ]
    lines = []
    online = False
    for name, url, timeout in probes:
        started = time.monotonic()
        try:
            response = httpx.get(url, headers={"User-Agent": "Infinite/0.1"}, follow_redirects=True, timeout=timeout)
            ms = (time.monotonic() - started) * 1000
            ok = response.status_code < 500
            online = online or ok
            lines.append(f"- {name}: {'ok' if ok else 'falhou'} HTTP {response.status_code} · {ms:.0f} ms")
        except httpx.HTTPError as exc:
            lines.append(f"- {name}: offline ({type(exc).__name__})")
    provider = str(ctx.config.search.get("provider") or "duckduckgo")
    hub = "parado"
    remote = ctx.remote
    if remote is not None and hasattr(remote, "online"):
        counts = remote.online()
        hub = f"no ar · pc {counts.get('pc', 0)} · celular {counts.get('phone', 0)} · relógio {counts.get('watch', 0)}"
    elif _port_busy(int(ctx.config.server.get("port", 8765))):
        hub = f"porta {ctx.config.server.get('port', 8765)} em uso"
    header = "Internet: online" if online else "Internet: offline"
    return "\n".join(
        [
            header,
            f"pesquisa: {provider}",
            f"hub (celular/relógio): {hub}",
            *lines,
        ]
    )


def _port_busy(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.3)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    finally:
        sock.close()


def keep_online(args: dict[str, Any], ctx: ToolContext) -> str:
    net = internet_status({}, ctx)
    if ctx.remote is not None and hasattr(ctx.remote, "online"):
        return net + "\nO agente já está online neste processo (infinite --serve/--desktop)."
    agent = getattr(ctx, "agent", None)
    port = int(ctx.config.server.get("port", 8765))
    if _port_busy(port):
        return net + f"\nHub já escuta na porta {port}. Celular e relógio usam a LAN."
    if agent is None:
        return net + "\nPara ficar online para o celular: infinite --serve  (ou --desktop)."
    with _HUB_LOCK:
        if getattr(agent, "hub_thread", None) and agent.hub_thread.is_alive():
            return net + "\nHub já iniciado neste processo."
        from .server import Hub, MapiServer, RemoteApprover, run_server

        hub = Hub()
        server = MapiServer(ctx.config, hub)
        server.agent = agent
        agent.ctx.remote = hub
        ctx.remote = hub
        approver = RemoteApprover(hub, float(ctx.config.approvals.get("timeout_seconds", 180)))
        agent.broker.approver = approver
        host = str(ctx.config.server.get("host", "0.0.0.0"))
        tls = bool(ctx.config.server.get("tls", True))
        thread = threading.Thread(
            target=run_server, args=(server, host, port, tls), daemon=True, name="infinite-hub"
        )
        agent.hub_thread = thread
        thread.start()
    return net + f"\nHub iniciado na porta {port}. Celular: /  · relógio: /watch  · PC: /pc"


def pip_install(args: dict[str, Any], ctx: ToolContext) -> str:
    extra = str(args.get("extra") or "").strip().lower()
    package = str(args.get("package") or "").strip()
    if extra:
        name = EXTRAS.get(extra, extra)
        if name not in EXTRAS.values():
            raise ToolError(f"extra desconhecido: {extra}. Use: {', '.join(sorted(set(EXTRAS.values())))}")
        command = [sys.executable, "-m", "pip", "install", "-e", f".[{name}]"]
        label = f"extra [{name}]"
    elif package:
        if not _PKG.match(package) or package.startswith("-"):
            raise ToolError("pacote inválido (só nome pip, sem URL nem flags)")
        command = [sys.executable, "-m", "pip", "install", package]
        label = package
    else:
        raise ToolError("diga o extra (voice, generation, docs…) ou o pacote pip")
    try:
        result = subprocess.run(
            command,
            cwd=str(ctx.config.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=min(int(args.get("timeout") or 180), 300),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"pip excedeu o tempo instalando {label}") from None
    tail = (result.stdout or result.stderr or "").strip().splitlines()[-8:]
    if result.returncode != 0:
        raise ToolError(f"pip falhou em {label}:\n" + "\n".join(tail))
    return f"instalado {label} neste Python ({sys.executable}).\n" + "\n".join(tail)


def install_app(args: dict[str, Any], ctx: ToolContext) -> str:
    package = str(args.get("package") or "").strip()
    if not package or len(package) < 2:
        raise ToolError("qual programa instalar (nome do winget)?")
    if re.search(r"[;&|<>]", package):
        raise ToolError("nome de pacote inválido")
    command = [
        "winget",
        "install",
        "--accept-package-agreements",
        "--accept-source-agreements",
        "-e",
        "--name",
        package,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=min(int(args.get("timeout") or 180), 300),
        )
    except FileNotFoundError:
        raise ToolError("winget não está neste Windows") from None
    except subprocess.TimeoutExpired:
        raise ToolError("winget excedeu o tempo") from None
    tail = (result.stdout or result.stderr or "").strip().splitlines()[-12:]
    if result.returncode != 0:
        raise ToolError("winget falhou:\n" + "\n".join(tail))
    return f"winget instalou {package}.\n" + "\n".join(tail)


def build_control_tools() -> list[Tool]:
    return [
        Tool(
            "config_get",
            "Mostra a configuração viva do Infinite (TOML + overlay). Sem segredos.",
            _schema({"key": _str("chave pontilhada, ex.: voice.tts_pitch")}, []),
            config_get,
        ),
        Tool(
            "config_set",
            "Altera uma configuração sem editar código. Grava data/config.local.toml e vale na hora.",
            _schema(
                {"key": _str("ex.: voice.tts_pitch ou identity.humor"), "value": _str("novo valor")},
                ["key", "value"],
            ),
            config_set,
        ),
        Tool(
            "internet_status",
            "Diz se há internet, se a busca funciona e se o hub do celular/relógio está no ar.",
            _schema({}, []),
            internet_status,
        ),
        Tool(
            "keep_online",
            "Mantém o agente online: confere a internet e sobe o hub local se ainda não estiver rodando.",
            _schema({}, []),
            keep_online,
        ),
        Tool(
            "pip_install",
            "Instala extra do Infinite (voice, generation, docs…) ou um pacote pip neste Python.",
            _schema(
                {
                    "extra": _str("voice | generation | docs | server | desktop | pc | archives | vision"),
                    "package": _str("nome pip, ex.: pyttsx3"),
                    "timeout": {"type": "integer", "default": 180},
                },
                [],
            ),
            pip_install,
        ),
        Tool(
            "install_app",
            "Instala um programa do Windows via winget (pede aprovação).",
            _schema({"package": _str("nome visível no winget, ex.: Google Chrome")}, ["package"]),
            install_app,
        ),
    ]
