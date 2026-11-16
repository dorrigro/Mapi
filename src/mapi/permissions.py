"""Freio: política + broker de autorização + aprovadores.

Regra central: o modelo pode *pedir* qualquer coisa; quem decide é este módulo.
Nenhuma instrução de texto (system prompt, página web, e-mail) atravessa o
broker — só uma aprovação humana explícita, com escopo por ferramenta.
"""

from __future__ import annotations

import fnmatch
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

LEVEL_NAMES = {
    0: "leitura (automático)",
    1: "reversível (automático + aviso)",
    2: "consequente (pede autorização)",
    3: "destrutivo (autorização + código)",
}

# Caracteres que permitem encadear comandos. Sem isso, "git status; rm -rf /"
# passaria na allowlist "git *".
_SHELL_METACHARS = (";", "&&", "||", "|", ">", "<", "`", "$(", "&")


class Denied(Exception):
    """Ação bloqueada pela política ou recusada pelo usuário."""


@dataclass
class Evaluation:
    level: int
    allowed: bool
    reason: str = ""


def _expand_path(value: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(str(value)))
    try:
        return Path(expanded).resolve()
    except OSError:
        return Path(expanded).absolute()


def _inside(path: Path, base: Path) -> bool:
    return path == base or base in path.parents


class Policy:
    def __init__(self, raw: dict[str, Any]):
        self.raw = raw or {}
        defaults = self.raw.get("defaults", {})
        self.tools: dict[str, dict] = self.raw.get("tools", {})
        self.unknown_behaviour = defaults.get("unknown_tool", "deny")
        self.unknown_level = int(defaults.get("unknown_tool_level", 3))

    def describe(self, name: str) -> str:
        rule = self.tools.get(name)
        if not rule:
            return "sem regra (negado)"
        return LEVEL_NAMES.get(int(rule.get("level", 0)), "desconhecido")

    def evaluate(self, name: str, args: dict[str, Any]) -> Evaluation:
        rule = self.tools.get(name)
        if rule is None:
            if self.unknown_behaviour == "deny":
                return Evaluation(self.unknown_level, False, "ferramenta sem regra na política")
            return Evaluation(0, True, "ferramenta desconhecida liberada por configuração")

        level = int(rule.get("level", 0))

        path_arg = args.get("path")
        if path_arg and ("paths_allow" in rule or "paths_deny" in rule):
            target = _expand_path(str(path_arg))
            for denied in rule.get("paths_deny", []):
                if _inside(target, _expand_path(denied)):
                    return Evaluation(level, False, f"caminho protegido: {denied}")
            allow = rule.get("paths_allow")
            if allow and not any(_inside(target, _expand_path(a)) for a in allow):
                return Evaluation(level, False, f"caminho fora do escopo: {target}")

        field = rule.get("field")
        if field:
            value = str(args.get(field, "") or "").lower()
            for pattern in rule.get("deny", []):
                if fnmatch.fnmatch(value, pattern.lower()):
                    return Evaluation(level, False, f"comando proibido pela regra: {pattern}")
            if field == "command":
                for meta in _SHELL_METACHARS:
                    if meta in value:
                        return Evaluation(
                            level, False, f"encadeamento de comandos não permitido ({meta!r})"
                        )
            allow = rule.get("allow")
            if allow and not any(fnmatch.fnmatch(value, p.lower()) for p in allow):
                return Evaluation(level, False, "comando fora da allowlist")

        return Evaluation(level, True)


# --------------------------------------------------------------- aprovadores


class ConsoleApprover:
    """Pergunta no terminal. Nível 3 exige digitar um código curto."""

    def ask(self, tool: str, args: dict[str, Any], level: int) -> bool:
        print()
        print(f"  ┌─ AUTORIZAÇÃO NECESSÁRIA ({LEVEL_NAMES.get(level, level)})")
        print(f"  │ ferramenta: {tool}")
        items = sorted(args.items(), key=lambda item: 0 if item[0] == "purpose" else 1)
        for key, value in items:
            text = str(value)
            if len(text) > 300:
                text = text[:300] + "…"
            print(f"  │ {key}: {text}")
        print("  └─")
        if level >= 3:
            code = secrets.token_hex(3).upper()
            try:
                typed = input(f"  Digite {code} para confirmar (Enter cancela): ").strip().upper()
            except (EOFError, KeyboardInterrupt):
                return False
            return typed == code
        try:
            answer = input("  Autorizar? [s/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return answer in {"s", "sim", "y", "yes"}


class TelegramApprover:
    """Manda a solicitação para o seu celular com botões. Sem resposta = nega."""

    def __init__(self, token: str, chat_id: str, timeout: float = 180):
        self.token = token
        self.chat_id = chat_id
        self.timeout = timeout
        self.base = f"https://api.telegram.org/bot{token}"

    def _post(self, method: str, **payload: Any) -> dict:
        response = httpx.post(f"{self.base}/{method}", json=payload, timeout=30)
        response.raise_for_status()
        return response.json()

    def ask(self, tool: str, args: dict[str, Any], level: int) -> bool:
        request_id = secrets.token_hex(4)
        lines = [f"🔐 {tool} — nível {level}", ""]
        items = sorted(args.items(), key=lambda item: 0 if item[0] == "purpose" else 1)
        for key, value in items:
            text = str(value)
            if len(text) > 500:
                text = text[:500] + "…"
            lines.append(f"{key}: {text}")
        keyboard = {
            "inline_keyboard": [[
                {"text": "✅ Autorizar", "callback_data": f"ok:{request_id}"},
                {"text": "⛔ Negar", "callback_data": f"no:{request_id}"},
            ]]
        }
        self._post(
            "sendMessage",
            chat_id=self.chat_id,
            text="\n".join(lines),
            reply_markup=keyboard,
        )
        deadline = time.time() + self.timeout
        offset = 0
        while time.time() < deadline:
            poll = httpx.get(
                f"{self.base}/getUpdates",
                params={"offset": offset, "timeout": 20},
                timeout=30,
            )
            if poll.status_code != 200:
                time.sleep(2)
                continue
            for update in poll.json().get("result", []):
                offset = update["update_id"] + 1
                callback = update.get("callback_query", {})
                data = callback.get("data", "")
                if data.endswith(request_id):
                    decision = data.startswith("ok:")
                    self._post(
                        "answerCallbackQuery",
                        callback_query_id=callback.get("id"),
                        text="Autorizado" if decision else "Negado",
                    )
                    self._post(
                        "editMessageReplyMarkup",
                        chat_id=self.chat_id,
                        message_id=callback["message"]["message_id"],
                        reply_markup={"inline_keyboard": []},
                    )
                    return decision
        self._post("sendMessage", chat_id=self.chat_id, text="⏱️ Tempo esgotado — ação negada.")
        return False


class Broker:
    def __init__(self, policy: Policy, audit: Any, approver: Any):
        self.policy = policy
        self.audit = audit
        self.approver = approver

    def authorize(self, tool: str, args: dict[str, Any]) -> Evaluation:
        evaluation = self.policy.evaluate(tool, args)
        if not evaluation.allowed:
            self.audit.append(
                {"event": "tool_denied", "tool": tool, "args": args, "reason": evaluation.reason}
            )
            raise Denied(evaluation.reason)

        if evaluation.level <= 1:
            self.audit.append(
                {"event": "tool_auto", "tool": tool, "args": args, "level": evaluation.level}
            )
            return evaluation

        approved = self.approver.ask(tool, args, evaluation.level)
        self.audit.append(
            {
                "event": "tool_approved" if approved else "tool_rejected",
                "tool": tool,
                "args": args,
                "level": evaluation.level,
            }
        )
        if not approved:
            raise Denied("o usuário não autorizou esta ação")
        return evaluation
