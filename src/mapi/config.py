from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import bundle_root, ensure_user_dirs, is_frozen, relocate_under_data, user_data_dir

ROOT = bundle_root()

_ENV_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}|\$([A-Za-z0-9_]+)")


def _expand(value: Any) -> Any:
    """Substitui $VAR e ${VAR} por variáveis de ambiente (vazio se ausente)."""
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1) or m.group(2), ""), value)
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def _load_toml(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"configuração não encontrada: {path}")
    with path.open("rb") as handle:
        return _expand(tomllib.load(handle))


def overlay_path(root: Path, data_dir: Path | None = None) -> Path:
    if data_dir is None:
        data_dir = root / "data"
    return Path(data_dir) / "config.local.toml"


def _merge(base: dict, overlay: dict) -> dict:
    out = dict(base)
    for key, value in overlay.items():
        if isinstance(out.get(key), dict) and isinstance(value, dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, list):
        return "[ " + ", ".join(_literal(item) for item in value) + " ]"
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def dump_toml(data: dict, path: tuple[str, ...] = ()) -> str:
    scalars: list[str] = []
    nested: list[tuple[str, dict]] = []
    for key, value in data.items():
        if isinstance(value, dict):
            nested.append((str(key), value))
        else:
            scalars.append(f"{key} = {_literal(value)}")
    chunks: list[str] = []
    if scalars:
        if path:
            chunks.append("[" + ".".join(path) + "]")
        chunks.extend(scalars)
    for key, value in nested:
        part = dump_toml(value, path + (key,))
        if part.strip():
            chunks.append(part)
    return "\n".join(chunks).strip() + ("\n" if chunks else "")


def parse_value(raw: str) -> Any:
    text = str(raw).strip()
    low = text.lower()
    if low in {"true", "sim", "yes", "on"}:
        return True
    if low in {"false", "nao", "não", "off", "no"}:
        return False
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+[.,]\d+", text):
        return float(text.replace(",", "."))
    return text.strip().strip("\"'")


def set_path(tree: dict, dotted: str, value: Any) -> dict:
    parts = [part for part in str(dotted).replace("/", ".").split(".") if part]
    if not parts or any(not re.fullmatch(r"[A-Za-z0-9_]+", part) for part in parts):
        raise ValueError(f"chave inválida: {dotted}")
    cursor = tree
    for part in parts[:-1]:
        next_item = cursor.get(part)
        if not isinstance(next_item, dict):
            next_item = {}
            cursor[part] = next_item
        cursor = next_item
    cursor[parts[-1]] = value
    return tree


def get_path(tree: dict, dotted: str) -> Any:
    cursor: Any = tree
    for part in str(dotted).split("."):
        if not isinstance(cursor, dict) or part not in cursor:
            return None
        cursor = cursor[part]
    return cursor


def load_overlay(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("rb") as handle:
        return tomllib.load(handle)


def save_overlay(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Ajustes feitos pelo Infinite (não edita o código).\n" + dump_toml(data), encoding="utf-8")


def refresh(cfg: Config) -> Config:
    """Recarrega o TOML no objeto vivo, sem recriar memória/auditoria."""
    fresh = load(cfg.root)
    cfg.raw = fresh.raw
    cfg.policy = fresh.policy
    cfg.identity = fresh.identity
    cfg.directives = fresh.directives
    cfg.brain = fresh.brain
    cfg.voice = fresh.voice
    cfg.search = fresh.search
    cfg.approvals = fresh.approvals
    cfg.integrations = fresh.integrations
    cfg.server = fresh.server
    cfg.journal = fresh.journal
    cfg.email = fresh.email
    cfg.generation = fresh.generation
    return cfg


@dataclass
class TrainingSettings:
    """Treino da LLM própria (`infinite --train`)."""

    size: str = "pequeno"
    steps: int = 3000
    batch_size: int = 32
    block_size: int = 384
    learning_rate: float = 6e-4
    dropout: float = 0.1
    warmup_steps: int = 100
    eval_every: int = 250
    vocab_size: int = 4096
    samples_per_intent: int = 400
    corpus_dir: Path = Path("data/corpus")
    include_journal: bool = False
    seed: int = 1337


@dataclass
class BrainSettings:
    """Entendimento próprio (NLU) + LLM própria do Infinite, ambos treinados no PC."""

    checkpoint_dir: Path
    device: str = "auto"
    max_new_tokens: int = 160
    temperature: float = 0.0
    top_k: int = 0
    accept: float = 0.55
    trust: float = 0.85
    min_confidence: float = 0.7
    training: TrainingSettings = field(default_factory=TrainingSettings)


@dataclass
class Config:
    root: Path
    raw: dict
    policy: dict
    identity: dict
    directives: dict
    brain: BrainSettings
    voice: dict
    search: dict
    approvals: dict
    integrations: dict
    server: dict
    journal: dict
    email: dict
    generation: dict
    memory_path: Path
    audit_path: Path
    journal_dir: Path = field(default_factory=lambda: Path("docs/diario"))

    @property
    def data_dir(self) -> Path:
        return self.memory_path.parent


def _path(value: Any, root: Path, default: str) -> Path:
    path = Path(str(value or default))
    return path if path.is_absolute() else root / path


def _directives(raw: dict) -> dict:
    flags = {
        "no_lie": True,
        "no_hallucination": True,
        "code_needs_consent": True,
        "personal_only": True,
    }
    for key in flags:
        if key in raw:
            flags[key] = bool(raw[key])
    return flags


def _brain(raw: dict, root: Path) -> BrainSettings:
    from .lm import SIZES

    device = str(raw.get("device", "auto")).lower()
    if device not in {"auto", "cuda", "cpu"}:
        raise ValueError(f"[brain].device inválido: {device} (use auto, cuda ou cpu)")
    train_raw = raw.get("training", {})
    defaults = TrainingSettings()
    size = str(train_raw.get("size", defaults.size)).lower()
    if size not in SIZES:
        raise ValueError(f"[brain.training].size inválido: {size} (use {', '.join(SIZES)})")
    training = TrainingSettings(
        size=size,
        steps=int(train_raw.get("steps", defaults.steps)),
        batch_size=int(train_raw.get("batch_size", defaults.batch_size)),
        block_size=int(train_raw.get("block_size", defaults.block_size)),
        learning_rate=float(train_raw.get("learning_rate", defaults.learning_rate)),
        dropout=float(train_raw.get("dropout", defaults.dropout)),
        warmup_steps=int(train_raw.get("warmup_steps", defaults.warmup_steps)),
        eval_every=int(train_raw.get("eval_every", defaults.eval_every)),
        vocab_size=int(train_raw.get("vocab_size", defaults.vocab_size)),
        samples_per_intent=int(train_raw.get("samples_per_intent", defaults.samples_per_intent)),
        corpus_dir=_path(train_raw.get("corpus_dir"), root, "data/corpus"),
        include_journal=bool(train_raw.get("include_journal", defaults.include_journal)),
        seed=int(train_raw.get("seed", defaults.seed)),
    )
    return BrainSettings(
        checkpoint_dir=_path(raw.get("checkpoint_dir"), root, "data/modelos/infinite"),
        device=device,
        max_new_tokens=int(raw.get("max_new_tokens", 160)),
        temperature=float(raw.get("temperature", 0.0)),
        top_k=int(raw.get("top_k", 0)),
        accept=float(raw.get("accept", 0.55)),
        trust=float(raw.get("trust", 0.85)),
        min_confidence=float(raw.get("min_confidence", 0.7)),
        training=training,
    )


def load(root: Path | None = None) -> Config:
    root = (root or bundle_root()).resolve()
    raw = _load_toml(root / "config" / "mapi.toml")
    policy = _load_toml(root / "config" / "policy.toml")

    data_dir = Path(raw.get("storage", {}).get("data_dir", "data"))
    if not data_dir.is_absolute():
        data_dir = root / data_dir
    if is_frozen() and not os.environ.get("INFINITE_DATA"):
        data_dir = user_data_dir()
    ensure_user_dirs()
    extra = load_overlay(overlay_path(root, data_dir))
    if extra:
        raw = _merge(raw, extra)

    identity = dict(raw.get("identity", {}))
    identity.setdefault("user", "Rodrigo")
    identity.setdefault("personal_only", True)
    flags = _directives(raw.get("directives", {}))
    server = dict(raw.get("server", {}))
    if identity.get("personal_only", True) or flags.get("personal_only", True):
        server["allow_public"] = False

    journal = dict(raw.get("journal", {}))
    journal_path = Path(journal.get("directory", "docs/diario"))
    if not journal_path.is_absolute():
        journal_path = (data_dir / "diario") if is_frozen() else (root / journal_path)

    brain = _brain(raw.get("brain", {}), root)
    brain.checkpoint_dir = relocate_under_data(brain.checkpoint_dir, root, data_dir)
    brain.training.corpus_dir = relocate_under_data(brain.training.corpus_dir, root, data_dir)

    return Config(
        root=root,
        raw=raw,
        policy=policy,
        identity=identity,
        directives=flags,
        brain=brain,
        voice=raw.get("voice", {}),
        search=raw.get("search", {}),
        approvals=raw.get("approvals", {}),
        integrations=raw.get("integrations", {}),
        server=server,
        journal=journal,
        email=raw.get("email", {}),
        generation=raw.get("generation", {}),
        memory_path=data_dir / "mapi.db",
        audit_path=data_dir / "audit.jsonl",
        journal_dir=journal_path,
    )
