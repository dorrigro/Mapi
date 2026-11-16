"""Biblioteca local de arquivos, no mesmo papel do file_search / sidebar do GPT-6.

Evidência pública (não é o binário do app):

* Ajuda OpenAI: a busca da barra lateral acha chats, projetos, imagens e
  documentos já salvos. Não pesquisa a web. Ctrl+K no Windows. Filtros:
  All, Chats, Images, Documents, Projects. Fonte:
  https://help.openai.com/en/articles/10056348-finding-your-chats-projects-and-files-in-chatgpt
* GPT-6 Astra (Responses API): ferramenta `file_search` — busca semântica e
  por palavra-chave nos arquivos enviados, devolve `file_citation` com
  filename, `queries` no tool call, `max_num_results` e filtros de metadados.
  Fonte: https://developers.openai.com/api/docs/guides/tools-file-search
  Modelo: https://developers.openai.com/api/docs/models/gpt-6-astra

Aqui não há vector store na nuvem da OpenAI. A biblioteca é pastas neste PC
(data/geracoes, data/projetos, data/biblioteca, docs/). Keyword + nome de
arquivo, citações com caminho.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable

from .documents import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, TEXT_EXTENSIONS, VIDEO_EXTENSIONS
from .search import Hit, _excerpt, _tokens

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "modelos",
    "dist",
    "build",
    ".tox",
}
BINARY_SKIP = {
    ".exe",
    ".dll",
    ".pyd",
    ".so",
    ".pyc",
    ".pyo",
    ".whl",
    ".zip",
    ".7z",
    ".rar",
    ".gz",
}
FILE_CAP = 220
MAX_SNIPPET_BYTES = 800_000


def library_roots(cfg: Any) -> list[Path]:
    roots: list[Path] = []
    data = Path(getattr(cfg, "data_dir", "") or "")
    root = Path(getattr(cfg, "root", "") or ".")
    generation = dict(getattr(cfg, "generation", {}) or {})
    candidates = [
        data / "biblioteca",
        data / "uploads",
        data / "geracoes",
        data / "projetos",
        root / "docs",
        Path(generation.get("output_dir") or "") if generation.get("output_dir") else None,
    ]
    seen: set[Path] = set()
    for item in candidates:
        if item is None:
            continue
        path = Path(item)
        if not path.is_absolute():
            path = root / path
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if not resolved.is_dir() or resolved in seen:
            continue
        seen.add(resolved)
        roots.append(resolved)
    return roots


def _kind_for(path: Path, origin_root: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in AUDIO_EXTENSIONS:
        return "audio"
    try:
        rel = path.relative_to(origin_root)
        if "projetos" in origin_root.as_posix().lower() or "projetos" in rel.as_posix().lower():
            return "project"
    except ValueError:
        pass
    return "document"


def _origin_for(path: Path) -> str:
    blob = path.as_posix().lower()
    if "/geracoes/" in blob or blob.endswith("/geracoes"):
        return "generated"
    return "uploaded"


def _iter_library_files(roots: Iterable[Path]) -> list[tuple[Path, Path]]:
    found: list[tuple[Path, Path]] = []
    for origin in roots:
        for dirpath, dirnames, filenames in os.walk(origin):
            dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS and not name.startswith(".")]
            current = Path(dirpath)
            for name in filenames:
                path = current / name
                if path.suffix.lower() in BINARY_SKIP:
                    continue
                found.append((origin, path))
                if len(found) >= FILE_CAP:
                    return found
    return found


def _score(path: Path, blob: str, tokens: list[str]) -> float:
    name = path.name.lower()
    stem = path.stem.lower().replace("_", " ").replace("-", " ")
    low = blob.lower()
    score = 0.0
    for token in tokens:
        if token == name or token in stem:
            score += 4.0
        if token in name:
            score += 2.0
        score += float(low.count(token))
    return score


def _snippet(path: Path, query: str) -> str:
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS or suffix in VIDEO_EXTENSIONS or suffix in AUDIO_EXTENSIONS:
        return path.name
    try:
        size = path.stat().st_size
    except OSError:
        return path.name
    if size > MAX_SNIPPET_BYTES and suffix not in TEXT_EXTENSIONS:
        return path.name
    try:
        from .documents import read_path

        raw = read_path(path, max_chars=1600)
    except Exception:  # noqa: BLE001 — arquivo ilegível ainda pode casar pelo nome
        return path.name
    body = " ".join(line.strip() for line in raw.splitlines() if line.strip() and not line.startswith("<"))
    return _excerpt(body, query, radius=140) or path.name


def search_library(
    cfg: Any,
    query: str,
    limit: int = 5,
    type_name: str = "",
    origin: str = "",
    kinds: Iterable[str] | None = None,
) -> list[Hit]:
    query = (query or "").strip()
    if not query:
        return []
    tokens = [token.lower() for token in _tokens(query)] or [query.lower()]
    wanted = {str(item).lower() for item in kinds} if kinds else None
    type_name = (type_name or "").strip().lower()
    origin = (origin or "").strip().lower()
    if type_name in {"image", "images", "imagem", "imagens"}:
        wanted = {"image"}
    elif type_name in {"video", "videos", "vídeo", "vídeos"}:
        wanted = {"video"}
    elif type_name in {"audio", "audios", "áudio", "áudios"}:
        wanted = {"audio"}
    elif type_name in {"document", "documents", "documento", "documentos"}:
        wanted = {"document"}
    elif type_name in {"project", "projects", "projeto", "projetos"}:
        wanted = {"project"}
    scored: list[tuple[float, Hit]] = []
    for root, path in _iter_library_files(library_roots(cfg)):
        kind = _kind_for(path, root)
        if wanted is not None and kind not in wanted:
            continue
        if origin and _origin_for(path) != origin:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        blob = path.name
        if kind not in {"image", "video", "audio"}:
            blob = f"{path.name} {_snippet(path, query)}"
        score = _score(path, blob, tokens)
        if score <= 0:
            continue
        when = ""
        try:
            from datetime import datetime

            when = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError):
            when = ""
        scored.append(
            (
                score,
                Hit(
                    kind=kind,
                    title=path.name,
                    excerpt=_excerpt(blob, query, radius=140),
                    when=when,
                    source=str(path),
                ),
            )
        )
    scored.sort(key=lambda item: (-item[0], item[1].title.lower()))
    return [hit for _, hit in scored[: max(1, min(int(limit), 10))]]
