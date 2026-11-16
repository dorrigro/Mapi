"""Defesa local de arquivos: varredura, quarentena e marcação.

Princípios:
- nada é apagado automaticamente; o usuário decide;
- arquivo suspeito que o usuário quer manter é preservado e **marcado**;
- ameaça confirmada pelo antivírus vai para quarentena reversível;
- toda decisão fica registrada no diário e na auditoria.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from .tools import Tool, ToolContext, ToolError, _bool, _schema, _str, _truncate

DANGEROUS_EXTENSIONS = {
    ".exe", ".scr", ".com", ".pif", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe",
    ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk", ".msi", ".msix", ".reg", ".dll",
    ".jar", ".apk", ".appx", ".cpl", ".inf", ".iso", ".img",
}
SUSPICIOUS_DOUBLE = re.compile(
    r"\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|txt|csv|mp[34]|avi)\."
    r"(exe|scr|bat|cmd|ps1|vbs|js|jar|lnk|hta|msi)$",
    re.IGNORECASE,
)
MAX_SCAN_BYTES = 32 * 1024 * 1024


# ------------------------------------------------------------------ análise


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for byte in data:
        counts[byte] += 1
    total = len(data)
    return -sum((count / total) * math.log2(count / total) for count in counts if count)


def _kind(head: bytes, path: Path) -> str:
    if head.startswith(b"MZ"):
        return "PE/executável Windows"
    if head.startswith(b"\x7fELF"):
        return "ELF (Linux)"
    if head.startswith(b"%PDF"):
        return "PDF"
    if head.startswith(b"PK\x03\x04"):
        return "ZIP (docx/xlsx/jar/apk/zip)"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if head.startswith(b"#!"):
        return "script com shebang"
    if head.startswith(b"{\\rtf"):
        return "RTF"
    if head.startswith(b"<"):
        return "texto/XML/HTML"
    return f"desconhecido ({path.suffix or 'sem extensão'})"


def _has_macros(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            return any("vbaProject.bin" in name for name in archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def _defender_path() -> Path | None:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Windows Defender"
        / "MpCmdRun.exe",
        Path(r"C:\ProgramData\Microsoft\Windows Defender\Platform"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    platform = candidates[1]
    if platform.is_dir():
        for child in sorted(platform.iterdir(), reverse=True):
            executable = child / "MpCmdRun.exe"
            if executable.is_file():
                return executable
    return None


def _defender_scan(path: Path) -> tuple[str, str]:
    executable = _defender_path()
    if executable is None:
        return "indisponível", "Windows Defender não encontrado neste sistema"
    try:
        result = subprocess.run(
            [str(executable), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return "indisponível", f"falha ao executar o Defender: {exc}"
    output = (result.stdout + "\n" + result.stderr).strip()[-600:]
    lowered = output.lower()
    if result.returncode == 2 or "threat" in lowered or "ameaça" in lowered or "found" in lowered:
        return "ameaça", output or f"exit {result.returncode}"
    if result.returncode == 0:
        return "limpo", output or "nenhuma ameaça"
    return "desconhecido", output or f"exit {result.returncode}"


def inspect_path(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ToolError(f"não existe: {path}")
    if not path.is_file():
        raise ToolError(f"não é um arquivo: {path}")

    size = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(4096)
        sample = head + handle.read(max(0, MAX_SCAN_BYTES - len(head)))

    flags: list[str] = []
    suffix = path.suffix.lower()
    if suffix in DANGEROUS_EXTENSIONS:
        flags.append(f"extensão executável/instalável ({suffix})")
    if SUSPICIOUS_DOUBLE.search(path.name):
        flags.append("extensão dupla (disfarce clássico)")
    if path.name.startswith(".") and os.name == "nt":
        flags.append("nome iniciado por ponto no Windows")
    kind = _kind(head, path)
    if kind.startswith("PE") and suffix not in {".exe", ".dll", ".scr", ".sys", ".com"}:
        flags.append("binário PE com extensão inesperada")
    entropy = _entropy(sample)
    if entropy > 7.4 and size > 64 * 1024:
        flags.append(f"entropia alta ({entropy:.2f}) — empacotado/criptografado")
    if suffix in {".docm", ".xlsm", ".pptm"} or _has_macros(path):
        flags.append("documento com macros VBA")
    if size == 0:
        flags.append("arquivo vazio")

    defender_verdict, defender_note = _defender_scan(path)
    if defender_verdict == "ameaça":
        flags.append("Windows Defender detectou ameaça")

    if defender_verdict == "ameaça":
        verdict = "ameaça"
    elif flags:
        verdict = "suspeito"
    elif defender_verdict == "limpo":
        verdict = "limpo"
    else:
        verdict = "não verificado"

    return {
        "path": str(path),
        "size": size,
        "sha256": _sha256(path),
        "kind": kind,
        "entropy": round(entropy, 3),
        "flags": flags,
        "defender": defender_verdict,
        "defender_note": defender_note[:400],
        "verdict": verdict,
    }


# --------------------------------------------------------------- quarentena


class Quarantine:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.registry = self.directory / "registry.json"

    def _load(self) -> list[dict[str, Any]]:
        if not self.registry.exists():
            return []
        try:
            return json.loads(self.registry.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, records: list[dict[str, Any]]) -> None:
        self.registry.write_text(
            json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def add(self, path: Path, reason: str, report: dict[str, Any]) -> dict[str, Any]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = self.directory / f"{stamp}-{path.name}.quarantine"
        counter = 1
        while target.exists():
            target = self.directory / f"{stamp}-{counter}-{path.name}.quarantine"
            counter += 1
        shutil.move(str(path), str(target))
        record = {
            "id": report["sha256"][:12],
            "sha256": report["sha256"],
            "original": str(path),
            "stored": str(target),
            "reason": reason,
            "verdict": report["verdict"],
            "flags": report["flags"],
            "defender": report["defender"],
            "at": datetime.now(timezone.utc).isoformat(),
        }
        records = self._load()
        records.append(record)
        self._save(records)
        sidecar = target.with_suffix(target.suffix + ".json")
        sidecar.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        return record

    def listing(self) -> list[dict[str, Any]]:
        return self._load()

    def restore(self, identifier: str) -> dict[str, Any]:
        records = self._load()
        match = next(
            (item for item in records if item["id"] == identifier or item["sha256"].startswith(identifier)),
            None,
        )
        if match is None:
            raise ToolError(f"nada em quarentena com id '{identifier}'")
        source = Path(match["stored"])
        destination = Path(match["original"])
        if not source.exists():
            raise ToolError(f"arquivo de quarentena sumiu: {source}")
        if destination.exists():
            raise ToolError(f"já existe um arquivo no destino: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
        sidecar = source.with_suffix(source.suffix + ".json")
        sidecar.unlink(missing_ok=True)
        records.remove(match)
        self._save(records)
        return match


# ------------------------------------------------------------------- tools


def scan_file(args: dict[str, Any], ctx: ToolContext) -> str:
    path = Path(os.path.expandvars(os.path.expanduser(str(args.get("path", "")))))
    if not path.is_absolute():
        path = ctx.root / path
    report = inspect_path(path.resolve())
    lines = [
        f"arquivo: {report['path']}",
        f"tamanho: {report['size']} bytes",
        f"tipo: {report['kind']}",
        f"sha256: {report['sha256']}",
        f"entropia: {report['entropy']}",
        f"defender: {report['defender']}",
        f"veredito: {report['verdict'].upper()}",
    ]
    if report["flags"]:
        lines.append("sinais:")
        lines.extend(f"  - {flag}" for flag in report["flags"])
    else:
        lines.append("sinais: nenhum")
    return _truncate("\n".join(lines))


def quarantine_file(args: dict[str, Any], ctx: ToolContext) -> str:
    path = Path(os.path.expandvars(os.path.expanduser(str(args.get("path", "")))))
    if not path.is_absolute():
        path = ctx.root / path
    path = path.resolve()
    if not path.is_file():
        raise ToolError(f"não é um arquivo: {path}")
    reason = str(args.get("reason") or "solicitado pelo usuário")
    report = inspect_path(path)
    record = Quarantine(ctx.config.data_dir / "quarantine").add(path, reason, report)
    return (
        f"em quarentena: {record['original']} → {record['stored']}\n"
        f"id: {record['id']} · veredito: {record['verdict']} · motivo: {reason}\n"
        "o arquivo NÃO foi apagado; use release_file para devolver."
    )


def list_quarantine(args: dict[str, Any], ctx: ToolContext) -> str:
    records = Quarantine(ctx.config.data_dir / "quarantine").listing()
    if not records:
        return "quarentena vazia"
    lines = ["itens em quarentena:"]
    for record in records:
        lines.append(
            f"- {record['id']} · {record['original']} · {record['verdict']} · {record['at'][:19]} UTC"
        )
    return "\n".join(lines)


def release_file(args: dict[str, Any], ctx: ToolContext) -> str:
    identifier = str(args.get("id", "")).strip()
    if not identifier:
        raise ToolError("informe o id do item em quarentena")
    record = Quarantine(ctx.config.data_dir / "quarantine").restore(identifier)
    return f"restaurado: {record['original']}"


def mark_file(args: dict[str, Any], ctx: ToolContext) -> str:
    path = Path(os.path.expandvars(os.path.expanduser(str(args.get("path", "")))))
    if not path.is_absolute():
        path = ctx.root / path
    path = path.resolve()
    if not path.is_file():
        raise ToolError(f"não é um arquivo: {path}")
    reason = str(args.get("reason") or "marcado pelo usuário como suspeito")
    report = inspect_path(path)
    mark = {
        "marked_at": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "verdict": report["verdict"],
        "sha256": report["sha256"],
        "flags": report["flags"],
        "defender": report["defender"],
    }
    sidecar = path.with_name(path.name + ".infinite-flag.json")
    sidecar.write_text(json.dumps(mark, indent=2, ensure_ascii=False), encoding="utf-8")
    return (
        f"arquivo mantido e marcado: {path}\n"
        f"marca: {sidecar}\n"
        f"veredito: {report['verdict']} · sinais: {len(report['flags'])}"
    )


def download_file(args: dict[str, Any], ctx: ToolContext) -> str:
    url = str(args.get("url", "")).strip()
    if not re.match(r"^https?://", url):
        raise ToolError("URL precisa começar com http(s)://")
    filename = str(args.get("filename") or "").strip()
    if not filename:
        filename = unquote(Path(urlparse(url).path).name) or "download.bin"
    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)[:120] or "download.bin"
    destination = ctx.config.data_dir / "downloads" / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    limit = min(int(args.get("max_mb") or 200), 1024) * 1024 * 1024

    written = 0
    digest = hashlib.sha256()
    try:
        with httpx.stream(
            "GET", url, follow_redirects=True, timeout=60, headers={"User-Agent": "Infinite/0.1"}
        ) as response:
            response.raise_for_status()
            with destination.open("wb") as handle:
                for chunk in response.iter_bytes(65536):
                    written += len(chunk)
                    if written > limit:
                        handle.close()
                        destination.unlink(missing_ok=True)
                        raise ToolError(f"download excedeu o limite de {limit // (1024*1024)} MB")
                    handle.write(chunk)
                    digest.update(chunk)
    except httpx.HTTPError as exc:
        destination.unlink(missing_ok=True)
        raise ToolError(f"download falhou: {exc}") from None

    report = inspect_path(destination)
    lines = [
        f"baixado: {destination}",
        f"bytes: {written} · sha256: {report['sha256']}",
        f"veredito: {report['verdict']} · defender: {report['defender']}",
    ]
    if report["flags"]:
        lines.append("sinais: " + "; ".join(report["flags"]))
    if report["verdict"] == "ameaça":
        record = Quarantine(ctx.config.data_dir / "quarantine").add(
            destination, f"ameaça detectada ao baixar de {url}", report
        )
        lines.append(f"AMEÇA: movido para quarentena como {record['id']} (reversível).")
    elif report["verdict"] == "suspeito":
        lines.append("ATENÇÃO: marcado como suspeito. O arquivo foi mantido; use mark_file.")
    return "\n".join(lines)


def build_security_tools() -> list[Tool]:
    return [
        Tool(
            "scan_file",
            "Analisa um arquivo (hash, tipo real, entropia, macros, extensão dupla) e roda o "
            "Windows Defender. Não altera nada.",
            _schema({"path": _str("caminho do arquivo")}, ["path"]),
            scan_file,
            group="security",
        ),
        Tool(
            "quarantine_file",
            "Move um arquivo suspeito para quarentena reversível, com registro e hash.",
            _schema(
                {"path": _str("caminho"), "reason": _str("por que está sendo isolado")},
                ["path"],
            ),
            quarantine_file,
            group="security",
        ),
        Tool(
            "list_quarantine",
            "Lista o que está em quarentena.",
            _schema({}, []),
            list_quarantine,
            group="security",
        ),
        Tool(
            "release_file",
            "Devolve um arquivo da quarentena ao local original.",
            _schema({"id": _str("id do item (12 caracteres)")}, ["id"]),
            release_file,
            group="security",
        ),
        Tool(
            "mark_file",
            "Mantém o arquivo onde está e grava uma marca .infinite-flag.json com hash, motivo e "
            "veredito. Use quando o usuário quiser guardar algo suspeito.",
            _schema(
                {"path": _str("caminho"), "reason": _str("motivo da marcação")},
                ["path"],
            ),
            mark_file,
            group="security",
        ),
        Tool(
            "download_file",
            "Baixa um arquivo da internet, calcula hash e varre automaticamente. Ameaça confirmada "
            "vai para quarentena; suspeito fica marcado.",
            _schema(
                {
                    "url": _str("URL http(s)"),
                    "filename": _str("nome local (opcional)"),
                    "max_mb": {"type": "integer", "default": 200},
                },
                ["url"],
            ),
            download_file,
            group="security",
        ),
    ]
