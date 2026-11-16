"""Memória em SQLite: fatos duráveis + histórico de conversa.

FTS5 dá busca textual decente sem dependências. A busca vetorial fica em
`vectors.py` e lê os fatos por `all_facts`.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Memory:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.fts = False
        self._init()

    def _init(self) -> None:
        cur = self.db.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY,
                ts TEXT NOT NULL,
                text TEXT NOT NULL,
                tags TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY,
                ts TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL
            );
            """
        )
        try:
            cur.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts
                USING fts5(text, tags, content='facts', content_rowid='id');
                CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
                  INSERT INTO facts_fts(rowid, text, tags)
                  VALUES (new.id, new.text, new.tags);
                END;
                CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
                  INSERT INTO facts_fts(facts_fts, rowid, text, tags)
                  VALUES ('delete', old.id, old.text, old.tags);
                END;
                CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
                  INSERT INTO facts_fts(facts_fts, rowid, text, tags)
                  VALUES ('delete', old.id, old.text, old.tags);
                  INSERT INTO facts_fts(rowid, text, tags)
                  VALUES (new.id, new.text, new.tags);
                END;
                """
            )
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False
        self.db.commit()

    # ------------------------------------------------------------- fatos
    def add_fact(self, text: str, tags: str = "") -> int:
        cur = self.db.execute(
            "INSERT INTO facts (ts, text, tags) VALUES (?, ?, ?)", (_now(), text.strip(), tags.strip())
        )
        self.db.commit()
        return int(cur.lastrowid)

    def search(self, query: str, limit: int = 6) -> list[str]:
        query = (query or "").strip()
        if not query:
            return []
        if self.fts:
            safe = " ".join(re.findall(r"[\wÀ-ÿ]+", query, flags=re.UNICODE))
            if not safe:
                return []
            try:
                rows = self.db.execute(
                    "SELECT text FROM facts_fts WHERE facts_fts MATCH ? ORDER BY rank LIMIT ?",
                    (safe, limit),
                ).fetchall()
                return [row["text"] for row in rows]
            except sqlite3.OperationalError:
                pass
        rows = self.db.execute(
            "SELECT text FROM facts WHERE text LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        return [row["text"] for row in rows]

    def all_facts(self) -> list[tuple[int, str]]:
        """(id, texto) de todos os fatos, para a busca vetorial."""
        rows = self.db.execute("SELECT id, text FROM facts ORDER BY id").fetchall()
        return [(int(row["id"]), row["text"]) for row in rows]

    def recent_facts(self, limit: int = 10) -> list[str]:
        rows = self.db.execute(
            "SELECT text FROM facts ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [row["text"] for row in rows]

    # --------------------------------------------------------- histórico
    def add_turn(self, role: str, content: str) -> None:
        self.db.execute(
            "INSERT INTO turns (ts, role, content) VALUES (?, ?, ?)", (_now(), role, content)
        )
        self.db.commit()

    def search_turns(self, query: str, limit: int = 8) -> list[dict[str, str]]:
        query = (query or "").strip()
        if not query:
            return []
        rows = self.db.execute(
            "SELECT id, ts, role, content FROM turns WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        if not rows:
            tokens = [token for token in re.findall(r"[\wÀ-ÿ]+", query, flags=re.UNICODE) if len(token) > 2]
            for token in tokens:
                extra = self.db.execute(
                    "SELECT id, ts, role, content FROM turns WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
                    (f"%{token}%", limit),
                ).fetchall()
                rows.extend(extra)
                if len(rows) >= limit:
                    break
        seen: set[int] = set()
        out: list[dict[str, str]] = []
        for row in rows:
            ident = int(row["id"])
            if ident in seen:
                continue
            seen.add(ident)
            out.append(
                {
                    "id": str(ident),
                    "ts": row["ts"],
                    "role": row["role"],
                    "content": row["content"],
                }
            )
            if len(out) >= limit:
                break
        return out

    def recent_turns(self, limit: int = 10) -> list[dict[str, str]]:
        rows = self.db.execute(
            "SELECT id, ts, role, content FROM turns ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [
            {"id": str(row["id"]), "ts": row["ts"], "role": row["role"], "content": row["content"]}
            for row in reversed(rows)
        ]

    # ------------------------------------------------------------ resumo
    def context(self, limit: int = 10) -> str:
        facts = self.recent_facts(limit)
        if not facts:
            return "(nenhum fato salvo ainda)"
        return "\n".join(f"- {fact}" for fact in facts)

    def close(self) -> None:
        self.db.close()
