from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader, StatCard


class HomeView(QWidget):
    def __init__(self, open_page=None):
        super().__init__()
        self.open_page = open_page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        self.header = PageHeader("Painel deste computador", "O cérebro do Infinite corre aqui. Celular e relógio só entram.")
        layout.addWidget(self.header)

        grid = QGridLayout()
        grid.setSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        self.brain = StatCard("Cérebro", "a carregar", "agente neste processo")
        self.code = StatCard("Código", "—", "pareamento na LAN")
        self.live = StatCard("Ligados", "—", "PC, celular, relógio")
        self.nlu = StatCard("Entendimento", "—", "intenções próprias")
        self.llm = StatCard("LLM própria", "—", "treino local")
        self.net = StatCard("Dados", "—", "pasta gravável")
        for index, card in enumerate((self.brain, self.code, self.live, self.nlu, self.llm, self.net)):
            grid.addWidget(card, index // 3, index % 3)
        layout.addLayout(grid)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        chat = QPushButton("Conversar")
        chat.setObjectName("primary")
        chat.clicked.connect(lambda: self._go("chat"))
        devices = QPushButton("Parear celular")
        devices.setObjectName("accent")
        devices.clicked.connect(lambda: self._go("devices"))
        status = QPushButton("Diagnóstico")
        status.clicked.connect(lambda: self._go("status"))
        actions.addWidget(chat)
        actions.addWidget(devices)
        actions.addWidget(status)
        actions.addStretch()
        layout.addLayout(actions)

        self.feed = QLabel("Ainda sem fatos na memória.")
        self.feed.setObjectName("feed")
        self.feed.setWordWrap(True)
        layout.addWidget(self.feed)
        layout.addStretch()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.refresh()

    def _go(self, key: str) -> None:
        if self.open_page:
            self.open_page(key)

    def refresh(self) -> None:
        snap = runtime.snapshot()
        user = snap.get("user") or "Rodrigo"
        self.header.subtitle.setText(
            f"Uso pessoal de {user}. Nada além deste PC — celular e relógio falam com o mesmo agente."
        )
        self.brain.set_data(
            "neste processo" if snap["ready"] else "ainda não anexou",
            f"{snap.get('name', 'Infinite')} {snap.get('version', '')}",
        )
        self.code.set_data(snap["pair_code"] or "—", f"porta {snap['port']} · {'TLS' if snap['tls'] else 'HTTP'}")
        online = snap["online"]
        self.live.set_data(
            f"PC {online.get('pc', 0)}   celular {online.get('phone', 0)}   relógio {online.get('watch', 0)}",
            "contagem ao vivo do hub",
        )
        self.nlu.set_data(
            f"{snap['nlu']} intenções" if snap["nlu"] else "—",
            f"{snap['tools']} ferramentas" if snap["tools"] else "padrões + classificador",
        )
        engine = snap.get("engine") or {}
        if engine.get("ready"):
            self.llm.set_data(
                str(engine.get("size") or "treinada"),
                f"passo {engine.get('step')} · {engine.get('gpu') or 'CPU'}",
            )
        else:
            self.llm.set_data("NLU sozinho", engine.get("error") or "ainda sem checkpoint neste PC")
        data_dir = str(snap.get("data_dir") or "")
        # Só o nome da pasta no valor; o caminho inteiro fica na linha de baixo.
        self.net.set_data(Path(data_dir).name if data_dir else "—", data_dir or (snap.get("journal") or ""))
        facts = snap.get("facts") or []
        if facts:
            self.feed.setText("Memória recente:\n" + "\n".join(f"• {item}" for item in facts[:6]))
        else:
            self.feed.setText("Memória vazia por enquanto. O que você contar no chat fica gravado aqui.")
