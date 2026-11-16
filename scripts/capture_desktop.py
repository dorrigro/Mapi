"""Abre o painel, grava um PNG de cada página e sai."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.chdir(ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402

from mapi.desktop_app.main import InfinitePanel, apply_palette, ensure_backend, setup_env  # noqa: E402

OUT = ROOT / "dist"


def main() -> int:
    setup_env()
    app = QApplication.instance() or QApplication(sys.argv)
    apply_palette(app)
    ensure_backend()
    window = InfinitePanel()
    window.resize(1280, 820)
    window.show()
    app.processEvents()

    def capture() -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        for key in window.order:
            window.switch(key)
            app.processEvents()
            path = OUT / f"desktop-{key}.png"
            ok = window.grab().save(str(path))
            print(f"{path.name}: {'ok' if ok else 'falhou'}")
        window.close()
        app.quit()

    QTimer.singleShot(1500, capture)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
