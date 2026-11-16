from __future__ import annotations

from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QLineEdit, QPushButton, QFrame, QTextEdit, QSpinBox, QHBoxLayout
from PySide6.QtCore import Qt

from ..core.api_client import api


class TrainingView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 30, 30, 30)
        layout.setSpacing(16)

        title = QLabel("AUTO-TREINAMENTO")
        title.setStyleSheet("font-size: 16pt; font-weight: bold; letter-spacing: 6px;")
        layout.addWidget(title)

        sub = QLabel("Treine o Infinite pela internet usando fontes públicas")
        sub.setStyleSheet("color: #94a3b8;")
        layout.addWidget(sub)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(20, 20, 20, 20)
        cl.setSpacing(10)
        cl.addWidget(QLabel("Temas (separados por vírgula)"))
        self.topics = QLineEdit("programming architecture, system design, algorithms, network security, rfc")
        cl.addWidget(self.topics)
        h = QHBoxLayout()
        h.addWidget(QLabel("Ciclos"))
        self.rounds = QSpinBox()
        self.rounds.setRange(1, 100)
        self.rounds.setValue(50)
        h.addWidget(self.rounds)
        h.addStretch()
        cl.addLayout(h)
        go = QPushButton("INICIAR TREINAMENTO")
        go.setObjectName("primary")
        go.clicked.connect(self.run)
        cl.addWidget(go)
        layout.addWidget(card)

        log = QFrame()
        log.setObjectName("card")
        ll = QVBoxLayout(log)
        ll.setContentsMargins(20, 20, 20, 20)
        ll.addWidget(QLabel("Log"))
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setObjectName("chatBox")
        ll.addWidget(self.out)
        layout.addWidget(log)

        layout.addStretch()

    def run(self):
        self.out.append("[INICIANDO] Auto-treinamento via API...")
        try:
            res = api.train(self.topics.text(), self.rounds.value())
            self.out.append(str(res))
        except Exception as e:
            self.out.append(f"[ERRO] {e}")
