from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.runtime import runtime
from ..widgets.chrome import PageHeader

FILTERS = [
    ("all", "Tudo", None),
    ("conversation", "Conversas", ("conversation",)),
    ("memory", "Memória", ("memory",)),
    ("journal", "Diário", ("journal",)),
    ("document", "Documentos", ("document",)),
    ("image", "Imagens", ("image",)),
    ("video", "Vídeos", ("video",)),
    ("element", "Elementos", ("element", "motion")),
    ("voice", "Estúdio", ("voice", "avatar", "template")),
    ("audio", "Áudio", ("audio",)),
    ("tool", "Ferramentas", ("tool",)),
    ("code", "Código", ("code",)),
]


class SearchPanel(QWidget):
    jumped = Signal(dict)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.query = QLineEdit()
        self.query.setPlaceholderText("Chats, documentos e imagens neste PC. A internet é outra busca.")
        self.query.returnPressed.connect(self.run)
        layout.addWidget(self.query)

        filters = QHBoxLayout()
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons: dict[str, QPushButton] = {}
        for key, title, _kinds in FILTERS:
            btn = QPushButton(title)
            btn.setObjectName("filterChip")
            btn.setCheckable(True)
            btn.clicked.connect(self.run)
            self.filter_group.addButton(btn)
            self.filter_buttons[key] = btn
            filters.addWidget(btn)
        self.filter_buttons["all"].setChecked(True)
        filters.addStretch()
        go = QPushButton("Buscar")
        go.setObjectName("primary")
        go.clicked.connect(self.run)
        filters.addWidget(go)
        layout.addLayout(filters)

        self.hint = QLabel(
            "Barra lateral: conversas, documentos, imagens, vídeos e elementos neste PC. "
            "Elementos (@) e movimentos de câmera são a Element/Motion Library (Kling), locais. "
            "Ctrl+K abre isto em qualquer tela."
        )
        self.hint.setObjectName("cardSub")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setObjectName("chatScroll")
        self.results = QWidget()
        self.results.setObjectName("chatThread")
        self.feed = QVBoxLayout(self.results)
        self.feed.setContentsMargins(4, 4, 4, 4)
        self.feed.setSpacing(8)
        self.feed.addStretch()
        self.scroll.setWidget(self.results)
        layout.addWidget(self.scroll, 1)

        QTimer.singleShot(0, self.run)

    def _kinds(self) -> list[str] | None:
        for key, _title, kinds in FILTERS:
            button = self.filter_buttons.get(key)
            if button is not None and button.isChecked():
                return list(kinds) if kinds else None
        return None

    def _clear(self) -> None:
        while self.feed.count() > 1:
            item = self.feed.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def run(self) -> None:
        query = self.query.text().strip()
        hits = runtime.search_local(query, self._kinds(), limit=12)
        self._clear()
        if not hits:
            empty = QLabel("Nada encontrado neste PC." if query else "Ainda não há conversas gravadas.")
            empty.setObjectName("cardSub")
            empty.setWordWrap(True)
            self.feed.insertWidget(0, empty)
            self.hint.setText("Nada neste PC combina com a busca." if query else "As conversas recentes aparecem aqui.")
            return
        self.hint.setText(f"{len(hits)} resultado{'s' if len(hits) != 1 else ''} neste PC.")
        for hit in hits:
            self.feed.insertWidget(self.feed.count() - 1, self._card(hit))

    def _card(self, hit: dict[str, str]) -> QPushButton:
        when = hit.get("when") or ""
        label = hit.get("label") or hit.get("kind") or ""
        title = hit.get("title") or "resultado"
        excerpt = (hit.get("excerpt") or "").replace("\n", " ")
        if len(excerpt) > 220:
            excerpt = excerpt[:220] + "…"
        text = f"{label.upper()}  {when}\n{title}\n{excerpt}"
        button = QPushButton(text)
        button.setObjectName("searchHit")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, item=hit: self.jumped.emit(item))
        return button


class SearchView(QWidget):
    jumped = Signal(dict)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        layout.addWidget(
            PageHeader(
                "Buscar",
                "Um campo, uma lista. Chats, arquivos, elementos, vozes SAPI, apresentadores e templates neste PC. Sem clone de voz. Sem HeyGen.",
            )
        )
        self.panel = SearchPanel()
        self.panel.jumped.connect(self.jumped.emit)
        layout.addWidget(self.panel, 1)

    def refresh(self) -> None:
        self.panel.run()

    def focus_query(self) -> None:
        self.panel.query.setFocus()
        self.panel.query.selectAll()


class SearchDialog(QDialog):
    jumped = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Buscar")
        self.setObjectName("searchDialog")
        self.setModal(True)
        self.resize(720, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        heading = QLabel("Buscar conversas e o que já está neste PC")
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        self.panel = SearchPanel()
        self.panel.jumped.connect(self._pick)
        layout.addWidget(self.panel, 1)
        close = QPushButton("Fechar")
        close.clicked.connect(self.reject)
        layout.addWidget(close, 0, Qt.AlignRight)

    def _pick(self, hit: dict) -> None:
        self.jumped.emit(hit)
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.panel.query.setFocus()
        self.panel.run()
