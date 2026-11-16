"""Registro de auditoria append-only com encadeamento de hash.

Cada linha carrega o hash da linha anterior. Se alguém editar ou apagar um
evento, a cadeia quebra e `verify()` aponta onde. Não é imutável (o dono do
arquivo sempre pode reescrever tudo), mas é à prova de edição casual.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _digest(record: dict[str, Any]) -> str:
    body = json.dumps(record, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._last: str | None = self._read_last_hash()

    def _read_last_hash(self) -> str | None:
        if not self.path.exists():
            return None
        with self.path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 8192))
            tail = fh.read().decode("utf-8", errors="replace").strip().splitlines()
        if not tail:
            return None
        try:
            return json.loads(tail[-1]).get("hash")
        except json.JSONDecodeError:
            return None

    def append(self, event: dict[str, Any]) -> str:
        record = dict(event)
        # Um evento por vez: subagentes em paralelo não podem quebrar a cadeia.
        with self._lock:
            record["ts"] = datetime.now(timezone.utc).isoformat()
            record["prev"] = self._last
            record["hash"] = _digest({k: v for k, v in record.items() if k != "hash"})
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._last = record["hash"]
            return record["hash"]

    @staticmethod
    def verify(path: Path) -> tuple[bool, int, str]:
        """Retorna (ok, total_de_eventos, mensagem)."""
        path = Path(path)
        if not path.exists():
            return True, 0, "sem eventos"
        prev = None
        total = 0
        with path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                total += 1
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    return False, total, f"linha {lineno} não é JSON"
                stored = record.get("hash")
                body = {k: v for k, v in record.items() if k != "hash"}
                if _digest(body) != stored:
                    return False, total, f"linha {lineno} adulterada (hash inválido)"
                if record.get("prev") != prev:
                    return False, total, f"linha {lineno} quebra a cadeia"
                prev = stored
        return True, total, "cadeia íntegra"
