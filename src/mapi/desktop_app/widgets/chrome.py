from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = ""):
        super().__init__()
        self.setObjectName("pageHeader")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 8)
        layout.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("pageSub")
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)


class StatCard(QFrame):
    def __init__(self, label: str, value: str = "—", hint: str = ""):
        super().__init__()
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(118)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(6)
        title = QLabel(label.upper())
        title.setObjectName("cardKicker")
        box.addWidget(title)
        self.value = QLabel(value)
        self.value.setObjectName("cardValue")
        self.value.setWordWrap(True)
        box.addWidget(self.value)
        self.hint = QLabel(hint)
        self.hint.setObjectName("cardSub")
        self.hint.setWordWrap(True)
        box.addWidget(self.hint)
        box.addStretch()

    def set_data(self, value: str, hint: str | None = None) -> None:
        self.value.setText(value)
        if hint is not None:
            self.hint.setText(hint)


class Bubble(QFrame):
    def __init__(self, role: str, text: str):
        super().__init__()
        self.setObjectName("bubbleUser" if role == "user" else "bubbleAgent")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        who = QLabel("Você" if role == "user" else "Infinite")
        who.setObjectName("bubbleWho")
        body = QLabel(text)
        body.setObjectName("bubbleText")
        body.setWordWrap(True)
        body.setTextFormat(Qt.PlainText)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # Bolha alinhada + texto com quebra: o Qt encolhe demais e corta a última
        # palavra. A largura mínima vem da linha mais longa, até 560 px.
        font = body.font()
        font.setPointSizeF(11)  # o mesmo tamanho do #bubbleText no infinite.qss
        body.setFont(font)
        metrics = QFontMetrics(font)
        longest = max((metrics.horizontalAdvance(line) for line in (text or " ").splitlines()), default=0)
        body.setMinimumWidth(min(longest + 24, 560))
        layout.addWidget(who)
        layout.addWidget(body)
