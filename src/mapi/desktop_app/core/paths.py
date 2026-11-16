from __future__ import annotations

from mapi.paths import bundle_root, user_data_dir

ROOT = bundle_root()
SRC = ROOT / "src"
DATA = user_data_dir()
CONFIG_DIR = ROOT / "config"
TREINAMENTO = DATA / "treinamento"
LOGS = DATA
DIARIO = DATA / "diario"

for p in [DATA, TREINAMENTO, DIARIO]:
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
