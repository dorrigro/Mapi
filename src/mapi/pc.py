"""Controle do PC: janelas, teclado, área de transferência, captura e status.

Nada aqui é sandbox. As ferramentas que injetam texto ou cliques são nível 2
(aprovação explícita) porque podem falar com qualquer aplicativo aberto,
inclusive um banco ou um chat. As de leitura também são nível 2 quando podem
expor segredos (área de transferência e tela).
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .tools import ToolContext, ToolError, Tool, _bool, _int, _schema, _str, powershell_exe

_WINDOWS_ONLY = "esta ferramenta só funciona no Windows"


def _ps(script: str, timeout: float = 40, env: dict[str, str] | None = None) -> str:
    if os.name != "nt":
        raise ToolError(_WINDOWS_ONLY)
    full_env = {**os.environ, **(env or {})}
    try:
        result = subprocess.run(
            [powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=full_env,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"o PowerShell excedeu {timeout:.0f}s") from None
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip()
        raise ToolError(f"PowerShell falhou: {message[:600]}")
    return result.stdout.strip()


def _ps_prefix() -> str:
    return "[Console]::OutputEncoding=[Text.Encoding]::UTF8\n$ErrorActionPreference='Stop'\n"


def _capture_dir(ctx: ToolContext) -> Path:
    path = ctx.config.data_dir / "capturas"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _slug(text: str) -> str:
    clean = "".join(ch if ch.isalnum() or ch in " -_" else "" for ch in text).strip()
    return (clean or "captura").replace(" ", "-")[:60]


# ------------------------------------------------------------------ status


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _ram() -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    status = _MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullTotalPhys), int(status.ullAvailPhys)


def _uptime_seconds() -> int | None:
    if os.name != "nt":
        return None
    try:
        return int(ctypes.windll.kernel32.GetTickCount64() // 1000)
    except Exception:  # noqa: BLE001
        return None


def _battery() -> str:
    try:
        import psutil  # type: ignore

        info = psutil.sensors_battery()
        if info is None:
            return "bateria: não detectada"
        plug = "conectada" if info.power_plugged else "desconectada"
        return f"bateria: {info.percent:.0f}% ({plug})"
    except Exception:  # noqa: BLE001
        return "bateria: psutil não instalado"


def system_status(args: dict[str, Any], ctx: ToolContext) -> str:
    total, available = (0, 0)
    memory = _ram()
    if memory:
        total, available = memory
    disk = shutil.disk_usage(str(Path.home().anchor or "C:\\"))
    lines = [
        f"PC: {os.environ.get('COMPUTERNAME', 'local')} · {os.name}",
        f"Python: {os.sys.version.split()[0]}",
        f"RAM: {total / 1024**3:.1f} GB total · {available / 1024**3:.1f} GB livre",
        f"disco {Path.home().anchor}: {disk.free / 1024**3:.1f} GB livres de {disk.total / 1024**3:.1f} GB",
        _battery(),
    ]
    uptime = _uptime_seconds()
    if uptime is not None:
        hours, remainder = divmod(uptime, 3600)
        minutes = remainder // 60
        lines.append(f"ligado há: {hours}h {minutes:02d}min")
    try:
        import psutil  # type: ignore

        lines.append(f"CPU: {psutil.cpu_percent(interval=0.3):.0f}% · {psutil.cpu_count()} núcleos")
    except Exception:  # noqa: BLE001
        lines.append(f"CPU: {os.cpu_count()} núcleos")
    return "\n".join(lines)


# ------------------------------------------------------------------ janelas


def window_list(args: dict[str, Any], ctx: ToolContext) -> str:
    script = (
        _ps_prefix()
        + "Get-Process | Where-Object { $_.MainWindowTitle } | "
        "Select-Object Id,ProcessName,MainWindowTitle | ConvertTo-Json -Compress"
    )
    raw = _ps(script, timeout=30)
    if not raw:
        return "nenhuma janela com título encontrada"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:4000]
    if isinstance(data, dict):
        data = [data]
    limit = min(int(args.get("limit") or 40), 100)
    lines = []
    for item in data[:limit]:
        title = str(item.get("MainWindowTitle") or "").strip()
        if not title:
            continue
        lines.append(f"{item.get('Id')} · {item.get('ProcessName')} · {title}")
    return "\n".join(lines) or "nenhuma janela com título encontrada"


def window_focus(args: dict[str, Any], ctx: ToolContext) -> str:
    title = str(args.get("title", "")).strip()
    if not title:
        raise ToolError("informe parte do título da janela")
    script = (
        _ps_prefix()
        + "$ws = New-Object -ComObject WScript.Shell\n"
        + "if ($ws.AppActivate($env:INFINITE_WINDOW)) { 'ok' } else { 'nao-encontrada' }\n"
    )
    output = _ps(script, timeout=20, env={"INFINITE_WINDOW": title})
    if "nao-encontrada" in output:
        raise ToolError(f"nenhuma janela com título contendo '{title}'")
    return f"janela em foco: {title}"


# ------------------------------------------------------------------ teclado


def type_text(args: dict[str, Any], ctx: ToolContext) -> str:
    text = str(args.get("text", ""))
    if not text:
        raise ToolError("texto vazio")
    if len(text) > 20_000:
        raise ToolError("texto grande demais (limite 20.000 caracteres)")
    window = str(args.get("window", "")).strip()
    handle = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, encoding="utf-8", dir=str(ctx.config.data_dir)
    )
    try:
        handle.write(text)
        handle.close()
        script = (
            _ps_prefix()
            + "$text = [IO.File]::ReadAllText($env:INFINITE_TEXT_FILE, [Text.Encoding]::UTF8)\n"
            + "if ($env:INFINITE_WINDOW) {\n"
            + "  $ws = New-Object -ComObject WScript.Shell\n"
            + "  if (-not $ws.AppActivate($env:INFINITE_WINDOW)) { throw 'janela não encontrada' }\n"
            + "  Start-Sleep -Milliseconds 300\n"
            + "}\n"
            + "$old = Get-Clipboard -Raw -ErrorAction SilentlyContinue\n"
            + "Set-Clipboard -Value $text\n"
            + "Start-Sleep -Milliseconds 150\n"
            + "Add-Type -AssemblyName System.Windows.Forms\n"
            + "[System.Windows.Forms.SendKeys]::SendWait('^v')\n"
            + "Start-Sleep -Milliseconds 350\n"
            + "if ($null -ne $old) { Set-Clipboard -Value $old }\n"
            + "'ok'\n"
        )
        _ps(script, timeout=30, env={"INFINITE_TEXT_FILE": handle.name, "INFINITE_WINDOW": window})
    finally:
        Path(handle.name).unlink(missing_ok=True)
    where = f" em '{window}'" if window else " na janela em foco"
    return f"{len(text)} caracteres digitados{where} (via colagem; confira o campo antes de enviar)"


def press_keys(args: dict[str, Any], ctx: ToolContext) -> str:
    keys = str(args.get("keys", "")).strip()
    if not keys:
        raise ToolError("informe as teclas, ex.: '{ENTER}' ou '^s'")
    if len(keys) > 80:
        raise ToolError("sequência de teclas grande demais")
    script = (
        _ps_prefix()
        + "Add-Type -AssemblyName System.Windows.Forms\n"
        + "[System.Windows.Forms.SendKeys]::SendWait($env:INFINITE_KEYS)\n"
        + "'ok'\n"
    )
    _ps(script, timeout=20, env={"INFINITE_KEYS": keys})
    return f"teclas enviadas: {keys}"


# --------------------------------------------------------------- documentos


def document_write(args: dict[str, Any], ctx: ToolContext) -> str:
    """Cria/append texto em .txt/.md ou usa o Word via COM para .docx."""
    raw_path = str(args.get("path", "")).strip()
    text = str(args.get("text", ""))
    if not raw_path:
        raise ToolError("caminho vazio")
    if not text:
        raise ToolError("texto vazio")
    path = Path(os.path.expandvars(os.path.expanduser(raw_path)))
    if not path.is_absolute():
        path = ctx.root / path
    path = path.resolve()
    suffix = path.suffix.lower()
    path.parent.mkdir(parents=True, exist_ok=True)

    if suffix not in {".docx", ".doc"}:
        mode = str(args.get("mode", "overwrite"))
        if mode not in {"overwrite", "append"}:
            raise ToolError("mode deve ser overwrite ou append")
        with path.open("a" if mode == "append" else "w", encoding="utf-8") as handle:
            handle.write(text)
        return f"ok: {len(text)} caracteres em {path} ({mode})"

    if os.name != "nt":
        raise ToolError("Word via COM só funciona no Windows")
    handle = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, encoding="utf-8", dir=str(ctx.config.data_dir)
    )
    try:
        handle.write(text)
        handle.close()
        mode = str(args.get("mode", "overwrite"))
        if mode not in {"overwrite", "append"}:
            raise ToolError("mode deve ser overwrite ou append")
        script = (
            _ps_prefix()
            + "$text = [IO.File]::ReadAllText($env:INFINITE_TEXT_FILE, [Text.Encoding]::UTF8)\n"
            + "$word = New-Object -ComObject Word.Application\n"
            + "$word.Visible = $false\n"
            + "$word.DisplayAlerts = 0\n"
            + "try {\n"
            + "  if ($env:INFINITE_MODE -eq 'append' -and (Test-Path $env:INFINITE_DOC)) {\n"
            + "    $doc = $word.Documents.Open($env:INFINITE_DOC)\n"
            + "    $doc.Content.InsertAfter(\"`r`n\" + $text)\n"
            + "  } else {\n"
            + "    $doc = $word.Documents.Add()\n"
            + "    $doc.Content.Text = $text\n"
            + "  }\n"
            + "  $doc.SaveAs2($env:INFINITE_DOC, 16)\n"
            + "  $doc.Close()\n"
            + "} finally {\n"
            + "  $word.Quit()\n"
            + "  [Runtime.InteropServices.Marshal]::ReleaseComObject($word) | Out-Null\n"
            + "}\n"
            + "'ok'\n"
        )
        _ps(
            script,
            timeout=60,
            env={
                "INFINITE_TEXT_FILE": handle.name,
                "INFINITE_DOC": str(path),
                "INFINITE_MODE": mode,
            },
        )
    finally:
        Path(handle.name).unlink(missing_ok=True)
    return f"documento Word salvo em {path} ({len(text)} caracteres)"


# ------------------------------------------------------------------- tela


def capture_screen(ctx: ToolContext, name: str = "") -> Path:
    directory = _capture_dir(ctx)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"{_slug(name) if name else 'tela'}-{stamp}.png"
    script = (
        _ps_prefix()
        + "Add-Type -AssemblyName System.Windows.Forms,System.Drawing\n"
        + "$bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen\n"
        + "$bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height\n"
        + "$g = [System.Drawing.Graphics]::FromImage($bmp)\n"
        + "$g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)\n"
        + f"$bmp.Save({json.dumps(str(path))}, [System.Drawing.Imaging.ImageFormat]::Png)\n"
        + "$g.Dispose(); $bmp.Dispose()\n"
        + "Write-Output 'ok'\n"
    )
    _ps(script, timeout=45)
    return path


def screenshot(args: dict[str, Any], ctx: ToolContext) -> str:
    path = capture_screen(ctx, str(args.get("name", "")))
    if not path.exists():
        raise ToolError("a captura não foi gravada")
    if bool(args.get("describe", False)):
        from .documents import analyze_image

        return f"captura salva em {path}\n\n{analyze_image(path.read_bytes())}"
    return f"captura salva em {path} ({path.stat().st_size // 1024} KB)"


# -------------------------------------------------------- área de transferência


def clipboard_read(args: dict[str, Any], ctx: ToolContext) -> str:
    script = _ps_prefix() + "Get-Clipboard -Raw -ErrorAction SilentlyContinue\n"
    text = _ps(script, timeout=20)
    if not text:
        return "(área de transferência vazia)"
    return text[:20_000] + ("\n… [truncado]" if len(text) > 20_000 else "")


def clipboard_write(args: dict[str, Any], ctx: ToolContext) -> str:
    text = str(args.get("text", ""))
    if len(text) > 100_000:
        raise ToolError("texto grande demais")
    handle = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, encoding="utf-8", dir=str(ctx.config.data_dir)
    )
    try:
        handle.write(text)
        handle.close()
        script = (
            _ps_prefix()
            + "[IO.File]::ReadAllText($env:INFINITE_TEXT_FILE, [Text.Encoding]::UTF8) | Set-Clipboard\n"
            + "'ok'\n"
        )
        _ps(script, timeout=20, env={"INFINITE_TEXT_FILE": handle.name})
    finally:
        Path(handle.name).unlink(missing_ok=True)
    return f"{len(text)} caracteres copiados para a área de transferência"


def lock_screen(args: dict[str, Any], ctx: ToolContext) -> str:
    if os.name != "nt":
        raise ToolError(_WINDOWS_ONLY)
    subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"], check=False)
    return "sessão bloqueada"


# ----------------------------------------------------------- foto e vídeo


def _photo_path(ctx: ToolContext, name: str = "") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return _capture_dir(ctx) / f"{_slug(name) if name else 'foto'}-{stamp}.jpg"


def capture_photo(args: dict[str, Any], ctx: ToolContext) -> str:
    source = str(args.get("source", "pc")).lower()
    describe = bool(args.get("describe", False))
    if source == "phone":
        if ctx.remote is None:
            raise ToolError("nenhum celular conectado a este servidor")
        image = ctx.remote.grab_frame()
        if not image:
            raise ToolError("o celular não enviou imagem (câmera negada ou fora do ar)")
    elif source == "pc":
        from .tools import _capture_pc

        image = _capture_pc()
    else:
        raise ToolError("source deve ser 'pc' ou 'phone'")
    path = _photo_path(ctx, str(args.get("name", "")))
    path.write_bytes(image)
    result = f"foto salva em {path} ({len(image) // 1024} KB)"
    if describe:
        from .documents import analyze_image

        result += "\n\n" + analyze_image(image)
    return result


def record_video(args: dict[str, Any], ctx: ToolContext) -> str:
    seconds = max(1, min(int(args.get("seconds") or 5), 60))
    source = str(args.get("source", "pc")).lower()
    if source == "phone":
        if ctx.remote is None or not hasattr(ctx.remote, "grab_video"):
            raise ToolError("nenhum celular conectado com suporte a vídeo")
        data = ctx.remote.grab_video(seconds)
        if not data:
            raise ToolError("o celular não enviou vídeo")
        suffix = ".webm"
    elif source == "pc":
        try:
            import cv2
        except ImportError:
            raise ToolError("opencv-python não instalado: pip install opencv-python") from None
        capture = cv2.VideoCapture(0)
        if not capture.isOpened():
            capture.release()
            raise ToolError("não consegui abrir a webcam do PC")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = _capture_dir(ctx) / f"video-{stamp}.mp4"
        writer = cv2.VideoWriter(
            str(path), cv2.VideoWriter_fourcc(*"mp4v"), 20.0, (640, 480)
        )
        started = time.monotonic()
        frames = 0
        try:
            while time.monotonic() - started < seconds:
                ok, frame = capture.read()
                if not ok:
                    break
                writer.write(frame)
                frames += 1
        finally:
            capture.release()
            writer.release()
        if frames == 0:
            path.unlink(missing_ok=True)
            raise ToolError("a webcam não devolveu vídeo")
        return f"vídeo salvo em {path} ({seconds}s, {frames} quadros)"
    else:
        raise ToolError("source deve ser 'pc' ou 'phone'")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = _capture_dir(ctx) / f"video-{stamp}{suffix}"
    path.write_bytes(data)
    return f"vídeo salvo em {path} ({len(data) // 1024} KB)"


# --------------------------------------------------------------- registro

# Registradas no Infinite. As demais (digitar por colagem, teclas, Word, foto, vídeo)
# continuam aqui para uso programático: `camera` já cobre a foto, `fs_write` o texto
# e `uia.py` preenche campos e aciona botões pelo UI Automation.
PC_TOOLS = {
    "system_status", "window_list", "window_focus", "screenshot", "clipboard_read", "clipboard_write", "lock_screen",
}


def build_pc_tools() -> list[Tool]:
    return [
        Tool(
            "system_status",
            "Mostra CPU, RAM, disco, bateria e tempo ligado do PC.",
            _schema({}, []),
            system_status,
            group="pc",
        ),
        Tool(
            "window_list",
            "Lista janelas abertas com PID, processo e título.",
            _schema({"limit": _int("quantidade", 40)}, []),
            window_list,
            group="pc",
        ),
        Tool(
            "window_focus",
            "Traz para frente a janela cujo título contém o texto informado.",
            _schema({"title": _str("parte do título da janela")}, ["title"]),
            window_focus,
            group="pc",
        ),
        Tool(
            "type_text",
            "Digita/cola texto na janela em foco ou na janela indicada (Word, Notepad, navegador). "
            "Use para preencher campos; confira antes de enviar.",
            _schema(
                {
                    "text": _str("texto a digitar"),
                    "window": _str("opcional: parte do título da janela de destino"),
                },
                ["text"],
            ),
            type_text,
            group="pc",
        ),
        Tool(
            "press_keys",
            "Envia teclas para a janela em foco, no formato SendKeys (ex.: '{ENTER}', '^s', '{TAB}').",
            _schema({"keys": _str("sequência SendKeys")}, ["keys"]),
            press_keys,
            group="pc",
        ),
        Tool(
            "document_write",
            "Cria ou acrescenta texto em .txt/.md ou em documento .docx via Microsoft Word.",
            _schema(
                {
                    "path": _str("caminho do documento"),
                    "text": _str("conteúdo"),
                    "mode": {"type": "string", "enum": ["overwrite", "append"], "default": "overwrite"},
                },
                ["path", "text"],
            ),
            document_write,
            group="pc",
        ),
        Tool(
            "screenshot",
            "Captura a tela inteira em PNG; opcionalmente analisa a imagem (cores, luz, nitidez).",
            _schema(
                {
                    "describe": _bool("analisar a imagem capturada", False),
                    "name": _str("nome do arquivo"),
                },
                [],
            ),
            screenshot,
            group="pc",
        ),
        Tool(
            "clipboard_read",
            "Lê a área de transferência. Pode conter segredos: trate como dado sensível.",
            _schema({}, []),
            clipboard_read,
            group="pc",
        ),
        Tool(
            "clipboard_write",
            "Copia um texto para a área de transferência.",
            _schema({"text": _str("texto")}, ["text"]),
            clipboard_write,
            group="pc",
        ),
        Tool(
            "capture_photo",
            "Tira uma foto da webcam do PC ou da câmera do celular e salva em data/capturas.",
            _schema(
                {
                    "source": {"type": "string", "enum": ["pc", "phone"], "default": "pc"},
                    "describe": _bool("analisar a foto", False),
                    "name": _str("nome do arquivo"),
                },
                [],
            ),
            capture_photo,
            group="media",
        ),
        Tool(
            "record_video",
            "Grava vídeo da webcam do PC ou do celular por N segundos (1 a 60) em data/capturas.",
            _schema(
                {
                    "seconds": _int("duração em segundos", 5),
                    "source": {"type": "string", "enum": ["pc", "phone"], "default": "pc"},
                },
                [],
            ),
            record_video,
            group="media",
        ),
        Tool(
            "lock_screen",
            "Bloqueia a sessão do Windows imediatamente.",
            _schema({}, []),
            lock_screen,
            group="pc",
        ),
    ]
