from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def _logo_pixmap() -> QPixmap | None:
    """O ícone do Infinite (gerado por installer/make_icon.py), no .exe ou no código."""
    bases = [Path(getattr(sys, "_MEIPASS", "")) / "styles", Path(__file__).resolve().parents[1] / "styles"]
    for base in bases:
        path = base / "logo.png"
        if path.is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                return pixmap
    return None


def _glow(widget: QWidget, color: str, radius: int) -> None:
    """Brilho de neon em volta do widget."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setColor(QColor(color))
    effect.setBlurRadius(radius)
    effect.setOffset(0, 0)
    widget.setGraphicsEffect(effect)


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

        head = QHBoxLayout()
        head.setSpacing(10)
        pixmap = _logo_pixmap()
        if pixmap is not None:
            mark = QLabel()
            mark.setPixmap(pixmap.scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            mark.setFixedSize(40, 40)
            _glow(mark, "#8b5cf6", 28)
            head.addWidget(mark)
        brand = QLabel("INFINITE")
        brand.setObjectName("logo")
        _glow(brand, "#3ee8ff", 22)
        head.addWidget(brand)
        head.addStretch()
        layout.addLayout(head)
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
