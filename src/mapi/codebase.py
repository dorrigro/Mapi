"""Busca no código, no mesmo papel do Glob/Grep do Claude Code.

Evidência pública (https://code.claude.com/docs/en/tools-reference,
https://code.claude.com/docs/en/how-claude-code-works):

* Categoria Search: achar arquivos por padrão, buscar conteúdo com regex,
  explorar o repositório. Ferramentas dedicadas, não `find`/`grep` no shell.
* Glob (Windows faz parte do conjunto padrão): padrão de nome, `**` recursivo,
  resultado por data de alteração, teto de 100 arquivos. Por padrão NÃO respeita
  .gitignore.
* Grep: conteúdo com sintaxe de ripgrep; modos files_with_matches (padrão),
  content, count; respeita .gitignore; glob/type para filtrar.
* Explore: subagente só de leitura para descoberta e arquitetura.
* 2.1.312: Glob/Grep saem do conjunto sempre-carregado e entram via
  ToolSearch (`select:Grep,Glob`). O schema público do Grep nessa versão
  inclui type, glob, output_mode (default files_with_matches), multiline
  e offset. Fonte: https://changelogs.core-directive.com/prompts/2.1.312/tools

Aqui: Python puro neste PC (o exe congelado não depende de rg.exe). .git,
.venv e binários ficam de fora. Sem shell.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Iterator

from .search import Hit

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".tox",
}
BINARY_EXT = {
    ".exe",
    ".dll",
    ".pyd",
    ".so",
    ".dylib",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".7z",
    ".rar",
    ".gz",
    ".whl",
    ".pyc",
    ".pyo",
    ".woff",
    ".woff2",
    ".ttf",
    ".mp3",
    ".mp4",
    ".wav",
}
MAX_FILE_BYTES = 1_000_000
GLOB_CAP = 100
GREP_CAP = 250
FILE_TYPES: dict[str, set[str]] = {
    "py": {".py"},
    "python": {".py"},
    "js": {".js", ".jsx", ".mjs", ".cjs"},
    "ts": {".ts", ".tsx", ".mts", ".cts"},
    "tsx": {".tsx"},
    "jsx": {".jsx"},
    "rs": {".rs"},
    "rust": {".rs"},
    "go": {".go"},
    "java": {".java"},
    "md": {".md", ".markdown"},
    "toml": {".toml"},
    "json": {".json"},
    "yaml": {".yml", ".yaml"},
    "yml": {".yml", ".yaml"},
    "html": {".html", ".htm"},
    "css": {".css"},
    "c": {".c", ".h"},
    "cpp": {".cpp", ".cc", ".cxx", ".hpp", ".hh"},
    "cs": {".cs"},
    "sh": {".sh", ".bash", ".zsh"},
    "ps1": {".ps1"},
    "xml": {".xml"},
    "sql": {".sql"},
}


def _load_gitignore(root: Path) -> list[re.Pattern[str]]:
    path = root / ".gitignore"
    if not path.is_file():
        return []
    patterns: list[re.Pattern[str]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        line = line.rstrip("/")
        escaped = re.escape(line).replace(r"\*", ".*").replace(r"\?", ".")
        try:
            patterns.append(re.compile(escaped, re.I))
        except re.error:
            continue
    return patterns


def _ignored(relative: str, rules: list[re.Pattern[str]]) -> bool:
    blob = relative.replace("\\", "/")
    name = Path(blob).name
    return any(rule.search(blob) or rule.fullmatch(name) for rule in rules)


def _iter_files(root: Path, respect_gitignore: bool) -> Iterator[Path]:
    rules = _load_gitignore(root) if respect_gitignore else []
    root = root.resolve()
    for dirpath, dirnames, filenames in os_walk(root):
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS and not name.startswith(".")]
        current = Path(dirpath)
        for name in filenames:
            path = current / name
            rel = str(path.relative_to(root)).replace("\\", "/")
            if respect_gitignore and _ignored(rel, rules):
                continue
            yield path


def os_walk(root: Path):
    import os

    return os.walk(root)


def _glob_ok(path: Path, glob_pat: str) -> bool:
    glob_pat = glob_pat.replace("\\", "/")
    posix = path.as_posix()
    return fnmatch.fnmatch(path.name, glob_pat) or fnmatch.fnmatch(posix, glob_pat) or fnmatch.fnmatch(
        posix, f"**/{glob_pat.lstrip('/')}"
    )


def glob_files(root: Path, pattern: str, limit: int = GLOB_CAP, respect_gitignore: bool = False) -> list[Path]:
    root = Path(root).resolve()
    pattern = (pattern or "").strip().replace("\\", "/")
    if not pattern:
        return []
    if "*" not in pattern and "?" not in pattern and "[" not in pattern:
        pattern = f"**/*{pattern}*" if "." not in pattern else f"**/*{pattern}"
    matches: list[tuple[float, Path]] = []
    rules = _load_gitignore(root) if respect_gitignore else []
    try:
        found = list(root.glob(pattern))
    except (OSError, ValueError):
        found = []
    for path in found:
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS or part == ".git" for part in path.parts):
            continue
        try:
            rel = str(path.relative_to(root)).replace("\\", "/")
        except ValueError:
            continue
        if respect_gitignore and _ignored(rel, rules):
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        matches.append((mtime, path))
    matches.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in matches[: max(1, min(limit, GLOB_CAP))]]


def _type_ok(path: Path, type_name: str) -> bool:
    type_name = (type_name or "").strip().lower()
    if not type_name:
        return True
    exts = FILE_TYPES.get(type_name)
    if exts is None:
        return path.suffix.lower() == f".{type_name.lstrip('.')}"
    return path.suffix.lower() in exts


def grep_files(
    root: Path,
    query: str,
    limit: int = GREP_CAP,
    glob: str = "",
    output_mode: str = "content",
    case_insensitive: bool = True,
    type_name: str = "",
    multiline: bool = False,
    offset: int = 0,
) -> list[dict[str, Any]]:
    root = Path(root).resolve()
    query = (query or "").strip()
    if not query or not root.is_dir():
        return []
    flags = re.I if case_insensitive else 0
    if multiline:
        flags |= re.DOTALL | re.MULTILINE
    try:
        pattern = re.compile(query, flags)
    except re.error:
        pattern = re.compile(re.escape(query), flags)
    glob_pat = (glob or "").strip()
    offset = max(0, int(offset or 0))
    cap = max(1, min(int(limit) + offset, GREP_CAP + offset))
    hits: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for path in _iter_files(root, respect_gitignore=True):
        if path.suffix.lower() in BINARY_EXT:
            continue
        if glob_pat and not _glob_ok(path, glob_pat):
            continue
        if not _type_ok(path, type_name):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "\x00" in text:
            continue
        rel = str(path.relative_to(root)).replace("\\", "/")
        file_hits = 0
        if multiline:
            for match in pattern.finditer(text):
                file_hits += 1
                if output_mode == "content":
                    line_no = text[: match.start()].count("\n") + 1
                    snippet = match.group(0).splitlines()[0].strip()[:240]
                    hits.append({"path": rel, "line": line_no, "text": snippet})
                    if len(hits) >= cap:
                        return _apply_offset(hits, offset, limit)
        else:
            for number, line in enumerate(text.splitlines(), start=1):
                if not pattern.search(line):
                    continue
                file_hits += 1
                if output_mode == "content":
                    hits.append({"path": rel, "line": number, "text": line.strip()[:240]})
                    if len(hits) >= cap:
                        return _apply_offset(hits, offset, limit)
        if file_hits:
            counts[rel] = file_hits
            if output_mode == "files_with_matches":
                hits.append({"path": rel, "line": 0, "text": ""})
                if len(hits) >= cap:
                    return _apply_offset(hits, offset, limit)
    if output_mode == "count":
        hits = [{"path": path, "line": count, "text": f"{count} ocorrências"} for path, count in counts.items()]
    return _apply_offset(hits, offset, limit)


def _apply_offset(hits: list[dict[str, Any]], offset: int, limit: int) -> list[dict[str, Any]]:
    if offset:
        if hits and offset >= len(hits):
            return [{"path": "", "line": 0, "text": "", "offset_empty": True}]
        hits = hits[offset:]
    return hits[: max(1, int(limit))]


def explore(root: Path, query: str, limit: int = 20) -> list[Hit]:
    """Um passo só: nome de arquivo + conteúdo. Papel do subagente Explore, sem spawn."""
    query = (query or "").strip()
    if not query:
        return []
    hits: list[Hit] = []
    for path in glob_files(root, query, limit=8):
        rel = str(path.relative_to(root)).replace("\\", "/")
        hits.append(Hit(kind="code", title=rel, excerpt="arquivo (Glob)", source=str(path)))
    for row in grep_files(root, query, limit=max(4, limit - len(hits)), output_mode="content"):
        hits.append(
            Hit(
                kind="code",
                title=f"{row['path']}:{row['line']}",
                excerpt=str(row["text"]),
                source=str(Path(root) / row["path"]),
            )
        )
        if len(hits) >= limit:
            break
    return hits[:limit]


def render_glob(root: Path, pattern: str, files: list[Path], truncated: bool) -> str:
    if not files:
        return f'Nenhum arquivo em {root} combina com "{pattern}".'
    lines = [f'Glob "{pattern}" em {root} ({len(files)} arquivo{"s" if len(files) != 1 else ""}):', ""]
    for path in files:
        try:
            rel = path.relative_to(root)
        except ValueError:
            rel = path
        lines.append(f"- {rel}")
    if truncated:
        lines.append("")
        lines.append("Lista truncada em 100. Afine o padrão.")
    return "\n".join(lines)


def render_grep(root: Path, query: str, rows: list[dict[str, Any]], mode: str) -> str:
    if not rows:
        return f'Nada em {root} contém "{query}".'
    lines = [f'Grep "{query}" em {root} ({len(rows)} resultado{"s" if len(rows) != 1 else ""}, modo {mode}):', ""]
    for row in rows:
        if mode == "files_with_matches":
            lines.append(f"- {row['path']}")
        elif mode == "count":
            lines.append(f"- {row['path']}: {row['line']}")
        else:
            lines.append(f"{row['path']}:{row['line']}: {row['text']}")
    lines.append("")
    lines.append("Citação: o trecho está neste PC. Não inventei o que não apareceu acima.")
    return "\n".join(lines)
