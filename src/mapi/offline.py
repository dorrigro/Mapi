"""O Infinite sem internet.

O cérebro (padrões, classificador, LLM própria), a memória, os arquivos, as
contas, os lembretes, o controle do PC e o hub da LAN nunca precisaram de rede.
Este módulo cuida do resto:

1. sabe se há internet (`is_online`), por uma conexão TCP curta, com o resultado
   guardado por alguns segundos; `[network] mode` força "online" ou "offline";
2. diz quais ferramentas dependem da rede (`needs_network`);
3. guarda neste PC o que as ferramentas de consulta devolveram enquanto havia
   rede (`WebCache`), para repetir a resposta depois, com a data em que foi
   guardada;
4. sem rede, responde com o que está gravado (`answer`): primeiro a resposta
   guardada daquela mesma pergunta, depois a memória, as conversas e o que o
   Infinite estudou. Se não houver nada, diz isso. Nunca inventa o que a rede
   teria dito;
5. põe as bibliotecas de modelo em modo offline (`apply_environment`), para a
   voz carregar o que já está baixado sem tentar a rede.
"""

from __future__ import annotations

import os
import re
import socket
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# (endereço, porta): DNS públicos por IP, para o teste não depender de DNS.
PROBES = (("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443))
PROBE_TIMEOUT = 1.2
ONLINE_TTL = 30.0
OFFLINE_TTL = 8.0

NETWORK_TOOLS = frozenset({
    "web_search", "web_fetch", "find_in_page", "url_context", "maps_search", "image_search", "video_search",
    "wiki", "geo", "earthquakes", "dns_lookup", "tls_certificate", "http_headers", "media_search",
    "where_to_watch", "download_file", "train_from_web", "read_email", "search_email", "send_email",
    "pip_install", "install_app",
})
# Consultas cuja resposta vale guardar para repetir sem rede.
CACHED_TOOLS = frozenset({
    "web_search", "wiki", "web_fetch", "url_context", "find_in_page", "maps_search", "geo", "media_search",
    "where_to_watch", "earthquakes",
})
# Perguntas de conhecimento: sem rede, vale procurar na memória e no que foi estudado.
KNOWLEDGE_TOOLS = frozenset({"web_search", "wiki", "live_search"})
_PRIMARY_KEYS = ("query", "url", "urls", "topic", "place", "title", "name", "host", "domain")
_SIMILAR_FLOOR = 0.6
_NUMBERS = re.compile(r"\d+")

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"online": None, "checked": 0.0, "refreshing": False}


# ----------------------------------------------------------------- conexão


def _settings(cfg: Any) -> dict[str, Any]:
    raw = getattr(cfg, "raw", None) or {}
    section = raw.get("network", {}) if isinstance(raw, dict) else {}
    return section if isinstance(section, dict) else {}


def mode(cfg: Any = None) -> str:
    """auto | online | offline. A variável INFINITE_NETWORK vence a configuração."""
    value = os.environ.get("INFINITE_NETWORK") or _settings(cfg).get("mode") or "auto"
    value = str(value).strip().lower()
    return value if value in {"auto", "online", "offline"} else "auto"


def _probe() -> bool:
    for host, port in PROBES:
        try:
            with socket.create_connection((host, port), timeout=PROBE_TIMEOUT):
                return True
        except OSError:
            continue
    return False


def _store(online: bool) -> bool:
    with _LOCK:
        _STATE.update(online=online, checked=time.monotonic(), refreshing=False)
    return online


def _fresh() -> bool:
    if _STATE["online"] is None:
        return False
    ttl = ONLINE_TTL if _STATE["online"] else OFFLINE_TTL
    return time.monotonic() - _STATE["checked"] < ttl


def is_online(cfg: Any = None, force: bool = False) -> bool:
    chosen = mode(cfg)
    if chosen != "auto":
        return chosen == "online"
    if not force and _fresh():
        return bool(_STATE["online"])
    return _store(_probe())


def peek(cfg: Any = None) -> bool | None:
    """Último estado conhecido, sem esperar a rede (para o HUD e o painel).

    Se o valor estiver velho, um fio à parte o renova; quem chamou recebe o
    antigo agora e o novo na próxima vez. `None` = ainda não medi.
    """
    chosen = mode(cfg)
    if chosen != "auto":
        return chosen == "online"
    with _LOCK:
        stale = not _fresh() and not _STATE["refreshing"]
        if stale:
            _STATE["refreshing"] = True
    if stale:
        threading.Thread(target=lambda: _store(_probe()), daemon=True, name="infinite-net").start()
    return _STATE["online"]


def reset() -> None:
    with _LOCK:
        _STATE.update(online=None, checked=0.0, refreshing=False)


def needs_network(name: str, args: dict[str, Any] | None = None) -> bool:
    if name in NETWORK_TOOLS:
        return True
    if name == "live_search":
        args = args or {}
        target = str(args.get("target") or "auto").strip().lower()
        if target in {"auto", "", "all"}:
            from .live import infer_target

            target = infer_target(str(args.get("query") or ""))
        return target == "web"
    return False


def apply_environment(cfg: Any = None) -> bool:
    """Sem internet, as bibliotecas de modelo usam só o que já está neste PC.

    Precisa rodar antes de `huggingface_hub`/`transformers` serem importados, por
    isso o CLI chama isto logo no início. Devolve se há internet.
    """
    online = is_online(cfg)
    if not online:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    return online


# ------------------------------------------------- modelos já neste PC


def _hf_cache() -> Path:
    home = os.environ.get("HF_HOME")
    base = Path(home) if home else Path.home() / ".cache" / "huggingface"
    return Path(os.environ.get("HF_HUB_CACHE") or base / "hub")


def model_cached(repo: str) -> bool:
    folder = _hf_cache() / ("models--" + repo.replace("/", "--")) / "snapshots"
    try:
        return any(folder.iterdir())
    except OSError:
        return False


def whisper_repo(size: str) -> str:
    size = str(size or "small").strip()
    return size if "/" in size else f"Systran/faster-whisper-{size}"


def readiness(cfg: Any) -> list[tuple[str, bool, str]]:
    """(item, pronto?, detalhe) do que o Infinite usa sem rede."""
    from .lm import CHECKPOINT
    from .vectors import VECTORS_FILE, vectors_dir

    voice = getattr(cfg, "voice", {}) or {}
    stt = whisper_repo(voice.get("stt_model", "small"))
    tts = str(voice.get("tts_model") or "facebook/mms-tts-por")
    checkpoint = Path(cfg.brain.checkpoint_dir) / CHECKPOINT
    vectors = vectors_dir(cfg.data_dir) / VECTORS_FILE
    cache = WebCache.for_config(cfg)
    saved = cache.count() if cache is not None else 0
    return [
        ("entendimento (padrões + classificador)", True, "sempre local"),
        ("LLM própria", checkpoint.is_file(), "treinada" if checkpoint.is_file() else "rode: infinite --train"),
        ("busca vetorial", vectors.is_file(), "vetores treinados" if vectors.is_file() else "só a camada lexical"),
        ("ouvir (Whisper)", model_cached(stt), stt if model_cached(stt) else f"{stt} ainda não baixado"),
        ("falar", True, "MMS local" if model_cached(tts) else "voz do Windows (SAPI); MMS ainda não baixado"),
        ("respostas guardadas da internet", saved > 0, f"{saved} consulta(s)"),
    ]


def prepare(cfg: Any) -> list[str]:
    """Baixa agora, com internet, os modelos de voz que o modo offline vai usar."""
    if not is_online(cfg, force=True):
        return ["Sem internet agora: não dá para baixar. O que já está neste PC continua valendo."]
    voice = getattr(cfg, "voice", {}) or {}
    lines: list[str] = []
    stt = whisper_repo(voice.get("stt_model", "small"))
    tts = str(voice.get("tts_model") or "facebook/mms-tts-por")
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        return ['huggingface_hub ausente: instale o extra de voz (pip install -e ".[voice]").']
    for label, repo in (("ouvir (Whisper)", stt), ("falar (MMS)", tts)):
        if model_cached(repo):
            lines.append(f"{label}: {repo} já estava neste PC")
            continue
        try:
            snapshot_download(repo)
            lines.append(f"{label}: {repo} baixado")
        except Exception as exc:  # noqa: BLE001 — um modelo que falha não impede o outro
            lines.append(f"{label}: não consegui baixar {repo} ({type(exc).__name__}: {exc})")
    return lines


# ------------------------------------------------- respostas guardadas


def primary(args: dict[str, Any] | None) -> str:
    """O texto que identifica a consulta (a pergunta, a URL, o lugar)."""
    for key in _PRIMARY_KEYS:
        value = (args or {}).get(key)
        if isinstance(value, (list, tuple)):
            value = " ".join(str(item) for item in value)
        if value not in (None, ""):
            return " ".join(str(value).split())
    return ""


def _family(name: str) -> str:
    return "web_search" if name == "live_search" else name


def _key(text: str) -> str:
    from .intents import fold

    return " ".join(fold(text).split()).strip(" ?!.")


class WebCache:
    """Consultas à internet guardadas em SQLite, com data, para repetir sem rede."""

    _OPEN: dict[str, "WebCache"] = {}

    _SCHEMA = (
        "CREATE TABLE IF NOT EXISTS answers ("
        "tool TEXT NOT NULL, key TEXT NOT NULL, query TEXT NOT NULL, ts TEXT NOT NULL, result TEXT NOT NULL, "
        "PRIMARY KEY (tool, key));"
    )

    def __init__(self, path: Path, limit: int = 500):
        from .sqlstore import Store

        self.path = Path(path)
        self.limit = max(10, int(limit))
        # O arquivo nasce na primeira consulta guardada e não fica aberto entre as operações.
        self.store = Store(self.path, self._SCHEMA)

    @classmethod
    def for_config(cls, cfg: Any, data_dir: Path | None = None) -> "WebCache | None":
        settings = _settings(cfg)
        if settings.get("cache", True) is False:
            return None
        data_dir = data_dir or getattr(cfg, "data_dir", None)
        if data_dir is None:
            return None
        path = Path(data_dir) / "offline.db"
        cache = cls._OPEN.get(str(path))
        if cache is None:
            cache = cls(path, int(settings.get("cache_max", 500)))
            cls._OPEN[str(path)] = cache
        return cache

    def put(self, tool: str, args: dict[str, Any], result: str, now: datetime | None = None) -> bool:
        query = primary(args)
        key = _key(query)
        if tool not in CACHED_TOOLS or not key or not (result or "").strip():
            return False
        stamp = (now or datetime.now()).isoformat(timespec="seconds")
        self.store.write([
            (
                "INSERT OR REPLACE INTO answers (tool, key, query, ts, result) VALUES (?, ?, ?, ?, ?)",
                (tool, key, query, stamp, result),
            ),
            (
                "DELETE FROM answers WHERE rowid NOT IN (SELECT rowid FROM answers ORDER BY ts DESC LIMIT ?)",
                (self.limit,),
            ),
        ])
        return True

    def get(self, tool: str, args: dict[str, Any]) -> dict[str, str] | None:
        """A mesma consulta; se não houver, a consulta guardada mais parecida."""
        tool = _family(tool)
        key = _key(primary(args))
        if not key:
            return None
        same = self.store.read("SELECT query, ts, result FROM answers WHERE tool = ? AND key = ?", (tool, key))
        if same:
            row = same[0]
            return {"query": row[0], "ts": row[1], "result": row[2], "match": "igual"}
        others = self.store.read("SELECT query, ts, result FROM answers WHERE tool = ? ORDER BY ts DESC", (tool,))
        if not others:
            return None
        from .vectors import VectorIndex

        found = VectorIndex([item[0] for item in others]).search(key, limit=1, floor=_SIMILAR_FLOOR)
        if not found:
            return None
        query, stamp, result = others[found[0][0]]
        # "tema 3" e "tema 13" são parecidas nas letras e diferentes no que pedem.
        if _NUMBERS.findall(key) != _NUMBERS.findall(_key(query)):
            return None
        return {"query": query, "ts": stamp, "result": result, "match": "parecida"}

    def count(self) -> int:
        rows = self.store.read("SELECT COUNT(*) FROM answers")
        return int(rows[0][0]) if rows else 0

    def close(self) -> None:
        """Nada fica aberto entre as operações; isto só tira o objeto do registro."""
        self._OPEN.pop(str(self.path), None)


def remember(cfg: Any, tool: str, args: dict[str, Any], result: str, data_dir: Path | None = None) -> None:
    """Chamado quando uma consulta deu certo com rede."""
    if _family(tool) not in CACHED_TOOLS:
        return
    cache = WebCache.for_config(cfg, data_dir)
    if cache is None:
        return
    try:
        cache.put(_family(tool), args, result)
    except (OSError, sqlite3.Error):
        pass  # não conseguir guardar não pode estragar a resposta que já saiu


def cached(cfg: Any, tool: str, args: dict[str, Any], data_dir: Path | None = None) -> dict[str, str] | None:
    cache = WebCache.for_config(cfg, data_dir)
    if cache is None:
        return None
    try:
        return cache.get(tool, args)
    except (OSError, sqlite3.Error):
        return None


# ------------------------------------------------------------- resposta


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%d/%m/%Y às %H:%M")
    except ValueError:
        return stamp


def _saved(found: dict[str, str], head: str) -> str:
    same = "" if found["match"] == "igual" else f' Era uma pergunta parecida: "{found["query"]}".'
    return (
        f"{head} Esta é a resposta que guardei em {_when(found['ts'])}; pode estar desatualizada.{same}\n\n"
        f"{found['result']}"
    )


def answer(
    name: str, args: dict[str, Any], cfg: Any, memory: Any = None, label: str = "", data_dir: Path | None = None
) -> str:
    """O que dizer quando a ferramenta precisa de rede e não há rede."""
    head = "Sem internet agora."
    found = cached(cfg, name, args, data_dir)
    if found:
        return _saved(found, head)
    query = primary(args)
    if name in KNOWLEDGE_TOOLS and query:
        from .retrieve import gather

        hits = gather(query, memory, getattr(cfg, "root", None))
        # O pedido que acabou de chegar já está nas conversas gravadas: ele não é resposta.
        try:
            asked = {str(turn.get("content") or "").strip() for turn in memory.recent_turns(1)}
        except Exception:  # noqa: BLE001
            asked = set()
        hits = [(source, text) for source, text in hits if text.strip() not in asked]
        if hits:
            lines = [f"{head} Não pesquisei; isto é o que já está gravado neste PC:"]
            lines += [f"- ({source}) {text}" for source, text in hits]
            return "\n".join(lines)
        return f'{head} Não tenho nada gravado neste PC sobre "{query}" e não vou inventar. Peça de novo quando a conexão voltar.'
    what = label or name
    return (
        f"{head} Não dá para {what} sem rede. O que não depende dela continua funcionando: contas, arquivos, "
        "memória, lembretes e o controle do PC. Peça de novo quando a conexão voltar."
    )


def after_failure(
    name: str, args: dict[str, Any], cfg: Any, error: str, data_dir: Path | None = None
) -> str | None:
    """A rede existe, mas a consulta falhou: se houver resposta guardada, vale mais que só o erro."""
    if not needs_network(name, args):
        return None
    found = cached(cfg, name, args, data_dir)
    if not found:
        return None
    return _saved(found, f"A consulta falhou agora ({error}).")
