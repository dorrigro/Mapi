"""SQLite sem conexão aberta entre uma operação e outra.

O aprendizado no uso e as respostas guardadas para o modo offline gravam pouco e
de vez em quando. Abrir e fechar a cada operação custa quase nada e evita que o
Windows trave o arquivo: dá para mover, copiar ou apagar a pasta de dados com o
Infinite aberto. O arquivo só nasce na primeira gravação.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

Statement = tuple[str, tuple[Any, ...]]


class Store:
    def __init__(self, path: Path, schema: str):
        self.path = Path(path)
        self.schema = schema
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(str(self.path))
        db.executescript(self.schema)
        return db

    def read(self, sql: str, params: Iterable[Any] = ()) -> list[tuple[Any, ...]]:
        """Linhas da consulta; lista vazia se o arquivo ainda não existe."""
        if not self.path.is_file():
            return []
        with self._lock, closing(self._connect()) as db:
            return db.execute(sql, tuple(params)).fetchall()

    def write(self, statements: Iterable[Statement]) -> None:
        """Executa as instruções numa transação só."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(self._connect()) as db:
            for sql, params in statements:
                db.execute(sql, params)
            db.commit()
