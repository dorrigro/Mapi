from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget

from mapi import __version__
from mapi.voice import voice_status

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader


class StatusView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        layout.addWidget(PageHeader("Diagnóstico", "O que realmente está instalado e no ar neste PC."))

        buttons = QHBoxLayout()
        refresh = QPushButton("Atualizar")
        refresh.setObjectName("primary")
        refresh.clicked.connect(self.refresh)
        net = QPushButton("Status da internet")
        net.clicked.connect(self.probe_net)
        buttons.addWidget(refresh)
        buttons.addWidget(net)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.body = QTextEdit()
        self.body.setReadOnly(True)
        self.body.setObjectName("panelText")
        layout.addWidget(self.body, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(10000)
        self.refresh()

    def refresh(self) -> None:
        snap = runtime.snapshot()
        engine = snap.get("engine") or {}
        lines = [
            f"Infinite {__version__}",
            f"dono: {snap.get('user')} (pessoal exclusivo)",
            f"raiz: {snap.get('root')}",
            f"dados: {snap.get('data_dir')}",
            f"diário: {snap.get('journal_dir')}",
            f"agente neste processo: {'sim' if snap.get('ready') else 'não'}",
            f"entendimento: {snap.get('nlu')} intenções · {snap.get('tools')} ferramentas",
        ]
        if engine.get("torch"):
            lines.append(f"PyTorch {engine.get('torch')}: {engine.get('gpu') or 'CPU'}")
        else:
            lines.append(f"PyTorch: {engine.get('error') or 'ausente neste executável'}")
        if engine.get("ready"):
            lines.append(
                f"LLM própria: {engine.get('size')} · passo {engine.get('step')} · {engine.get('directory')}"
            )
        else:
            lines.append("LLM própria: ainda não treinada; o NLU responde sozinho")
        lines.append(f"hub: porta {snap.get('port')} · {'TLS' if snap.get('tls') else 'HTTP'}")
        online = snap.get("online") or {}
        lines.append(
            f"ligados: PC {online.get('pc', 0)} · celular {online.get('phone', 0)} · relógio {online.get('watch', 0)}"
        )
        for name, present in voice_status().items():
            lines.append(f"{name}: {'ok' if present else 'ausente'}")
        cfg = runtime.cfg
        if cfg is not None:
            try:
                cfg.data_dir.mkdir(parents=True, exist_ok=True)
                probe = cfg.data_dir / ".write-test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
                lines.append("dados graváveis: sim")
            except OSError as exc:
                lines.append(f"dados graváveis: NÃO ({exc})")
        self.body.setPlainText("\n".join(lines))

    def probe_net(self) -> None:
        agent = runtime.agent
        if agent is None:
            self.body.append("\nInternet: agente ainda não anexou.")
            return
        try:
            from mapi.control import internet_status

            text = internet_status({}, agent.ctx)
        except Exception as exc:  # noqa: BLE001
            text = f"Internet: falhou ({type(exc).__name__}: {exc})"
        self.body.append("\n" + text)
