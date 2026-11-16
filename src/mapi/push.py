"""Web Push para o celular e o relógio (resposta e aprovação).

Sem `pywebpush` o módulo existe mas não envia nada — a PWA continua funcionando.
Chaves VAPID ficam em data/vapid.json, geradas neste servidor.
"""

from __future__ import annotations

import base64
import json
import threading
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()


def _store(data_dir: Path) -> Path:
    return Path(data_dir) / "push.json"


def _vapid_path(data_dir: Path) -> Path:
    return Path(data_dir) / "vapid.json"


def public_key(data_dir: Path) -> str | None:
    keys = _keys(data_dir)
    return None if keys is None else keys.get("public")


def _keys(data_dir: Path) -> dict[str, str] | None:
    path = _vapid_path(data_dir)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("private") and data.get("public"):
                return data
        except (json.JSONDecodeError, OSError):
            return None
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        return None
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    point = key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    public = base64.urlsafe_b64encode(point).decode("ascii").rstrip("=")
    payload = {"private": private, "public": public, "mailto": "mailto:infinite@localhost"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def subscribe(data_dir: Path, subscription: dict[str, Any]) -> None:
    endpoint = str(subscription.get("endpoint") or "")
    if not endpoint:
        return
    path = _store(data_dir)
    with _LOCK:
        items: list[dict[str, Any]] = []
        if path.exists():
            try:
                items = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                items = []
        items = [item for item in items if item.get("endpoint") != endpoint]
        items.append(subscription)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items[-20:], indent=2), encoding="utf-8")


def notify(data_dir: Path, title: str, body: str, extra: dict[str, Any] | None = None) -> int:
    keys = _keys(data_dir)
    if keys is None:
        return 0
    try:
        from pywebpush import webpush
    except ImportError:
        return 0
    path = _store(data_dir)
    if not path.exists():
        return 0
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return 0
    payload = json.dumps(
        {"title": title, "body": body[:400], **(extra or {})},
        ensure_ascii=False,
    )
    sent = 0
    alive = []
    for item in items:
        try:
            webpush(
                subscription_info=item,
                data=payload,
                vapid_private_key=keys["private"],
                vapid_claims={"sub": keys.get("mailto", "mailto:infinite@localhost")},
            )
            sent += 1
            alive.append(item)
        except Exception:  # noqa: BLE001 — inscrição morta sai da lista
            continue
    if len(alive) != len(items):
        path.write_text(json.dumps(alive, indent=2), encoding="utf-8")
    return sent
