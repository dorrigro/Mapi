"""Raiz do pacote (somente leitura) e pasta gravável do usuário.

No desenvolvimento a raiz é o repositório e os dados ficam em `data/`.
No executável Windows a raiz é `_MEIPASS` (config, web, estilos) e os dados
vão para `%LOCALAPPDATA%\\Infinite`, porque Program Files não é gravável.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Infinite"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def user_data_dir() -> Path:
    override = os.environ.get("INFINITE_DATA")
    if override:
        return Path(override)
    if is_frozen():
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            return base / APP_NAME
        return Path.home() / ".infinite"
    return bundle_root() / "data"


def ensure_user_dirs() -> Path:
    data = user_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    if is_frozen():
        (data / "diario").mkdir(parents=True, exist_ok=True)
        (data / "modelos").mkdir(parents=True, exist_ok=True)
        (data / "corpus").mkdir(parents=True, exist_ok=True)
    return data


def relocate_under_data(path: Path, root: Path, data_dir: Path) -> Path:
    """Move caminhos relativos à raiz do pacote para a pasta gravável."""
    if not is_frozen():
        return path
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return path
    parts = relative.parts
    if parts and parts[0] == "data":
        relative = Path(*parts[1:]) if len(parts) > 1 else Path()
    return (data_dir / relative).resolve()
