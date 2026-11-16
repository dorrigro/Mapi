from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader


class MemoryView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        layout.addWidget(PageHeader("Memória e diário", "Fatos duráveis neste PC e o registro humano do dia."))

        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Buscar um fato…")
        self.query.returnPressed.connect(self.search)
        go = QPushButton("Buscar")
        go.clicked.connect(self.search)
        reload_btn = QPushButton("Atualizar")
        reload_btn.clicked.connect(self.reload)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(go)
        search_row.addWidget(reload_btn)
        layout.addLayout(search_row)

        self.facts = QTextEdit()
        self.facts.setReadOnly(True)
        self.facts.setObjectName("panelText")
        layout.addWidget(self.facts, 1)

        self.journal_meta = QLabel("")
        self.journal_meta.setObjectName("cardSub")
        layout.addWidget(self.journal_meta)

        self.journal = QTextEdit()
        self.journal.setReadOnly(True)
        self.journal.setObjectName("panelText")
        layout.addWidget(self.journal, 2)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reload)
        self.timer.start(8000)
        self.reload()

    def _memory(self):
        agent = runtime.agent
        return None if agent is None else getattr(agent, "memory", None)

    def search(self) -> None:
        memory = self._memory()
        query = self.query.text().strip()
        if memory is None:
            self.facts.setPlainText("Memória ainda não anexou.")
            return
        if not query:
            self.reload()
            return
        hits = memory.search(query, limit=20)
        self.facts.setPlainText("\n".join(f"• {item}" for item in hits) or "Nada encontrado.")

    def reload(self) -> None:
        memory = self._memory()
        if memory is None:
            self.facts.setPlainText("Memória ainda não anexou neste processo.")
        else:
            facts = memory.recent_facts(30)
            self.facts.setPlainText("\n".join(f"• {item}" for item in facts) or "Nenhum fato gravado ainda.")
        cfg = runtime.cfg
        journal_dir = Path(getattr(cfg, "journal_dir", "") or "")
        today = journal_dir / f"{__import__('datetime').date.today():%Y-%m-%d}.md" if journal_dir else Path()
        if today.is_file():
            self.journal_meta.setText(str(today))
            self.journal.setPlainText(today.read_text(encoding="utf-8"))
        else:
            self.journal_meta.setText(str(journal_dir) if journal_dir else "diário não configurado")
            self.journal.setPlainText("Sem registros hoje.")
