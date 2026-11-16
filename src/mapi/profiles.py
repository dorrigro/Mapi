"""Perfis de usuário: memória, preferências e voz separadas por pessoa.

O objetivo é que o Infinite aprenda com cada pessoa sem misturar contextos. O
perfil padrão continua usando os caminhos antigos (`data/mapi.db`,
`docs/diario`) para não perder o que já existe; perfis novos ficam em
`data/usuarios/<id>/`.

Identificação por voz é **aproximada**: serve para escolher o perfil e adaptar a
conversa, não como senha. Ações destrutivas continuam exigindo aprovação
explícita (e código no nível 3).
"""

from __future__ import annotations

import json
import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .voiceprint import cosine


def _slug(value: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return clean[:40] or "usuario"


@dataclass
class Profile:
    id: str
    name: str
    nickname: str = ""
    preferences: dict[str, Any] = field(default_factory=dict)
    voiceprint: list[float] = field(default_factory=list)
    legacy: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "nickname": self.nickname or self.name,
            "has_voice": bool(self.voiceprint),
        }

    def prompt_section(self) -> str:
        lines = [f"## Perfil de {self.name} (aprendido com o próprio usuário)"]
        if self.nickname and self.nickname != self.name:
            lines.append(f"- Trate o usuário por **{self.nickname}**.")
        prefs = [str(item) for item in self.preferences.get("preferences", [])][-12:]
        dislikes = [str(item) for item in self.preferences.get("dislikes", [])][-8:]
        rules = [str(item) for item in self.preferences.get("rules", [])][-12:]
        if prefs:
            lines.append("- Preferências: " + "; ".join(prefs))
        if dislikes:
            lines.append("- Evite: " + "; ".join(dislikes))
        if rules:
            lines.append("- Regras do usuário: " + "; ".join(rules))
        style = str(self.preferences.get("verbosity", "")).strip()
        if style:
            lines.append(f"- Estilo pedido: {style}.")
        language = str(self.preferences.get("language", "")).strip()
        if language:
            lines.append(f"- Idioma preferido: {language}.")
        if len(lines) == 1:
            lines.append("- Ainda não há preferências registradas; aprenda com a conversa.")
        return "\n".join(lines)


class ProfileStore:
    def __init__(self, cfg):
        self.cfg = cfg
        self.path = cfg.data_dir / "usuarios" / "profiles.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.profiles: dict[str, Profile] = {}
        self._load()

    # ------------------------------------------------------------- persistência
    def _load(self) -> None:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                for item in raw.get("profiles", []):
                    profile = Profile(
                        id=str(item["id"]),
                        name=str(item["name"]),
                        nickname=str(item.get("nickname") or item["name"]),
                        preferences=dict(item.get("preferences") or {}),
                        voiceprint=[float(v) for v in item.get("voiceprint") or []],
                        legacy=bool(item.get("legacy", False)),
                    )
                    self.profiles[profile.id] = profile
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                self.profiles = {}
        if not self.profiles:
            name = str(self.cfg.identity.get("user") or "Usuário")
            self.profiles["default"] = Profile(
                id="default", name=name, nickname=name, legacy=True
            )
            self.save()

    def save(self) -> None:
        payload = {
            "version": 1,
            "profiles": [
                {
                    "id": profile.id,
                    "name": profile.name,
                    "nickname": profile.nickname,
                    "preferences": profile.preferences,
                    "voiceprint": [round(value, 6) for value in profile.voiceprint],
                    "legacy": profile.legacy,
                }
                for profile in self.profiles.values()
            ],
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # ------------------------------------------------------------------ leitura
    def list(self) -> list[Profile]:
        with self._lock:
            return sorted(self.profiles.values(), key=lambda item: (not item.legacy, item.name.lower()))

    def get(self, key: str | None) -> Profile | None:
        if not key:
            return self.default()
        with self._lock:
            if key in self.profiles:
                return self.profiles[key]
            lowered = key.lower()
            for profile in self.profiles.values():
                if profile.name.lower() == lowered or profile.nickname.lower() == lowered:
                    return profile
        return None

    def default(self) -> Profile:
        with self._lock:
            if "default" in self.profiles:
                return self.profiles["default"]
            return next(iter(self.profiles.values()))

    def create(self, name: str, nickname: str = "") -> Profile:
        name = str(name or "").strip()
        if not name:
            raise ValueError("nome do usuário vazio")
        with self._lock:
            base = _slug(name)
            candidate = base
            index = 2
            while candidate in self.profiles:
                candidate = f"{base}-{index}"
                index += 1
            profile = Profile(
                id=candidate,
                name=name,
                nickname=(nickname or name).strip(),
                preferences={},
                legacy=False,
            )
            self.profiles[candidate] = profile
            self.save()
            return profile

    # --------------------------------------------------------------- adaptação
    def observe(self, profile: Profile, text: str) -> list[str]:
        """Aprende preferências explícitas sem transformar tudo em memória."""
        learned: list[str] = []
        lowered = str(text or "").lower()
        prefs = profile.preferences.setdefault("preferences", [])
        dislikes = profile.preferences.setdefault("dislikes", [])
        rules = profile.preferences.setdefault("rules", [])

        def add(bucket: list[str], value: str, label: str) -> None:
            value = value.strip(" .!?,;")
            if len(value) < 2:
                return
            item = f"{label}: {value}" if label else value
            if item not in bucket:
                bucket.append(item)
                if len(bucket) > 40:
                    del bucket[0]
                learned.append(item)

        for match in re.finditer(r"(?:pode me chamar de|me chame de|me chama de)\s+([\wÀ-ÿ][\wÀ-ÿ ]{0,30})", lowered):
            nickname = match.group(1).strip(" .!?,")
            if nickname:
                profile.nickname = nickname.title()
                learned.append(f"tratamento: {profile.nickname}")

        for match in re.finditer(r"(?:eu )?prefiro\s+([^.!?\n]{2,120})", lowered):
            add(prefs, match.group(1), "prefere")
        for match in re.finditer(r"(?:eu )?gosto (?:mais )?de\s+([^.!?\n]{2,120})", lowered):
            add(prefs, match.group(1), "gosta de")
        for match in re.finditer(r"(?:eu )?n[aã]o gosto de\s+([^.!?\n]{2,120})", lowered):
            add(dislikes, match.group(1), "não gosta de")
        for match in re.finditer(r"\bsempre\s+([^.!?\n]{3,120})", lowered):
            add(rules, match.group(1), "sempre")
        for match in re.finditer(r"\bnunca\s+([^.!?\n]{3,120})", lowered):
            add(rules, match.group(1), "nunca")

        if re.search(r"\b(responda|respostas?)\b.{0,20}\b(curta|curto|curtas|breve|objetiv[ao])\b", lowered):
            profile.preferences["verbosity"] = "respostas curtas e diretas"
            learned.append("estilo: respostas curtas")
        elif re.search(r"\b(responda|respostas?)\b.{0,20}\b(detalhad|completa|aprofundad)", lowered):
            profile.preferences["verbosity"] = "respostas detalhadas"
            learned.append("estilo: respostas detalhadas")

        if re.search(r"\b(sem piadas|menos humor|mais s[eé]ri[oa])\b", lowered):
            profile.preferences["humor"] = 0.0
            learned.append("humor: desligado")
        elif re.search(r"\bmais humor\b", lowered):
            profile.preferences["humor"] = 0.5
            learned.append("humor: mais frequente")

        languages = {
            "português": "pt-BR",
            "portugues": "pt-BR",
            "inglês": "en",
            "ingles": "en",
            "espanhol": "es",
            "francês": "fr",
            "frances": "fr",
            "alemão": "de",
            "alemao": "de",
            "italiano": "it",
        }
        for name, code in languages.items():
            if re.search(rf"\b(fale|responda|converse)\b.{{0,25}}\b{name}\b", lowered):
                profile.preferences["language"] = code
                learned.append(f"idioma: {code}")
                break

        if learned:
            self.save()
        return learned

    # ------------------------------------------------------------------- voz
    def enroll(self, profile: Profile, embedding: list[float]) -> None:
        if not embedding:
            raise ValueError("voiceprint vazio")
        profile.voiceprint = [round(float(value), 6) for value in embedding]
        self.save()

    def identify(self, embedding: list[float], threshold: float = 0.82) -> tuple[Profile | None, float]:
        best: tuple[Profile | None, float] = (None, -1.0)
        if not embedding:
            return best
        for profile in self.list():
            if not profile.voiceprint:
                continue
            score = cosine(embedding, profile.voiceprint)
            if score > best[1]:
                best = (profile, score)
        if best[0] is not None and best[1] >= threshold:
            return best
        return None, best[1]

    # ------------------------------------------------------------------ caminhos
    def memory_path(self, profile: Profile) -> Path:
        if profile.legacy:
            return Path(self.cfg.memory_path)
        return self.cfg.data_dir / "usuarios" / profile.id / "memory.db"

    def audit_path(self, profile: Profile) -> Path:
        if profile.legacy:
            return Path(self.cfg.audit_path)
        return self.cfg.data_dir / "usuarios" / profile.id / "audit.jsonl"

    def scheduler_path(self, profile: Profile) -> Path:
        if profile.legacy:
            return self.cfg.data_dir / "scheduler.db"
        return self.cfg.data_dir / "usuarios" / profile.id / "scheduler.db"

    def journal_path(self, profile: Profile) -> Path:
        base = Path(self.cfg.journal_dir)
        if profile.legacy:
            return base
        return base / profile.id
