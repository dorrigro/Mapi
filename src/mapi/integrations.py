"""Integrações com o que já está instalado na máquina.

Nada aqui usa chave de terceiros. O que precisa de credencial lê de variável
de ambiente (nunca do TOML, nunca do diário).

- navegadores, VS Code, Cursor, WhatsApp Desktop e outros apps: descoberta e abertura;
- e-mail: qualquer provedor IMAP/SMTP (Gmail, Outlook, Yahoo, iCloud, Proton Bridge…);
- WhatsApp: abre a conversa com o texto pronto — o envio é confirmado no app.

O raciocínio é sempre do modelo que roda dentro do Infinite (`engine.py`);
nenhum servidor de IA externo é consultado.
"""

from __future__ import annotations

import email
import imaplib
import json
import os
import re
import shutil
import smtplib
import subprocess
import time
import webbrowser
from email.message import EmailMessage
from email.policy import default as email_policy
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .tools import Tool, ToolContext, ToolError, _int, _schema, _str, _truncate

APP_CATALOG: dict[str, dict[str, Any]] = {
    "chrome": {
        "name": "Google Chrome",
        "kind": "browser",
        "cli": ["chrome"],
        "paths": [
            r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
            r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ],
    },
    "edge": {
        "name": "Microsoft Edge",
        "kind": "browser",
        "cli": ["msedge"],
        "paths": [
            r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
            r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
        ],
    },
    "firefox": {
        "name": "Mozilla Firefox",
        "kind": "browser",
        "cli": ["firefox"],
        "paths": [r"%PROGRAMFILES%\Mozilla Firefox\firefox.exe"],
    },
    "brave": {
        "name": "Brave",
        "kind": "browser",
        "cli": ["brave"],
        "paths": [r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe"],
    },
    "opera": {
        "name": "Opera",
        "kind": "browser",
        "cli": ["opera"],
        "paths": [r"%LOCALAPPDATA%\Programs\Opera\opera.exe"],
    },
    "vivaldi": {
        "name": "Vivaldi",
        "kind": "browser",
        "cli": ["vivaldi"],
        "paths": [r"%LOCALAPPDATA%\Vivaldi\Application\vivaldi.exe"],
    },
    "vscode": {
        "name": "Visual Studio Code",
        "kind": "editor",
        "cli": ["code", "code.cmd"],
        "paths": [
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
            r"%PROGRAMFILES%\Microsoft VS Code\Code.exe",
        ],
    },
    "cursor": {
        "name": "Cursor",
        "kind": "editor",
        "cli": ["cursor", "cursor.cmd"],
        "paths": [
            r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe",
            r"%LOCALAPPDATA%\Programs\Cursor\Cursor.exe",
        ],
    },
    "windsurf": {
        "name": "Windsurf",
        "kind": "editor",
        "cli": ["windsurf"],
        "paths": [r"%LOCALAPPDATA%\Programs\Windsurf\Windsurf.exe"],
    },
    "whatsapp": {
        "name": "WhatsApp",
        "kind": "chat",
        "cli": ["WhatsApp.exe"],
        "paths": [r"%LOCALAPPDATA%\WhatsApp\WhatsApp.exe"],
    },
    "telegram": {
        "name": "Telegram Desktop",
        "kind": "chat",
        "cli": ["Telegram.exe"],
        "paths": [r"%APPDATA%\Telegram Desktop\Telegram.exe"],
    },
    "outlook": {
        "name": "Microsoft Outlook",
        "kind": "email",
        "cli": ["outlook"],
        "paths": [
            r"%PROGRAMFILES%\Microsoft Office\root\Office16\OUTLOOK.EXE",
            r"%PROGRAMFILES(X86)%\Microsoft Office\root\Office16\OUTLOOK.EXE",
        ],
    },
    "thunderbird": {
        "name": "Mozilla Thunderbird",
        "kind": "email",
        "cli": ["thunderbird"],
        "paths": [r"%PROGRAMFILES%\Mozilla Thunderbird\thunderbird.exe"],
    },
    "claude": {
        "name": "Claude Desktop",
        "kind": "ai",
        "cli": ["Claude.exe"],
        "paths": [r"%LOCALAPPDATA%\AnthropicClaude\Claude.exe"],
    },
    "chatgpt": {
        "name": "ChatGPT Desktop",
        "kind": "ai",
        "cli": ["ChatGPT.exe"],
        "paths": [r"%LOCALAPPDATA%\Programs\ChatGPT\ChatGPT.exe"],
    },
    "jan": {
        "name": "Jan",
        "kind": "ai",
        "cli": ["jan.exe"],
        "paths": [r"%LOCALAPPDATA%\Programs\Jan\jan.exe"],
    },
    "gpt4all": {
        "name": "GPT4All",
        "kind": "ai",
        "cli": ["GPT4All.exe"],
        "paths": [r"%LOCALAPPDATA%\Programs\GPT4All\GPT4All.exe"],
    },
    "msty": {
        "name": "Msty",
        "kind": "ai",
        "cli": ["Msty.exe"],
        "paths": [r"%LOCALAPPDATA%\Programs\Msty\Msty.exe"],
    },
}

EMAIL_PRESETS = {
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 587),
    "googlemail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 587),
    "outlook.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "hotmail.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "live.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "yahoo.com": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 587),
    "yahoo.com.br": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 587),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "me.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "proton.me": ("127.0.0.1", 1143, "127.0.0.1", 1025),
    "protonmail.com": ("127.0.0.1", 1143, "127.0.0.1", 1025),
}

_DETECT_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_ADDRESS = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")


# --------------------------------------------------------------- descoberta


def _resolve(app: dict[str, Any]) -> Path | None:
    for command in app.get("cli", []):
        found = shutil.which(command)
        if found:
            return Path(found)
    for raw in app.get("paths", []):
        candidate = Path(os.path.expandvars(raw))
        if candidate.is_file():
            return candidate
    return None


def detect(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _DETECT_CACHE["data"] is not None and now - _DETECT_CACHE["at"] < 30:
        return _DETECT_CACHE["data"]

    apps: dict[str, dict[str, Any]] = {}
    for app_id, spec in APP_CATALOG.items():
        executable = _resolve(spec)
        apps[app_id] = {
            "name": spec["name"],
            "kind": spec["kind"],
            "available": executable is not None,
            "path": str(executable) if executable else "",
        }
    data = {"apps": apps}
    _DETECT_CACHE.update({"at": now, "data": data})
    return data


def detect_integrations(args: dict[str, Any], ctx: ToolContext) -> str:
    data = detect(force=bool(args.get("refresh", False)))
    labels = {"browser": "navegadores", "editor": "editores", "chat": "mensagens", "email": "e-mail", "ai": "apps de IA"}
    lines = ["integrações detectadas:"]
    for kind, title in labels.items():
        items = [info["name"] for info in data["apps"].values() if info["kind"] == kind and info["available"]]
        lines.append(f"- {title}: {', '.join(items) if items else 'nenhum encontrado'}")
    address, _password, _hosts = _email_settings(ctx.config, required=False)
    lines.append(f"- e-mail: {address or 'não configurado'}")
    return "\n".join(lines)


# ------------------------------------------------------------------- apps


def _launch(executable: Path, extra: list[str]) -> None:
    command = [str(executable), *extra]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    try:
        if executable.suffix.lower() in {".cmd", ".bat"}:
            subprocess.Popen(
                subprocess.list2cmdline(command),
                shell=False,
                creationflags=flags,
                close_fds=True,
            )
        else:
            subprocess.Popen(command, creationflags=flags, close_fds=True)
    except OSError as exc:
        raise ToolError(f"não consegui abrir {executable.name}: {exc}") from None


def open_app(args: dict[str, Any], ctx: ToolContext) -> str:
    app_id = str(args.get("app", "")).strip().lower()
    spec = APP_CATALOG.get(app_id)
    if spec is None:
        raise ToolError(f"app desconhecido: {app_id}. Use detect_integrations para ver a lista.")
    executable = _resolve(spec)
    if executable is None:
        raise ToolError(f"{spec['name']} não encontrado nesta máquina")
    extra: list[str] = []
    target = str(args.get("target", "")).strip()
    if target:
        if spec["kind"] == "browser":
            if not re.match(r"^https?://", target):
                raise ToolError("target de navegador precisa ser http(s)://")
            extra = [target]
        elif spec["kind"] == "editor":
            candidate = Path(os.path.expandvars(os.path.expanduser(target)))
            if not candidate.exists():
                raise ToolError(f"caminho não existe: {candidate}")
            extra = [str(candidate)]
        else:
            raise ToolError("target só é aceito para navegador ou editor")
    _launch(executable, extra)
    return f"aberto: {spec['name']}" + (f" → {target}" if target else "")


def browser_open(args: dict[str, Any], ctx: ToolContext) -> str:
    url = str(args.get("url", "")).strip()
    if not re.match(r"^https?://", url):
        raise ToolError("URL precisa começar com http(s)://")
    app_id = str(args.get("browser", "")).strip().lower()
    if app_id:
        return open_app({"app": app_id, "target": url}, ctx)
    webbrowser.open(url, new=2)
    return f"aberto no navegador padrão: {url}"


def editor_open(args: dict[str, Any], ctx: ToolContext) -> str:
    target = str(args.get("path", "")).strip() or str(ctx.root)
    candidate = Path(os.path.expandvars(os.path.expanduser(target)))
    if not candidate.is_absolute():
        candidate = ctx.root / candidate
    if not candidate.exists():
        raise ToolError(f"caminho não existe: {candidate}")
    editor = str(args.get("editor", "auto")).strip().lower()
    if editor == "auto":
        data = detect()
        editor = next(
            (
                app_id
                for app_id in ("cursor", "vscode", "windsurf")
                if data["apps"].get(app_id, {}).get("available")
            ),
            "",
        )
    if editor not in {"cursor", "vscode", "windsurf"}:
        raise ToolError("editor precisa ser cursor, vscode, windsurf ou auto")
    return open_app({"app": editor, "target": str(candidate)}, ctx)


def editor_recent(args: dict[str, Any], ctx: ToolContext) -> str:
    limit = max(1, min(int(args.get("limit") or 10), 30))
    bases = [
        Path(os.path.expandvars(r"%APPDATA%\Cursor\User\workspaceStorage")),
        Path(os.path.expandvars(r"%APPDATA%\Code\User\workspaceStorage")),
    ]
    found: list[tuple[float, str]] = []
    for base in bases:
        if not base.is_dir():
            continue
        for entry in base.iterdir():
            workspace = entry / "workspace.json"
            if not workspace.is_file():
                continue
            try:
                data = json.loads(workspace.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            raw = data.get("folder") or data.get("workspace") or ""
            if not raw:
                continue
            from urllib.parse import unquote

            path = unquote(raw)
            if path.startswith("file:///"):
                path = path[8:]
            elif path.startswith("file://"):
                path = path[7:]
            if os.name == "nt" and re.match(r"^/[A-Za-z]:", path):
                path = path[1:]
            found.append((workspace.stat().st_mtime, path))
    found.sort(reverse=True)
    if not found:
        return "nenhum workspace recente encontrado"
    return "workspaces recentes:\n" + "\n".join(f"- {path}" for _stamp, path in found[:limit])


# ------------------------------------------------------------------ e-mail


def _email_settings(cfg, required: bool = True) -> tuple[str, str, dict[str, Any]]:
    section = cfg.email or {}
    address = str(section.get("address") or os.environ.get("INFINITE_EMAIL", "")).strip()
    password_env = str(section.get("password_env", "INFINITE_EMAIL_PASSWORD"))
    password = os.environ.get(password_env, "")
    domain = address.split("@")[-1].lower() if "@" in address else ""
    preset = EMAIL_PRESETS.get(domain, ("", 993, "", 587))
    settings = {
        "imap_host": str(section.get("imap_host") or preset[0]),
        "imap_port": int(section.get("imap_port") or preset[1]),
        "smtp_host": str(section.get("smtp_host") or preset[2]),
        "smtp_port": int(section.get("smtp_port") or preset[3]),
        "password_env": password_env,
    }
    if required:
        if not address or not _ADDRESS.match(address):
            raise ToolError("e-mail não configurado: preencha [email].address no config/mapi.toml")
        if not password:
            raise ToolError(f"defina a senha de app na variável {password_env}")
        if not settings["imap_host"] or not settings["smtp_host"]:
            raise ToolError(
                "provedor sem preset: informe [email].imap_host e [email].smtp_host no config"
            )
    return address, password, settings


def _decode(raw: bytes) -> tuple[str, str, str, str]:
    message = email.message_from_bytes(raw, policy=email_policy)
    subject = str(message.get("subject", ""))[:200]
    sender = str(message.get("from", ""))[:200]
    date = str(message.get("date", ""))[:80]
    body = ""
    try:
        if message.is_multipart():
            for part in message.walk():
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    body = str(part.get_content())
                    break
        else:
            body = str(message.get_content())
    except Exception:  # noqa: BLE001 — MIME quebrado não derruba a leitura
        body = ""
    body = re.sub(r"\s+", " ", body).strip()
    return subject, sender, date, body[:400]


def _imap(cfg, mailbox: str = "INBOX"):
    address, password, settings = _email_settings(cfg)
    client = imaplib.IMAP4_SSL(settings["imap_host"], settings["imap_port"], timeout=30)
    client.login(address, password)
    client.select(mailbox or "INBOX", readonly=True)
    return client


def read_email(args: dict[str, Any], ctx: ToolContext) -> str:
    limit = max(1, min(int(args.get("limit") or 5), 20))
    unread_only = bool(args.get("unread_only", False))
    client = _imap(ctx.config, str(args.get("mailbox") or "INBOX"))
    try:
        typ, data = client.search(None, "UNSEEN" if unread_only else "ALL")
        if typ != "OK":
            return "não consegui listar a caixa"
        ids = data[0].split()[-limit:]
        lines = [f"{len(ids)} mensagem(ns) em {args.get('mailbox') or 'INBOX'}:"]
        for uid in reversed(ids):
            typ, payload = client.fetch(uid, "(BODY.PEEK[])")
            if typ != "OK" or not payload or not isinstance(payload[0], tuple):
                continue
            subject, sender, date, body = _decode(payload[0][1])
            lines.append(f"- {date} · {sender}\n  assunto: {subject}\n  {body[:220]}")
        return _truncate("\n".join(lines))
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass


def search_email(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query", "")).strip()
    if not query or len(query) > 200:
        raise ToolError("query vazia ou longa demais")
    if any(char in query for char in '"\r\n'):
        raise ToolError("query não pode conter aspas ou quebras de linha")
    limit = max(1, min(int(args.get("limit") or 5), 20))
    client = _imap(ctx.config, str(args.get("mailbox") or "INBOX"))
    try:
        typ, data = client.search(None, f'TEXT "{query}"')
        if typ != "OK":
            return "busca não retornou nada"
        ids = data[0].split()[-limit:]
        lines = [f"resultados para '{query}':"]
        for uid in reversed(ids):
            typ, payload = client.fetch(uid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])")
            if typ != "OK" or not payload or not isinstance(payload[0], tuple):
                continue
            subject, sender, date, _body = _decode(payload[0][1])
            lines.append(f"- {date} · {sender} · {subject}")
        return _truncate("\n".join(lines))
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass


def _valid_addresses(raw: str) -> list[str]:
    items = [item.strip() for item in re.split(r"[,;]", raw) if item.strip()]
    if not items or any(not _ADDRESS.match(item) for item in items):
        raise ToolError("endereço de e-mail inválido")
    return items


def send_email(args: dict[str, Any], ctx: ToolContext) -> str:
    to = _valid_addresses(str(args.get("to", "")))
    cc = _valid_addresses(str(args.get("cc", ""))) if args.get("cc") else []
    subject = str(args.get("subject", "")).strip()
    body = str(args.get("body", ""))
    if not subject or not body:
        raise ToolError("assunto e corpo são obrigatórios")
    if len(body) > 100_000:
        raise ToolError("corpo grande demais")
    address, password, settings = _email_settings(ctx.config)

    message = EmailMessage()
    message["From"] = address
    message["To"] = ", ".join(to)
    if cc:
        message["Cc"] = ", ".join(cc)
    message["Subject"] = subject
    message.set_content(body)

    try:
        if settings["smtp_port"] == 465:
            with smtplib.SMTP_SSL(settings["smtp_host"], settings["smtp_port"], timeout=40) as smtp:
                smtp.login(address, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(settings["smtp_host"], settings["smtp_port"], timeout=40) as smtp:
                smtp.starttls()
                smtp.login(address, password)
                smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        raise ToolError(f"falha ao enviar: {exc}") from None
    return f"e-mail enviado para {', '.join(to)}"


# ---------------------------------------------------------------- WhatsApp


def whatsapp_send(args: dict[str, Any], ctx: ToolContext) -> str:
    text = str(args.get("text", "")).strip()
    if not text:
        raise ToolError("texto vazio")
    phone = re.sub(r"\D", "", str(args.get("phone", "")))
    if phone and not (10 <= len(phone) <= 15):
        raise ToolError("telefone precisa ter DDI+DDD+número (só dígitos)")
    base = "whatsapp://send?" + (f"phone={phone}&" if phone else "") + f"text={quote(text)}"
    try:
        if os.name == "nt":
            os.startfile(base)  # type: ignore[attr-defined]
        else:
            webbrowser.open(base)
    except OSError:
        webbrowser.open(f"https://wa.me/{phone}?text={quote(text)}" if phone else "https://web.whatsapp.com")
    return (
        "WhatsApp aberto com a mensagem pronta. "
        "Confirme o envio no aplicativo — o Infinite não envia sozinho."
    )


def build_integration_tools() -> list[Tool]:
    return [
        Tool(
            "detect_integrations",
            "Lista navegadores, editores (VS Code/Cursor), WhatsApp, clientes de e-mail e outros "
            "apps instalados que o Infinite consegue abrir.",
            _schema({"refresh": {"type": "boolean", "default": False}}, []),
            detect_integrations,
            group="integrations",
        ),
        Tool(
            "open_app",
            "Abre um app detectado. Para navegador, aceita uma URL; para editor, um arquivo/pasta.",
            _schema({"app": _str("id do app, ex.: chrome, vscode, cursor, whatsapp"), "target": _str("URL ou caminho (opcional)")}, ["app"]),
            open_app,
            group="integrations",
        ),
        Tool(
            "browser_open",
            "Abre uma URL no navegador escolhido ou no padrão.",
            _schema({"url": _str("URL http(s)"), "browser": _str("id opcional: chrome, edge, firefox…")}, ["url"]),
            browser_open,
            group="integrations",
        ),
        Tool(
            "editor_open",
            "Abre uma pasta ou arquivo no VS Code, Cursor ou Windsurf.",
            _schema({"path": _str("caminho"), "editor": _str("auto | cursor | vscode | windsurf")}, ["path"]),
            editor_open,
            group="integrations",
        ),
        Tool(
            "editor_recent",
            "Lista os workspaces abertos recentemente no VS Code e no Cursor.",
            _schema({"limit": _int("quantidade", 10)}, []),
            editor_recent,
            group="integrations",
        ),
        Tool(
            "read_email",
            "Lê as mensagens mais recentes de qualquer provedor IMAP configurado.",
            _schema(
                {"limit": _int("quantidade", 5), "unread_only": {"type": "boolean", "default": False}, "mailbox": _str("caixa (padrão INBOX)")},
                [],
            ),
            read_email,
            group="integrations",
        ),
        Tool(
            "search_email",
            "Busca mensagens por texto no servidor IMAP.",
            _schema({"query": _str("texto a buscar"), "limit": _int("quantidade", 5)}, ["query"]),
            search_email,
            group="integrations",
        ),
        Tool(
            "send_email",
            "Envia e-mail pelo SMTP configurado. Requer aprovação e senha de app no ambiente.",
            _schema(
                {"to": _str("destinatários, separados por vírgula"), "subject": _str("assunto"), "body": _str("corpo"), "cc": _str("cópia (opcional)")},
                ["to", "subject", "body"],
            ),
            send_email,
            group="integrations",
        ),
        Tool(
            "whatsapp_send",
            "Abre o WhatsApp com a mensagem pronta (o envio é confirmado no app).",
            _schema({"phone": _str("DDI+DDD+número, só dígitos"), "text": _str("mensagem")}, ["text"]),
            whatsapp_send,
            group="integrations",
        ),
    ]
