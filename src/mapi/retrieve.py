"""Recuperação de conhecimento já gravado neste PC.

Inspirado na ideia de buscar antes de inventar (bases de conhecimento), sem
framework de terceiros: memória SQLite + itens do auto-treino, por texto exato
e por proximidade vetorial (`vectors.py`). Só devolve o que está armazenado.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_WORD = re.compile(r"[\wÀ-ÿ]+", re.UNICODE)
_KNOWLEDGE_FLOOR = 0.3


def _needles(query: str) -> list[str]:
    query = (query or "").strip()
    if not query:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for candidate in [query, *[word for word in _WORD.findall(query) if len(word) > 3]]:
        key = candidate.lower()
        if key not in seen:
            seen.add(key)
            out.append(candidate)
    return out


def gather(query: str, memory: Any = None, root: Path | None = None, limit: int = 8) -> list[tuple[str, str]]:
    needles = _needles(query)
    if not needles or limit <= 0:
        return []
    hits: list[tuple[str, str]] = []
    if memory is not None:
        for needle in needles:
            try:
                found = list(memory.search(needle, limit) or [])
            except Exception:  # noqa: BLE001 — busca ruim não inventa no lugar
                found = []
            for text in found:
                hits.append(("memória", text))
        if hasattr(memory, "search_turns"):
            current = query.strip().lower()
            for needle in needles:
                try:
                    turns = list(memory.search_turns(needle, min(limit, 4)) or [])
                except Exception:  # noqa: BLE001
                    turns = []
                for row in turns:
                    content = str(row.get("content") or "").strip()
                    if not content:
                        continue
                    if content.lower() == current:
                        continue
                    hits.append(("conversa", content))
        if not any(source == "memória" for source, _ in hits) and hasattr(memory, "recent_facts"):
            keys = {needle.lower() for needle in needles}
            try:
                recent = list(memory.recent_facts(40) or [])
            except Exception:  # noqa: BLE001
                recent = []
            for text in recent:
                blob = text.lower()
                if any(key in blob for key in keys if len(key) > 3):
                    hits.append(("memória", text))
    data_dir = Path(root) / "data" if root is not None else None
    if memory is not None:
        try:
            from .vectors import memory_hits

            for text, _score in memory_hits(memory, query, limit, data_dir):
                hits.append(("memória", text))
        except Exception:  # noqa: BLE001 — a busca vetorial é reforço, não requisito
            pass
    try:
        from .selftrain import get_trainer
        from .vectors import knowledge_hits

        trainer = get_trainer(root)
        # Só o que está perto da pergunta inteira; uma palavra solta em comum não basta.
        for item, _score in knowledge_hits(trainer.knowledge, query, limit, data_dir, floor=_KNOWLEDGE_FLOOR):
            summary = item.summary or (item.rules[0] if item.rules else item.title)
            hits.append(("treino", f"{item.topic}: {summary}"))
    except Exception:  # noqa: BLE001 — treino ausente não derruba a conversa
        pass
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for source, text in hits:
        key = text.strip()
        if key and key not in seen:
            seen.add(key)
            unique.append((source, text))
        if len(unique) >= limit:
            break
    return unique


def render(hits: list[tuple[str, str]]) -> str:
    lines = ["Não inventei. O que já está gravado neste PC:"]
    for source, text in hits:
        lines.append(f"- ({source}) {text}")
    return "\n".join(lines)
