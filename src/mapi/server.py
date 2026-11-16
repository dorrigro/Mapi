"""Servidor local: PC, celular e relógio falam com o cérebro neste computador.

O agente só roda nesta máquina. Os aparelhos são clientes (PWA / painel) na
LAN: pareamento com código de 6 dígitos ou QR. Nada disso passa por nuvem.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import hashlib
import ipaddress
import json
import secrets
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from . import __version__
from .paths import bundle_root
from .permissions import ConsoleApprover
from .voice import Listener

WEB_DIR = bundle_root() / "web"
MAX_AUDIO_BYTES = 20_000_000
MAX_TEXT_CHARS = 8_000
HTTP_PER_MINUTE = 240
WS_PER_MINUTE = 60
DEVICE_KINDS = ("pc", "phone", "watch")
WATCH_UA = ("watch", "wear os", "wearos", "tizen")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), payment=(), usb=()",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
        "connect-src 'self' ws: wss:; script-src 'self'; style-src 'self'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_device(value: str | None, default: str = "phone") -> str:
    kind = str(value or default).lower().strip()
    return kind if kind in DEVICE_KINDS else default


def _loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header.split(" ", 1)[1].strip()
    return ""


def _watch_ua(value: str | None) -> bool:
    text = (value or "").lower()
    return any(marker in text for marker in WATCH_UA)


class DeviceStore:
    """Tokens de aparelhos pareados. Só o hash fica em disco, com o tipo (pc/phone/watch)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.tokens: dict[str, str] = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
            if isinstance(data.get("devices"), dict):
                self.tokens = {
                    str(key): normalize_device(kind) for key, kind in data["devices"].items()
                }
            elif isinstance(data.get("tokens"), list):
                self.tokens = {str(item): "phone" for item in data["tokens"]}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"devices": dict(self.tokens)}, indent=2), encoding="utf-8"
        )

    def add(self, token: str, kind: str = "phone") -> str:
        kind = normalize_device(kind)
        self.tokens[_hash(token)] = kind
        self._save()
        return kind

    def valid(self, token: str) -> str | None:
        if not token:
            return None
        return self.tokens.get(_hash(token))

    def counts(self) -> dict[str, int]:
        tally = {kind: 0 for kind in DEVICE_KINDS}
        for kind in self.tokens.values():
            if kind in tally:
                tally[kind] += 1
        return tally

    def revoke_all(self) -> None:
        self.tokens.clear()
        self._save()


class Hub:
    """Ponte entre o agente (thread) e os aparelhos conectados (asyncio)."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: dict[WebSocket, str] = {}
        self._approvals: dict[str, asyncio.Future] = {}
        self._frames: dict[str, asyncio.Future] = {}
        self._last_frame: bytes | None = None
        self._last_frame_at = 0.0
        self.on_notify: Any = None

    # ------------------------------------------------------------ conexões
    @property
    def has_clients(self) -> bool:
        return bool(self.clients)

    def attach(self, websocket: WebSocket, device: str = "phone") -> None:
        self.clients[websocket] = normalize_device(device)

    def detach(self, websocket: WebSocket) -> None:
        self.clients.pop(websocket, None)

    def online(self) -> dict[str, int]:
        tally = {kind: 0 for kind in DEVICE_KINDS}
        for kind in self.clients.values():
            if kind in tally:
                tally[kind] += 1
        return tally

    async def broadcast(self, payload: dict[str, Any], devices: set[str] | None = None) -> None:
        if not self.clients:
            return
        message = json.dumps(payload, ensure_ascii=False, default=str)
        dead = []
        for websocket, kind in list(self.clients.items()):
            if devices is not None and kind not in devices:
                continue
            try:
                await websocket.send_text(message)
            except Exception:  # noqa: BLE001
                dead.append(websocket)
        for websocket in dead:
            self.clients.pop(websocket, None)

    def publish(self, payload: dict[str, Any]) -> None:
        """Chamável de qualquer thread."""
        if self.loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(self.broadcast(payload), self.loop)
        except RuntimeError:
            pass

    # ---------------------------------------------------------- aprovações
    async def _ask(self, tool: str, args: dict, level: int, timeout: float) -> bool:
        request_id = secrets.token_hex(4)
        future = self.loop.create_future()  # type: ignore[union-attr]
        self._approvals[request_id] = future
        payload = {
            "type": "approval_request",
            "id": request_id,
            "tool": tool,
            "args": args,
            "level": level,
        }
        await self.broadcast(payload)
        if callable(self.on_notify):
            try:
                self.on_notify(
                    "Infinite: autorizar",
                    f"{tool} (nível {level})",
                    {"kind": "approval", "id": request_id, "level": level, "tool": tool},
                )
            except Exception:  # noqa: BLE001 — push não derruba a aprovação
                pass
        try:
            return bool(await asyncio.wait_for(future, timeout))
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return False
        finally:
            self._approvals.pop(request_id, None)

    def request_approval(self, tool: str, args: dict, level: int, timeout: float) -> bool | None:
        """None = nenhum aparelho conectado; o chamador decide o fallback."""
        if not self.has_clients or self.loop is None:
            return None
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._ask(tool, args, level, timeout), self.loop
            )
            return bool(future.result(timeout + 10))
        except (concurrent.futures.TimeoutError, RuntimeError):
            return False

    def resolve_approval(self, request_id: str, decision: bool) -> None:
        future = self._approvals.get(request_id)
        if future is not None and not future.done():
            future.set_result(bool(decision))

    # -------------------------------------------------------------- câmera
    async def _request_frame(self, timeout: float) -> bytes | None:
        request_id = secrets.token_hex(4)
        future = self.loop.create_future()  # type: ignore[union-attr]
        self._frames[request_id] = future
        cameras = {ws for ws, kind in self.clients.items() if kind in {"phone", "pc"}}
        if cameras:
            message = json.dumps({"type": "need_frame", "id": request_id}, ensure_ascii=False)
            for websocket in cameras:
                try:
                    await websocket.send_text(message)
                except Exception:  # noqa: BLE001
                    self.clients.pop(websocket, None)
        else:
            await self.broadcast({"type": "need_frame", "id": request_id})
        try:
            return await asyncio.wait_for(future, timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None
        finally:
            self._frames.pop(request_id, None)

    def grab_frame(self, timeout: float = 20.0) -> bytes | None:
        if not self.has_clients or self.loop is None:
            return None
        if self._last_frame and (time.time() - self._last_frame_at) < 1.5:
            return self._last_frame
        try:
            future = asyncio.run_coroutine_threadsafe(self._request_frame(timeout), self.loop)
            return future.result(timeout + 5)
        except (concurrent.futures.TimeoutError, RuntimeError):
            return None

    def deliver_frame(self, request_id: str, data: bytes) -> None:
        self._last_frame = data
        self._last_frame_at = time.time()
        future = self._frames.get(request_id)
        if future is not None and not future.done():
            future.set_result(data)


class RemoteApprover:
    """Aprovação no PC, no celular ou no relógio; cai para o terminal se ninguém estiver ligado."""

    def __init__(self, hub: Hub, timeout: float = 180.0):
        self.hub = hub
        self.timeout = timeout
        self.fallback = ConsoleApprover()

    def ask(self, tool: str, args: dict[str, Any], level: int) -> bool:
        result = self.hub.request_approval(tool, args, level, self.timeout)
        if result is None:
            return self.fallback.ask(tool, args, level)
        return result


class MapiServer:
    def __init__(self, cfg, hub: Hub):
        self.cfg = cfg
        self.hub = hub
        self.agent: Any = None
        self.devices = DeviceStore(cfg.data_dir / "devices.json")
        self.pair_code = f"{secrets.randbelow(900_000) + 100_000}"
        self.listener = Listener(cfg)
        self._run_lock: asyncio.Lock | None = None
        self._pair_attempts: dict[str, list[float]] = {}
        self._http_hits: dict[str, list[float]] = {}
        self._ws_hits: dict[str, list[float]] = {}
        self.app = self._build()

    # ------------------------------------------------------------- proteção
    def _client_allowed(self, host: str | None) -> bool:
        """Por padrão, só rede local. Uso pessoal nunca abre a internet de fora."""
        from .directives import enabled

        if bool(self.cfg.server.get("allow_public", False)) and not enabled(self.cfg, "personal_only"):
            return True
        if not host:
            return True
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return True  # TestClient / socket local
        return address.is_private or address.is_loopback or address.is_link_local

    @staticmethod
    def _rate_ok(bucket: dict[str, list[float]], key: str, limit: int, window: float = 60.0) -> bool:
        now = time.time()
        hits = [stamp for stamp in bucket.get(key, []) if now - stamp < window]
        if len(hits) >= limit:
            bucket[key] = hits
            return False
        hits.append(now)
        bucket[key] = hits
        if len(bucket) > 512:
            for stale in [k for k, v in bucket.items() if not v or now - v[-1] > window]:
                bucket.pop(stale, None)
        return True

    # -------------------------------------------------------------- eventos
    def on_event(self, kind: str, data: Any) -> None:
        payload: dict[str, Any] = {"type": "event", "kind": kind}
        if kind == "tool":
            name, args = data
            payload.update({"name": name, "args": args})
        elif kind == "denied":
            name, reason = data
            payload.update({"name": name, "reason": reason})
        elif kind == "model":
            payload["model"] = data
        self.hub.publish(payload)

    # ----------------------------------------------------------------- app
    def _build(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            self.hub.loop = asyncio.get_running_loop()
            self._run_lock = asyncio.Lock()
            yield

        app = FastAPI(
            title=self.cfg.identity.get("name", "Infinite"),
            version=__version__,
            lifespan=lifespan,
        )

        @app.middleware("http")
        async def harden(request: Request, call_next):
            client = request.client.host if request.client else "?"
            if not self._client_allowed(client):
                return JSONResponse({"error": "acesso apenas pela rede local"}, status_code=403)
            if request.url.path != "/api/health" and not self._rate_ok(
                self._http_hits, client, HTTP_PER_MINUTE
            ):
                return JSONResponse({"error": "muitas requisições"}, status_code=429)
            response = await call_next(request)
            for name, value in SECURITY_HEADERS.items():
                response.headers.setdefault(name, value)
            response.headers.setdefault("Cache-Control", "no-store")
            return response

        @app.get("/api/health")
        async def health():
            return {
                "name": self.cfg.identity.get("name", "Infinite"),
                "version": __version__,
                "brain": "pc",
                "paired": self.devices.counts(),
                "clients": self.hub.online(),
                "online": self.hub.has_clients,
            }

        @app.post("/api/pair")
        async def pair(request: Request):
            client = request.client.host if request.client else "?"
            if not self._client_allowed(client):
                return JSONResponse({"error": "acesso apenas pela rede local"}, status_code=403)
            now = time.time()
            attempts = [t for t in self._pair_attempts.get(client, []) if now - t < 120]
            if len(attempts) >= 6:
                return JSONResponse({"error": "muitas tentativas, aguarde 2 minutos"}, status_code=429)
            try:
                data = await request.json()
            except json.JSONDecodeError:
                return JSONResponse({"error": "json inválido"}, status_code=400)
            code_ok = secrets.compare_digest(str(data.get("code", "")), self.pair_code)
            if not code_ok and not _loopback(client):
                attempts.append(now)
                self._pair_attempts[client] = attempts
                return JSONResponse({"error": "código incorreto"}, status_code=403)
            kind = normalize_device(
                data.get("device") or ("pc" if _loopback(client) else "phone")
            )
            token = secrets.token_urlsafe(32)
            self.devices.add(token, kind)
            return {
                "token": token,
                "name": self.cfg.identity.get("name", "Infinite"),
                "device": kind,
            }

        @app.post("/api/chat")
        async def chat(request: Request):
            if not self.devices.valid(_bearer(request)):
                return JSONResponse({"error": "pareie este aparelho"}, status_code=401)
            try:
                data = await request.json()
            except json.JSONDecodeError:
                return JSONResponse({"error": "json inválido"}, status_code=400)
            text = str(data.get("message") or data.get("text") or "").strip()
            if not text:
                return JSONResponse({"error": "mensagem vazia"}, status_code=400)
            if len(text) > MAX_TEXT_CHARS:
                return JSONResponse({"error": "mensagem longa demais"}, status_code=400)
            if self.agent is None:
                return JSONResponse({"error": "agente indisponível"}, status_code=503)
            if self._run_lock is None:
                self._run_lock = asyncio.Lock()
            async with self._run_lock:
                try:
                    answer = await asyncio.to_thread(self.agent.run, text)
                except Exception as exc:  # noqa: BLE001
                    return JSONResponse(
                        {"error": f"{type(exc).__name__}: {exc}"}, status_code=500
                    )
            return {"answer": answer}

        @app.get("/api/search")
        async def api_search(request: Request):
            if not self.devices.valid(_bearer(request)):
                return JSONResponse({"error": "pareie este aparelho"}, status_code=401)
            query = str(request.query_params.get("q") or "").strip()
            if len(query) > 200:
                return JSONResponse({"error": "busca longa demais"}, status_code=400)
            kinds_raw = str(request.query_params.get("kinds") or "").strip()
            kinds = [part.strip() for part in kinds_raw.split(",") if part.strip()] or None
            try:
                limit = int(request.query_params.get("limit") or 8)
            except ValueError:
                limit = 8
            limit = max(1, min(limit, 20))
            from .search import past_chats_enabled, recent_chats, search

            memory = getattr(self.agent, "memory", None) if self.agent is not None else None
            journal = getattr(self.cfg, "journal_dir", None)
            wanted = kinds
            if not past_chats_enabled(self.cfg):
                wanted = [
                    kind
                    for kind in (kinds or ["conversation", "memory", "journal"])
                    if kind != "conversation"
                ]
            if query:
                hits = search(query, memory, journal, kinds=wanted, limit=limit)
                if wanted is None or "tool" in wanted:
                    registry = getattr(self.agent, "registry", None) if self.agent is not None else None
                    if registry is not None and hasattr(registry, "catalog"):
                        from .search import search_tools

                        hits.extend(search_tools(registry.catalog(), query, min(5, limit)))
                if wanted is None or any(kind in wanted for kind in ("document", "image", "project")):
                    from .library import search_library

                    lib_kinds = None
                    if wanted is not None:
                        lib_kinds = [kind for kind in wanted if kind in {"document", "image", "project"}]
                    hits.extend(search_library(self.cfg, query, limit=min(8, limit), kinds=lib_kinds))
            else:
                hits = recent_chats(memory, journal, limit)
                if wanted:
                    hits = [hit for hit in hits if hit.kind in wanted]
            return {"query": query, "hits": [hit.as_dict() for hit in hits]}

        @app.get("/api/push/key")
        async def push_key():
            from . import push

            key = push.public_key(self.cfg.data_dir)
            if not key:
                return JSONResponse({"error": "push indisponível"}, status_code=404)
            return {"publicKey": key}

        @app.post("/api/push/subscribe")
        async def push_subscribe(request: Request):
            if not self.devices.valid(_bearer(request)):
                return JSONResponse({"error": "pareie este aparelho"}, status_code=401)
            try:
                data = await request.json()
            except json.JSONDecodeError:
                return JSONResponse({"error": "json inválido"}, status_code=400)
            from . import push

            push.subscribe(self.cfg.data_dir, data)
            return {"ok": True}

        def _page(name: str):
            async def route(request: Request):
                if name == "index" and _watch_ua(request.headers.get("user-agent")):
                    return FileResponse(WEB_DIR / "watch.html")
                return FileResponse(WEB_DIR / ("watch.html" if name == "watch" else "index.html"))

            return route

        app.add_api_route("/", _page("index"), methods=["GET"], include_in_schema=False)
        app.add_api_route("/pc", _page("pc"), methods=["GET"], include_in_schema=False)
        app.add_api_route("/watch", _page("watch"), methods=["GET"], include_in_schema=False)

        for filename, media in (
            ("app.js", "text/javascript"),
            ("style.css", "text/css"),
            ("manifest.webmanifest", "application/manifest+json"),
            ("manifest-watch.webmanifest", "application/manifest+json"),
            ("icon.svg", "image/svg+xml"),
            ("watch.html", "text/html"),
        ):
            app.add_api_route(
                f"/{filename}",
                self._static(filename, media),
                methods=["GET"],
                include_in_schema=False,
            )

        @app.websocket("/ws")
        async def websocket_endpoint(websocket: WebSocket):
            client = websocket.client.host if websocket.client else "?"
            if not self._client_allowed(client):
                await websocket.close(code=4403)
                return
            await websocket.accept()
            try:
                hello = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
                await websocket.close(code=4401)
                return
            kind = self.devices.valid(str(hello.get("token", "")))
            if hello.get("type") != "auth" or not kind:
                await websocket.close(code=4401)
                return

            self.hub.attach(websocket, kind)
            await websocket.send_json(
                {
                    "type": "ready",
                    "name": self.cfg.identity.get("name", "Infinite"),
                    "device": kind,
                    "clients": self.hub.online(),
                    "brain": "pc",
                }
            )
            try:
                while True:
                    message = await websocket.receive_json()
                    if not self._rate_ok(self._ws_hits, client, WS_PER_MINUTE):
                        await websocket.send_json(
                            {"type": "error", "text": "muitas mensagens, aguarde um minuto"}
                        )
                        continue
                    await self._handle(websocket, message)
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                self.hub.detach(websocket)

        return app

    @staticmethod
    def _static(filename: str, media_type: str):
        async def route():
            path = WEB_DIR / filename
            if not path.exists():
                return JSONResponse({"error": "arquivo ausente"}, status_code=404)
            return FileResponse(path, media_type=media_type)

        return route

    # ------------------------------------------------------------ mensagens
    async def _handle(self, websocket: WebSocket, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "ask":
            text = str(message.get("text", "")).strip()
            if len(text) > MAX_TEXT_CHARS:
                await websocket.send_json(
                    {
                        "type": "error",
                        "text": f"mensagem longa demais ({len(text)} caracteres, limite {MAX_TEXT_CHARS})",
                    }
                )
                return
            if text:
                asyncio.create_task(self._run(websocket, text))
            return
        if kind == "audio":
            try:
                data = base64.b64decode(str(message.get("audio", "")))
            except (ValueError, TypeError):
                await websocket.send_json({"type": "error", "text": "áudio inválido"})
                return
            if not data or len(data) > MAX_AUDIO_BYTES:
                await websocket.send_json({"type": "error", "text": "áudio vazio ou grande demais"})
                return
            asyncio.create_task(
                self._run_audio(websocket, data, str(message.get("mime", "audio/webm")))
            )
            return
        if kind == "approval":
            self.hub.resolve_approval(str(message.get("id")), bool(message.get("decision")))
            return
        if kind == "frame":
            try:
                data = base64.b64decode(str(message.get("image", "")))
            except (ValueError, TypeError):
                return
            self.hub.deliver_frame(str(message.get("id")), data)
            return
        if kind == "ping":
            await websocket.send_json({"type": "pong"})

    # ------------------------------------------------------------- execução
    async def _run_audio(self, websocket: WebSocket, data: bytes, mime: str) -> None:
        await websocket.send_json({"type": "status", "state": "transcribing"})
        try:
            text = await asyncio.to_thread(self._transcribe, data, mime)
        except Exception as exc:  # noqa: BLE001
            await websocket.send_json(
                {"type": "error", "text": f"transcrição falhou: {type(exc).__name__}: {exc}"}
            )
            return
        if not text:
            await websocket.send_json({"type": "error", "text": "não entendi o áudio"})
            return
        await websocket.send_json({"type": "transcript", "text": text})
        await self._run(websocket, text)

    def _transcribe(self, data: bytes, mime: str) -> str:
        suffix = ".webm"
        if "mp4" in mime or "aac" in mime:
            suffix = ".m4a"
        elif "ogg" in mime:
            suffix = ".ogg"
        elif "wav" in mime:
            suffix = ".wav"
        handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        try:
            handle.write(data)
            handle.close()
            return self.listener.transcribe(Path(handle.name))
        finally:
            Path(handle.name).unlink(missing_ok=True)

    async def _run(self, websocket: WebSocket, text: str) -> None:
        if self._run_lock is None:
            self._run_lock = asyncio.Lock()
        if self._run_lock.locked():
            await websocket.send_json({"type": "status", "state": "queued"})
        async with self._run_lock:
            await websocket.send_json({"type": "status", "state": "thinking"})
            try:
                answer = await asyncio.to_thread(self.agent.run, text)
            except Exception as exc:  # noqa: BLE001
                answer = f"Erro: {type(exc).__name__}: {exc}"
            await websocket.send_json({"type": "answer", "text": answer})
            watch_online = self.hub.online().get("watch", 0) > 0
            if self.devices.counts().get("watch") and not watch_online:
                try:
                    from . import push

                    push.notify(
                        self.cfg.data_dir,
                        self.cfg.identity.get("name", "Infinite"),
                        answer[:180],
                        {"kind": "answer"},
                    )
                except Exception:  # noqa: BLE001
                    pass


def run_server(server: MapiServer, host: str, port: int, use_tls: bool = True) -> None:
    import uvicorn

    from .tls import ensure_cert, lan_ip

    url_host = lan_ip() if host in {"0.0.0.0", "::"} else host
    scheme = "https" if use_tls else "http"
    phone = f"{scheme}://{url_host}:{port}/?code={server.pair_code}"
    watch = f"{scheme}://{url_host}:{port}/watch?code={server.pair_code}"
    pc = f"{scheme}://127.0.0.1:{port}/pc"

    print()
    print(f"  {server.cfg.identity.get('name', 'Infinite')} neste PC — cérebro único")
    print(f"  computador: {pc}")
    print(f"  celular:    {phone}")
    print(f"  relógio:    {watch}")
    print(f"  código de pareamento: {server.pair_code}")
    if host in {"0.0.0.0", "::"}:
        print("  alcance: rede local (LAN). NÃO faça port-forward deste servidor.")
    if not use_tls:
        print("  ⚠️  sem TLS o celular e o relógio BLOQUEIAM microfone. Use TLS.")
    print("  (celular/relógio: aceite o certificado uma vez e use o código; o QR está no painel)")
    print()

    kwargs: dict[str, Any] = {
        "host": host,
        "port": port,
        "log_level": "warning",
        "timeout_keep_alive": 10,
        "limit_concurrency": 64,
        "ws_max_size": MAX_AUDIO_BYTES + 1_000_000,
    }
    if use_tls:
        cert, key, created = ensure_cert(server.cfg.data_dir / "tls")
        kwargs.update({"ssl_certfile": str(cert), "ssl_keyfile": str(key)})
        if created:
            print("  certificado local criado em data/tls/")
    uvicorn.run(server.app, **kwargs)
