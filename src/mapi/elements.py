"""Biblioteca local de elementos, no mesmo papel da Element Library do Kling AI.

Evidência pública (não é o binário do app):

* Guia oficial (5 fev 2026): Element Library — personagens, animais, props,
  figurinos, cenas, efeitos. Criar uma vez, reusar. No Omni, digite "@" para
  chamar um elemento; "Add from Element Library" para navegar. Nomes únicos.
  Fonte: https://kling.ai/quickstart/klingai-element-library-3-user-guide
* API: POST/GET /v1/general/advanced-custom-elements, GET presets, tags
  (Character, Animal, Item, Costume, Scene, Effect). Prompt Omni:
  "Character @element_1" + mapa element_1 → id.
  Fonte: https://kling.ai/document-api/api/image/o1/elements
* App: busca global /app/search/all (Explore, Assets, ferramentas).
  Motion Control escolhe um clipe na Motion Library.
  Fonte: https://kling.ai/app/search/all
  Fonte: https://kling.ai/quickstart/motion-control-user-guide

Aqui não há conta Kling. Elementos são JSON + caminhos neste PC
(data/elementos). Movimentos são receitas de câmera em texto, não vídeos
baixados. @Nome no prompt de geração expande a descrição e, se houver
imagem local, usa como referência — sem enviar nada para a Kuaishou.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from .search import Hit, _excerpt, _tokens, format_grounding, grounding_from_hits
from .tools import Tool, ToolContext, ToolError, _int, _schema, _str, _truncate

ELEMENT_TYPES = ("character", "animal", "prop", "costume", "scene", "effect", "other")
TYPE_ALIASES = {
    "personagem": "character",
    "character": "character",
    "animal": "animal",
    "prop": "prop",
    "objeto": "prop",
    "item": "prop",
    "figurino": "costume",
    "costume": "costume",
    "roupa": "costume",
    "cena": "scene",
    "scene": "scene",
    "efeito": "effect",
    "effect": "effect",
    "outro": "other",
    "other": "other",
}
_AT = re.compile(r"\[@([^\]]+)\]|@([\wÀ-ÿ][\wÀ-ÿ._-]*)")
_SLUG = re.compile(r"[^a-z0-9]+")
_FOLD = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüç", "aaaaaeeeeiiiiooooouuuuc")


def _fold(text: str) -> str:
    return (text or "").lower().translate(_FOLD)

# Receitas nossas de câmera/movimento — analogia da Motion Library, texto local.
MOTIONS: list[dict[str, str]] = [
    {
        "name": "órbita",
        "description": "Câmera gira cerca de 90° em torno do sujeito, sujeito no centro, ambiente estável.",
        "tags": "camera orbita produto",
    },
    {
        "name": "aproximação",
        "description": "Câmera avança em linha até um close do rosto ou do objeto, fundo desfocando.",
        "tags": "camera push-in close",
    },
    {
        "name": "panorâmica",
        "description": "Pan horizontal lento da esquerda para a direita, revelando a paisagem.",
        "tags": "camera pan ken-burns",
    },
    {
        "name": "tilt",
        "description": "Câmera sobe ou desce no eixo vertical, revelando altura ou chão.",
        "tags": "camera tilt vertical",
    },
    {
        "name": "tracking",
        "description": "Câmera acompanha o sujeito em movimento lateral, velocidade constante.",
        "tags": "camera tracking follow",
    },
    {
        "name": "estático",
        "description": "Câmera parada; só o sujeito se move. Bom para diálogo e produtos.",
        "tags": "camera lockoff estatico",
    },
]


def elements_dir(cfg: Any) -> Path:
    data = Path(getattr(cfg, "data_dir", "") or ".")
    path = data / "elementos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def slugify(name: str) -> str:
    folded = (
        name.lower()
        .replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ã", "a")
        .replace("õ", "o")
        .replace("ç", "c")
    )
    slug = _SLUG.sub("-", folded).strip("-")
    return slug[:40] or "elemento"


def normalize_type(raw: str) -> str:
    key = (raw or "other").strip().lower()
    return TYPE_ALIASES.get(key, key if key in ELEMENT_TYPES else "other")


def _load_one(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not str(data.get("name") or "").strip():
        return None
    data["path"] = str(path)
    data["slug"] = str(data.get("slug") or path.stem)
    return data


def list_elements(cfg: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for path in sorted(elements_dir(cfg).glob("*.json")):
        item = _load_one(path)
        if item:
            found.append(item)
    return found


def get_element(cfg: Any, name: str) -> dict[str, Any] | None:
    want = slugify(name)
    folded = name.strip().lower()
    for item in list_elements(cfg):
        if item.get("slug") == want or str(item.get("name") or "").strip().lower() == folded:
            return item
    return None


def save_element(
    cfg: Any,
    *,
    name: str,
    description: str = "",
    type_name: str = "other",
    images: list[str] | None = None,
    video: str = "",
    voice: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise ToolError("nome do elemento vazio")
    if len(name) > 40:
        raise ToolError("nome do elemento com no máximo 40 caracteres")
    slug = slugify(name)
    existing = get_element(cfg, name)
    path = Path(existing["path"]) if existing else elements_dir(cfg) / f"{slug}.json"
    payload = {
        "name": name,
        "slug": slug,
        "type": normalize_type(type_name),
        "description": (description or "").strip()[:400],
        "reference_type": "video_refer" if video else "image_refer",
        "images": [str(Path(item).expanduser()) for item in (images or []) if str(item).strip()][:4],
        "video": str(Path(video).expanduser()) if video else "",
        "voice": voice.strip(),
        "tags": [str(tag).strip() for tag in (tags or []) if str(tag).strip()][:8],
        "updated": date.today().isoformat(),
    }
    if existing:
        payload["created"] = existing.get("created") or payload["updated"]
    else:
        payload["created"] = payload["updated"]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    payload["path"] = str(path)
    return payload


def search_elements(
    cfg: Any,
    query: str,
    limit: int = 8,
    type_name: str = "",
) -> list[Hit]:
    items = list_elements(cfg)
    wanted = normalize_type(type_name) if type_name else ""
    if wanted:
        items = [item for item in items if item.get("type") == wanted]
    query = (query or "").strip()
    if not query:
        return [_element_hit(item) for item in items[: max(1, min(int(limit), 20))]]
    tokens = [_fold(token) for token in _tokens(query)] or [_fold(query)]
    scored: list[tuple[float, Hit]] = []
    for item in items:
        blob = _fold(
            " ".join(
                [
                    str(item.get("name") or ""),
                    str(item.get("slug") or ""),
                    str(item.get("description") or ""),
                    str(item.get("type") or ""),
                    " ".join(item.get("tags") or []),
                ]
            )
        )
        score = 0.0
        for token in tokens:
            if token == str(item.get("slug") or "") or token == str(item.get("name") or "").lower():
                score += 6.0
            if token in blob:
                score += 2.0
            score += float(blob.count(token))
        if score <= 0:
            continue
        scored.append((score, _element_hit(item, query)))
    scored.sort(key=lambda pair: (-pair[0], pair[1].title.lower()))
    return [hit for _, hit in scored[: max(1, min(int(limit), 10))]]


def search_motions(query: str, limit: int = 8) -> list[Hit]:
    query = _fold((query or "").strip())
    hits: list[Hit] = []
    for item in MOTIONS:
        blob = _fold(f"{item['name']} {item['description']} {item['tags']}")
        if query and query not in blob and not any(_fold(token) in blob for token in _tokens(query)):
            continue
        hits.append(
            Hit(
                kind="motion",
                title=item["name"],
                excerpt=item["description"],
                source=f"motion:{item['name']}",
            )
        )
        if len(hits) >= max(1, min(int(limit), 10)):
            break
    if query and not hits:
        return []
    if not query:
        return [
            Hit(kind="motion", title=item["name"], excerpt=item["description"], source=f"motion:{item['name']}")
            for item in MOTIONS[: max(1, min(int(limit), 10))]
        ]
    return hits


def expand_at_mentions(prompt: str, cfg: Any) -> tuple[str, list[str], list[str]]:
    """Troca [@Nome]/@slug pela descrição do elemento e devolve imagens locais ligadas."""
    bound: list[str] = []
    notes: list[str] = []

    def replace(match: re.Match[str]) -> str:
        raw = (match.group(1) or match.group(2) or "").strip()
        if not raw:
            return match.group(0)
        item = get_element(cfg, raw)
        if item is None:
            notes.append(f"@{raw} não está na biblioteca de elementos.")
            return match.group(0)
        for image in item.get("images") or []:
            path = Path(str(image))
            if path.is_file() and str(path) not in bound:
                bound.append(str(path))
        desc = str(item.get("description") or item.get("name") or raw).strip()
        return f"{item.get('name')} ({desc})"

    expanded = _AT.sub(replace, prompt)
    return expanded, bound[:4], notes


def _element_hit(item: dict[str, Any], query: str = "") -> Hit:
    name = str(item.get("name") or item.get("slug") or "elemento")
    desc = str(item.get("description") or "")
    kind = str(item.get("type") or "other")
    excerpt = _excerpt(f"{kind} · {desc}", query, radius=160) if query else f"{kind} · {desc}"
    return Hit(
        kind="element",
        title=f"@{item.get('slug') or slugify(name)} {name}",
        excerpt=excerpt or name,
        when=str(item.get("updated") or item.get("created") or ""),
        source=str(item.get("path") or ""),
    )


def element_search(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query") or args.get("name") or "").strip()
    limit = int(args.get("max_results") or args.get("limit") or 8)
    hits = search_elements(ctx.config, query, limit=limit, type_name=str(args.get("type") or ""))
    if not hits:
        if query:
            return 'Nenhum elemento combina. Crie um com element_save (nome + descrição + imagem local).'
        return "Biblioteca de elementos vazia. Salve um com element_save."
    return format_grounding(
        query or "elementos",
        grounding_from_hits(hits, [query] if query else ["elementos"]),
        note=(
            "Element Library local (Kling: @ no Omni, GET custom/presets). "
            "Use @slug no prompt de generate_image/generate_video. Sem conta Kling."
        ),
    )


def motion_search(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query") or "").strip()
    hits = search_motions(query, limit=int(args.get("max_results") or args.get("limit") or 8))
    if not hits:
        return "Nenhum movimento nessa receita. Tente órbita, aproximação, panorâmica, tilt, tracking."
    return format_grounding(
        query or "movimentos",
        grounding_from_hits(hits, [query] if query else ["movimentos"]),
        note="Motion Library local: receitas de câmera em texto, não clipe baixado da Kling.",
    )


def element_save(args: dict[str, Any], ctx: ToolContext) -> str:
    name = str(args.get("name") or args.get("element_name") or "").strip()
    if not name:
        raise ToolError("name vazio")
    images = str(args.get("images") or args.get("image") or "")
    tags = str(args.get("tags") or "")
    saved = save_element(
        ctx.config,
        name=name,
        description=str(args.get("description") or args.get("element_description") or ""),
        type_name=str(args.get("type") or args.get("element_type") or "other"),
        images=[part.strip() for part in images.replace(";", ",").split(",") if part.strip()],
        video=str(args.get("video") or ""),
        voice=str(args.get("voice") or ""),
        tags=[part.strip() for part in tags.replace(";", ",").split(",") if part.strip()],
    )
    refs = ", ".join(saved.get("images") or []) or "(sem imagem local)"
    return _truncate(
        f"elemento salvo: @{saved['slug']} ({saved['type']})\n"
        f"nome: {saved['name']}\n"
        f"descrição: {saved.get('description') or '(vazia)'}\n"
        f"imagens: {refs}\n"
        f"arquivo: {saved['path']}\n"
        f"No prompt: gere uma imagem de [@{saved['name']}] na rua."
    )


def build_element_tools() -> list[Tool]:
    return [
        Tool(
            "element_search",
            "Busca a biblioteca local de elementos (Kling Element Library neste PC): nome, tipo, tags, @slug. Sem a nuvem da Kling.",
            _schema(
                {
                    "query": _str("nome, tipo ou @slug; vazio lista todos"),
                    "type": {
                        "type": "string",
                        "enum": ["", *ELEMENT_TYPES],
                        "description": "character, animal, prop, costume, scene, effect",
                    },
                    "max_results": _int("quantidade", 8),
                },
                [],
            ),
            element_search,
            group="media",
        ),
        Tool(
            "element_save",
            "Cria ou atualiza um elemento local (nome único, descrição, imagens neste PC). Analogia do POST advanced-custom-elements, sem API Kling.",
            _schema(
                {
                    "name": _str("nome único, até 40 caracteres"),
                    "description": _str("traços que a geração deve manter"),
                    "type": {
                        "type": "string",
                        "enum": list(ELEMENT_TYPES),
                        "default": "other",
                    },
                    "images": _str("caminhos de imagem, separados por vírgula, até 4"),
                    "video": _str("vídeo local opcional"),
                    "voice": _str("nota de voz, sem clonar ninguém"),
                    "tags": _str("etiquetas separadas por vírgula"),
                },
                ["name"],
            ),
            element_save,
            group="media",
        ),
        Tool(
            "motion_search",
            "Busca receitas de câmera/movimento neste PC (papel da Motion Library do Kling). Texto, não baixa clipe.",
            _schema(
                {"query": _str("órbita, aproximação, panorâmica…"), "max_results": _int("quantidade", 8)},
                [],
            ),
            motion_search,
            group="media",
        ),
    ]
