"""Biblioteca de estúdio local, no mesmo papel da busca do app HeyGen.

Evidência pública (não é o binário do app):

* Voice Library: aba própria (jun 2026), busca por nome, My Voices vs
  biblioteca HeyGen, filtros língua/gênero/engine. Fonte:
  https://heygen.noticeable.news/publications/june-2026-enterprise-releases
  https://help.heygen.com/en/articles/9834925-how-to-get-started-with-voices
  API: GET /v3/voices?type=public|private&language=&gender=&engine=
  https://developers.heygen.com/reference/list-voices
* Avatares: GET /v3/avatars?ownership=public|private — grupo (personagem)
  + looks + default_voice_id. Quick Avatar: My Avatars vs Public Avatars.
  https://developers.heygen.com/docs/avatars
  https://help.heygen.com/en/articles/12903996-quick-avatar-video
* Templates: aba Brand Templates, filtro por uso (marketing, treino,
  social). Variáveis {{nome}}. GET /v3/templates.
  https://www.heygen.com/academy/templates
  https://help.heygen.com/en/articles/10344284-personalized-video-step-one-creating-a-template
* Áudio: GET /v3/audio/sounds — catálogo semântico de música e efeitos.
  https://developers.heygen.com/reference/search-audio-music-or-sound-effects
* Video Agent: até 20 arquivos para ancorar o vídeo (já coberto por
  file_search neste PC).

Aqui não há conta HeyGen nem clone de voz. Vozes = SAPI deste Windows +
a voz Infinite. Apresentadores = fichas locais (não gêmeo digital de
ninguém). Templates = JSON com {{variáveis}}. Áudio = arquivos neste PC.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from .documents import AUDIO_EXTENSIONS
from .search import Hit, _excerpt, _tokens, format_grounding, grounding_from_hits
from .tools import Tool, ToolContext, ToolError, _int, _schema, _str, _truncate
from .tts import list_voices

_FOLD = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüç", "aaaaaeeeeiiiiooooouuuuc")
_SLUG = re.compile(r"[^a-z0-9]+")
_VAR = re.compile(r"\{\{\s*([a-zA-Z_][\w]*)\s*\}\}")

BUILTIN_PRESENTERS = [
    {
        "name": "Narrador técnico",
        "slug": "narrador-tecnico",
        "gender": "male",
        "language": "Portuguese",
        "voice": "infinite",
        "description": "Apresentador calmo para explicações de produto e treino. Não é uma pessoa real.",
    },
    {
        "name": "Apresentadora clara",
        "slug": "apresentadora-clara",
        "gender": "female",
        "language": "Portuguese",
        "voice": "infinite",
        "description": "Apresentadora direta para anúncios curtos. Não é uma pessoa real.",
    },
]

BUILTIN_TEMPLATES = [
    {
        "name": "explicador",
        "category": "training",
        "script": "Olá. Em {{minutos}} minutos eu explico {{tema}} sem enrolar.",
    },
    {
        "name": "anúncio",
        "category": "announcements",
        "script": "{{empresa}} informa: {{mensagem}}. Valeu.",
    },
    {
        "name": "social",
        "category": "social",
        "script": "Três pontos sobre {{tema}}: {{ponto_um}}. {{ponto_dois}}. {{ponto_tres}}.",
    },
]


def _fold(text: str) -> str:
    return (text or "").lower().translate(_FOLD)


def _slug(name: str) -> str:
    folded = _fold(name)
    return _SLUG.sub("-", folded).strip("-")[:40] or "item"


def _match(blob: str, query: str) -> bool:
    query = _fold(query).strip()
    if not query:
        return True
    blob = _fold(blob)
    if query in blob:
        return True
    return all(_fold(token) in blob for token in _tokens(query))


def _dir(cfg: Any, name: str) -> Path:
    data = Path(getattr(cfg, "data_dir", "") or ".")
    path = data / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def search_voices(cfg: Any, query: str = "", *, language: str = "", gender: str = "", engine: str = "") -> list[Hit]:
    voice_cfg = dict(getattr(cfg, "voice", {}) or {}) if cfg is not None else {}
    hits: list[Hit] = []
    for item in list_voices(voice_cfg):
        if language and _fold(language) not in _fold(item.get("language") or ""):
            continue
        if gender and _fold(gender) not in _fold(item.get("gender") or ""):
            continue
        if engine and _fold(engine) not in _fold(item.get("engine") or ""):
            continue
        blob = " ".join(item.get(key) or "" for key in ("name", "id", "language", "gender", "engine", "type"))
        if not _match(blob, query):
            continue
        excerpt = (
            f"{item.get('language') or 'idioma ?'} · {item.get('engine') or '?'} · "
            f"{item.get('type') or ''} · {item.get('gender') or 'sem gênero no SAPI'}"
        )
        hits.append(
            Hit(
                kind="voice",
                title=str(item.get("name") or item.get("id") or "voz"),
                excerpt=excerpt,
                source=str(item.get("id") or ""),
            )
        )
    return hits


def _load_json_dir(directory: Path) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("name"):
            data["path"] = str(path)
            found.append(data)
    return found


def list_presenters(cfg: Any) -> list[dict[str, Any]]:
    saved = _load_json_dir(_dir(cfg, "apresentadores"))
    slugs = {str(item.get("slug") or _slug(item.get("name") or "")) for item in saved}
    extras = [dict(item) for item in BUILTIN_PRESENTERS if item["slug"] not in slugs]
    return extras + saved


def search_presenters(cfg: Any, query: str = "") -> list[Hit]:
    hits: list[Hit] = []
    for item in list_presenters(cfg):
        blob = " ".join(str(item.get(key) or "") for key in ("name", "slug", "description", "voice", "gender", "language"))
        if not _match(blob, query):
            continue
        hits.append(
            Hit(
                kind="avatar",
                title=str(item.get("name") or item.get("slug") or "apresentador"),
                excerpt=_excerpt(str(item.get("description") or blob), query, radius=160)
                or f"voz {item.get('voice') or 'infinite'}",
                source=str(item.get("path") or f"presenter:{item.get('slug')}"),
            )
        )
    return hits


def save_presenter(cfg: Any, *, name: str, description: str = "", voice: str = "infinite", gender: str = "", language: str = "Portuguese") -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise ToolError("nome do apresentador vazio")
    slug = _slug(name)
    payload = {
        "name": name,
        "slug": slug,
        "description": (description or "").strip()[:400],
        "voice": voice.strip() or "infinite",
        "gender": gender.strip(),
        "language": language.strip() or "Portuguese",
        "updated": date.today().isoformat(),
    }
    path = _dir(cfg, "apresentadores") / f"{slug}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    payload["path"] = str(path)
    return payload


def list_templates(cfg: Any) -> list[dict[str, Any]]:
    saved = _load_json_dir(_dir(cfg, "modelos_video"))
    names = {str(item.get("name") or "").lower() for item in saved}
    extras = [dict(item) for item in BUILTIN_TEMPLATES if item["name"] not in names]
    return extras + saved


def search_templates(cfg: Any, query: str = "", category: str = "") -> list[Hit]:
    hits: list[Hit] = []
    for item in list_templates(cfg):
        if category and _fold(category) not in _fold(str(item.get("category") or "")):
            continue
        script = str(item.get("script") or "")
        blob = f"{item.get('name')} {item.get('category')} {script}"
        if not _match(blob, query):
            continue
        variables = ", ".join(f"{{{{{name}}}}}" for name in _VAR.findall(script)) or "(sem variáveis)"
        hits.append(
            Hit(
                kind="template",
                title=str(item.get("name") or "template"),
                excerpt=f"{item.get('category') or 'geral'} · {variables} · {script[:160]}",
                source=str(item.get("path") or f"template:{item.get('name')}"),
            )
        )
    return hits


def save_template(cfg: Any, *, name: str, script: str, category: str = "other") -> dict[str, Any]:
    name = name.strip()
    script = script.strip()
    if not name or not script:
        raise ToolError("template precisa de name e script")
    payload = {
        "name": name,
        "category": category.strip() or "other",
        "script": script,
        "updated": date.today().isoformat(),
    }
    path = _dir(cfg, "modelos_video") / f"{_slug(name)}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    payload["path"] = str(path)
    return payload


def search_studio_audio(cfg: Any, query: str = "", limit: int = 8) -> list[Hit]:
    from .library import search_library

    hits = search_library(cfg, query or "wav", limit=limit, type_name="audio") if query else []
    if not query:
        from .library import library_roots, _iter_library_files, _kind_for

        extra: list[Hit] = []
        for root, path in _iter_library_files(library_roots(cfg)):
            if _kind_for(path, root) != "audio":
                continue
            extra.append(Hit(kind="audio", title=path.name, excerpt=path.name, source=str(path)))
            if len(extra) >= limit:
                break
        return extra
    return hits


def voice_search(args: dict[str, Any], ctx: ToolContext) -> str:
    hits = search_voices(
        ctx.config,
        str(args.get("query") or ""),
        language=str(args.get("language") or ""),
        gender=str(args.get("gender") or ""),
        engine=str(args.get("engine") or ""),
    )
    if not hits:
        return "Nenhuma voz neste PC combina. Instale pyttsx3 para listar as vozes SAPI. Não clono vozes."
    return format_grounding(
        str(args.get("query") or "vozes"),
        grounding_from_hits(hits, [str(args.get("query") or "vozes")]),
        note="Voice Library local (HeyGen GET /v3/voices). SAPI + Infinite. Sem clone, sem ElevenLabs.",
    )


def avatar_search(args: dict[str, Any], ctx: ToolContext) -> str:
    hits = search_presenters(ctx.config, str(args.get("query") or ""))
    if not hits:
        return "Nenhum apresentador. Salve um com avatar_save (ficha local, não é clone de pessoa)."
    return format_grounding(
        str(args.get("query") or "apresentadores"),
        grounding_from_hits(hits, [str(args.get("query") or "apresentadores")]),
        note="Avatares locais (HeyGen GET /v3/avatars). Fichas + voz padrão. Sem gêmeo digital de ninguém.",
    )


def avatar_save(args: dict[str, Any], ctx: ToolContext) -> str:
    saved = save_presenter(
        ctx.config,
        name=str(args.get("name") or ""),
        description=str(args.get("description") or ""),
        voice=str(args.get("voice") or "infinite"),
        gender=str(args.get("gender") or ""),
        language=str(args.get("language") or "Portuguese"),
    )
    return _truncate(
        f"apresentador salvo: {saved['name']} (@{saved['slug']})\n"
        f"voz padrão: {saved['voice']}\narquivo: {saved['path']}\n"
        "Não é clone de uma pessoa real."
    )


def template_search(args: dict[str, Any], ctx: ToolContext) -> str:
    hits = search_templates(ctx.config, str(args.get("query") or ""), str(args.get("category") or ""))
    if not hits:
        return "Nenhum template. Salve um com template_save (script com {{variavel}})."
    return format_grounding(
        str(args.get("query") or "templates"),
        grounding_from_hits(hits, [str(args.get("query") or "templates")]),
        note="Templates locais (HeyGen GET /v3/templates). Variáveis no estilo {{nome}}.",
    )


def template_save(args: dict[str, Any], ctx: ToolContext) -> str:
    saved = save_template(
        ctx.config,
        name=str(args.get("name") or ""),
        script=str(args.get("script") or ""),
        category=str(args.get("category") or "other"),
    )
    variables = ", ".join(_VAR.findall(saved["script"])) or "(nenhuma)"
    return _truncate(
        f"template salvo: {saved['name']} ({saved['category']})\n"
        f"variáveis: {variables}\narquivo: {saved['path']}"
    )


def audio_search(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query") or "").strip()
    hits = search_studio_audio(ctx.config, query, limit=int(args.get("max_results") or args.get("limit") or 8))
    if not hits:
        return "Nenhum áudio na biblioteca deste PC. Ponha .wav/.mp3 em data/biblioteca."
    return format_grounding(
        query or "áudios",
        grounding_from_hits(hits, [query] if query else ["audio"]),
        note="Catálogo de áudio local (HeyGen GET /v3/audio/sounds). Arquivos neste PC, sem stock da HeyGen.",
    )


def build_studio_tools() -> list[Tool]:
    return [
        Tool(
            "voice_search",
            "Busca vozes neste PC (papel da Voice Library do HeyGen): nome, língua, gênero, engine. Sem clone.",
            _schema(
                {
                    "query": _str("nome da voz"),
                    "language": _str("Portuguese, English…"),
                    "gender": _str("male ou female, se o SAPI informar"),
                    "engine": _str("sapi, mms, auto"),
                },
                [],
            ),
            voice_search,
            group="media",
        ),
        Tool(
            "avatar_search",
            "Busca apresentadores locais (papel de GET /v3/avatars). Fichas com voz padrão, não gêmeos digitais.",
            _schema({"query": _str("nome ou estilo do apresentador")}, []),
            avatar_search,
            group="media",
        ),
        Tool(
            "avatar_save",
            "Salva uma ficha de apresentador local (nome, voz padrão). Não clona pessoa.",
            _schema(
                {
                    "name": _str("nome da ficha"),
                    "description": _str("como deve falar/aparecer"),
                    "voice": _str("id de voice_search, padrão infinite"),
                    "language": _str("Portuguese"),
                    "gender": _str("opcional"),
                },
                ["name"],
            ),
            avatar_save,
            group="media",
        ),
        Tool(
            "template_search",
            "Busca templates de roteiro com {{variaveis}} (papel da Template Library do HeyGen).",
            _schema(
                {
                    "query": _str("explicador, anúncio, social…"),
                    "category": _str("training, announcements, social"),
                },
                [],
            ),
            template_search,
            group="media",
        ),
        Tool(
            "template_save",
            "Salva um template de roteiro local. Use {{variavel}} no script.",
            _schema(
                {
                    "name": _str("nome único"),
                    "script": _str("texto com {{variaveis}}"),
                    "category": _str("training, announcements, social, other"),
                },
                ["name", "script"],
            ),
            template_save,
            group="media",
        ),
        Tool(
            "audio_search",
            "Busca música e efeitos neste PC (papel de GET /v3/audio/sounds). Sem catálogo pago.",
            _schema({"query": _str("nome do arquivo de áudio"), "max_results": _int("quantidade", 8)}, []),
            audio_search,
            group="media",
        ),
    ]
