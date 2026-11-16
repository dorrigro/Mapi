"""Busca delegada em voz, no mesmo papel do GPT-Live-1.

Evidência pública (não é o binário do app):

* GPT-Live-1 é modelo de voz full-duplex. Ele não pesquisa sozinho: quando a
  pergunta precisa de busca, raciocínio ou ferramenta, *delega* a um backend
  (Responses ou o agente do cliente) e continua a conversa. Fonte:
  https://openai.com/index/introducing-gpt-live/
  https://developers.openai.com/api/docs/models/gpt-live-1
* Ferramentas hospedadas no backend: web_search, file_search, Code Interpreter…
  Config: delegation.responses.tools = [{type: web_search}]. Fonte:
  https://developers.openai.com/api/docs/guides/live-delegation
* Prompting: pedir backend com `Generate <|SpawnThinking|>`; não chutar o
  resultado enquanto espera; um “já estou olhando” falado NÃO confirma que a
  busca começou. Fonte:
  https://developers.openai.com/api/docs/guides/live-prompting
* ChatGPT Voice (Live): dá para pedir busca web durante a conversa de voz;
  busca e memória entram no Live; vídeo/tela não. Fonte:
  https://help.openai.com/en/articles/20001274-chatgpt-voice
  https://help.openai.com/en/articles/9237897-searching-the-web-with-chatgpt

Aqui não há API da OpenAI nem GPT-Live. A voz continua neste PC (TTS local).
A busca (web, arquivos, conversas) corre num fio à parte. O ack falado não
inventa o placar.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .tools import Tool, ToolContext, ToolError, _schema, _str, _truncate

_JOBS: dict[str, "LiveJob"] = {}
_LOCK = threading.Lock()
_LATEST = ""
_CAP = 24

ACKS = (
    "Já estou olhando. Não invento o resultado enquanto a busca corre no fundo.",
    "Certo — mandei a busca para o fundo. Continuo aqui, sem chutar.",
)

_SPOKEN = re.compile(r"^spoken:\s*(.+)$", re.I | re.M)
_DELEGATION = re.compile(r"delegation_id:\s*(live_[0-9a-f]+)", re.I)
_RUNNING = re.compile(r"status:\s*running\b", re.I)


@dataclass
class LiveJob:
    id: str
    query: str
    target: str
    status: str = "running"
    spoken: str = ""
    result: str = ""
    error: str = ""
    created: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)


def parse_delegation_id(text: str) -> str:
    match = _DELEGATION.search(text or "")
    return match.group(1) if match else ""


def spoken_line(text: str) -> str:
    match = _SPOKEN.search(text or "")
    if match:
        return match.group(1).strip()
    return ""


def is_running_ack(text: str) -> bool:
    return bool(parse_delegation_id(text) and _RUNNING.search(text or ""))


def infer_target(query: str) -> str:
    blob = (query or "").lower()
    if re.search(r"\b(?:conversa|conversas|discutimos|falamos|chat)\b", blob):
        return "chats"
    if re.search(r"\b(?:arquivo|arquivos|documento|pdf|biblioteca)\b", blob):
        return "files"
    return "web"


def _trim_jobs() -> None:
    if len(_JOBS) <= _CAP:
        return
    oldest = sorted(_JOBS.values(), key=lambda job: job.created)[: len(_JOBS) - _CAP]
    for job in oldest:
        _JOBS.pop(job.id, None)


def _store(job: LiveJob) -> None:
    global _LATEST
    with _LOCK:
        _JOBS[job.id] = job
        _LATEST = job.id
        _trim_jobs()


def get_job(job_id: str = "") -> LiveJob | None:
    with _LOCK:
        return _JOBS.get(job_id or _LATEST)


def _backend(target: str, query: str, ctx: ToolContext) -> str:
    from . import tools as tools_mod

    if target == "files":
        return tools_mod.file_search({"query": query}, ctx)
    if target == "chats":
        return tools_mod.conversation_search({"query": query}, ctx)
    return tools_mod.web_search({"query": query}, ctx)


def _speakable(result: str) -> str:
    lines = [line.strip() for line in (result or "").splitlines() if line.strip()]
    titles = [re.sub(r"^\[\d+\]\s*", "", line) for line in lines if line.startswith("[")]
    if titles:
        body = "; ".join(titles[:2])
        return f"Voltei da busca. {body[:280]}"
    blob = " ".join(lines)
    blob = re.sub(r"https?://\S+", "", blob)
    blob = re.sub(r"\s+", " ", blob).strip()
    if not blob:
        return "A busca voltou vazia. Não inventei o resto."
    return f"Voltei da busca. {blob[:280]}"


def _run(job: LiveJob, ctx: ToolContext) -> None:
    try:
        result = _backend(job.target, job.query, ctx)
        job.result = result
        job.spoken = _speakable(result)
        job.status = "done"
    except Exception as exc:  # noqa: BLE001 — o fio da busca não pode derrubar a voz
        job.error = f"{type(exc).__name__}: {exc}"
        job.spoken = "A busca no fundo falhou. Não chuto o resultado."
        job.status = "error"
        job.result = job.spoken
    finally:
        job.done.set()


def spawn(query: str, *, target: str = "auto", ctx: ToolContext | None = None) -> LiveJob:
    query = (query or "").strip()
    if not query:
        raise ToolError("query vazia")
    chosen = (target or "auto").strip().lower()
    if chosen in {"auto", "", "all"}:
        chosen = infer_target(query)
    if chosen not in {"web", "files", "chats"}:
        raise ToolError("target deve ser web, files, chats ou auto")
    job = LiveJob(
        id=f"live_{secrets.token_hex(4)}",
        query=query,
        target=chosen,
        spoken=ACKS[len(_JOBS) % len(ACKS)],
    )
    _store(job)
    thread = threading.Thread(target=_run, args=(job, ctx), daemon=True)
    thread.start()
    return job


def wait_for(job_id: str, timeout: float = 25.0) -> str:
    job = get_job(job_id)
    if job is None:
        return "Nenhuma delegação com esse id. Peça uma busca ao vivo primeiro."
    job.done.wait(timeout=max(0.2, float(timeout)))
    return format_job(job)


def format_job(job: LiveJob) -> str:
    if job.status == "running":
        return (
            f"SpawnThinking: sim\n"
            f"delegation_id: {job.id}\n"
            f"status: running\n"
            f"target: {job.target}\n"
            f"query: {job.query}\n"
            f"spoken: {job.spoken}\n"
            "A voz segue; a busca está no fundo. Não chuto o resultado."
        )
    marker = "feito" if job.status == "done" else "erro"
    body = job.result if job.status == "done" else (job.error or job.result)
    return _truncate(
        f"SpawnThinking: {marker}\n"
        f"delegation_id: {job.id}\n"
        f"status: {job.status}\n"
        f"target: {job.target}\n"
        f"spoken: {job.spoken}\n"
        "---\n"
        f"{body}\n"
        "Citação: só o que a busca no fundo devolveu."
    )


def live_search(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query") or "").strip()
    wait = str(args.get("wait") or "").strip().lower() in {"1", "true", "sim", "yes"}
    job = spawn(query, target=str(args.get("target") or "auto"), ctx=ctx)
    if wait:
        job.done.wait(timeout=float(args.get("timeout") or 25))
    return format_job(job)


def live_search_status(args: dict[str, Any], ctx: ToolContext) -> str:
    job_id = str(args.get("id") or args.get("query") or "").strip()
    if job_id and not job_id.startswith("live_"):
        match = _DELEGATION.search(job_id)
        job_id = match.group(1) if match else job_id
    job = get_job(job_id)
    if job is None:
        return "Nenhuma busca ao vivo neste processo. Peça: busca ao vivo {tema}."
    wait = str(args.get("wait") or "").strip().lower() in {"1", "true", "sim", "yes"}
    if wait and job.status == "running":
        job.done.wait(timeout=float(args.get("timeout") or 25))
    return format_job(job)


def build_live_tools() -> list[Tool]:
    return [
        Tool(
            "live_search",
            "Busca delegada (papel do GPT-Live-1): fala um ack e pesquisa no fundo (web, arquivos ou conversas). Não chuta o resultado enquanto espera.",
            _schema(
                {
                    "query": _str("o que buscar"),
                    "target": _str("auto, web, files ou chats"),
                    "wait": _str("true para esperar o fundo neste turno"),
                },
                ["query"],
            ),
            live_search,
            group="search",
        ),
        Tool(
            "live_search_status",
            "Status de uma busca ao vivo (delegation_id). Sem id, a mais recente deste processo.",
            _schema({"id": _str("live_…"), "query": _str("alias de id"), "wait": _str("true para esperar")}, []),
            live_search_status,
            group="search",
        ),
    ]
