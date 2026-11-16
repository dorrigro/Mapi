"""Aprovação no painel deste PC — sem terminal (o .exe não tem console)."""

from __future__ import annotations

import secrets
import threading
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from mapi.permissions import LEVEL_NAMES


class DesktopApprover(QObject):
    """Dono está neste computador: diálogo Qt. Sem isso o exe recusava tudo."""

    _asked = Signal(str, dict, int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._asked.connect(self._prompt, Qt.BlockingQueuedConnection)

    def ask(self, tool: str, args: dict[str, Any], level: int) -> bool:
        app = QApplication.instance()
        if app is None:
            return level < 3
        if threading.current_thread() is threading.main_thread():
            return self._decide(tool, args, level)
        box: dict[str, bool] = {}
        self._asked.emit(tool, args, level, box)
        return bool(box.get("ok"))

    def _prompt(self, tool: str, args: dict[str, Any], level: int, box: dict) -> None:
        box["ok"] = self._decide(tool, args, level)

    def _decide(self, tool: str, args: dict[str, Any], level: int) -> bool:
        details = []
        for key, value in list(args.items())[:8]:
            text = str(value)
            if len(text) > 180:
                text = text[:180] + "…"
            details.append(f"{key}: {text}")
        body = f"{tool}\n{LEVEL_NAMES.get(level, level)}\n\n" + "\n".join(details)
        if level >= 3:
            code = secrets.token_hex(3).upper()
            typed, ok = QInputDialog.getText(
                None,
                "Infinite — autorização",
                f"{body}\n\nDigite {code} para confirmar:",
            )
            return bool(ok) and typed.strip().upper() == code
        reply = QMessageBox.question(
            None,
            "Infinite — autorização",
            f"{body}\n\nAutorizar esta ação neste PC?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return reply == QMessageBox.Yes
