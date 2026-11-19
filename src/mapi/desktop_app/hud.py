"""HUD do Infinite: faixa pequena, sem moldura e sempre visível (`infinite --hud`).

Mostra relógio, estado do PC e do cérebro, o próximo lembrete e a última
resposta, com um campo para mandar um pedido ao mesmo agente do REPL. Arraste
para mover; Esc recolhe a resposta; o × fecha. Autorizações de nível 2 e 3
aparecem como diálogo deste PC (`DesktopApprover`), igual ao painel.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .. import hud as hud_data

WIDTH = 440
MARGIN = 18
ALERT_SECONDS = 60  # quanto tempo um lembrete ou aviso da casa fica visível
_STYLE = """
#alert { color: #e879f9; font-weight: 600; }
#hud { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(12, 18, 40, 232), stop:1 rgba(8, 5, 22, 232));
       border: 1px solid rgba(62, 232, 255, 140); border-top: 2px solid #3ee8ff; border-radius: 16px; }
QLabel { color: #e6f1ff; background: transparent; }
#name { color: #3ee8ff; font-weight: 800; letter-spacing: 5px; }
#clock { color: #ffffff; font-size: 22px; font-weight: 600; }
#dim { color: #7d8cab; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 8pt; }
#trace { color: #a98bff; font-family: "Cascadia Mono", "Consolas", monospace; }
#answer { color: #e6f1ff; }
QLineEdit { background: rgba(6, 10, 22, 235); color: #e6f1ff; border: 1px solid #1f2d52; border-radius: 10px;
            padding: 7px 10px; selection-background-color: #3ee8ff; selection-color: #04060d; }
QLineEdit:focus { border-color: #3ee8ff; }
QPushButton { background: transparent; color: #7d8cab; border: none; font-size: 16px; padding: 0 4px; }
QPushButton:hover { color: #3ee8ff; }
"""


class _Bridge(QObject):
    answered = Signal(str)
    traced = Signal(str)
    notified = Signal(str)


class Hud(QWidget):
    def __init__(self, cfg, agent):
        super().__init__()
        self.cfg = cfg
        self.agent = agent
        self.bridge = _Bridge()
        self.bridge.answered.connect(self._show_answer)
        self.bridge.traced.connect(self._show_trace)
        self.bridge.notified.connect(self._show_alert)
        self._drag: QPoint | None = None
        self._busy = False

        self.setWindowTitle("Infinite HUD")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(WIDTH)
        self.setStyleSheet(_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("hud")
        outer.addWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(6)

        top = QHBoxLayout()
        self.name = QLabel()
        self.name.setObjectName("name")
        self.date = QLabel()
        self.date.setObjectName("dim")
        self.clock = QLabel()
        self.clock.setObjectName("clock")
        close = QPushButton("×")
        close.setToolTip("Fechar o HUD")
        close.clicked.connect(self.close)
        top.addWidget(self.name)
        top.addStretch()
        top.addWidget(self.date)
        top.addWidget(self.clock)
        top.addWidget(close)
        layout.addLayout(top)

        self.status = QLabel()
        self.status.setObjectName("dim")
        layout.addWidget(self.status)
        self.reminder = QLabel()
        self.reminder.setWordWrap(True)
        layout.addWidget(self.reminder)
        self.alert = QLabel()
        self.alert.setObjectName("alert")
        self.alert.setWordWrap(True)
        self.alert.setTextFormat(Qt.PlainText)
        self.alert.setVisible(False)
        layout.addWidget(self.alert)
        self._alert_timer = QTimer(self)
        self._alert_timer.setSingleShot(True)
        self._alert_timer.timeout.connect(self._hide_alert)
        self.trace = QLabel()
        self.trace.setObjectName("trace")
        self.trace.setWordWrap(True)
        layout.addWidget(self.trace)
        self.answer = QLabel()
        self.answer.setObjectName("answer")
        self.answer.setWordWrap(True)
        self.answer.setTextFormat(Qt.PlainText)
        self.answer.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.answer)

        self.input = QLineEdit()
        self.input.setPlaceholderText("Peça ao Infinite…  (Enter envia, Esc recolhe)")
        self.input.returnPressed.connect(self.send)
        layout.addWidget(self.input)

        QShortcut(QKeySequence(Qt.Key_Escape), self).activated.connect(self.collapse)

        previous = agent.on_event

        def on_event(kind: str, data) -> None:
            previous(kind, data)
            if kind == "tool":
                self.bridge.traced.emit(f"→ {data[0]}")
            elif kind == "denied":
                self.bridge.traced.emit(f"⛔ {data[0]}: {data[1]}")

        agent.on_event = on_event

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.refresh()
        self.collapse()

    # ------------------------------------------------------------- estado
    def refresh(self) -> None:
        snap = hud_data.snapshot(self.cfg, self.agent)
        self.name.setText(snap["name"].upper())
        self.date.setText(snap["date"])
        self.clock.setText(snap["clock"])
        self.status.setText(hud_data.status_line(snap))
        reminder = snap.get("reminder")
        self.reminder.setText(f"⏰ {reminder}" if reminder else "")
        self.reminder.setVisible(bool(reminder))

    def notify(self, item) -> None:
        """Recebe lembretes e avisos da casa de outra thread e mostra na faixa."""
        text = item.get("text") if isinstance(item, dict) else str(item)
        if text:
            self.bridge.notified.emit(str(text))

    def _show_alert(self, text: str) -> None:
        self.alert.setText(f"🔔 {text}")
        self.alert.setVisible(True)
        self.adjustSize()
        self._alert_timer.start(ALERT_SECONDS * 1000)
        QApplication.beep()

    def _hide_alert(self) -> None:
        self.alert.setVisible(False)
        self.adjustSize()

    def collapse(self) -> None:
        self.trace.setVisible(False)
        self.answer.setVisible(False)
        self.adjustSize()

    def _show_trace(self, text: str) -> None:
        self.trace.setText(text)
        self.trace.setVisible(True)
        self.adjustSize()

    def _show_answer(self, text: str) -> None:
        self._busy = False
        self.input.setEnabled(True)
        self.input.setFocus()
        shown = text if len(text) <= 900 else text[:900] + "…"
        self.answer.setText(shown)
        self.answer.setVisible(True)
        self.adjustSize()

    # -------------------------------------------------------------- pedido
    def send(self) -> None:
        text = self.input.text().strip()
        if not text or self._busy:
            return
        self._busy = True
        self.input.clear()
        self.input.setEnabled(False)
        self._show_trace("…")
        self.answer.setVisible(False)

        def work() -> None:
            try:
                answer = self.agent.run(text)
            except Exception as exc:  # noqa: BLE001 — erro do agente aparece no HUD, não o derruba
                answer = f"Erro: {type(exc).__name__}: {exc}"
            self.bridge.answered.emit(str(answer))

        threading.Thread(target=work, daemon=True, name="infinite-hud").start()

    # --------------------------------------------------------------- mover
    def mousePressEvent(self, event) -> None:  # noqa: N802 — API do Qt
        if event.button() == Qt.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = None

    def place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - MARGIN, area.top() + MARGIN)


def run_hud(cfg, agent, on_ready=None) -> int:
    """`on_ready(notify)` liga lembretes e casa depois que a janela existe."""
    from .core.approver import DesktopApprover
    from .main import setup_env

    setup_env()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Infinite")
    app.setFont(QFont("Segoe UI", 10))
    agent.broker.approver = DesktopApprover()
    window = Hud(cfg, agent)
    window.place()
    window.show()
    if on_ready is not None:
        on_ready(window.notify)
    shot = os.environ.get("INFINITE_SHOT")
    if shot:
        # Captura para conferência: manda um pedido de verdade e fotografa a resposta.
        def ask() -> None:
            window.input.setText("quanto é 17% de 4.320?")
            window.send()

        def capture() -> None:
            window.refresh()
            dest = Path(shot)
            dest.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(dest))
            app.quit()

        QTimer.singleShot(600, ask)
        QTimer.singleShot(4500, capture)
    return app.exec()
