from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader


class SettingsView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)
        layout.addWidget(
            PageHeader(
                "Ajustes",
                "Grava em config.local.toml. Não mexe no código. personal_only não desliga.",
            )
        )

        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 18, 20, 18)
        form.setSpacing(10)

        self.humor = QSlider(Qt.Horizontal)
        self.humor.setRange(0, 100)
        form.addRow("Humor (0–100%)", self.humor)

        self.wake = QLineEdit()
        form.addRow("Palavra de ativação", self.wake)

        self.backend = QComboBox()
        self.backend.addItems(["auto", "sapi", "mms"])
        form.addRow("Voz falada", self.backend)

        self.rate = QLineEdit()
        form.addRow("Velocidade SAPI", self.rate)

        self.pitch = QLineEdit()
        form.addRow("Tom (semitons)", self.pitch)

        self.search = QComboBox()
        self.search.addItems(["duckduckgo", "tavily", "brave"])
        form.addRow("Pesquisa", self.search)

        self.results = QLineEdit()
        form.addRow("Máximo de resultados", self.results)

        self.past_chats = QCheckBox("Buscar e citar conversas passadas")
        form.addRow("Conversas", self.past_chats)

        layout.addWidget(card)

        self.note = QLabel("")
        self.note.setObjectName("cardSub")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

        buttons = QHBoxLayout()
        save = QPushButton("Salvar ajustes")
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        reload_btn = QPushButton("Recarregar da config")
        reload_btn.clicked.connect(self.reload)
        buttons.addWidget(save)
        buttons.addWidget(reload_btn)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        self.reload()

    def reload(self) -> None:
        cfg = runtime.cfg
        if cfg is None:
            self.note.setText("Configuração ainda não anexou.")
            return
        identity = dict(cfg.identity)
        voice = dict(cfg.voice)
        search = dict(cfg.search)
        self.humor.setValue(int(float(identity.get("humor", 0.25)) * 100))
        self.wake.setText(str(voice.get("wake_word", "infinite")))
        backend = str(voice.get("tts_backend", "auto"))
        index = max(0, self.backend.findText(backend))
        self.backend.setCurrentIndex(index)
        self.rate.setText(str(voice.get("tts_rate", 158)))
        from mapi.tts import voice_settings

        # O tom mostrado é o do perfil de voz (ex.: "profunda" = -5), a menos que você tenha fixado outro.
        self._shown_pitch = str(voice_settings(voice)["tts_pitch"])
        self.pitch.setText(self._shown_pitch)
        provider = str(search.get("provider", "duckduckgo"))
        self.search.setCurrentIndex(max(0, self.search.findText(provider)))
        self.results.setText(str(search.get("max_results", 5)))
        self.past_chats.setChecked(bool(search.get("past_chats", True)))
        self.note.setText(
            f"Dono: {identity.get('user', 'Rodrigo')} · personal_only ligado · overlay em {cfg.data_dir}"
        )

    def save(self) -> None:
        try:
            runtime.apply_config("identity.humor", self.humor.value() / 100)
            runtime.apply_config("voice.wake_word", self.wake.text().strip() or "infinite")
            runtime.apply_config("voice.tts_backend", self.backend.currentText())
            runtime.apply_config("voice.tts_rate", self.rate.text().strip() or "158")
            pitch = self.pitch.text().strip()
            if pitch and pitch != getattr(self, "_shown_pitch", ""):
                # Só grava se você mudou: senão o perfil de voz continua mandando no tom.
                runtime.apply_config("voice.tts_pitch", pitch)
            runtime.apply_config("search.provider", self.search.currentText())
            runtime.apply_config("search.max_results", self.results.text().strip() or "5")
            runtime.apply_config("search.past_chats", self.past_chats.isChecked())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Ajustes", str(exc))
            return
        self.reload()
        QMessageBox.information(self, "Ajustes", "Gravei em config.local.toml. Vale daqui pra frente.")
