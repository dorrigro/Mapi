"""Diário em Markdown: um arquivo por dia com tudo o que aconteceu.

O audit log é para integridade (hash encadeado, compacto, máquina). O diário é
para leitura humana: conversas, ferramentas, aprovações e erros, com contexto.

Segredos são redigidos antes de escrever. Ainda assim, trate `docs/diario/`
como privado: ele contém o conteúdo das suas conversas.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|senha|password|passwd|authorization)\b"
            r"\s*[:=]\s*(\"[^\"]*\"|'[^']*'|\S+)"
        ),
        r"\1=***",
    ),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), "***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"), "Bearer ***"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "sk-***"),
]

MAX_BLOCK = 4000
MAX_DETAIL = 700


def redact(text: str) -> str:
    clean = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        clean = pattern.sub(replacement, clean)
    return clean


def _fence(text: str, language: str = "") -> str:
    """Bloco de código seguro mesmo quando o conteúdo tem crases."""
    if "```" in text:
        return "\n".join("    " + line for line in text.splitlines())
    return f"```{language}\n{text}\n```"


class DailyJournal:
    def __init__(self, directory: Path, enabled: bool = True):
        self.directory = Path(directory)
        self.enabled = enabled
        self._lock = threading.Lock()
        if self.enabled:
            self.directory.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- interno
    def path_for(self, day: date | None = None) -> Path:
        return self.directory / f"{(day or date.today()):%Y-%m-%d}.md"

    def _append(self, heading: str, body: str) -> None:
        if not self.enabled:
            return
        body = redact(body).strip()
        if len(body) > MAX_BLOCK:
            body = body[:MAX_BLOCK] + "\n\n… [truncado]"
        path = self.path_for()
        stamp = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            new_file = not path.exists()
            with path.open("a", encoding="utf-8") as handle:
                if new_file:
                    handle.write(f"# Diário — {date.today():%d/%m/%Y}\n\n")
                    handle.write(
                        "> Registro automático do Infinite. Contém conversas e ações; "
                        "mantenha privado.\n\n"
                    )
                handle.write(f"## {stamp} — {heading}\n\n{body}\n\n")

    # -------------------------------------------------------------- eventos
    def user(self, text: str) -> None:
        self._append("você", text)

    def assistant(self, text: str) -> None:
        self._append("infinite", text)

    def note(self, text: str) -> None:
        self._append("nota", text)

    def error(self, where: str, message: str) -> None:
        self._append(f"erro em {where}", message)

    def denied(self, tool: str, reason: str) -> None:
        self._append(f"bloqueado · `{tool}`", reason)

    def tool(
        self,
        name: str,
        args: dict[str, Any],
        status: str,
        detail: str,
        seconds: float,
    ) -> None:
        arguments = json.dumps(args, ensure_ascii=False, indent=2, default=str)
        if len(arguments) > MAX_DETAIL:
            arguments = arguments[:MAX_DETAIL] + "…"
        detail = str(detail)
        if len(detail) > MAX_DETAIL:
            detail = detail[:MAX_DETAIL] + "…"
        body = "\n\n".join(
            [
                f"**status:** {status} · **tempo:** {seconds:.2f}s",
                "argumentos:\n" + _fence(arguments, "json"),
                "resultado:\n" + _fence(redact(detail) if detail else "(vazio)"),
            ]
        )
        self._append(f"ferramenta · `{name}`", body)

    def today_summary(self) -> str:
        path = self.path_for()
        if not path.exists():
            return "sem registros hoje"
        text = path.read_text(encoding="utf-8")
        entries = text.count("\n## ")
        return f"{path} ({entries} eventos)"


class NullJournal:
    """Usado quando o diário está desligado; mantém o agente sem ramificações."""

    enabled = False

    def path_for(self, day=None) -> Path:
        return Path("")

    def user(self, text: str) -> None: ...
    def assistant(self, text: str) -> None: ...
    def note(self, text: str) -> None: ...
    def error(self, where: str, message: str) -> None: ...
    def denied(self, tool: str, reason: str) -> None: ...
    def tool(self, name, args, status, detail, seconds) -> None: ...
    def today_summary(self) -> str:
        return "diário desligado"
