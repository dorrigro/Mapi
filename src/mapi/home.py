"""Ferramentas que só existem neste Windows.

Celular e relógio pedem; o cérebro executa aqui. Se o PC estiver desligado,
a resposta admite isso — não finge que executou.
"""

from __future__ import annotations

import os
from typing import Any

HOME_TOOLS = frozenset(
    {
        "system_status",
        "window_list",
        "window_focus",
        "type_text",
        "press_keys",
        "document_write",
        "screenshot",
        "clipboard_read",
        "clipboard_write",
        "lock_screen",
        "open_app",
        "browser_open",
        "editor_open",
        "editor_recent",
        "detect_integrations",
        "whatsapp_send",
    }
)

OFFLINE = "O PC da casa está desligado. Ligue o Infinite neste computador."


def needs_home(name: str, args: dict[str, Any] | None = None) -> bool:
    if name in HOME_TOOLS:
        return True
    args = args or {}
    if name == "camera" and str(args.get("source", "pc")).lower() == "pc":
        return True
    return False


def runs_locally() -> bool:
    return os.name == "nt"
