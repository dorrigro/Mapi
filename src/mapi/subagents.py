"""Subagentes: um pedido composto vira tarefas, cada uma num agente isolado (Fase 7).

Aqui não há LLM planejando. O que existe:

- `split_tasks` corta o pedido nos separadores que o usuário escreveu (";",
  quebra de linha, "e depois", "em seguida", "ao mesmo tempo");
- cada tarefa vai para um `Agent` novo, com histórico próprio e a mesma memória,
  o mesmo registro de ferramentas e **o mesmo freio** do agente principal: o que
  pede autorização continua pedindo;
- tarefas de leitura (nível 0) correm em paralelo; as demais, uma por vez e na
  ordem, para que duas autorizações não disputem a sua atenção;
- o subagente não delega de novo e não grava turnos na memória de conversa.

A resposta junta o que cada subagente devolveu, sem resumir nem completar.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .tools import Tool, ToolContext, ToolError, _schema, _str, _truncate

MAX_TASKS = 6
MAX_PARALLEL = 4
_SEPARATOR = re.compile(
    r"\s*(?:;|\n+|\s+e\s+depois\s+|\s+depois\s+disso\s+|\s+em\s+seguida\s+|\s+e\s+ent[aã]o\s+|"
    r"\s+ao\s+mesmo\s+tempo\s+|\s+e\s+tamb[eé]m\s+)\s*",
    re.IGNORECASE,
)
_LEAD = re.compile(
    r"^(?:(?:fa[cç]a|faz|execute|rode|resolva)\s+)?(?:(?:em\s+paralelo|ao\s+mesmo\s+tempo|com\s+subagentes?|"
    r"dividindo\s+em\s+tarefas)\s*[:,-]?\s*|(?:deleg(?:ue|a|ar)|divid(?:a|e|ir))\s+(?:as\s+)?(?:tarefas?)?\s*[:,-]?\s*)",
    re.IGNORECASE,
)
_NUMBERED = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+")


def split_tasks(text: str) -> list[str]:
    """Tarefas na ordem em que foram pedidas; sem separador, o pedido inteiro é uma só."""
    body = _LEAD.sub("", (text or "").strip(), count=1)
    tasks = []
    for part in _SEPARATOR.split(body):
        part = _NUMBERED.sub("", part).strip(" .;,")
        if len(part) >= 2:
            tasks.append(part)
    return tasks


@dataclass
class TaskResult:
    task: str
    answer: str
    tool: str = ""
    seconds: float = 0.0
    parallel: bool = False


class _NoTurns:
    """Memória do agente principal, sem gravar a conversa interna do subagente."""

    def __init__(self, memory: Any):
        self._memory = memory

    def add_turn(self, role: str, content: str) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._memory, name)


def _subagent(parent: Any):
    from .agent import Agent

    agent = Agent(
        parent.cfg, parent.brain, parent.registry, parent.broker, _NoTurns(parent.memory), parent.audit,
        remote=parent.ctx.remote, journal=parent.journal,
    )
    agent.humor_rate = 0.0
    agent.is_subagent = True  # type: ignore[attr-defined]
    agent.ctx.scheduler = parent.ctx.scheduler
    for flag in ("allow_web_search", "allow_past_chats", "allow_image_search", "allow_video_search"):
        setattr(agent, flag, getattr(parent, flag, True))
    return agent


def _level(parent: Any, task: str) -> tuple[str, int]:
    """Ferramenta que a tarefa vai usar e o nível dela na política (99 = roda em ordem).

    Só o NLU opina aqui. Se ele não reconhece a tarefa, a LLM própria ainda pode
    escolher uma ferramenta dentro do subagente, então ela não entra no paralelo.
    """
    understanding = parent.brain.nlu.parse(task)
    name = understanding.intent or ""
    if not name:
        return name, 99
    if understanding.is_chat:
        return name, 0
    if name == "delegate":
        return name, 99
    evaluation = parent.broker.policy.evaluate(name, understanding.args)
    return name, int(evaluation.level) if evaluation.allowed else 99


def _run_one(parent: Any, task: str, tool: str, parallel: bool) -> TaskResult:
    started = time.monotonic()
    if tool == "delegate":
        return TaskResult(task, "Um subagente não delega de novo.", tool)
    try:
        answer = _subagent(parent).run(task)
    except Exception as exc:  # noqa: BLE001 — um subagente que quebra não derruba os outros
        answer = f"falhou: {type(exc).__name__}: {exc}"
    return TaskResult(task, answer, tool, time.monotonic() - started, parallel)


def run_tasks(parent: Any, tasks: list[str]) -> list[TaskResult]:
    plans = [(task, *_level(parent, task)) for task in tasks]
    results: dict[int, TaskResult] = {}
    readers = [index for index, (_, _, level) in enumerate(plans) if level == 0]
    if len(readers) > 1:
        with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(readers))) as pool:
            futures = {
                index: pool.submit(_run_one, parent, plans[index][0], plans[index][1], True) for index in readers
            }
            for index, future in futures.items():
                results[index] = future.result()
    for index, (task, tool, _level_) in enumerate(plans):
        if index not in results:
            results[index] = _run_one(parent, task, tool, False)
    return [results[index] for index in range(len(plans))]


def format_results(results: list[TaskResult]) -> str:
    parallel = sum(1 for item in results if item.parallel)
    head = f"Subagentes: {len(results)} tarefa(s)"
    if parallel:
        head += f", {parallel} em paralelo"
    lines = [head + "."]
    for number, item in enumerate(results, 1):
        via = f" · {item.tool}" if item.tool else ""
        lines.append(f"\n[{number}] {item.task}{via} ({item.seconds:.1f}s)")
        lines.append(item.answer.strip() or "(sem resposta)")
    lines.append("\nCada resposta é a do subagente, sem resumo meu.")
    return _truncate("\n".join(lines))


def delegate(args: dict[str, Any], ctx: ToolContext) -> str:
    parent = getattr(ctx, "agent", None)
    if parent is None:
        raise ToolError("subagentes só existem dentro de uma conversa com o Infinite")
    if getattr(parent, "is_subagent", False):
        raise ToolError("um subagente não delega de novo")
    raw = args.get("tasks")
    tasks = [str(item).strip() for item in raw] if isinstance(raw, list) else split_tasks(str(raw or ""))
    tasks = [task for task in tasks if task]
    if not tasks:
        raise ToolError("diga as tarefas separadas por ';' (ex.: pesquise X; quanto é 2+2)")
    if len(tasks) > MAX_TASKS:
        raise ToolError(f"no máximo {MAX_TASKS} tarefas por vez (recebi {len(tasks)})")
    return format_results(run_tasks(parent, tasks))


def build_subagent_tools() -> list[Tool]:
    return [
        Tool(
            "delegate",
            "Divide um pedido composto em tarefas e roda cada uma num subagente isolado. Leituras correm em "
            "paralelo; o que pede autorização roda em ordem e continua pedindo autorização.",
            _schema({"tasks": _str("tarefas separadas por ';' ou 'e depois'")}, ["tasks"]),
            delegate,
            group="core",
        ),
    ]
