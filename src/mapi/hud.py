"""Dados do HUD (Fase 6): o que a faixa sempre visível mostra.

Só leitura local, sem rede e sem Qt: o desenho fica em `desktop_app/hud.py`.
Cada campo vem de uma fonte deste PC; o que não dá para medir fica `None` e a
faixa simplesmente não mostra (em vez de mostrar um número inventado).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

_WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
_CPU_PRIMED = False


def _memory_used() -> float | None:
    try:
        from .pc import _ram

        ram = _ram()
    except Exception:  # noqa: BLE001
        return None
    if not ram or not ram[0]:
        return None
    total, available = ram
    return round(100.0 * (total - available) / total, 1)


def _cpu_and_battery() -> tuple[float | None, str | None]:
    try:
        import psutil  # type: ignore
    except Exception:  # noqa: BLE001
        return None, None
    global _CPU_PRIMED
    try:
        cpu = float(psutil.cpu_percent(interval=None))
    except Exception:  # noqa: BLE001
        cpu = None
    if not _CPU_PRIMED:
        # A primeira leitura do psutil não tem intervalo para comparar e vem 0.0.
        _CPU_PRIMED = True
        cpu = None
    try:
        info = psutil.sensors_battery()
        battery = None if info is None else f"{info.percent:.0f}%{' ⚡' if info.power_plugged else ''}"
    except Exception:  # noqa: BLE001
        battery = None
    return cpu, battery


def _next_reminder(agent: Any) -> str | None:
    scheduler = getattr(getattr(agent, "ctx", None), "scheduler", None)
    store = getattr(scheduler, "store", None)
    if store is None:
        return None
    try:
        items = store.list(active_only=True, limit=1)
    except Exception:  # noqa: BLE001
        return None
    if not items:
        return None
    item = items[0]
    try:
        due = datetime.fromisoformat(str(item.get("due_local") or item.get("due")))
        when = due.strftime("%d/%m %H:%M")
    except ValueError:
        when = str(item.get("due") or "")
    return f"{when} · {str(item.get('text') or '')[:60]}"


def snapshot(cfg: Any, agent: Any = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    cpu, battery = _cpu_and_battery()
    brain = getattr(agent, "brain", None)
    engine = getattr(brain, "engine", None)
    try:
        llm = bool(engine.available()) if engine is not None else None
    except Exception:  # noqa: BLE001
        llm = None
    nlu = getattr(brain, "nlu", None)
    return {
        "name": str(cfg.identity.get("name", "Infinite")),
        "clock": now.strftime("%H:%M"),
        "date": f"{_WEEKDAYS[now.weekday()]} {now:%d/%m}",
        "cpu": cpu,
        "ram": _memory_used(),
        "battery": battery,
        "llm": llm,
        "intents": len(nlu.intents) if nlu is not None else None,
        "reminder": _next_reminder(agent),
        "online": _online(cfg),
    }


def _online(cfg: Any) -> bool | None:
    try:
        from . import offline

        return offline.peek(cfg)
    except Exception:  # noqa: BLE001
        return None


def status_line(snap: dict[str, Any]) -> str:
    parts = []
    if snap.get("cpu") is not None:
        parts.append(f"CPU {snap['cpu']:.0f}%")
    if snap.get("ram") is not None:
        parts.append(f"RAM {snap['ram']:.0f}%")
    if snap.get("battery"):
        parts.append(f"bateria {snap['battery']}")
    if snap.get("llm") is not None:
        parts.append("LLM própria" if snap["llm"] else "só NLU")
    if snap.get("intents"):
        parts.append(f"{snap['intents']} intenções")
    if snap.get("online") is False:
        parts.append("sem internet")
    return " · ".join(parts)
