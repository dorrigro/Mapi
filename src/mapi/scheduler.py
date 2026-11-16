"""Lembretes e rotinas: o que faz o Infinite deixar de ser reativo.

O armazenamento é SQLite separado da memória (`data/scheduler.db`) para que
apagar fatos ou conversas não apague compromissos. O agendador roda em uma
thread daemon e só publica eventos; quem decide como avisar (terminal, PWA,
diário) é o chamador.

Formatos aceitos em `when`:
  - ISO:        2026-10-22T18:30, 2026-10-22 18:30
  - hora:       18:30 (hoje ou amanhã, se já passou)
  - relativo:   +15m, 2h, 30 minutos, em 3 dias
  - nome do dia: segunda 08:00, amanhã 07:30, hoje 22:00
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

_WEEKDAYS = {
    "segunda": 0,
    "terça": 1,
    "terca": 1,
    "quarta": 2,
    "quinta": 3,
    "sexta": 4,
    "sábado": 5,
    "sabado": 5,
    "domingo": 6,
}

_UNIT_SECONDS = {
    "s": 1,
    "seg": 1,
    "segundo": 1,
    "segundos": 1,
    "m": 60,
    "min": 60,
    "minuto": 60,
    "minutos": 60,
    "h": 3600,
    "hora": 3600,
    "horas": 3600,
    "d": 86400,
    "dia": 86400,
    "dias": 86400,
    "semana": 604800,
    "semanas": 604800,
}

_RECURRENCE_RE = re.compile(r"^(none|diario|diário|daily|dias|uteis|úteis|weekdays|semanal|weekly|every:(\d+))$")


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _parse_hhmm(text: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def parse_when(value: str, now: datetime | None = None) -> datetime:
    """Converte texto humano em datetime com fuso local. Levanta ValueError."""
    text = str(value or "").strip().lower()
    if not text:
        raise ValueError("quando? informe data/hora ou um intervalo")
    now = now or _local_now()
    if now.tzinfo is None:
        now = now.astimezone()

    # ISO / data e hora explícitas.
    iso = text.replace("z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=now.tzinfo)
        return parsed
    except ValueError:
        pass

    date_only = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if date_only:
        parsed = datetime(int(date_only[1]), int(date_only[2]), int(date_only[3]), 9, 0)
        return parsed.replace(tzinfo=now.tzinfo)

    # "amanhã 08:00", "hoje 22:30", "segunda 07:00".
    day_match = re.fullmatch(r"(hoje|amanh[aã]|segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo)(?:\s+(.+))?", text)
    if day_match:
        day_word = day_match.group(1)
        rest = (day_match.group(2) or "09:00").strip()
        hhmm = _parse_hhmm(rest)
        if hhmm is None:
            raise ValueError("hora inválida; use HH:MM")
        base = now.date()
        if day_word == "amanhã" or day_word == "amanha":
            base = base + timedelta(days=1)
        elif day_word not in {"hoje"}:
            target = _WEEKDAYS[day_word.replace("ç", "c")]
            delta = (target - now.weekday()) % 7
            if delta == 0 and (hhmm[0], hhmm[1]) <= (now.hour, now.minute):
                delta = 7
            base = base + timedelta(days=delta)
        return datetime(base.year, base.month, base.day, hhmm[0], hhmm[1], tzinfo=now.tzinfo)

    hhmm = _parse_hhmm(text)
    if hhmm:
        candidate = now.replace(hour=hhmm[0], minute=hhmm[1], second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate

    # "em 15 minutos", "+2h", "30m", "1 dia".
    relative = re.fullmatch(
        r"(?:em\s+|daqui\s+a\s+|\+)?(\d+)\s*(s|seg|segundo|segundos|m|min|minuto|minutos|h|hora|horas|d|dia|dias|semana|semanas)",
        text,
    )
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2)
        seconds = amount * _UNIT_SECONDS[unit]
        if seconds <= 0:
            raise ValueError("o intervalo precisa ser positivo")
        return now + timedelta(seconds=seconds)

    raise ValueError(
        "não entendi o horário. Use, por exemplo: 18:30, amanhã 08:00, +30m, 2h, segunda 09:00"
    )


def normalize_recurrence(value: str | None) -> str:
    text = str(value or "none").strip().lower()
    if text in {"diario", "diário", "daily", "todo dia", "todos os dias"}:
        return "daily"
    if text in {"dias uteis", "dias úteis", "uteis", "úteis", "weekdays"}:
        return "weekdays"
    if text in {"semanal", "weekly", "toda semana"}:
        return "weekly"
    match = re.fullmatch(r"every:(\d+)", text)
    if match:
        minutes = int(match.group(1))
        if minutes < 5:
            raise ValueError("o intervalo mínimo é 5 minutos")
        return f"every:{minutes}"
    if text in {"none", "nunca", "uma vez", "once", ""}:
        return "none"
    raise ValueError("recorrência inválida: use none, daily, weekdays, weekly ou every:N")


def _next_due(current: datetime, recurrence: str) -> datetime | None:
    if recurrence == "daily":
        return current + timedelta(days=1)
    if recurrence == "weekdays":
        candidate = current + timedelta(days=1)
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
        return candidate
    if recurrence == "weekly":
        return current + timedelta(days=7)
    if recurrence.startswith("every:"):
        return current + timedelta(minutes=int(recurrence.split(":", 1)[1]))
    return None


def humanize(dt: datetime) -> str:
    """Data local curta, sem depender de locale do Windows."""
    months = [
        "jan", "fev", "mar", "abr", "mai", "jun",
        "jul", "ago", "set", "out", "nov", "dez",
    ]
    names = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
    local = dt.astimezone()
    return f"{names[local.weekday()]} {local.day:02d} {months[local.month - 1]} {local:%H:%M}"


class ReminderStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY,
                created TEXT NOT NULL,
                due TEXT NOT NULL,
                text TEXT NOT NULL,
                recurrence TEXT NOT NULL DEFAULT 'none',
                active INTEGER NOT NULL DEFAULT 1,
                last_run TEXT
            );
            """
        )
        self.db.commit()

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["active"] = bool(item["active"])
        item["due_local"] = datetime.fromisoformat(item["due"]).astimezone().isoformat()
        return item

    def add(
        self,
        text: str,
        when: str,
        recurrence: str = "none",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        text = str(text or "").strip()
        if not text:
            raise ValueError("texto do lembrete vazio")
        reference = now or _local_now()
        if reference.tzinfo is None:
            reference = reference.astimezone()
        due = parse_when(when, reference)
        recurrence = normalize_recurrence(recurrence)
        if due <= reference:
            raise ValueError("o horário precisa estar no futuro")
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO reminders (created, due, text, recurrence) VALUES (?, ?, ?, ?)",
                (datetime.now(timezone.utc).isoformat(), due.astimezone(timezone.utc).isoformat(), text, recurrence),
            )
            self.db.commit()
            row = self.db.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row(row)

    def list(self, active_only: bool = True, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT * FROM reminders"
        if active_only:
            query += " WHERE active = 1"
        query += " ORDER BY due ASC LIMIT ?"
        with self._lock:
            rows = self.db.execute(query, (max(1, min(int(limit), 200)),)).fetchall()
        return [self._row(row) for row in rows]

    def cancel(self, reminder_id: int) -> bool:
        with self._lock:
            cur = self.db.execute("UPDATE reminders SET active = 0 WHERE id = ? AND active = 1", (int(reminder_id),))
            self.db.commit()
            return cur.rowcount > 0

    def due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        reference = (now or _local_now()).astimezone(timezone.utc).isoformat()
        with self._lock:
            rows = self.db.execute(
                "SELECT * FROM reminders WHERE active = 1 AND due <= ? ORDER BY due ASC",
                (reference,),
            ).fetchall()
        return [self._row(row) for row in rows]

    def mark_run(self, reminder_id: int, now: datetime | None = None) -> dict[str, Any] | None:
        """Marca como executado e agenda a próxima ocorrência, se houver."""
        reference = now or _local_now()
        with self._lock:
            row = self.db.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            if row is None:
                return None
            current = datetime.fromisoformat(row["due"]).astimezone()
            following = _next_due(current, row["recurrence"])
            if following is None:
                self.db.execute(
                    "UPDATE reminders SET active = 0, last_run = ? WHERE id = ?",
                    (reference.astimezone(timezone.utc).isoformat(), int(reminder_id)),
                )
            else:
                # Se o PC ficou desligado, não dispara uma avalanche de ocorrências:
                # pula para a primeira ocorrência futura.
                while following <= reference:
                    nxt = _next_due(following, row["recurrence"])
                    if nxt is None:
                        break
                    following = nxt
                self.db.execute(
                    "UPDATE reminders SET due = ?, last_run = ? WHERE id = ?",
                    (
                        following.astimezone(timezone.utc).isoformat(),
                        reference.astimezone(timezone.utc).isoformat(),
                        int(reminder_id),
                    ),
                )
            self.db.commit()
        return self.list_one(int(reminder_id))

    def list_one(self, reminder_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.db.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        return self._row(row) if row else None

    def count_active(self) -> int:
        with self._lock:
            row = self.db.execute("SELECT COUNT(*) AS n FROM reminders WHERE active = 1").fetchone()
        return int(row["n"])

    def close(self) -> None:
        self.db.close()


class Scheduler:
    """Thread que verifica vencimentos e publica eventos. Não executa o agente."""

    def __init__(
        self,
        store: ReminderStore,
        on_due: Callable[[dict[str, Any]], None] | None = None,
        interval: float = 15.0,
    ):
        self.store = store
        self.on_due = on_due or (lambda item: None)
        self.interval = max(2.0, float(interval))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="infinite-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — o agendador nunca pode morrer
                time.sleep(self.interval)

    def tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        fired: list[dict[str, Any]] = []
        for item in self.store.due(now):
            following = self.store.mark_run(item["id"], now)
            event = dict(item)
            event["next_due"] = following["due"] if following else None
            try:
                self.on_due(event)
            except Exception:  # noqa: BLE001
                pass
            fired.append(event)
        return fired


# ------------------------------------------------------------------ ferramentas


def _store(ctx) -> tuple[ReminderStore, bool]:
    """Usa o agendador do processo; se não houver, abre o banco na hora."""
    scheduler = getattr(ctx, "scheduler", None)
    if scheduler is not None and getattr(scheduler, "store", None) is not None:
        return scheduler.store, False
    return ReminderStore(ctx.config.data_dir / "scheduler.db"), True


def _recurrence_label(value: str) -> str:
    return {
        "none": "uma vez",
        "daily": "todo dia",
        "weekdays": "dias úteis",
        "weekly": "toda semana",
    }.get(value, value.replace("every:", "a cada ") + (" min" if value.startswith("every:") else ""))


def _format_item(item: dict[str, Any]) -> str:
    due = datetime.fromisoformat(item["due"]).astimezone()
    when = humanize(due)
    if item["active"]:
        return f"#{item['id']} · {when} · {_recurrence_label(item['recurrence'])}\n  {item['text']}"
    last = item.get("last_run")
    extra = f" (executado em {humanize(datetime.fromisoformat(last))})" if last else ""
    return f"#{item['id']} · inativo{extra}\n  {item['text']}"


def reminder_create(args: dict[str, Any], ctx) -> str:
    text = str(args.get("text", "")).strip()
    when = str(args.get("when", "")).strip()
    recurrence = str(args.get("recurrence") or "none")
    store, owned = _store(ctx)
    try:
        item = store.add(text, when, recurrence)
        due = datetime.fromisoformat(item["due"]).astimezone()
        return (
            f"lembrete #{item['id']} agendado para {humanize(due)} "
            f"({_recurrence_label(item['recurrence'])}): {item['text']}"
        )
    except ValueError as exc:
        from .tools import ToolError

        raise ToolError(str(exc)) from None
    finally:
        if owned:
            store.close()


def reminder_list(args: dict[str, Any], ctx) -> str:
    store, owned = _store(ctx)
    try:
        items = store.list(active_only=bool(args.get("active_only", True)), limit=int(args.get("limit") or 30))
    finally:
        if owned:
            store.close()
    if not items:
        return "nenhum lembrete agendado"
    return "\n".join(_format_item(item) for item in items)


def _plain(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(ch))


def reminder_cancel(args: dict[str, Any], ctx) -> str:
    from .tools import ToolError

    raw = args.get("id")
    query = str(args.get("text") or "").strip()
    try:
        reminder_id: int | None = int(raw)
    except (TypeError, ValueError):
        reminder_id = None
        query = query or str(raw or "").strip()
    if reminder_id is None and not query:
        raise ToolError("informe o número do lembrete ou parte do texto dele")
    store, owned = _store(ctx)
    try:
        if reminder_id is None:
            matches = [item for item in store.list() if _plain(query) in _plain(item["text"])]
            if not matches:
                raise ToolError(f"nenhum lembrete ativo com \"{query}\"")
            if len(matches) > 1:
                options = "; ".join(f"#{item['id']} {item['text']}" for item in matches[:5])
                raise ToolError(f"mais de um lembrete com \"{query}\" ({options}); diga o número")
            reminder_id = int(matches[0]["id"])
        removed = store.cancel(reminder_id)
        item = store.list_one(reminder_id)
    finally:
        if owned:
            store.close()
    if not removed:
        return f"lembrete #{reminder_id} não encontrado ou já inativo"
    return f"lembrete #{reminder_id} cancelado: {item['text']}" if item else f"lembrete #{reminder_id} cancelado"


def build_scheduler_tools() -> list:
    from .tools import Tool, _int, _schema, _str

    return [
        Tool(
            "reminder_create",
            "Agenda um lembrete ou alarme. Aceita 18:30, amanhã 08:00, +30m, segunda 09:00; "
            "recorrência none, daily, weekdays, weekly ou every:N (minutos).",
            _schema(
                {
                    "text": _str("o que lembrar"),
                    "when": _str("quando: 18:30, amanhã 08:00, +30m, 2h, segunda 09:00"),
                    "recurrence": {
                        "type": "string",
                        "description": "none | daily | weekdays | weekly | every:30",
                        "default": "none",
                    },
                },
                ["text", "when"],
            ),
            reminder_create,
            group="rotina",
        ),
        Tool(
            "reminder_list",
            "Lista lembretes agendados, com id, horário e recorrência.",
            _schema(
                {
                    "active_only": {"type": "boolean", "default": True},
                    "limit": _int("quantidade", 30),
                },
                [],
            ),
            reminder_list,
            group="rotina",
        ),
        Tool(
            "reminder_cancel",
            "Cancela um lembrete pelo id ou por parte do texto. Não apaga o histórico; apenas o desativa.",
            _schema({"id": _int("id do lembrete"), "text": _str("parte do texto, se não souber o id")}, []),
            reminder_cancel,
            group="rotina",
        ),
    ]
