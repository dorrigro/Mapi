"""Busca local no Infinite, no mesmo papel da busca do app da Claude.

Evidência pública (não é engenharia reversa do binário):

* Ajuda da Anthropic: a busca de chats passados é RAG sob demanda. O usuário
  pede (“o que a gente discutiu sobre X?”) e aparece um *tool call*; o recorte
  volta com citação para a conversa original. Não é memória persistente.
  Escopo: chats fora de projetos, ou só dentro de um projeto. Incógnito fica de
  fora. Fonte: https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-context
* Modal de UI: um campo, uma lista, fecha e volta ao lugar. No desktop,
  Go → Search. Na web, botão Search na barra. Cobre chats e projetos.
  Fonte: https://www.weloveclaude.com/features/search
* Relato de parâmetros do tool `conversation_search` (query, max_results 1–10)
  e `recent_chats` (n, before/after). Resultados por conversa, com trecho, não
  o texto inteiro. Fonte: https://note.com/kubinashi_ai/n/n80538b2820bb
* Web search da Claude devolve título, URL e citação verificável. A lista
  oficial inclui Haiku 5.5. Fonte: https://support.claude.com/en/articles/10684626-enable-and-use-web-search
* Web search tool da Claude Sonnet 5.5 no API (max_uses, domínios, citações
  de até 150 caracteres, filtragem dinâmica): evidência e analog em
  websearch.py.
* Haiku 5.5 no app (system prompt público, 7 out 2026): o modelo se identifica
  como Haiku 5.5 no chat web/mobile/desktop. Toggles do “+” / Ajustes:
  web search, Search and reference past chats, memory. Fonte:
  https://platform.claude.com/docs/en/release-notes/system-prompts/claude-haiku-5-5
* Haiku 5.5 no API: `tool_search_tool_bm25` / `tool_search_tool_regex` —
  não carrega as dezenas de tools de uma vez; busca no catálogo e carrega 3–5.
  Fonte: https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool
* Prompting Haiku 5.5: colocar a data de hoje na busca. Fonte:
  https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-haiku-5-5
* Claude Code 2.1.312 (changelog 27 out 2026): a versão em si é OIDC, Write
  mais seguro e correções — não troca o motor de busca. Fonte:
  https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md
* Prompt interativo 2.1.312 (captura pública): 30 tools sempre carregadas,
  entre elas ToolSearch e WebSearch. Glob e Grep NÃO entram nessa lista —
  ficam deferred e o modelo pede o schema via ToolSearch. Formas de query:
  `select:Read,Edit,Grep` (nomes exatos), palavras-chave (`notebook jupyter`,
  max_results 5), `+slack send` (o token tem que aparecer no nome). O retorno
  é uma linha JSON por tool: name, description, parameters. Fonte:
  https://changelogs.core-directive.com/prompts/2.1.312/tools
* Grep no mesmo dump: ALWAYS use Grep, never bash grep/rg; default
  output_mode files_with_matches; type, glob, path, multiline, offset
  (“No entries at this offset”). Explore (subagente) para >3 buscas.

* GPT-6 no app ChatGPT (ajuda oficial): duas buscas distintas. A da barra
  lateral acha chats, projetos, imagens e arquivos já salvos (Ctrl+K);
  não pesquisa a web. A busca web é outra ferramenta, com citações e
  Sources. Fonte:
  https://help.openai.com/en/articles/10056348-finding-your-chats-projects-and-files-in-chatgpt
  https://help.openai.com/en/articles/9237897-searching-the-web-with-chatgpt
* Web search no GPT-6: o modelo reescreve o pedido em uma ou mais consultas
  direcionadas, pode mandar consultas de follow-up, e cita fontes. Memória
  salva pode entrar na reescrita (ex.: vegano + cidade). Fonte: o mesmo
  artigo de web search da OpenAI.
* GPT-6 Astra API: `web_search`, `file_search` (keyword + semântica, citações
  de arquivo, max_num_results) e `tool_search`. Ações de busca com raciocínio:
  search, open_page, find_in_page. Fontes:
  https://developers.openai.com/api/docs/models/gpt-6-astra
  https://developers.openai.com/api/docs/guides/tools-web-search
  https://developers.openai.com/api/docs/guides/tools-file-search
* Relato público sobre GPT-6: perguntas com informação que muda no tempo
  (esporte, how-to, “qual o melhor”) disparam busca web em vez de responder
  só da memória de treino. Fonte:
  https://www.camino5.com/insights/the-search-inside-chatgpt
* Gemini 4 Argon (app + API, out 2026): grounding com Google Search — o
  modelo decide se busca, gera uma ou várias consultas, devolve
  groundingMetadata: webSearchQueries, groundingChunks (uri, title) e
  groundingSupports (segmento startIndex/endIndex ligado aos chunks).
  Dá para citar no meio da frase. Combina com URL context (ler páginas
  dadas) e Google Maps. File Search é RAG semântico nos arquivos; no
  generateContent não mistura com Google Search. No app: Search no menu
  de chats, e “pergunte sobre conversas passadas” com o rótulo
  “Previous chats” em Sources. Fontes:
  https://ai.google.dev/gemini-api/docs/models/gemini-4-argon
  https://ai.google.dev/gemini-api/docs/generate-content/google-search
  https://ai.google.dev/gemini-api/docs/generate-content/file-search
  https://ai.google.dev/gemini-api/docs/url-context
  https://ai.google.dev/gemini-api/docs/generate-content/maps-grounding
  https://support.google.com/gemini/answer/13666746
* Veo 3.1 (API, preview encerrado 22 out 2026): gerador de vídeo, não
  motor de busca. Parâmetros: prompt, image, lastFrame, referenceImages
  (até 3), extensão de vídeo, personGeneration. Sem google_search na
  ficha. Fontes:
  https://ai.google.dev/gemini-api/docs/veo
  https://ai.google.dev/gemini-api/docs/models/veo-3.1-generate-preview
* App Gemini no lugar do Veo: “Find videos of…” usa informação pública
  do YouTube (vídeos, playlists, canais). Galeria: achar *meus* vídeos
  no Google Photos. Omni (substituto do Veo no app) gera vídeo com
  conhecimento de mundo; a lista de grounding do google_search não
  inclui Omni Flash. Fontes:
  https://support.google.com/gemini/answer/16622858
  https://support.google.com/gemini/answer/15734842
  https://gemini.google/overview/video-generation/
  https://ai.google.dev/gemini-api/docs/google-search
* Kling AI (app + API): busca não é a web — é a Element Library
  (personagens/props/cenas; "@" no Omni; GET custom + presets; tags) e
  a Motion Library no Motion Control, mais /app/search/all em Assets
  e Explore. Fonte:
  https://kling.ai/quickstart/klingai-element-library-3-user-guide
  https://kling.ai/document-api/api/image/o1/elements
  https://kling.ai/app/search/all
* HeyGen (app + API v3): Voice Library (busca por nome, My Voices vs
  pública, filtros língua/gênero/engine), avatares
  (GET /v3/avatars ownership public|private + default_voice), templates
  (Brand Templates, {{variáveis}}), GET /v3/audio/sounds. Sem busca web.
  Fontes:
  https://developers.heygen.com/reference/list-voices
  https://developers.heygen.com/docs/avatars
  https://developers.heygen.com/reference/list-templates
  https://developers.heygen.com/reference/search-audio-music-or-sound-effects
  https://help.heygen.com/en/articles/9834925-how-to-get-started-with-voices
  https://www.heygen.com/academy/templates
* GPT-Live-1 (ChatGPT Voice Live + API): o modelo de voz não pesquisa
  sozinho. Delega web_search / file_search a um backend (Responses) e
  continua falando; SpawnThinking dispara o fundo; não chutar o resultado
  enquanto espera. Fontes:
  https://openai.com/index/introducing-gpt-live/
  https://developers.openai.com/api/docs/guides/live-delegation
  https://developers.openai.com/api/docs/guides/live-prompting
  https://help.openai.com/en/articles/20001274-chatgpt-voice

Aqui o equivalente cabe neste PC: conversas, fatos, diário, catálogo,
código, biblioteca, consultas web reescritas e grounding (queries +
chunks + apoios). Sem índice da Google. Sem File Search store hospedado.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

_WORD = re.compile(r"[\wÀ-ÿ]+", re.UNICODE)
KINDS = ("conversation", "memory", "journal", "tool")
KIND_LABEL = {
    "conversation": "conversa",
    "memory": "memória",
    "journal": "diário",
    "tool": "ferramenta",
    "code": "código",
    "web": "internet",
    "document": "documento",
    "image": "imagem",
    "project": "projeto",
    "page": "página",
    "maps": "mapa",
    "video": "vídeo",
    "element": "elemento",
    "motion": "movimento",
    "voice": "voz",
    "avatar": "apresentador",
    "template": "template",
    "audio": "áudio",
}
_TIME_SENSITIVE = re.compile(
    r"\b(?:hoje|agora|atual|recente|ultim[oa]s?|ontem|amanha|noticia|"
    r"melhor|ganhou|placar|resultado|preco|precos|cotacao|versao|"
    r"como (?:faco|fazer|configur|instal)|who won|best|latest)\b",
    re.I,
)


@dataclass
class Hit:
    kind: str
    title: str
    excerpt: str
    when: str = ""
    source: str = ""

    def as_citation(self, index: int) -> str:
        label = KIND_LABEL.get(self.kind, self.kind)
        when = f" · {self.when}" if self.when else ""
        body = self.excerpt.strip().replace("\n", " ")
        if len(body) > 420:
            body = body[:420] + "…"
        return f"[{index}] ({label}) {self.title}{when}\n    {body}\n    fonte: {self.source}"

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "title": self.title,
            "excerpt": self.excerpt,
            "when": self.when,
            "source": self.source,
            "label": KIND_LABEL.get(self.kind, self.kind),
        }


def past_chats_enabled(cfg: Any) -> bool:
    search = dict(getattr(cfg, "search", {}) or {})
    return bool(search.get("past_chats", True))


def _tokens(query: str) -> list[str]:
    return [word for word in _WORD.findall(query or "") if len(word) > 2]


def _excerpt(text: str, query: str, radius: int = 180) -> str:
    blob = text or ""
    lower = blob.lower()
    needle = (query or "").strip().lower()
    at = lower.find(needle) if needle else -1
    if at < 0:
        for token in _tokens(query):
            at = lower.find(token.lower())
            if at >= 0:
                break
    if at < 0:
        return blob[: radius * 2].strip()
    start = max(0, at - radius)
    end = min(len(blob), at + len(needle) + radius)
    chunk = blob[start:end].strip()
    if start > 0:
        chunk = "…" + chunk
    if end < len(blob):
        chunk = chunk + "…"
    return chunk


def _stamp(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return raw[:16]


def search_conversations(memory: Any, query: str, limit: int = 5) -> list[Hit]:
    if memory is None or not query.strip():
        return []
    rows = []
    if hasattr(memory, "search_turns"):
        try:
            rows = list(memory.search_turns(query, limit) or [])
        except Exception:
            rows = []
    hits: list[Hit] = []
    for row in rows:
        when = _stamp(str(row.get("ts") or ""))
        day = when[:10] or "conversa"
        role = "você" if row.get("role") == "user" else "infinite"
        content = str(row.get("content") or "")
        hits.append(
            Hit(
                kind="conversation",
                title=f"Conversa {day}",
                excerpt=f"{role}: {_excerpt(content, query)}",
                when=when,
                source=f"turns:{row.get('id', '')}",
            )
        )
    return hits[:limit]


def search_memory(memory: Any, query: str, limit: int = 5) -> list[Hit]:
    if memory is None or not query.strip() or not hasattr(memory, "search"):
        return []
    try:
        rows = list(memory.search(query, limit) or [])
    except Exception:
        return []
    return [
        Hit(kind="memory", title="Fato", excerpt=_excerpt(str(text), query), source="facts")
        for text in rows
        if str(text).strip()
    ][:limit]


def search_journal(directory: Path | None, query: str, limit: int = 5) -> list[Hit]:
    if not query.strip() or directory is None:
        return []
    root = Path(directory)
    if not root.is_dir():
        return []
    needles = [query.lower(), *[token.lower() for token in _tokens(query)]]
    hits: list[Hit] = []
    for path in sorted(root.glob("*.md"), reverse=True):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        blob = text.lower()
        if not any(needle and needle in blob for needle in needles):
            continue
        hits.append(
            Hit(
                kind="journal",
                title=f"Diário {path.stem}",
                excerpt=_excerpt(text, query, radius=220),
                when=path.stem,
                source=str(path),
            )
        )
        if len(hits) >= limit:
            break
    return hits


def recent_chats(
    memory: Any,
    journal_dir: Path | None = None,
    limit: int = 5,
    before: str = "",
    after: str = "",
) -> list[Hit]:
    hits: list[Hit] = []
    if memory is not None and hasattr(memory, "recent_turns"):
        try:
            turns = list(memory.recent_turns(max(limit * 4, 12)) or [])
        except Exception:
            turns = []
        by_day: dict[str, list[dict]] = {}
        for turn in turns:
            day = _stamp(str(turn.get("ts") or ""))[:10] or "hoje"
            by_day.setdefault(day, []).append(turn)
        for day, group in by_day.items():
            if after and day < after[:10]:
                continue
            if before and day > before[:10]:
                continue
            preview = " / ".join(
                str(item.get("content") or "")[:80] for item in group[-2:]
            )
            hits.append(
                Hit(
                    kind="conversation",
                    title=f"Conversa {day}",
                    excerpt=preview,
                    when=day,
                    source=f"day:{day}",
                )
            )
            if len(hits) >= limit:
                break
    if journal_dir is not None:
        root = Path(journal_dir)
        if root.is_dir():
            for path in sorted(root.glob("*.md"), reverse=True)[:limit]:
                if any(hit.source == str(path) or hit.when == path.stem for hit in hits):
                    continue
                hits.append(
                    Hit(
                        kind="journal",
                        title=f"Diário {path.stem}",
                        excerpt="registro do dia",
                        when=path.stem,
                        source=str(path),
                    )
                )
    return hits[:limit]


def search(
    query: str,
    memory: Any = None,
    journal_dir: Path | None = None,
    kinds: Iterable[str] | None = None,
    limit: int = 8,
) -> list[Hit]:
    query = (query or "").strip()
    if not query:
        return []
    wanted = tuple(kinds) if kinds else KINDS
    per = max(2, limit)
    hits: list[Hit] = []
    if "conversation" in wanted:
        hits.extend(search_conversations(memory, query, per))
    if "memory" in wanted:
        hits.extend(search_memory(memory, query, per))
    if "journal" in wanted:
        hits.extend(search_journal(journal_dir, query, per))
    seen: set[str] = set()
    unique: list[Hit] = []
    for hit in hits:
        key = f"{hit.kind}:{hit.source}:{hit.excerpt[:80]}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(hit)
        if len(unique) >= limit:
            break
    return unique


def render_hits(
    query: str,
    hits: list[Hit],
    empty: str = "Nada encontrado neste PC.",
    source_banner: str = "",
) -> str:
    if not hits:
        return empty
    lines: list[str] = []
    if source_banner:
        lines.append(source_banner)
    lines.append(f'Busca local por "{query}" ({len(hits)} resultado{"s" if len(hits) != 1 else ""}):')
    lines.append("")
    for index, hit in enumerate(hits, start=1):
        lines.append(hit.as_citation(index))
        lines.append("")
    lines.append("Citação: o trecho está gravado neste PC. Não inventei o que não apareceu acima.")
    return "\n".join(lines).strip()


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def filter_web_results(results: list[dict[str, str]], allowed: list[str] | None, blocked: list[str] | None) -> list[dict[str, str]]:
    allowed_hosts = [host.lower().removeprefix("www.") for host in (allowed or []) if host]
    blocked_hosts = [host.lower().removeprefix("www.") for host in (blocked or []) if host]
    kept: list[dict[str, str]] = []
    for item in results:
        host = _host(str(item.get("url") or ""))
        if allowed_hosts and not any(host == want or host.endswith("." + want) for want in allowed_hosts):
            continue
        if blocked_hosts and any(host == deny or host.endswith("." + deny) for deny in blocked_hosts):
            continue
        kept.append(item)
    return kept


def _tool_blob(item: dict[str, Any]) -> str:
    return " ".join(
        str(part)
        for part in (
            item.get("name"),
            item.get("description"),
            item.get("group"),
            item.get("args"),
        )
        if part
    )


_TOOL_NAME_ALIASES = {
    "grep": "fs_grep",
    "glob": "fs_glob",
    "toolsearch": "tool_search",
    "read": "fs_read",
    "websearch": "web_search",
    "webfetch": "web_fetch",
}


def select_tools(catalog: list[dict[str, Any]], query: str, limit: int = 5) -> list[dict[str, Any]]:
    """ToolSearch do Claude Code 2.1.312: select:Name, +token e palavras-chave.

    Fonte pública do prompt dessa versão: select:Read,Edit,Grep carrega o schema
    exato; '+slack send' exige o token no nome; o resto é busca por palavras.
    """
    raw = (query or "").strip()
    if not raw or not catalog:
        return []
    limit = max(1, min(int(limit), 8))
    by_name = {str(item.get("name") or "").lower(): item for item in catalog}
    if raw.lower().startswith("select:"):
        names = [part.strip() for part in raw.split(":", 1)[1].split(",") if part.strip()]
        out: list[dict[str, Any]] = []
        for name in names:
            key = name.lower()
            item = by_name.get(key) or by_name.get(_TOOL_NAME_ALIASES.get(key, key))
            if item is not None:
                out.append(item)
        return out[:limit]
    pool = catalog
    rest = raw
    if raw.startswith("+"):
        token, _, rest = raw[1:].partition(" ")
        required = token.lower()
        rest = rest.strip() or token
        pool = [item for item in catalog if required in str(item.get("name") or "").lower()]
        if not rest or rest.lower() == required:
            return pool[:limit]
    ranked = {str(item.get("name") or "").lower(): item for item in pool}
    return [ranked[hit.title.lower()] for hit in search_tools(pool, rest, limit, "bm25") if hit.title.lower() in ranked]


def search_tools(catalog: list[dict[str, Any]], query: str, limit: int = 5, mode: str = "bm25") -> list[Hit]:
    """Equivalente local do tool_search BM25/regex do Haiku 5.5: só o catálogo deste PC."""
    query = (query or "").strip()
    if query.lower().startswith("select:") or query.startswith("+"):
        return [_tool_hit(item) for item in select_tools(catalog, query, limit)]
    if not query or not catalog:
        return []
    limit = max(1, min(int(limit), 8))
    mode = (mode or "bm25").lower()
    hits: list[Hit] = []
    if mode == "regex":
        try:
            pattern = re.compile(query, re.I)
        except re.error:
            return []
        for item in catalog:
            blob = _tool_blob(item)
            if pattern.search(blob) or pattern.search(str(item.get("name") or "")):
                hits.append(_tool_hit(item))
            if len(hits) >= limit:
                break
        return hits
    tokens = [token.lower() for token in _tokens(query)] or [query.lower()]
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in catalog:
        name = str(item.get("name") or "")
        blob = _tool_blob(item).lower()
        score = 0.0
        for token in tokens:
            slug = name.lower().replace("_", " ")
            if token == name.lower() or token in slug:
                score += 4.0
            score += float(blob.count(token))
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("name") or "")))
    return [_tool_hit(item) for _, item in scored[:limit]]


def _tool_hit(item: dict[str, Any]) -> Hit:
    name = str(item.get("name") or "ferramenta")
    description = str(item.get("description") or "")
    args = str(item.get("args") or "")
    excerpt = description
    if args:
        excerpt = f"{description} · args: {args}"
    return Hit(kind="tool", title=name, excerpt=excerpt, source=f"tool:{name}")


def rewrite_web_queries(query: str, *, today: date | None = None, place: str = "") -> list[str]:
    """Papel da reescrita de consulta do GPT-6: 1–3 buscas direcionadas, neste PC."""
    raw = (query or "").strip()
    if not raw:
        return []
    today = today or date.today()
    cleaned = re.sub(
        r"^(?:qual(?: e)? o |quais (?:sao )?os |me (?:diga|fale) (?:o |a )?)",
        "",
        raw,
        flags=re.I,
    ).strip() or raw
    out: list[str] = []
    for item in (raw, cleaned):
        if item and item.lower() not in {value.lower() for value in out}:
            out.append(item)
    if _TIME_SENSITIVE.search(raw) and not re.search(r"\b20\d{2}\b", raw):
        dated = f"{cleaned} {today.year}"
        if dated.lower() not in {value.lower() for value in out}:
            out.append(dated)
    if place and re.search(r"\b(?:perto|aqui|perto de mim|na minha cidade|local)\b", raw, re.I):
        local = f"{cleaned} {place}"
        if place.lower() not in raw.lower() and local.lower() not in {value.lower() for value in out}:
            out.append(local)
    return out[:3]


def find_in_text(text: str, query: str, limit: int = 8, source: str = "") -> list[Hit]:
    """Papel do find_in_page do web_search com raciocínio no GPT-6 Astra."""
    query = (query or "").strip()
    if not query or not text:
        return []
    pattern = re.compile(re.escape(query), re.I)
    hits: list[Hit] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not pattern.search(line) and not any(token.lower() in line.lower() for token in _tokens(query)):
            continue
        hits.append(
            Hit(
                kind="page",
                title=f"linha {number}",
                excerpt=line.strip()[:240],
                source=f"{source}:{number}" if source else str(number),
            )
        )
        if len(hits) >= limit:
            break
    return hits


@dataclass
class GroundingChunk:
    title: str
    uri: str
    snippet: str = ""
    kind: str = "web"


@dataclass
class GroundingSupport:
    text: str
    chunk_indices: list[int]


@dataclass
class Grounding:
    queries: list[str]
    chunks: list[GroundingChunk]
    supports: list[GroundingSupport]


def chunk_text(text: str, size: int = 420) -> list[str]:
    """File Search do Gemini parte o arquivo em pedaços; aqui o corte é por tamanho, neste PC."""
    words = [part for part in (text or "").split() if part]
    if not words:
        return []
    out: list[str] = []
    buf: list[str] = []
    n = 0
    for word in words:
        buf.append(word)
        n += len(word) + 1
        if n >= size:
            out.append(" ".join(buf))
            buf, n = [], 0
    if buf:
        out.append(" ".join(buf))
    return out


SEARCH_TYPES = ("web_search", "image_search", "video_search")
PEOPLE_IMAGE_REFUSAL = (
    "Não busco imagens de pessoas. O Image Search do Gemini Nano Banana 2.1 tem a mesma "
    "restrição. Descreva um objeto, lugar, animal, gráfico ou cena."
)
_PERSON_IMAGE = re.compile(
    r"\b(?:pessoa|pessoas|rosto humano|rostos|selfie|celebridade|famos[oa]s?|"
    r"ator|atriz|politic[oa]|cantor(?:a)?|who is this|"
    r"quem e (?:esta|esse|a pessoa)|retrato humano)\b",
    re.I,
)
_NAMED_PORTRAIT = re.compile(
    r"(?:retrato|selfie|foto d[ao] (?:rosto|cara)|pictures? of)\s+"
    r"(?:d[eoa]s?\s+)?[A-ZÁÉÍÓÚ][\wÀ-ÿ]+(?:\s+[A-ZÁÉÍÓÚ][\wÀ-ÿ]+)+",
)


def parse_search_types(raw: Any, query: str = "") -> list[str]:
    """search_types: web_search, image_search (Nano Banana 2.1) e video_search (achar vídeos, app Veo/Gemini)."""
    items: list[str] = []
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[\s,|;]+", raw) if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw if str(part).strip()]
    out: list[str] = []
    aliases = {
        "web": "web_search",
        "web_search": "web_search",
        "google_search": "web_search",
        "image": "image_search",
        "images": "image_search",
        "image_search": "image_search",
        "google_image_search": "image_search",
        "video": "video_search",
        "videos": "video_search",
        "video_search": "video_search",
        "youtube": "video_search",
        "youtube_search": "video_search",
    }
    for item in items:
        key = aliases.get(item.lower().replace("-", "_"))
        if key in SEARCH_TYPES and key not in out:
            out.append(key)
    if out:
        return out
    if query and re.search(r"\b(?:imagens?|fotos?)\b", query, re.I):
        return ["image_search"]
    if query and re.search(r"\b(?:videos?|youtube|clipes?)\b", query, re.I):
        return ["video_search"]
    return ["web_search"]


def blocks_people_image_search(query: str) -> bool:
    text = (query or "").strip()
    if not text:
        return False
    return bool(_PERSON_IMAGE.search(text) or _NAMED_PORTRAIT.search(text))


def format_search_suggestions(queries: list[str] | None, query: str = "") -> str:
    """Nano Banana 2.1 exige mostrar search_suggestions quando a busca entra na resposta."""
    shown: list[str] = []
    for item in [query, *(queries or [])]:
        value = str(item or "").strip()
        if value and value.lower() not in {part.lower() for part in shown}:
            shown.append(value)
    if not shown:
        return ""
    return "Sugestões de busca: " + " · ".join(shown)


def grounding_from_images(results: list[dict[str, str]], queries: list[str] | None = None) -> Grounding:
    chunks: list[GroundingChunk] = []
    supports: list[GroundingSupport] = []
    for item in results:
        uri = str(item.get("url") or item.get("image") or "")
        snippet = str(item.get("snippet") or item.get("page") or item.get("title") or "").strip()
        chunks.append(
            GroundingChunk(
                title=str(item.get("title") or "(imagem)"),
                uri=uri,
                snippet=snippet,
                kind="image",
            )
        )
        if snippet:
            supports.append(GroundingSupport(text=snippet, chunk_indices=[len(chunks) - 1]))
    return Grounding(queries=list(queries or []), chunks=chunks, supports=supports)


def grounding_from_videos(results: list[dict[str, str]], queries: list[str] | None = None) -> Grounding:
    chunks: list[GroundingChunk] = []
    supports: list[GroundingSupport] = []
    for item in results:
        uri = str(item.get("url") or item.get("content") or "")
        snippet = str(item.get("snippet") or item.get("duration") or item.get("title") or "").strip()
        chunks.append(
            GroundingChunk(
                title=str(item.get("title") or "(vídeo)"),
                uri=uri,
                snippet=snippet,
                kind="video",
            )
        )
        if snippet:
            supports.append(GroundingSupport(text=snippet, chunk_indices=[len(chunks) - 1]))
    return Grounding(queries=list(queries or []), chunks=chunks, supports=supports)


def format_video_results(
    query: str,
    results: list[dict[str, str]],
    queries: list[str] | None = None,
) -> str:
    if not results:
        return "Nenhum vídeo público. Reformule (isto acha vídeos na web, não gera um clipe)."
    suggestions = format_search_suggestions(queries, query)
    body = format_grounding(
        query,
        grounding_from_videos(results, queries or [query]),
        note=(
            "Achar vídeos (Gemini/Veo no app: “Find videos of…”). "
            "Cito a URL pública; não baixei o arquivo e não uso a API do YouTube."
        ),
    )
    if suggestions:
        return suggestions + "\n" + body
    return body


def format_image_results(
    query: str,
    results: list[dict[str, str]],
    queries: list[str] | None = None,
) -> str:
    if not results:
        return "Nenhuma imagem. Reformule (não uso isso para buscar pessoas)."
    suggestions = format_search_suggestions(queries, query)
    body = format_grounding(
        query,
        grounding_from_images(results, queries or [query]),
        note=(
            "Grounding com busca de imagens (search_types: image_search, Nano Banana 2.1). "
            "URLs são contexto visual citado, não baixei o arquivo. Não busco pessoas."
        ),
    )
    if suggestions:
        return suggestions + "\n" + body
    return body


def grounding_from_web(results: list[dict[str, str]], queries: list[str] | None = None) -> Grounding:
    chunks: list[GroundingChunk] = []
    supports: list[GroundingSupport] = []
    for item in results:
        chunks.append(
            GroundingChunk(
                title=str(item.get("title") or "(sem título)"),
                uri=str(item.get("url") or ""),
                snippet=str(item.get("snippet") or "").strip(),
                kind="web",
            )
        )
        text = str(item.get("snippet") or item.get("title") or "").strip()
        if text:
            supports.append(GroundingSupport(text=text, chunk_indices=[len(chunks) - 1]))
    return Grounding(queries=list(queries or []), chunks=chunks, supports=supports)


def grounding_from_hits(hits: list[Hit], queries: list[str] | None = None) -> Grounding:
    chunks: list[GroundingChunk] = []
    supports: list[GroundingSupport] = []
    for hit in hits:
        chunks.append(
            GroundingChunk(
                title=hit.title,
                uri=hit.source,
                snippet=hit.excerpt,
                kind=hit.kind or "file",
            )
        )
        if hit.excerpt:
            supports.append(GroundingSupport(text=hit.excerpt, chunk_indices=[len(chunks) - 1]))
    return Grounding(queries=list(queries or []), chunks=chunks, supports=supports)


def format_grounding(query: str, grounding: Grounding, note: str = "") -> str:
    """Papel do groundingMetadata do Gemini 4 Argon: queries, chunks e apoios trecho→fonte."""
    if not grounding.chunks:
        return "Nenhuma fonte para ancorar. Reformule ou aponte uma URL."
    today = date.today().isoformat()
    lines = [f"Data de hoje: {today}", f'Grounding para "{query}":']
    if grounding.queries:
        lines.append("webSearchQueries: " + " | ".join(grounding.queries))
    lines.append("")
    for index, chunk in enumerate(grounding.chunks, start=1):
        label = KIND_LABEL.get(chunk.kind, chunk.kind)
        lines.append(f"[{index}] ({label}) {chunk.title or '(sem título)'}")
        if chunk.uri:
            lines.append(f"    {chunk.uri}")
        snippet = chunk.snippet.strip()
        if snippet:
            lines.append(f'    "{snippet[:240]}"')
        lines.append("")
    if grounding.supports:
        lines.append("Apoios (trecho → fontes):")
        for support in grounding.supports:
            refs = "".join(f"[{index + 1}]" for index in support.chunk_indices)
            body = support.text.strip().replace("\n", " ")[:180]
            lines.append(f'  "{body}" → {refs}')
        lines.append("")
    if note:
        lines.append(note)
        lines.append("")
    lines.append("Citação: só o que está nas fontes acima. Não inventei o resto.")
    return "\n".join(lines).strip()


def format_web_results(query: str, results: list[dict[str, str]], queries: list[str] | None = None) -> str:
    """Citações da busca web: título, URL, trecho. Consultas reescritas quando houver."""
    if not results:
        return "Nenhum resultado. Reformule a busca ou use web_fetch numa URL específica."
    today = date.today().isoformat()
    lines = [f"Data de hoje: {today}", f'Resultados na internet para "{query}":']
    extra = [item for item in (queries or []) if item and item.strip().lower() != query.strip().lower()]
    shown = [query] + extra if extra else [query]
    if extra:
        lines.append("Consultas: " + " | ".join(shown))
    suggestions = format_search_suggestions(shown, query)
    if suggestions:
        lines.append(suggestions)
    lines.append("")
    for index, item in enumerate(results, start=1):
        lines.append(f"[{index}] {item.get('title') or '(sem título)'}")
        lines.append(f"    {item.get('url') or ''}")
        snippet = str(item.get("snippet") or "").strip()
        if snippet:
            lines.append(f'    "{snippet}"')
        lines.append("")
    lines.append("Apoios (trecho → fontes):")
    for index, item in enumerate(results, start=1):
        snippet = str(item.get("snippet") or item.get("title") or "").strip()
        if snippet:
            lines.append(f'  "{snippet[:180]}" → [{index}]')
    lines.append("")
    lines.append("Citação: confira o URL acima. Não inventei o que não está nestes trechos.")
    return "\n".join(lines).strip()
