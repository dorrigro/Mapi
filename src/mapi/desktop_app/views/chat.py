from __future__ import annotations

import html
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.runtime import runtime
from ..widgets.chrome import Bubble, PageHeader


class _Bridge(QObject):
    answered = Signal(str)
    followed = Signal(str)
    traced = Signal(str, str)

    def ask(self, text: str) -> None:
        def work() -> None:
            try:
                answer = runtime.ask(text)
            except Exception as exc:  # noqa: BLE001
                answer = f"Erro: {type(exc).__name__}: {exc}"
            self.answered.emit(str(answer))

        threading.Thread(target=work, daemon=True).start()


class ChatView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 16)
        layout.setSpacing(12)
        layout.addWidget(PageHeader("Conversar neste PC", "O pedido passa pelo mesmo agente que o celular e o relógio usam."))

        self.trace = QLabel("")
        self.trace.setObjectName("trace")
        self.trace.setWordWrap(True)
        layout.addWidget(self.trace)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setObjectName("chatScroll")
        self.thread = QWidget()
        self.thread.setObjectName("chatThread")
        self.feed = QVBoxLayout(self.thread)
        self.feed.setContentsMargins(8, 8, 8, 8)
        self.feed.setSpacing(10)
        self.feed.addStretch()
        self.scroll.setWidget(self.thread)
        layout.addWidget(self.scroll, 1)

        bar = QWidget()
        bar.setObjectName("composer")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 4, 0, 0)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Escreva para o Infinite neste computador…")
        self.input.returnPressed.connect(self.send)
        send = QPushButton("Enviar")
        send.setObjectName("primary")
        send.clicked.connect(self.send)
        row.addWidget(self.input, 1)
        row.addWidget(send)
        layout.addWidget(bar)

        tools = QHBoxLayout()
        self.web_on = QCheckBox("Internet")
        self.web_on.setChecked(True)
        self.web_on.setToolTip("Como o + → Web search do Haiku 5.5 neste chat.")
        self.images_on = QCheckBox("Imagens")
        self.images_on.setChecked(True)
        self.images_on.setToolTip(
            "search_types: image_search do Nano Banana 2.1 — busca de imagens na web, não pessoas."
        )
        self.videos_on = QCheckBox("Vídeos")
        self.videos_on.setChecked(True)
        self.videos_on.setToolTip(
            "Achar vídeos públicos — o “Find videos of…” do Gemini/Veo. Não baixa o arquivo."
        )
        self.chats_on = QCheckBox("Conversas")
        self.chats_on.setChecked(True)
        self.chats_on.setToolTip("Como Search and reference past chats neste chat.")
        self.live_on = QCheckBox("Ao vivo")
        self.live_on.setChecked(False)
        self.live_on.setToolTip(
            "Como o GPT-Live-1: fala o ack e busca no fundo. Não inventa o placar enquanto espera."
        )
        self.speak = QCheckBox("Falar a resposta")
        self.speak.setChecked(False)
        clear = QPushButton("Limpar tela")
        clear.clicked.connect(self._clear)
        tools.addWidget(self.web_on)
        tools.addWidget(self.images_on)
        tools.addWidget(self.videos_on)
        tools.addWidget(self.chats_on)
        tools.addWidget(self.live_on)
        tools.addWidget(self.speak)
        tools.addStretch()
        tools.addWidget(clear)
        layout.addLayout(tools)

        self.bridge = _Bridge()
        self.bridge.answered.connect(self._show)
        self.bridge.followed.connect(self._show_follow)
        self.bridge.traced.connect(self._trace)
        self._busy = False
        runtime.listen(self._on_event)
        self._seed()

    def _seed(self) -> None:
        agent = runtime.agent
        turns = []
        if agent is not None and getattr(agent, "memory", None) is not None:
            try:
                turns = agent.memory.recent_turns(8)
            except Exception:
                turns = []
        if not turns:
            self._add("assistant", "Estou neste PC. Pode perguntar, mandar abrir um arquivo, pesquisar ou ajustar o Infinite.")
            return
        for turn in turns:
            role = "user" if turn.get("role") == "user" else "assistant"
            self._add(role, turn.get("content") or "")

    def _add(self, role: str, text: str) -> None:
        bubble = Bubble(role, text)
        bubble.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        bubble.setMaximumWidth(720)
        align = Qt.AlignRight if role == "user" else Qt.AlignLeft
        self.feed.insertWidget(self.feed.count() - 1, bubble, 0, align)
        self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum())

    def _clear(self) -> None:
        while self.feed.count() > 1:
            item = self.feed.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.trace.setText("")

    def send(self) -> None:
        msg = self.input.text().strip()
        if not msg or self._busy:
            return
        self.input.clear()
        self._busy = True
        self.trace.setText("entendendo…")
        agent = runtime.agent
        if agent is not None:
            agent.allow_web_search = self.web_on.isChecked()
            agent.allow_image_search = self.images_on.isChecked()
            agent.allow_video_search = self.videos_on.isChecked()
            agent.allow_past_chats = self.chats_on.isChecked()
            agent.allow_live_search = self.live_on.isChecked()
        self._add("user", msg)
        self.bridge.ask(msg)

    def _show(self, answer: str) -> None:
        self._busy = False
        self.trace.setText("")
        self._add("assistant", answer)
        spoken = answer
        try:
            from mapi.live import is_running_ack, spoken_line

            spoken = spoken_line(answer) or answer
            if self.live_on.isChecked() and is_running_ack(answer):
                self.trace.setText("delegação…")
                threading.Thread(target=self._follow_live, args=(answer,), daemon=True).start()
        except Exception:
            spoken = answer
        if (self.speak.isChecked() or self.live_on.isChecked()) and spoken:
            threading.Thread(target=self._say, args=(spoken,), daemon=True).start()

    def _show_follow(self, answer: str) -> None:
        self.trace.setText("")
        self._add("assistant", answer)
        if self.speak.isChecked() and answer:
            try:
                from mapi.live import spoken_line

                spoken = spoken_line(answer) or answer
            except Exception:
                spoken = answer
            threading.Thread(target=self._say, args=(spoken,), daemon=True).start()

    def _follow_live(self, ack: str) -> None:
        try:
            from mapi.live import parse_delegation_id, wait_for

            job_id = parse_delegation_id(ack)
            result = wait_for(job_id, timeout=25) if job_id else ""
        except Exception as exc:  # noqa: BLE001
            result = f"A busca no fundo falhou ({type(exc).__name__}: {exc}). Não chutei o resultado."
        self.bridge.followed.emit(str(result))

    def _say(self, answer: str) -> None:
        try:
            from mapi.tts import speak

            cfg = runtime.cfg
            speak(answer, dict(getattr(cfg, "voice", {}) or {}))
        except Exception:
            pass

    def _on_event(self, kind: str, data) -> None:
        if kind == "model":
            self.bridge.traced.emit("entendimento", str(data))
        elif kind == "tool":
            name, args = data
            preview = ", ".join(f"{key}={html.escape(str(value)[:40])}" for key, value in dict(args).items())
            self.bridge.traced.emit("ferramenta", f"{name}({preview})")
        elif kind == "denied":
            name, reason = data
            self.bridge.traced.emit("bloqueado", f"{name}: {reason}")

    def _trace(self, kind: str, text: str) -> None:
        self.trace.setText(f"{kind}: {text}")
