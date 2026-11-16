"""Runtime hook: pasta de trabalho ao lado do .exe, não dentro de _MEIPASS."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    os.environ.setdefault("INFINITE_FROZEN", "1")
    os.chdir(Path(sys.executable).resolve().parent)
