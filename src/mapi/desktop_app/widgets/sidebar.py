from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QLabel, QPushButton, QVBoxLayout, QWidget


PAGES = [
    ("home", "Início", "Painel deste PC"),
    ("chat", "Conversar", "Fale com o agente"),
    ("search", "Buscar", "Conversas, estúdio e memória"),
    ("devices", "Aparelhos", "Celular e relógio"),
    ("house", "Casa", "Cenas e automações"),
    ("memory", "Memória", "Fatos e diário"),
    ("settings", "Ajustes", "Voz, busca, hub"),
    ("status", "Diagnóstico", "O que está no ar"),
]


class Sidebar(QWidget):
    page_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("sidebar")
        self.setFixedWidth(248)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 22, 18, 18)
        layout.setSpacing(6)

        brand = QLabel("INFINITE")
        brand.setObjectName("logo")
        layout.addWidget(brand)
        self.owner = QLabel("uso pessoal")
        self.owner.setObjectName("logoSub")
        self.owner.setWordWrap(True)
        layout.addWidget(self.owner)
        layout.addSpacing(18)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, title, hint in PAGES:
            btn = QPushButton(f"{title}\n{hint}")
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setCursor(self.cursor())
            btn.clicked.connect(lambda _checked=False, k=key: self.page_changed.emit(k))
            self.group.addButton(btn)
            self.buttons[key] = btn
            layout.addWidget(btn)

        layout.addStretch()
        self.live = QLabel("hub: a subir")
        self.live.setObjectName("sideLive")
        self.live.setWordWrap(True)
        layout.addWidget(self.live)
        self.group.buttons()[0].setChecked(True)

    def set_live(self, text: str) -> None:
        self.live.setText(text)

    def set_owner(self, text: str) -> None:
        self.owner.setText(text)
