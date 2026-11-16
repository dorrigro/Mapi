"""Catálogo de filmes, séries e animações — metadados públicos, sem pirataria.

Não existe "catálogo completo da Netflix" aberto: cada plataforma é dona dos seus
dados. O Infinite consulta fontes públicas e sem chave (TVmaze, MyAnimeList via
Jikan, Wikipédia) e monta links de busca oficiais para você assistir no serviço
que já assina.
"""

from __future__ import annotations

import html as htmllib
import re
from typing import Any

import httpx

from .tools import Tool, ToolContext, ToolError, _int, _schema, _str, _truncate

UA = {
    "User-Agent": "Infinite/0.1 (assistente pessoal local)",
    "Accept": "application/json",
}
PLATFORMS = {
    "Netflix": "https://www.netflix.com/search?q={query}",
    "Prime Video": "https://www.primevideo.com/search/ref=atv_nb_sr?phrase={query}",
    "Disney+": "https://www.disneyplus.com/search?q={query}",
    "Max": "https://play.max.com/search?q={query}",
    "Globoplay": "https://globoplay.globo.com/busca/?q={query}",
    "Apple TV": "https://tv.apple.com/search?term={query}",
    "Paramount+": "https://www.paramountplus.com/search/?q={query}",
    "JustWatch": "https://www.justwatch.com/br/busca?q={query}",
    "YouTube (trailer)": "https://www.youtube.com/results?search_query={query}+trailer+oficial",
}
FREE_PLATFORMS = {
    "Internet Archive (domínio público)": "https://archive.org/search?query=title%3A%28{query}%29+AND+mediatype%3Amovies",
    "Pluto TV (grátis com anúncios)": "https://pluto.tv/br/search?q={query}",
    "Plex (grátis com anúncios)": "https://watch.plex.tv/search?q={query}",
    "Tubi (grátis com anúncios)": "https://tubitv.com/search/{query}",
}


def _clean(value: str | None) -> str:
    text = re.sub(r"(?is)<[^>]+>", " ", str(value or ""))
    return re.sub(r"\s+", " ", htmllib.unescape(text)).strip()


def _get(url: str, params: dict[str, Any] | None = None, timeout: float = 25) -> Any:
    try:
        response = httpx.get(url, params=params, headers=UA, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"fonte indisponível ({url.split('/')[2]}): {exc}") from None


def _series(query: str, limit: int) -> list[str]:
    data = _get("https://api.tvmaze.com/search/shows", {"q": query})
    lines: list[str] = []
    for item in data[:limit]:
        show = item.get("show", {})
        genres = ", ".join(show.get("genres", [])) or "sem gênero"
        year = str(show.get("premiered") or "")[:4] or "ano desconhecido"
        rating = (show.get("rating") or {}).get("average")
        note = f"nota {rating}" if rating else "sem nota"
        summary = _clean(show.get("summary"))[:240]
        channel = (show.get("webChannel") or {}).get("name") or (show.get("network") or {}).get("name") or ""
        extra = f" · {channel}" if channel else ""
        lines.append(
            f"- [série] {show.get('name')} ({year}) · {genres} · {note}{extra}\n"
            f"  {summary}\n  {show.get('url', '')}"
        )
    return lines


def _anime(query: str, limit: int) -> list[str]:
    data = _get(
        "https://api.jikan.moe/v4/anime",
        {"q": query, "limit": limit, "sfw": "true", "order_by": "score", "sort": "desc"},
    )
    lines: list[str] = []
    for item in (data.get("data") or [])[:limit]:
        title = item.get("title") or item.get("title_english") or "?"
        year = (item.get("aired") or {}).get("prop", {}).get("from", {}).get("year") or "?"
        kind = item.get("type") or "anime"
        episodes = item.get("episodes") or "?"
        score = item.get("score") or "sem nota"
        synopsis = _clean(item.get("synopsis"))[:240]
        lines.append(
            f"- [desenho/anime] {title} ({year}) · {kind} · {episodes} ep. · nota {score}\n"
            f"  {synopsis}\n  {item.get('url', '')}"
        )
    return lines


def _film(query: str, limit: int) -> list[str]:
    search = _get(
        "https://pt.wikipedia.org/w/api.php",
        {
            "action": "query",
            "list": "search",
            "srsearch": f"{query} filme",
            "srlimit": limit,
            "format": "json",
            "formatversion": "2",
        },
    )
    hits = (search.get("query") or {}).get("search") or []
    titles = [hit.get("title", "") for hit in hits if hit.get("title")]
    if not titles:
        return []
    safe_titles = "|".join(title.replace("|", " ") for title in titles)
    details = _get(
        "https://pt.wikipedia.org/w/api.php",
        {
            "action": "query",
            "prop": "extracts",
            "exintro": "1",
            "explaintext": "1",
            "redirects": "1",
            "titles": safe_titles,
            "format": "json",
            "formatversion": "2",
        },
    )
    pages = {page.get("title"): page for page in (details.get("query") or {}).get("pages") or []}
    lines: list[str] = []
    for title in titles:
        page = pages.get(title) or {}
        extract = _clean(page.get("extract"))[:300]
        link = f"https://pt.wikipedia.org/wiki/{title.replace(' ', '_')}"
        lines.append(f"- [filme] {title}\n  {extract}\n  {link}")
    return lines


def _archive(query: str, limit: int) -> list[str]:
    data = _get(
        "https://archive.org/advancedsearch.php",
        {
            "q": (
                f"title:({query}) AND mediatype:movies AND "
                "collection:(feature_films OR opensource_movies OR classic_tv)"
            ),
            "fl[]": ["identifier", "title", "year"],
            "rows": limit,
            "page": 1,
            "output": "json",
        },
    )
    lines: list[str] = []
    for doc in (data.get("response") or {}).get("docs") or []:
        identifier = doc.get("identifier", "")
        if not identifier:
            continue
        title = doc.get("title") or identifier
        year = doc.get("year") or "ano desconhecido"
        lines.append(
            f"- [grátis/legal] {title} ({year})\n"
            f"  https://archive.org/details/{identifier}"
        )
    return lines


def media_search(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ToolError("informe o título ou tema")
    kind = str(args.get("kind", "todos")).strip().lower()
    limit = max(1, min(int(args.get("limit") or 5), 10))
    blocks: list[str] = []
    errors: list[str] = []

    if kind in {"todos", "serie", "série"}:
        try:
            blocks.extend(_series(query, limit))
        except ToolError as exc:
            errors.append(str(exc))
    if kind in {"todos", "desenho", "anime", "animação", "animacao"}:
        try:
            blocks.extend(_anime(query, limit))
        except ToolError as exc:
            errors.append(str(exc))
    if kind in {"todos", "filme"}:
        try:
            blocks.extend(_film(query, limit))
        except ToolError as exc:
            errors.append(str(exc))
        try:
            blocks.extend(_archive(query, limit))
        except ToolError as exc:
            errors.append(str(exc))

    if not blocks:
        note = "\n".join(errors) if errors else "nada encontrado"
        return f"sem resultados para '{query}' ({note})"
    header = f"resultados para '{query}' (metadados públicos; disponibilidade varia por plataforma):"
    return _truncate(header + "\n" + "\n".join(blocks[: limit * 2]))


def where_to_watch(args: dict[str, Any], ctx: ToolContext) -> str:
    title = str(args.get("title", "")).strip()
    if not title:
        raise ToolError("informe o título")
    from urllib.parse import quote

    encoded = quote(title)
    lines = [f"onde procurar '{title}':", "", "grátis e legal:"]
    lines.extend(f"- {name}: {pattern.format(query=encoded)}" for name, pattern in FREE_PLATFORMS.items())
    lines.extend(["", "streaming por assinatura:"])
    lines.extend(f"- {name}: {pattern.format(query=encoded)}" for name, pattern in PLATFORMS.items())
    lines.append("")
    lines.append(
        "A disponibilidade muda por país e por data; o link mostra o catálogo atual. "
        "O Infinite não acessa nem indica fontes piratas."
    )
    return "\n".join(lines)


def build_media_tools() -> list[Tool]:
    return [
        Tool(
            "media_search",
            "Busca filmes (Wikipédia), séries (TVmaze), desenhos/animes (MyAnimeList) e títulos "
            "de domínio público (Internet Archive). Traz sinopse, ano e link da fonte.",
            _schema(
                {
                    "query": _str("título ou tema"),
                    "kind": _str("todos | filme | serie | desenho"),
                    "limit": _int("resultados por fonte", 5),
                },
                ["query"],
            ),
            media_search,
            group="media",
        ),
        Tool(
            "where_to_watch",
            "Monta links de busca oficiais e opções gratuitas e legais (Internet Archive, Pluto TV, "
            "Plex, Tubi, Netflix, Prime, Disney+, Max, Globoplay, Apple TV, Paramount+, JustWatch).",
            _schema({"title": _str("título")}, ["title"]),
            where_to_watch,
            group="media",
        ),
    ]
