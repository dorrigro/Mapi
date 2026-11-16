from __future__ import annotations

from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QFrame, QRadioButton, QButtonGroup, QMessageBox
from PySide6.QtCore import Qt

from ..core.session import session
from ..core.api_client import api


class ConnectionView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 30, 30, 30)
        layout.setSpacing(20)

        title = QLabel("CONEXÃO")
        title.setStyleSheet("font-size: 16pt; font-weight: bold; letter-spacing: 6px;")
        layout.addWidget(title)

        sub = QLabel("Conecte ao servidor Infinite (Local ou Nuvem)")
        sub.setStyleSheet("color: #94a3b8;")
        layout.addWidget(sub)

        # Modo
        mode_card = QFrame()
        mode_card.setObjectName("card")
        mlay = QVBoxLayout(mode_card)
        mlay.setContentsMargins(20, 20, 20, 20)
        mlay.setSpacing(12)
        mlay.addWidget(QLabel("Modo de Conexão"))
        self.grp = QButtonGroup(self)
        self.local = QRadioButton("Local (127.0.0.1:8765)")
        self.cloud = QRadioButton("Nuvem (API Remota)")
        self.grp.addButton(self.local)
        self.grp.addButton(self.cloud)
        if session.cfg.mode == "cloud":
            self.cloud.setChecked(True)
        else:
            self.local.setChecked(True)
        mlay.addWidget(self.local)
        mlay.addWidget(self.cloud)
        layout.addWidget(mode_card)

        # Local
        self.local_card = QFrame()
        self.local_card.setObjectName("card")
        llay = QVBoxLayout(self.local_card)
        llay.setContentsMargins(20, 20, 20, 20)
        llay.setSpacing(10)
        llay.addWidget(QLabel("Servidor Local"))
        self.local_url = QLineEdit(session.cfg.local_url)
        llay.addWidget(self.local_url)
        btns = QHBoxLayout()
        test_local = QPushButton("Testar Conexão Local")
        test_local.clicked.connect(self.test_local)
        btns.addWidget(test_local)
        btns.addStretch()
        llay.addLayout(btns)
        layout.addWidget(self.local_card)

        # Cloud
        self.cloud_card = QFrame()
        self.cloud_card.setObjectName("card")
        clay = QVBoxLayout(self.cloud_card)
        clay.setContentsMargins(20, 20, 20, 20)
        clay.setSpacing(10)
        clay.addWidget(QLabel("Servidor Nuvem"))
        clay.addWidget(QLabel("URL da API"))
        self.cloud_url = QLineEdit(session.cfg.cloud_url)
        self.cloud_url.setPlaceholderText("https://api.seudominio.com")
        clay.addWidget(self.cloud_url)
        clay.addWidget(QLabel("Código de pareamento (6 dígitos)"))
        self.pair_code = QLineEdit()
        self.pair_code.setPlaceholderText("000000")
        self.pair_code.setMaxLength(6)
        clay.addWidget(self.pair_code)
        pair_btn = QPushButton("Parear e obter token")
        pair_btn.clicked.connect(self.pair_cloud)
        clay.addWidget(pair_btn)
        clay.addWidget(QLabel("Token de Acesso"))
        self.token = QLineEdit(session.cfg.token)
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("cole o token do pareamento")
        clay.addWidget(self.token)
        btns2 = QHBoxLayout()
        test_cloud = QPushButton("Testar Conexão Nuvem")
        test_cloud.clicked.connect(self.test_cloud)
        btns2.addWidget(test_cloud)
        btns2.addStretch()
        clay.addLayout(btns2)
        layout.addWidget(self.cloud_card)

        self.local.toggled.connect(self.toggle)
        self.cloud.toggled.connect(self.toggle)
        self.toggle()

        save = QPushButton("Salvar e Aplicar")
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        layout.addWidget(save, alignment=Qt.AlignLeft)
        layout.addStretch()

    def toggle(self):
        self.local_card.setVisible(self.local.isChecked())
        self.cloud_card.setVisible(self.cloud.isChecked())

    def test_local(self):
        session.cfg.mode = "local"
        session.cfg.local_url = self.local_url.text()
        session.save()
        st = api.status()
        if st.get("ok"):
            QMessageBox.information(self, "Conexão", "Conectado ao servidor local com sucesso!")
        else:
            QMessageBox.warning(self, "Conexão", f"Falha: {st.get('error')}")

    def pair_cloud(self):
        session.cfg.mode = "cloud"
        session.cfg.cloud_url = self.cloud_url.text()
        session.save()
        res = api.pair(self.pair_code.text().strip())
        token = res.get("token")
        if token:
            self.token.setText(token)
            session.cfg.token = token
            session.save()
            QMessageBox.information(self, "Pareado", "Token salvo. O chat já pode falar com a nuvem.")
        else:
            QMessageBox.warning(self, "Parear", str(res.get("error") or res.get("raw") or res))

    def test_cloud(self):
        session.cfg.mode = "cloud"
        session.cfg.cloud_url = self.cloud_url.text()
        session.cfg.token = self.token.text()
        session.save()
        st = api.status()
        if st.get("ok"):
            QMessageBox.information(self, "Conexão", "Conectado ao servidor na nuvem com sucesso!")
        else:
            QMessageBox.warning(self, "Conexão", f"Falha: {st.get('error')}")

    def save(self):
        session.cfg.mode = "cloud" if self.cloud.isChecked() else "local"
        session.cfg.local_url = self.local_url.text()
        session.cfg.cloud_url = self.cloud_url.text()
        session.cfg.token = self.token.text()
        session.save()
        QMessageBox.information(self, "Salvo", "Configurações de conexão salvas.")
