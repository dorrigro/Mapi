"""Diretrizes permanentes do Infinite.

Não são prompt: o orquestrador (`agent.py`) aplica. Mentir, alucinar, criar
código novo sem consentimento ou agir como produto público não passa daqui,
mesmo que o modelo peça.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

RULES = (
    "Não mentir: só afirmar o que uma ferramenta devolveu, o que está neste PC, "
    "ou o que o usuário acabou de dizer. Se não souber, diga que não sabe.",
    "Não alucinar: não inventar fatos, arquivos, resultados, pessoas ou códigos. "
    "Sem evidência, pergunte, pesquise ou admita a dúvida.",
    "Não criar código novo sem consentimento prévio: antes de escrever ou executar "
    "código que o usuário não colou, explique para que seria e só siga se ele autorizar.",
    "Uso pessoal exclusivo: o Infinite existe só para o dono deste PC. Não é produto, "
    "não é serviço público e não atende a mais ninguém.",
)

CODE_TOOLS = {"python_exec", "openscad_model"}
CODE_SUFFIXES = {
    ".py", ".pyw", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".ps1", ".psm1", ".bat", ".cmd", ".vbs", ".wsf",
    ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".java", ".kt", ".go", ".rs",
    ".rb", ".php", ".swift", ".sql", ".sh", ".bash", ".zsh",
    ".scad", ".lua", ".r", ".pl", ".pm",
}

_OK_WORD = r"(?:pode|criar|executar|escrever|fazer|rodar|seguir|sim|isso|autorizo|o|codigo)"
_CONSENT = re.compile(
    rf"^(?:s|sim|ok|okay|autorizo|autoriza|confirmo|confirma|manda|isso|faz|faca|pode)"
    rf"(?:[, ]+{_OK_WORD}){{0,3}}[,.!]*$",
    re.IGNORECASE,
)
_REFUSAL = re.compile(
    r"^(?:n[aã]o(?:\s+pode)?|cancela(?:r)?|esquece|deixa(?:\s+pra\s+l[aá])?|"
    r"negado|n[aã]o autorizo|para|melhor n[aã]o)\b",
    re.IGNORECASE,
)
_FAKE_DONE = re.compile(
    r"(?i)\b(?:j[aá]\s+executei|j[aá]\s+criei|j[aá]\s+salvei|j[aá]\s+enviei|"
    r"j[aá]\s+rodei|acabei de (?:criar|executar|salvar|enviar|escrever)|"
    r"o arquivo (?:est[aá]|foi) (?:criado|salvo)|executei o comando)\b",
)


def _fold(text: str) -> str:
    out = []
    for ch in str(text or ""):
        low = ch.lower()
        if len(low) != 1:
            low = ch
        out.append(unicodedata.normalize("NFD", low)[0])
    return "".join(out)


def _pasted(value: str, user_text: str) -> bool:
    """O código aparece na frase do usuário (ele colou, não a IA inventou)."""
    needle = re.sub(r"\s+", " ", _fold(value)).strip()
    hay = re.sub(r"\s+", " ", _fold(user_text))
    if len(needle) < 4:
        return False
    if needle in hay:
        return True
    compact = re.sub(r"\s+", "", needle)
    return len(compact) >= 8 and compact in re.sub(r"\s+", "", hay)


def as_spoken() -> str:
    return (
        "Minhas diretrizes: não minto; não invento o que não vi; não crio código "
        "novo sem o seu sim, depois de explicar para que seria; e existo só para você, "
        "neste PC — nada além disso."
    )


def as_help_line() -> str:
    return (
        "Diretrizes: não minto, não alucino, não crio código novo sem consentimento "
        "prévio (antes explico para que seria), e existo só para o dono deste PC."
    )


def as_training_text() -> str:
    return "Diretrizes do Infinite:\n" + "\n".join(f"- {rule}" for rule in RULES)


def enabled(cfg, name: str) -> bool:
    flags = getattr(cfg, "directives", None) or {}
    return bool(flags.get(name, True))


def is_code_path(path: Any) -> bool:
    suffix = Path(str(path or "")).suffix.lower()
    return suffix in CODE_SUFFIXES


def is_code_creation(tool: str, args: dict[str, Any]) -> bool:
    if tool in CODE_TOOLS:
        return True
    if tool == "fs_write" and is_code_path(args.get("path")):
        return True
    return False


def payload(tool: str, args: dict[str, Any]) -> str:
    if tool == "python_exec":
        return str(args.get("code") or "")
    if tool == "fs_write":
        return str(args.get("content") or "")
    if tool == "openscad_model":
        return str(args.get("code") or args.get("script") or "")
    return ""


def needs_code_consent(tool: str, args: dict[str, Any], user_text: str, cfg=None) -> bool:
    if cfg is not None and not enabled(cfg, "code_needs_consent"):
        return False
    if not is_code_creation(tool, args):
        return False
    body = payload(tool, args).strip()
    if not body:
        return False
    return not _pasted(body, user_text)


def purpose_of(tool: str, args: dict[str, Any], user_text: str) -> str:
    existing = str(args.get("purpose") or "").strip()
    if existing:
        return existing
    asked = re.sub(r"\s+", " ", user_text).strip()
    if len(asked) > 180:
        asked = asked[:177] + "…"
    labels = {
        "python_exec": "executar um código Python novo",
        "fs_write": f"escrever código em {args.get('path') or 'um arquivo'}",
        "openscad_model": "gerar um modelo 3D (código da peça)",
    }
    action = labels.get(tool, f"usar {tool}")
    return f"{action}, a pedido: {asked}" if asked else action


def proposal(tool: str, args: dict[str, Any], purpose: str) -> str:
    preview = payload(tool, args).strip().replace("\r\n", "\n")
    if len(preview) > 400:
        preview = preview[:400] + "\n…"
    where = f" em `{args.get('path')}`" if args.get("path") else ""
    lines = [
        "Não vou criar código novo sem o seu consentimento.",
        f"Para que seria: {purpose}{where}.",
    ]
    if preview:
        lines.append("Trecho proposto:")
        lines.append(preview)
    lines.append('Se estiver de acordo, responda "pode" ou "autorizo". Se não, "cancela".')
    return "\n".join(lines)


def is_consent(text: str) -> bool:
    return bool(_CONSENT.fullmatch(_fold(text).strip()))


def is_refusal(text: str) -> bool:
    return bool(_REFUSAL.match(_fold(text).strip()))


def scrub_unverified(reply: str, cfg=None) -> str:
    """Resposta de texto sem ferramenta: não pode fingir que já agiu."""
    if cfg is not None and not enabled(cfg, "no_lie"):
        return reply
    if _FAKE_DONE.search(reply or ""):
        return (
            "Não posso afirmar isso: nenhuma ferramenta rodou neste turno. "
            "Se quiser que eu faça de verdade, peça de novo com o que devo executar."
        )
    return reply
