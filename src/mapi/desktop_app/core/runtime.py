"""Estado vivo do painel: o mesmo agente, hub e config deste processo."""

from __future__ import annotations

import io
import secrets
import threading
from typing import Any, Callable

from mapi import __version__


class Runtime:
    def __init__(self) -> None:
        self.server: Any = None
        self.hub: Any = None
        self.agent: Any = None
        self.token = ""
        self._listeners: list[Callable[[str, Any], None]] = []
        self._lock = threading.Lock()

    def attach(self, server: Any, hub: Any) -> None:
        self.server = server
        self.hub = hub
        agent = getattr(server, "agent", None)
        self.agent = agent
        token = secrets.token_urlsafe(32)
        if server is not None and getattr(server, "devices", None) is not None:
            server.devices.add(token, "pc")
        self.token = token
        if agent is not None:
            previous = agent.on_event

            def hooked(kind: str, data: Any) -> None:
                if previous is not None:
                    previous(kind, data)
                self.emit(kind, data)

            agent.on_event = hooked

    def listen(self, fn: Callable[[str, Any], None]) -> None:
        self._listeners.append(fn)

    def emit(self, kind: str, data: Any) -> None:
        for fn in list(self._listeners):
            try:
                fn(kind, data)
            except Exception:
                pass

    @property
    def cfg(self):
        return getattr(self.server, "cfg", None) or getattr(self.agent, "cfg", None)

    @property
    def pair_code(self) -> str:
        return str(getattr(self.server, "pair_code", "") or "")

    def online(self) -> dict[str, int]:
        if self.hub is None or not hasattr(self.hub, "online"):
            return {"pc": 0, "phone": 0, "watch": 0}
        return dict(self.hub.online())

    def port(self) -> int:
        cfg = self.cfg
        if cfg is None:
            return 8765
        return int(getattr(cfg, "server", {}).get("port", 8765))

    def tls(self) -> bool:
        cfg = self.cfg
        if cfg is None:
            return True
        return bool(getattr(cfg, "server", {}).get("tls", True))

    def lan_host(self) -> str:
        try:
            from mapi.tls import lan_ip

            return lan_ip()
        except Exception:
            return "127.0.0.1"

    def urls(self) -> dict[str, str]:
        scheme = "https" if self.tls() else "http"
        port = self.port()
        host = self.lan_host()
        code = self.pair_code
        query = f"?code={code}" if code else ""
        return {
            "pc": f"{scheme}://127.0.0.1:{port}/pc",
            "phone": f"{scheme}://{host}:{port}/{query}",
            "watch": f"{scheme}://{host}:{port}/watch{query}",
            "phone_host": f"{scheme}://{host}:{port}/",
        }

    def ask(self, text: str) -> str:
        if self.agent is None:
            return "O cérebro ainda não subiu neste processo. Feche e abra o Infinite de novo."
        return str(self.agent.run(text))

    def search_local(self, query: str, kinds: list[str] | None = None, limit: int = 12) -> list[dict[str, str]]:
        from pathlib import Path

        from mapi.search import past_chats_enabled, recent_chats, search

        cfg = self.cfg
        agent = self.agent
        memory = getattr(agent, "memory", None) if agent is not None else None
        journal_dir = Path(getattr(cfg, "journal_dir", "") or "") if cfg is not None else None
        wanted = list(kinds) if kinds else None
        if cfg is not None and not past_chats_enabled(cfg):
            wanted = [kind for kind in (wanted or ["conversation", "memory", "journal"]) if kind != "conversation"]
        if (query or "").strip():
            hits = search(query, memory, journal_dir, kinds=wanted, limit=limit)
            if wanted is None or "tool" in wanted:
                registry = getattr(agent, "registry", None)
                if registry is not None and hasattr(registry, "catalog"):
                    from mapi.search import search_tools

                    hits.extend(search_tools(registry.catalog(), query, min(5, limit)))
            if wanted is None or any(kind in wanted for kind in ("document", "image", "project", "video", "audio")):
                from mapi.library import search_library

                lib_kinds = None
                if wanted is not None:
                    lib_kinds = [kind for kind in wanted if kind in {"document", "image", "project", "video", "audio"}]
                hits.extend(search_library(cfg, query, limit=min(8, limit), kinds=lib_kinds))
            if wanted is None or any(kind in wanted for kind in ("element", "motion")):
                from mapi.elements import search_elements, search_motions

                if wanted is None or "element" in wanted:
                    hits.extend(search_elements(cfg, query, limit=min(8, limit)))
                if wanted is None or "motion" in wanted:
                    hits.extend(search_motions(query, limit=min(6, limit)))
            if wanted is None or any(kind in wanted for kind in ("voice", "avatar", "template")):
                from mapi.studio import search_presenters, search_templates, search_voices

                if wanted is None or "voice" in wanted:
                    hits.extend(search_voices(cfg, query)[:8])
                if wanted is None or "avatar" in wanted:
                    hits.extend(search_presenters(cfg, query)[:6])
                if wanted is None or "template" in wanted:
                    hits.extend(search_templates(cfg, query)[:6])
            if wanted is not None and "code" in wanted:
                from mapi.codebase import explore

                root = Path(getattr(cfg, "root", "") or ".") if cfg is not None else Path(".")
                hits.extend(explore(root, query, min(12, limit)))
        else:
            hits = recent_chats(memory, journal_dir, limit)
            if wanted and any(kind in wanted for kind in ("element", "motion")):
                from mapi.elements import search_elements, search_motions

                if "element" in wanted:
                    hits.extend(search_elements(cfg, "", limit=min(8, limit)))
                if "motion" in wanted:
                    hits.extend(search_motions("", limit=min(6, limit)))
            if wanted and any(kind in wanted for kind in ("voice", "avatar", "template", "audio")):
                from mapi.studio import search_presenters, search_studio_audio, search_templates, search_voices

                if "voice" in wanted:
                    hits.extend(search_voices(cfg, "")[:8])
                if "avatar" in wanted:
                    hits.extend(search_presenters(cfg, "")[:6])
                if "template" in wanted:
                    hits.extend(search_templates(cfg, "")[:6])
                if "audio" in wanted:
                    hits.extend(search_studio_audio(cfg, "", limit=min(8, limit)))
            if wanted:
                hits = [hit for hit in hits if hit.kind in wanted]
        unique = []
        seen: set[str] = set()
        for hit in hits:
            key = f"{hit.kind}:{hit.source}"
            if key in seen:
                continue
            seen.add(key)
            unique.append(hit)
            if len(unique) >= limit:
                break
        return [hit.as_dict() for hit in unique]

    def snapshot(self) -> dict[str, Any]:
        cfg = self.cfg
        agent = self.agent
        identity = dict(getattr(cfg, "identity", {}) or {})
        voice = dict(getattr(cfg, "voice", {}) or {})
        server = dict(getattr(cfg, "server", {}) or {})
        search = dict(getattr(cfg, "search", {}) or {})
        nlu = 0
        engine: dict[str, Any] = {}
        tools = 0
        if agent is not None:
            brain = getattr(agent, "brain", None)
            if brain is not None:
                nlu = len(getattr(getattr(brain, "nlu", None), "intents", []) or [])
                try:
                    engine = dict(brain.engine.status())
                except Exception as exc:  # noqa: BLE001
                    engine = {"error": str(exc), "ready": False}
            names = getattr(agent, "registry_names", None)
            if names:
                tools = len(names)
            else:
                registry = getattr(agent, "registry", None)
                tools = len(registry.names()) if registry is not None else 0
        facts: list[str] = []
        journal = "diário indisponível"
        if agent is not None and getattr(agent, "memory", None) is not None:
            try:
                facts = list(agent.memory.recent_facts(8))
            except Exception:
                facts = []
        if agent is not None and getattr(agent, "journal", None) is not None:
            try:
                journal = agent.journal.today_summary()
            except Exception:
                journal = "diário indisponível"
        return {
            "version": __version__,
            "ready": agent is not None,
            "name": identity.get("name", "Infinite"),
            "user": identity.get("user", "Rodrigo"),
            "personal_only": bool(identity.get("personal_only", True)),
            "nlu": nlu,
            "tools": tools,
            "engine": engine,
            "pair_code": self.pair_code,
            "online": self.online(),
            "port": self.port(),
            "tls": self.tls(),
            "urls": self.urls(),
            "data_dir": str(getattr(cfg, "data_dir", "")),
            "root": str(getattr(cfg, "root", "")),
            "journal_dir": str(getattr(cfg, "journal_dir", "")),
            "journal": journal,
            "facts": facts,
            "voice": voice,
            "search": search,
            "server": server,
            "identity": identity,
        }

    def apply_config(self, key: str, value: Any) -> str:
        from mapi.config import load_overlay, overlay_path, parse_value, refresh, save_overlay, set_path

        cfg = self.cfg
        if cfg is None:
            raise RuntimeError("configuração ainda não carregou")
        if key in {"identity.personal_only", "directives.personal_only"} and value in {False, "false", "nao", "não"}:
            raise ValueError("personal_only permanece ligado: este Infinite é só seu")
        path = overlay_path(cfg.root, cfg.data_dir)
        overlay = load_overlay(path)
        parsed = parse_value(value) if isinstance(value, str) else value
        set_path(overlay, key, parsed)
        save_overlay(path, overlay)
        refresh(cfg)
        if self.agent is not None:
            self.agent.cfg = cfg
        return f"{key} = {parsed!r}"

    def qr_png(self, url: str, size: int = 280) -> bytes:
        import qrcode
        from qrcode.image.pil import PilImage

        qr = qrcode.QRCode(border=1, box_size=8, image_factory=PilImage)
        qr.add_data(url)
        qr.make(fit=True)
        image = qr.make_image(fill_color=(5, 8, 12), back_color=(79, 209, 197)).convert("RGB")
        image = image.resize((size, size))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue()


runtime = Runtime()
