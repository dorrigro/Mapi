from __future__ import annotations

import json
from typing import Any

import httpx

from .session import session


class ApiClient:
    def __init__(self):
        self.timeout = 180.0
        self.ws_url = None

    @property
    def base(self) -> str:
        return session.base_url

    @property
    def headers(self) -> dict:
        return session.headers

    def get(self, path: str, params: dict | None = None) -> dict:
        url = f"{self.base}{path}"
        r = httpx.get(url, headers=self.headers, params=params, timeout=self.timeout)
        r.raise_for_status()
        try:
            return r.json()
        except Exception:
            return {"raw": r.text}

    def post(self, path: str, json_data: dict | None = None) -> dict:
        url = f"{self.base}{path}"
        r = httpx.post(url, headers=self.headers, json=json_data or {}, timeout=self.timeout)
        r.raise_for_status()
        try:
            return r.json()
        except Exception:
            return {"raw": r.text}

    def status(self) -> dict:
        try:
            data = self.get("/api/health")
            data.setdefault("ok", True)
            return data
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def tools(self) -> dict:
        try:
            return self.get("/api/health")
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def pair(self, code: str) -> dict:
        try:
            return self.post("/api/pair", {"code": code})
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def chat(self, message: str, history: list[dict] | None = None) -> dict:
        try:
            return self.post("/api/chat", {"message": message, "history": history or []})
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def train(self, topics: str, rounds: int = 5) -> dict:
        try:
            return self.post("/train", {"topics": topics, "rounds": rounds})
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def config_get(self) -> dict:
        try:
            return self.get("/config")
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def config_set(self, data: dict) -> dict:
        try:
            return self.post("/config", data)
        except Exception as e:
            return {"ok": False, "error": str(e)}


api = ApiClient()
