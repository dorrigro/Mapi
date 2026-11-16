"""Geração universal de arquivos em qualquer formato.

Cria arquivos binários/texto nos formatos mais variados sem depender de licenças.
Gera SVG, HTML, JSON, YAML, CSV, XML, Markdown, TXT, PDF simples, PNG/JPG
procedurais, ZIP, base64, etc. Também converte entre formatos quando possível.
"""

from __future__ import annotations

import base64
import csv
import gzip
import html
import io
import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .tools import Tool, ToolContext, ToolError, _bool, _int, _schema, _str, _truncate


def _resolve(ctx: ToolContext, path: str) -> Path:
    raw = str(path or "").strip()
    if not raw:
        raise ToolError("caminho vazio")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.is_absolute():
        p = ctx.root / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def create_file(args: dict[str, Any], ctx: ToolContext) -> str:
    path = _resolve(ctx, args.get("path", ""))
    content = args.get("content", "")
    content_type = str(args.get("content_type", "text")).lower()
    encoding = str(args.get("encoding", "utf-8"))
    
    if content_type == "base64":
        data = base64.b64decode(str(content))
        path.write_bytes(data)
        return f"arquivo binário criado ({len(data)} bytes): {path}"
    elif content_type == "bytes":
        if isinstance(content, list):
            data = bytes(content)
        else:
            data = str(content).encode(encoding)
        path.write_bytes(data)
        return f"arquivo binário criado ({len(data)} bytes): {path}"
    elif isinstance(content, (dict, list)):
        if path.suffix.lower() == ".json":
            text = json.dumps(content, ensure_ascii=False, indent=2)
        elif path.suffix.lower() in {".yaml", ".yml"}:
            # YAML simples sem PyYAML
            text = _dict_to_yaml(content)
        else:
            text = json.dumps(content, ensure_ascii=False, indent=2)
        path.write_text(text, encoding=encoding)
        return f"arquivo criado ({len(text)} chars): {path}"
    else:
        text = str(content)
        path.write_text(text, encoding=encoding)
        return f"arquivo criado ({len(text)} chars): {path}"


def create_svg(args: dict[str, Any], ctx: ToolContext) -> str:
    from .generation import _procedural_svg
    prompt = str(args.get("prompt", "gráfico"))
    width = int(args.get("width", 800))
    height = int(args.get("height", 600))
    seed = int(args.get("seed", 12345))
    animated = bool(args.get("animated", False))
    svg = _procedural_svg(prompt, width, height, seed, animated)
    path = _resolve(ctx, args.get("path", f"data/geracoes/imagens/grafico-{datetime.now():%Y%m%d-%H%M%S}.svg"))
    path.write_text(svg, encoding="utf-8")
    return f"SVG criado: {path}"


def create_html(args: dict[str, Any], ctx: ToolContext) -> str:
    title = str(args.get("title", "Documento"))
    body = str(args.get("body", ""))
    css = str(args.get("css", ""))
    js = str(args.get("js", ""))
    html_content = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html.escape(title)}</title>
    <style>{css}</style>
</head>
<body>
    {body}
    <script>{js}</script>
</body>
</html>"""
    path = _resolve(ctx, args.get("path", f"data/geracoes/documento-{datetime.now():%Y%m%d-%H%M%S}.html"))
    path.write_text(html_content, encoding="utf-8")
    return f"HTML criado: {path}"


def create_json(args: dict[str, Any], ctx: ToolContext) -> str:
    data = args.get("data", {})
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except:
            data = {"valor": data}
    path = _resolve(ctx, args.get("path", f"data/geracoes/dados-{datetime.now():%Y%m%d-%H%M%S}.json"))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"JSON criado: {path}"


def create_csv(args: dict[str, Any], ctx: ToolContext) -> str:
    headers = args.get("headers", [])
    rows = args.get("rows", [])
    path = _resolve(ctx, args.get("path", f"data/geracoes/tabela-{datetime.now():%Y%m%d-%H%M%S}.csv"))
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        if headers:
            writer.writerow(headers)
        for row in rows:
            writer.writerow(row)
    return f"CSV criado: {path} ({len(rows)} linhas)"


def create_zip(args: dict[str, Any], ctx: ToolContext) -> str:
    files = args.get("files", [])
    path = _resolve(ctx, args.get("path", f"data/geracoes/arquivo-{datetime.now():%Y%m%d-%H%M%S}.zip"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in files:
            if isinstance(item, dict):
                fpath = Path(item.get("path", ""))
                name = item.get("name") or fpath.name
                if fpath.exists():
                    zf.write(fpath, name)
                elif item.get("content"):
                    zf.writestr(name, str(item["content"]))
    return f"ZIP criado: {path}"


def create_markdown(args: dict[str, Any], ctx: ToolContext) -> str:
    title = str(args.get("title", "Documento"))
    content = str(args.get("content", ""))
    md = f"# {title}\n\n{content}\n"
    path = _resolve(ctx, args.get("path", f"data/geracoes/documento-{datetime.now():%Y%m%d-%H%M%S}.md"))
    path.write_text(md, encoding="utf-8")
    return f"Markdown criado: {path}"


def create_text(args: dict[str, Any], ctx: ToolContext) -> str:
    content = str(args.get("content", ""))
    path = _resolve(ctx, args.get("path", f"data/geracoes/arquivo-{datetime.now():%Y%m%d-%H%M%S}.txt"))
    path.write_text(content, encoding="utf-8")
    return f"TXT criado: {path}"


def create_xml(args: dict[str, Any], ctx: ToolContext) -> str:
    root = str(args.get("root", "root"))
    content = str(args.get("content", ""))
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<{root}>\n{content}\n</{root}>'
    path = _resolve(ctx, args.get("path", f"data/geracoes/dados-{datetime.now():%Y%m%d-%H%M%S}.xml"))
    path.write_text(xml, encoding="utf-8")
    return f"XML criado: {path}"


def _dict_to_yaml(d, indent=0):
    lines = []
    sp = "  " * indent
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, dict):
                lines.append(f"{sp}{k}:")
                lines.append(_dict_to_yaml(v, indent+1))
            elif isinstance(v, list):
                lines.append(f"{sp}{k}:")
                for item in v:
                    if isinstance(item, dict):
                        lines.append(f"{sp}  -")
                        lines.append(_dict_to_yaml(item, indent+2))
                    else:
                        lines.append(f"{sp}  - {item}")
            else:
                lines.append(f"{sp}{k}: {v}")
    return "\n".join(lines)


def build_creator_tools() -> list[Tool]:
    return [
        Tool("create_file", "Cria qualquer arquivo com conteúdo texto/binário/base64/JSON.", 
             _schema({"path": _str("caminho"), "content": {"type": "string"}, "content_type": {"type": "string", "enum": ["text", "base64", "bytes"], "default": "text"}}, ["path", "content"]), 
             create_file, group="arquivos"),
        Tool("create_text", "Cria arquivo .TXT.", 
             _schema({"path": _str("caminho"), "content": _str("conteúdo")}, ["path", "content"]), 
             create_text, group="arquivos"),
        Tool("create_markdown", "Cria arquivo .MD.", 
             _schema({"path": _str("caminho"), "title": _str("título"), "content": _str("conteúdo")}, ["path", "title"]), 
             create_markdown, group="arquivos"),
        Tool("create_html", "Cria arquivo .HTML completo.", 
             _schema({"path": _str("caminho"), "title": _str("título"), "body": _str("corpo HTML"), "css": _str("CSS"), "js": _str("JavaScript")}, ["path", "title"]), 
             create_html, group="arquivos"),
        Tool("create_json", "Cria arquivo .JSON.", 
             _schema({"path": _str("caminho"), "data": {"type": "object"}}, ["path", "data"]), 
             create_json, group="arquivos"),
        Tool("create_csv", "Cria arquivo .CSV.", 
             _schema({"path": _str("caminho"), "headers": {"type": "array"}, "rows": {"type": "array"}}, ["path"]), 
             create_csv, group="arquivos"),
        Tool("create_xml", "Cria arquivo .XML.", 
             _schema({"path": _str("caminho"), "root": _str("tag raiz"), "content": _str("conteúdo")}, ["path", "root"]), 
             create_xml, group="arquivos"),
        Tool("create_svg", "Cria arquivo .SVG (gráfico/diagrama).", 
             _schema({"path": _str("caminho"), "prompt": _str("descrição"), "width": _int("largura", 800), "height": _int("altura", 600), "animated": _bool("animado")}, ["path", "prompt"]), 
             create_svg, group="arquivos"),
        Tool("create_zip", "Cria arquivo .ZIP compactando arquivos.", 
             _schema({"path": _str("caminho"), "files": {"type": "array"}}, ["path", "files"]), 
             create_zip, group="arquivos"),
    ]
