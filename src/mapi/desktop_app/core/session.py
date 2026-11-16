from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .paths import DATA


@dataclass
class ConnConfig:
    mode: str = "local"  # local | cloud
    local_url: str = "http://127.0.0.1:8765"
    cloud_url: str = ""
    token: str = ""
    auto_connect: bool = True


class Session:
    def __init__(self):
        self.dir = DATA / "desktop"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "connection.json"
        self.cfg = self.load()

    def load(self) -> ConnConfig:
        if self.file.exists():
            try:
                data = json.loads(self.file.read_text(encoding="utf-8"))
                return ConnConfig(**data)
            except Exception:
                pass
        return ConnConfig()

    def save(self):
        self.file.write_text(json.dumps(asdict(self.cfg), ensure_ascii=False, indent=2), encoding="utf-8")

    @property
    def base_url(self) -> str:
        if self.cfg.mode == "cloud" and self.cfg.cloud_url.strip():
            return self.cfg.cloud_url.rstrip("/")
        return self.cfg.local_url.rstrip("/")

    @property
    def headers(self) -> dict:
        h = {"User-Agent": "Infinite-Desktop/1.0"}
        if self.cfg.token.strip():
            h["Authorization"] = f"Bearer {self.cfg.token.strip()}"
        return h


session = Session()
