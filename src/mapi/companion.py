"""Companion Windows: o PC da casa executa o que a nuvem não consegue.

Abre um WebSocket de saída (`wss://dominio/ws`) com o token de aparelho e
`role=pc`. Sem port-forward. Sem o companion, o Infinite na nuvem continua
conversando; só o controle do Windows some.
"""

from __future__ import annotations

import json
from urllib.parse import urlparse, urlunparse

from .config import Config
from .memory import Memory
from .tools import ToolContext, ToolError, build_registry


def _ws_url(url: str) -> str:
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme in {"http", "ws"}:
        scheme = "ws"
    else:
        scheme = "wss"
    path = parsed.path if parsed.path and parsed.path != "/" else "/ws"
    if not path.endswith("/ws"):
        path = path.rstrip("/") + "/ws"
    return urlunparse((scheme, parsed.netloc, path, "", "", ""))


def run_companion(cfg: Config, url: str, token: str) -> int:
    try:
        import websockets
    except ImportError:
        print("erro: pip install websockets  (ou pip install -e \".[server]\")")
        return 1
    target = _ws_url(url)
    if not token:
        print("erro: informe --token (o mesmo do pareamento) ou INFINITE_COMPANION_TOKEN")
        return 1
    registry = build_registry(cfg)
    ctx = ToolContext(cfg, Memory(cfg.memory_path), remote=None)
    print(f"companion: conectando em {target}")
    print("Ctrl+C para sair. O Infinite na nuvem usa este PC só para janelas, apps e Defender.")

    async def session() -> None:
        import asyncio

        backoff = 1.0
        while True:
            try:
                async with websockets.connect(target, ping_interval=20, ping_timeout=20) as ws:
                    await ws.send(json.dumps({"type": "auth", "token": token, "role": "pc"}))
                    hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
                    if hello.get("type") != "ready":
                        print(f"companion: recusado ({hello})")
                        return
                    print("companion: ligado ao Infinite na nuvem")
                    backoff = 1.0
                    async for raw in ws:
                        try:
                            message = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if message.get("type") != "rpc":
                            continue
                        name = str(message.get("name") or "")
                        args = message.get("args") if isinstance(message.get("args"), dict) else {}
                        request_id = str(message.get("id") or "")
                        try:
                            result = registry.call(name, args, ctx)
                            status = "ok"
                        except ToolError as exc:
                            result, status = str(exc), "error"
                        except Exception as exc:  # noqa: BLE001
                            result, status = f"{type(exc).__name__}: {exc}", "error"
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "rpc_result",
                                    "id": request_id,
                                    "status": status,
                                    "result": result,
                                },
                                ensure_ascii=False,
                            )
                        )
            except Exception as exc:  # noqa: BLE001
                print(f"companion: queda ({type(exc).__name__}: {exc}); reconecta em {backoff:.0f}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    import asyncio

    try:
        asyncio.run(session())
    except KeyboardInterrupt:
        print()
    return 0
