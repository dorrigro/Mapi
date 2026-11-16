from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader, StatCard


class DevicesView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)
        layout.addWidget(
            PageHeader(
                "Celular e relógio",
                "O agente não sai deste PC. Os aparelhos entram na LAN com o código ou o QR.",
            )
        )

        row = QHBoxLayout()
        row.setSpacing(18)

        qr_card = QFrame()
        qr_card.setObjectName("card")
        qr_box = QVBoxLayout(qr_card)
        qr_box.setContentsMargins(18, 18, 18, 18)
        self.qr = QLabel("QR do celular")
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setMinimumSize(280, 280)
        self.qr.setObjectName("qr")
        qr_box.addWidget(self.qr)
        hint = QLabel("Aponte a câmera do celular para este QR (depois aceite o certificado TLS).")
        hint.setObjectName("cardSub")
        hint.setWordWrap(True)
        qr_box.addWidget(hint)
        row.addWidget(qr_card, 0)

        info = QVBoxLayout()
        info.setSpacing(12)
        self.code = StatCard("Código de 6 dígitos", "—", "válido enquanto o Infinite estiver aberto")
        info.addWidget(self.code)
        self.pc = QLabel("")
        self.phone = QLabel("")
        self.watch = QLabel("")
        for label in (self.pc, self.phone, self.watch):
            label.setObjectName("mono")
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setWordWrap(True)
            info.addWidget(label)
        self.status = QLabel("")
        self.status.setObjectName("cardSub")
        info.addWidget(self.status)

        buttons = QHBoxLayout()
        copy_code = QPushButton("Copiar código")
        copy_code.setObjectName("primary")
        copy_code.clicked.connect(self.copy_code)
        copy_phone = QPushButton("Copiar URL do celular")
        copy_phone.clicked.connect(self.copy_phone)
        buttons.addWidget(copy_code)
        buttons.addWidget(copy_phone)
        buttons.addStretch()
        info.addLayout(buttons)
        info.addStretch()
        row.addLayout(info, 1)
        layout.addLayout(row)

        note = QFrame()
        note.setObjectName("card")
        inner = QVBoxLayout(note)
        inner.addWidget(QLabel("Computador: neste painel, ou abra /pc no navegador local."))
        inner.addWidget(QLabel("Celular: instale a PWA depois de aceitar o certificado."))
        inner.addWidget(QLabel("Wear OS / Galaxy Watch: abra /watch no navegador do relógio."))
        inner.addWidget(QLabel("Apple Watch: PWA no iPhone; aprovações chegam como notificação."))
        layout.addWidget(note)
        layout.addStretch()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self._last_qr = ""
        self.refresh()

    def copy_code(self) -> None:
        QApplication.clipboard().setText(runtime.pair_code)

    def copy_phone(self) -> None:
        QApplication.clipboard().setText(runtime.urls().get("phone", ""))

    def refresh(self) -> None:
        urls = runtime.urls()
        code = runtime.pair_code
        self.code.set_data(code or "—", "mostre no celular ou no relógio")
        self.pc.setText(f"PC      {urls['pc']}")
        self.phone.setText(f"Celular {urls['phone']}")
        self.watch.setText(f"Relógio {urls['watch']}")
        online = runtime.online()
        self.status.setText(
            f"Ligados agora — PC {online.get('pc', 0)} · celular {online.get('phone', 0)} · relógio {online.get('watch', 0)}"
        )
        target = urls.get("phone") or ""
        if target and target != self._last_qr:
            try:
                png = runtime.qr_png(target)
                pix = QPixmap()
                pix.loadFromData(png)
                self.qr.setPixmap(pix)
                self._last_qr = target
            except Exception as exc:  # noqa: BLE001
                self.qr.setText(f"QR indisponível\n{exc}")
