from __future__ import annotations

import os
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QIcon, QKeySequence, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QStackedWidget, QStatusBar, QWidget

from .core.runtime import runtime
from .views.chat import ChatView
from .views.devices import DevicesView
from .views.home import HomeView
from .views.house import HouseView
from .views.memory import MemoryView
from .views.search import SearchDialog, SearchView
from .views.settings import SettingsView
from .views.status import StatusView
from .widgets.sidebar import Sidebar


def resource_path(relative_path: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base_path = Path(sys._MEIPASS)
    else:
        base_path = Path(__file__).parent
    return base_path / relative_path


def setup_env() -> None:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        exe_dir = Path(sys.executable).resolve().parent
        for plugins in (
            base / "PySide6" / "plugins",
            exe_dir / "_internal" / "PySide6" / "plugins",
        ):
            if plugins.exists():
                os.environ["QT_PLUGIN_PATH"] = str(plugins)
                break
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")


def apply_palette(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    bg = QColor("#04060d")
    text = QColor("#e6f1ff")
    panel = QColor("#0b1224")
    pal.setColor(QPalette.Window, bg)
    pal.setColor(QPalette.WindowText, text)
    pal.setColor(QPalette.Base, panel)
    pal.setColor(QPalette.AlternateBase, QColor("#121c36"))
    pal.setColor(QPalette.Text, text)
    pal.setColor(QPalette.Button, QColor("#121c36"))
    pal.setColor(QPalette.ButtonText, text)
    pal.setColor(QPalette.Highlight, QColor("#3ee8ff"))
    pal.setColor(QPalette.HighlightedText, QColor("#04060d"))
    pal.setColor(QPalette.ToolTipBase, panel)
    pal.setColor(QPalette.ToolTipText, text)
    pal.setColor(QPalette.PlaceholderText, QColor("#7d8cab"))
    app.setPalette(pal)


def _load_stylesheet(window: QMainWindow) -> None:
    qss_path = resource_path("styles/infinite.qss")
    if not qss_path.exists():
        qss_path = Path(__file__).parent / "styles" / "infinite.qss"
    if qss_path.exists():
        window.setStyleSheet(qss_path.read_text(encoding="utf-8"))


def _window_icon() -> QIcon:
    for candidate in (
        resource_path("infinite.ico"),
        Path(__file__).resolve().parents[3] / "installer" / "infinite.ico",
        Path(sys.executable).resolve().parent / "infinite.ico",
    ):
        if candidate.is_file():
            return QIcon(str(candidate))
    pix = QPixmap(64, 64)
    pix.fill(QColor("#05080c"))
    return QIcon(pix)


def ensure_backend(server=None, hub=None) -> None:
    if server is not None:
        runtime.attach(server, hub)
        return
    from mapi.cli import _start_hub
    from mapi.config import load
    from mapi.server import run_server

    cfg = load()
    server, hub = _start_hub(cfg)
    host = str(cfg.server.get("host", "0.0.0.0"))
    port = int(cfg.server.get("port", 8765))
    use_tls = bool(cfg.server.get("tls", True))
    threading.Thread(
        target=run_server, args=(server, host, port, use_tls), daemon=True, name="infinite-hub"
    ).start()
    runtime.attach(server, hub)


class InfinitePanel(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Infinite")
        self.setMinimumSize(1220, 780)
        self.setObjectName("MainWindow")
        self.setWindowIcon(_window_icon())
        _load_stylesheet(self)

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)

        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sidebar = Sidebar()
        self.sidebar.page_changed.connect(self.switch)
        root.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("stack")
        root.addWidget(self.stack, 1)

        self.order = ["home", "chat", "search", "devices", "house", "memory", "settings", "status"]
        self.views = {
            "home": HomeView(self.switch),
            "chat": ChatView(),
            "search": SearchView(),
            "devices": DevicesView(),
            "house": HouseView(),
            "memory": MemoryView(),
            "settings": SettingsView(),
            "status": StatusView(),
        }
        for key in self.order:
            self.stack.addWidget(self.views[key])
        self.views["search"].jumped.connect(self._jump_hit)

        for sequence in ("Ctrl+K", "Ctrl+F", "Ctrl+Shift+F"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(self.open_search)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1500)
        self._tick()

    def open_search(self) -> None:
        dialog = SearchDialog(self)
        dialog.jumped.connect(self._jump_hit)
        dialog.exec()

    def _jump_hit(self, hit: dict) -> None:
        kind = str(hit.get("kind") or "")
        if kind == "code":
            self.switch("chat")
            chat = self.views.get("chat")
            title = str(hit.get("title") or "")
            path = title.split(":")[0] if title else ""
            if chat is not None and path and hasattr(chat, "input"):
                chat.input.setText(f"leia {path}")
                chat.input.setFocus()
            return
        if kind == "tool":
            self.switch("chat")
            chat = self.views.get("chat")
            name = str(hit.get("title") or "")
            if chat is not None and name and hasattr(chat, "input"):
                chat.input.setText(f"use a ferramenta {name}")
                chat.input.setFocus()
            return
        if kind in {"memory", "journal"}:
            self.switch("memory")
            memory = self.views.get("memory")
            query = str(hit.get("excerpt") or hit.get("title") or "")[:80]
            if memory is not None and hasattr(memory, "query") and query:
                memory.query.setText(query)
                if hasattr(memory, "search"):
                    memory.search()
            return
        self.switch("chat")

    def switch(self, key: str) -> None:
        if key not in self.order:
            return
        self.stack.setCurrentIndex(self.order.index(key))
        button = self.sidebar.buttons.get(key)
        if button is not None:
            button.setChecked(True)
        view = self.views.get(key)
        if hasattr(view, "refresh"):
            view.refresh()
        if hasattr(view, "reload"):
            view.reload()

    def _tick(self) -> None:
        snap = runtime.snapshot()
        online = snap.get("online") or {}
        self.sidebar.set_owner(f"só {snap.get('user') or 'Rodrigo'}")
        self.sidebar.set_live(
            f"hub :{snap.get('port')}\n"
            f"PC {online.get('pc', 0)} · celular {online.get('phone', 0)} · relógio {online.get('watch', 0)}"
        )
        code = snap.get("pair_code") or "—"
        state = "agente neste PC" if snap.get("ready") else "sem agente"
        self.status.showMessage(
            f"Infinite · {state} · código {code} · {snap.get('nlu', 0)} intenções · dados {snap.get('data_dir')}"
        )


def run_panel(server=None, hub=None) -> int:
    setup_env()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Infinite")
    app.setOrganizationName("Infinite")
    apply_palette(app)
    app.setFont(QFont("Segoe UI", 10))
    ensure_backend(server, hub)
    if runtime.agent is not None:
        from .core.approver import DesktopApprover

        runtime.agent.broker.approver = DesktopApprover()
    window = InfinitePanel()
    screen = QGuiApplication.screenAt(QCursor.pos()) or app.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        width = min(1280, geo.width() - 80)
        height = min(840, geo.height() - 80)
        window.setGeometry(geo.x() + 40, geo.y() + 30, width, height)
    window.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    window.show()
    window.raise_()
    window.activateWindow()
    QTimer.singleShot(2500, lambda: (window.setWindowFlag(Qt.WindowStaysOnTopHint, False), window.show()))
    shot = os.environ.get("INFINITE_SHOT")
    if shot:
        def _capture() -> None:
            dest = Path(shot)
            dest.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(dest))
            for key in window.order:
                window.switch(key)
                app.processEvents()
                window.grab().save(str(dest.with_name(f"desktop-{key}.png")))
            window.switch("home")

        QTimer.singleShot(1200, _capture)
    return app.exec()


def main():
    try:
        sys.exit(run_panel())
    except Exception:
        try:
            crash_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Infinite"
            crash_dir.mkdir(parents=True, exist_ok=True)
            (crash_dir / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
